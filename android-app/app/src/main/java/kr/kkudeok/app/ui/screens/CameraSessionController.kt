package kr.kkudeok.app.ui.screens

import android.content.Context
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import androidx.camera.core.Camera
import androidx.camera.core.CameraEffect
import androidx.camera.core.CameraInfo
import androidx.camera.core.CameraSelector
import androidx.camera.core.CameraState
import androidx.camera.core.CompositionSettings
import androidx.camera.core.ConcurrentCamera
import androidx.camera.core.MirrorMode
import androidx.camera.core.Preview
import androidx.camera.core.UseCaseGroup
import androidx.camera.effects.OverlayEffect
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.FallbackStrategy
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.VideoCapture
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.Observer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.concurrent.atomic.AtomicInteger
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/**
 * 동의 녹화용 카메라 세션 하나(Preview·VideoCapture·OverlayEffect·HandlerThread·카메라 바인딩)를 한 단위로 관리합니다.
 *
 * 강제 종료 원인(Unable to update texture contents @ kkudeok-overlay):
 *  - 큰/작은 화면 전환 때마다 이전 OverlayEffect를 닫지 않은 채 같은 HandlerThread에 새 OverlayEffect(새 GL 컨텍스트)를 만들어,
 *    이전 SurfaceTexture의 onFrameAvailable이 다른 EGL 컨텍스트가 current인 상태로 실행됨.
 * 해결:
 *  - 세션마다 독립 HandlerThread. 전환 순서: 그리기 해제 → unbind → 이전 effect.close() → (이전 카메라가 CLOSED가 된 뒤) 이전 스레드 종료
 *    → 새 세션 생성·바인딩. 바인딩은 Mutex로 직렬화하고 세대(generation) 번호로 뒤늦은 콜백을 무시.
 *  - CameraX 1.5.1의 CompositionSettings(메인/PIP 위치)는 bind 시점에 고정되고 바꾸는 API가 없으므로,
 *    저장되는 MP4의 배치를 바꾸려면 재바인딩이 필요함 → 위 순서로 안전하게 재바인딩.
 */
class CameraSessionController(
    private val ctx: Context,
    private val owner: LifecycleOwner,
    private val previewView: PreviewView,
    private val draw: (androidx.camera.effects.Frame) -> Boolean,
    private val listener: Listener,
) {
    interface Listener {
        fun onBound(dual: Boolean, dualSupported: Boolean, dualError: String?, videoCapture: VideoCapture<Recorder>)
        fun onBindFailed(message: String)
        /** 다른 앱 점유·카메라 비활성화 등 실행 중 오류 */
        fun onCameraError(message: String)
    }

    private class Session(val gen: Int, val thread: HandlerThread, val effect: OverlayEffect, val videoCapture: VideoCapture<Recorder>,
                          val cameras: List<Camera>, val observers: MutableList<Pair<Camera, Observer<CameraState>>> = mutableListOf())

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val mutex = Mutex()
    private val generation = AtomicInteger(0)
    private var provider: ProcessCameraProvider? = null
    private var session: Session? = null
    @Volatile var released = false; private set
    /** 같은 기기에서 동시 촬영 바인딩이 한 번 실패하면 이후에는 단일 카메라로(런타임 판단, 모델명으로 단정하지 않음) */
    private var dualFailed: String? = null

    fun bind(useFront: Boolean) {
        val myGen = generation.incrementAndGet()
        scope.launch {
            mutex.withLock {
                if (released || myGen != generation.get()) return@withLock // 더 새 요청이 있으면 건너뜀
                val p = try { provider ?: awaitProvider().also { provider = it } } catch (e: Exception) {
                    listener.onBindFailed("카메라를 준비하지 못했어요. 센터 문의로 진행할 수 있어요."); return@withLock
                }
                teardown(p) // 이전 세션을 완전히 정리한 뒤에만 새 effect 생성
                if (released || myGen != generation.get()) return@withLock
                try {
                    session = create(p, myGen, useFront)
                } catch (e: Exception) {
                    Log.w(TAG, "bind failed: ${e.javaClass.simpleName}")
                    teardown(p)
                    listener.onBindFailed("카메라를 연결하지 못했어요. 다른 앱이 카메라를 쓰는지 확인하거나 센터 문의로 진행하세요.")
                }
            }
        }
    }

    /** 화면 이탈: 모든 카메라·effect·스레드 반환. 녹화 중이면 호출 쪽에서 Finalize 뒤 부르도록 함. */
    fun release() {
        if (released) return
        released = true
        generation.incrementAndGet()
        scope.launch {
            mutex.withLock { provider?.let { teardown(it) } }
            scope.cancel()
        }
    }

    private suspend fun awaitProvider(): ProcessCameraProvider = suspendCancellableCoroutine { cont ->
        val f = ProcessCameraProvider.getInstance(ctx)
        f.addListener({
            try { cont.resume(f.get()) } catch (e: Exception) { cont.resumeWithException(e) }
        }, ContextCompat.getMainExecutor(ctx))
        cont.invokeOnCancellation { /* 결과는 무시됨(세대 번호로도 차단) */ }
    }

    private fun create(p: ProcessCameraProvider, gen: Int, useFront: Boolean): Session {
        val thread = HandlerThread("kkudeok-overlay-$gen").also { it.start() }
        val handler = Handler(thread.looper)
        val effect = OverlayEffect(CameraEffect.PREVIEW or CameraEffect.VIDEO_CAPTURE, 0, handler) { t ->
            Log.w(TAG, "overlay error: ${t.javaClass.simpleName}")
            ContextCompat.getMainExecutor(ctx).execute { if (gen == generation.get()) listener.onCameraError("화면 합성 중 오류가 났어요. 카메라를 다시 준비해 주세요.") }
        }
        effect.setOnDrawListener { f -> if (gen == generation.get()) draw(f) else true }
        val preview = Preview.Builder().build().also { it.surfaceProvider = previewView.surfaceProvider }
        // 얼굴·신청 내용·서명 판독에 충분한 HD(동시 촬영 시 기기가 정한 크기)·2.5Mbps H.264(하드웨어 인코더) → 150초 ≈ 47MB < 58MiB
        val recorder = Recorder.Builder()
            .setQualitySelector(QualitySelector.from(Quality.HD, FallbackStrategy.lowerQualityOrHigherThan(Quality.SD)))
            .setTargetVideoEncodingBitRate(VIDEO_BITRATE)
            .build()
        val vc = VideoCapture.Builder(recorder).setMirrorMode(MirrorMode.MIRROR_MODE_ON_FRONT_ONLY).build()
        val group = UseCaseGroup.Builder().addUseCase(preview).addUseCase(vc).addEffect(effect).build()
        val pair = if (dualFailed == null) frontBackPair(p) else null
        val dualSupported = frontBackPair(p) != null
        var cameras: List<Camera> = emptyList()
        var dual = false
        if (pair != null) {
            val (front, back) = pair
            val main = if (useFront) front else back
            val pip = if (useFront) back else front
            try {
                val cc = p.bindToLifecycle(listOf(
                    ConcurrentCamera.SingleCameraConfig(main.cameraSelector, group, MAIN_LAYOUT, owner),
                    ConcurrentCamera.SingleCameraConfig(pip.cameraSelector, group, PIP_LAYOUT, owner),
                ))
                cameras = cc.cameras
                dual = true
            } catch (e: Exception) {
                dualFailed = e.javaClass.simpleName
                p.unbindAll()
            }
        }
        if (!dual) {
            var selector = if (useFront) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
            if (!p.hasCamera(selector)) selector = if (useFront) CameraSelector.DEFAULT_BACK_CAMERA else CameraSelector.DEFAULT_FRONT_CAMERA
            cameras = listOf(p.bindToLifecycle(owner, selector, group))
        }
        val s = Session(gen, thread, effect, vc, cameras)
        cameras.forEach { cam ->
            val obs = Observer<CameraState> { st -> st.error?.let { e -> if (gen == generation.get()) listener.onCameraError(errorText(e.code)) } }
            cam.cameraInfo.cameraState.observeForever(obs)
            s.observers += cam to obs
        }
        listener.onBound(dual, dualSupported, if (pair != null && !dual) dualFailed else null, vc)
        return s
    }

    /** 순서 보장 정리: 그리기 해제 → unbind → effect.close() → 카메라 CLOSED 확인 후 스레드 종료 */
    private fun teardown(p: ProcessCameraProvider) {
        val s = session ?: run { p.unbindAll(); return }
        session = null
        s.effect.clearOnDrawListener()
        s.observers.forEach { (cam, obs) -> cam.cameraInfo.cameraState.removeObserver(obs) }
        p.unbindAll()
        s.effect.close() // 해제 작업은 이 세션의 핸들러에 차례로 올라감
        quitWhenClosed(s)
    }

    /** unbind 직후 GL·Surface 해제 콜백이 아직 이 스레드로 올 수 있으므로, 카메라가 모두 CLOSED가 된 뒤 그 뒤에 종료를 줄 세움 */
    private fun quitWhenClosed(s: Session) {
        val handler = Handler(s.thread.looper)
        val pending = AtomicInteger(s.cameras.size)
        var done = false
        fun quit() { if (!done) { done = true; handler.post { s.thread.quitSafely() } } }
        if (s.cameras.isEmpty()) { quit(); return }
        s.cameras.forEach { cam ->
            val live = cam.cameraInfo.cameraState
            val obs = object : Observer<CameraState> {
                override fun onChanged(value: CameraState) {
                    if (value.type == CameraState.Type.CLOSED) {
                        live.removeObserver(this)
                        if (pending.decrementAndGet() == 0) quit()
                    }
                }
            }
            live.observeForever(obs)
        }
        // 안전망: 상태 알림이 오지 않는 기기에서도 스레드가 영구히 남지 않도록(정상 경로는 위 CLOSED)
        ContextCompat.getMainExecutor(ctx).let { ex -> Handler(ctx.mainLooper).postDelayed({ ex.execute { quit() } }, 5_000) }
    }

    private fun errorText(code: Int): String = when (code) {
        CameraState.ERROR_CAMERA_IN_USE, CameraState.ERROR_MAX_CAMERAS_IN_USE -> "다른 앱(통화·카메라 앱 등)이 카메라를 쓰고 있어요. 그 앱을 닫고 다시 시도해 주세요."
        CameraState.ERROR_CAMERA_DISABLED -> "기기 정책으로 카메라를 쓸 수 없어요. 센터 문의로 진행하세요."
        CameraState.ERROR_DO_NOT_DISTURB_MODE_ENABLED -> "방해 금지 모드 때문에 카메라를 열 수 없어요."
        else -> "카메라에 문제가 생겼어요. 다시 준비해 주세요."
    }

    companion object {
        private const val TAG = "kkudeok-camera"
        const val VIDEO_BITRATE = 2_500_000

        /**
         * 합성 배치(정규화 좌표 -1..1, y는 위쪽이 +). PIP는 30% 크기로 오른쪽 위, 상단 안내 띠(12.5%) 아래 14%~44% 구간에 둡니다.
         * 신청 내용·서명 패널은 OverlayRenderer에서 46% 아래부터 그려 PIP와 겹치지 않습니다.
         */
        val MAIN_LAYOUT: CompositionSettings = CompositionSettings.Builder().setAlpha(1f).setOffset(0f, 0f).setScale(1f, 1f).build()
        val PIP_LAYOUT: CompositionSettings = CompositionSettings.Builder().setAlpha(1f).setOffset(0.64f, 0.42f).setScale(0.3f, 0.3f).build()
        const val PIP_BOTTOM_FRACTION = 0.44f
        const val PIP_LEFT_FRACTION = 0.67f

        /** 동시에 열 수 있는 전면·후면 조합을 런타임에 확인(모델명으로 단정하지 않음). 없으면 null → 단일 카메라. */
        fun frontBackPair(provider: ProcessCameraProvider): Pair<CameraInfo, CameraInfo>? = try {
            provider.availableConcurrentCameraInfos.firstNotNullOfOrNull { infos ->
                val f = infos.firstOrNull { it.lensFacing == CameraSelector.LENS_FACING_FRONT }
                val b = infos.firstOrNull { it.lensFacing == CameraSelector.LENS_FACING_BACK }
                if (f != null && b != null) f to b else null
            }
        } catch (e: Exception) { null }
    }
}
