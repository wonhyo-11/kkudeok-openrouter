package kr.kkudeok.app.ui.screens

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Color as AColor
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.RectF
import android.media.MediaMetadataRetriever
import android.os.Handler
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraEffect
import androidx.camera.core.CameraInfo
import androidx.camera.core.CameraSelector
import androidx.camera.core.CompositionSettings
import androidx.camera.core.ConcurrentCamera
import androidx.camera.core.MirrorMode
import androidx.camera.core.Preview
import androidx.camera.core.UseCaseGroup
import androidx.camera.effects.Frame
import androidx.camera.effects.OverlayEffect
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.*
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import kotlinx.coroutines.delay
import kr.kkudeok.app.*
import kr.kkudeok.app.logic.ApplicationLogic
import kr.kkudeok.app.logic.ConsentRules
import android.os.StatFs
import java.util.concurrent.atomic.AtomicBoolean
import kr.kkudeok.app.ui.*
import java.io.File
import java.util.Locale

/**
 * 녹화 파일에 합성될 화면 상태. UI 스레드가 쓰고 카메라 효과 스레드가 읽으므로
 * 통째로 바꾸는 불변 스냅샷(@Volatile)으로 주고받습니다.
 */
data class OverlaySnapshot(
    val recording: Boolean = false,
    val elapsedMs: Long = 0,
    val stage: String = "준비",
    val prompt: String = "",
    val formLines: List<String> = emptyList(),
    val strokes: List<List<Offset>> = emptyList(),
    val showPad: Boolean = false,
    val completed: Boolean = false,
    val warn: String? = null,
    /** 전·후면 합성 중이면 PIP(오른쪽 위 14~44%)를 피해 신청 내용·서명 패널을 그림 */
    val pip: Boolean = false,
)

class OverlayRenderer {
    @Volatile var snap = OverlaySnapshot()
    private val text = Paint().apply { isAntiAlias = true; color = AColor.WHITE; textSize = 34f; isFakeBoldText = true }
    private val red = Paint().apply { isAntiAlias = true; color = AColor.rgb(220, 38, 38) }
    private val panel = Paint().apply { color = AColor.argb(215, 255, 255, 255) }
    private val dark = Paint().apply { isAntiAlias = true; color = AColor.rgb(24, 26, 31); textSize = 28f }
    private val pen = Paint().apply { isAntiAlias = true; color = AColor.BLACK; style = Paint.Style.STROKE; strokeWidth = 5f; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND }
    private val box = Paint().apply { color = AColor.rgb(37, 99, 235); style = Paint.Style.STROKE; strokeWidth = 4f }
    private val shade = Paint().apply { color = AColor.argb(140, 0, 0, 0) }
    private val warnPaint = Paint().apply { isAntiAlias = true; color = AColor.rgb(220, 38, 38); textSize = 30f; isFakeBoldText = true }
    private val okPaint = Paint().apply { isAntiAlias = true; color = AColor.rgb(21, 128, 61); textSize = 40f; isFakeBoldText = true }

    /** 녹화 대상(VIDEO_CAPTURE) 프레임 버퍼에 직접 그립니다. 회전·좌우반전을 보정해 똑바로 보이게 합니다. */
    fun draw(frame: Frame): Boolean {
        val s = snap
        val canvas = frame.overlayCanvas
        canvas.drawColor(AColor.TRANSPARENT, PorterDuff.Mode.CLEAR)
        val crop = frame.cropRect
        val rot = frame.rotationDegrees
        val uw = if (rot % 180 == 0) crop.width() else crop.height()
        val uh = if (rot % 180 == 0) crop.height() else crop.width()
        val m = Matrix()
        if (frame.isMirroring) m.postScale(-1f, 1f, uw / 2f, uh / 2f)
        m.postRotate(-rot.toFloat())
        val r = RectF(0f, 0f, uw.toFloat(), uh.toFloat())
        m.mapRect(r)
        m.postTranslate(-r.left + crop.left, -r.top + crop.top)
        canvas.save()
        canvas.concat(m)
        val scale = uw / 720f
        canvas.scale(scale, scale)
        val w = 720f
        val h = uh / scale

        // 상단 띠: 녹화 중 + 경과 시간 + 단계
        canvas.drawRect(0f, 0f, w, 120f, shade)
        if (s.recording) {
            canvas.drawCircle(30f, 40f, 12f, red)
            canvas.drawText("녹화 중 ${fmt(s.elapsedMs)} / 2:30 · 남은 ${fmt((ConsentRules.RECORDING_MAX_MS - s.elapsedMs).coerceAtLeast(0))}", 52f, 52f, text)
        }
        canvas.drawText("끄덕 · ${s.stage}", 20f, 100f, text)
        s.warn?.let { canvas.drawText(it.take(if (s.pip) 16 else 30), 20f, 150f, warnPaint) }

        if (s.prompt.isNotBlank() && !s.showPad) {
            canvas.drawRect(0f, h - 230f, w, h, panel)
            wrap(s.prompt, 24).take(5).forEachIndexed { i, line -> canvas.drawText(line, 20f, h - 190f + i * 38f, dark) }
        }
        if (s.showPad) {
            val top = h * (if (s.pip) CameraSessionController.PIP_BOTTOM_FRACTION + 0.02f else 0.42f)
            canvas.drawRect(0f, top, w, h, panel)
            var y = top + 36f
            s.formLines.take(5).forEach { canvas.drawText(it.take(30), 20f, y, dark); y += 34f }
            val padTop = y + 4f
            val padRect = RectF(20f, padTop, w - 20f, (h - 16f).coerceAtLeast(padTop + 60f))
            canvas.drawRect(padRect, box)
            canvas.drawText("신청서 본인 서명", padRect.left + 8f, padRect.top + 28f, dark)
            s.strokes.forEach { st ->
                if (st.size < 2) return@forEach
                val p = android.graphics.Path()
                p.moveTo(padRect.left + st[0].x * padRect.width(), padRect.top + st[0].y * padRect.height())
                st.drop(1).forEach { o -> p.lineTo(padRect.left + o.x * padRect.width(), padRect.top + o.y * padRect.height()) }
                canvas.drawPath(p, pen)
            }
            if (s.completed) canvas.drawText("✓ 서명 완료", padRect.right - 230f, padRect.top + 40f, okPaint)
        }
        canvas.restore()
        return true
    }

    private fun wrap(t: String, n: Int): List<String> = t.chunked(n)
}

@SuppressLint("MissingPermission")
@Composable
fun AppRecordScreen(vm: AppViewModel, key: String) {
    val ctx = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val a = vm.app(key) ?: run { vm.back(); return }
    val itemName = a.program?.name ?: a.helpItem
    val prompt = "$itemName 신청을 원하시면 ‘동의합니다’라고 말씀해 주세요. 원하지 않으시면 중단하셔도 됩니다."
    val mock = a.demoMock
    val v = vm.visitDetails[a.visitId]

    val renderer = remember { OverlayRenderer() }
    val sig = remember { SignatureState() }
    // prepare → starting → recording → intent_agree → finishing → (finalized) | failed
    var phase by remember { mutableStateOf("prepare") }
    var elapsed by remember { mutableLongStateOf(0L) }
    var recStartAt by remember { mutableStateOf<Long?>(null) }
    var ttsMode by remember { mutableStateOf("device_tts") }
    var ttsSpoken by remember { mutableStateOf(false) }
    var camReady by remember { mutableStateOf(mock) }
    var switching by remember { mutableStateOf(false) }
    var camError by remember { mutableStateOf<String?>(null) }
    var dualSupported by remember { mutableStateOf(false) }
    var dualActive by remember { mutableStateOf(false) }
    var dualFailed by remember { mutableStateOf<String?>(null) }
    var useFront by remember { mutableStateOf(true) }
    var weakSamples by remember { mutableIntStateOf(0) }
    var allSamples by remember { mutableIntStateOf(0) }
    var weakNow by remember { mutableStateOf(false) }
    var permOk by remember { mutableStateOf(hasPerms(ctx)) }
    var finishMode by remember { mutableStateOf<String?>(null) } // signed | refuse | hold | timeout | lifecycle | abort | camera

    val videoCapture = remember { mutableStateOf<VideoCapture<Recorder>?>(null) }
    var recording by remember { mutableStateOf<Recording?>(null) }
    val file = remember { vm.evidence.video(key) }
    val disposed = remember { AtomicBoolean(false) }
    val stopRequested = remember { AtomicBoolean(false) }
    val finalized = remember { AtomicBoolean(false) }
    val busy = phase != "prepare"

    fun overlay(stage: String, showPad: Boolean = false, completed: Boolean = false) {
        renderer.snap = renderer.snap.copy(stage = stage, showPad = showPad, completed = completed, strokes = sig.snapshot(),
            prompt = prompt, recording = phase in setOf("recording", "intent_agree", "finishing"), elapsedMs = elapsed, pip = dualActive,
            warn = if (elapsed >= ConsentRules.RECORDING_WARN_MS) "종료 임박 · 남은 ${fmt((ConsentRules.RECORDING_MAX_MS - elapsed).coerceAtLeast(0))}" else if (weakNow) "소리가 약해요" else null,
            formLines = listOf(
                "신청인: ${v?.client?.name ?: "-"} (${v?.client?.clientNo ?: "-"}) ${v?.client?.age ?: "-"}세",
                "방문일: ${v?.date ?: vm.today?.todayKst ?: "-"}",
                "선택한 지원: $itemName",
                "사유: ${a.reason.take(26)}",
                "※ 센터에 신청 도움 요청 · 기관 미제출",
            ))
    }

    // TTS: 카메라 세션과 생명주기를 분리(카메라 스레드를 TTS 정리에서 종료하지 않음)
    val tts = remember { mutableStateOf<TextToSpeech?>(null) }
    DisposableEffect(Unit) {
        var t: TextToSpeech? = null
        t = TextToSpeech(ctx) { st ->
            if (st == TextToSpeech.SUCCESS) {
                val res = t?.setLanguage(Locale.KOREAN) ?: TextToSpeech.LANG_NOT_SUPPORTED
                if (res == TextToSpeech.LANG_MISSING_DATA || res == TextToSpeech.LANG_NOT_SUPPORTED) ttsMode = "read_aloud"
                else { t?.setSpeechRate(0.93f); tts.value = t }
            } else ttsMode = "read_aloud"
        }
        onDispose { t?.stop(); t?.shutdown(); tts.value = null }
    }

    val permLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        permOk = hasPerms(ctx)
        camError = if (!permOk) "카메라·마이크 권한이 없어 촬영할 수 없어요. 설정에서 허용하거나 센터 문의로 진행하세요." else null
    }
    LaunchedEffect(Unit) { if (!mock && !permOk) permLauncher.launch(arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)) }

    fun discardAll(reason: String) {
        sig.clear()
        vm.discardApp(key, reason)
    }

    fun onFinalized(ok: Boolean, err: String?, durationMs: Long) {
        if (!finalized.compareAndSet(false, true)) return // Finalize 처리는 한 번만
        val mode = finishMode
        if (disposed.get()) { discardAll("화면을 벗어나 녹화가 끊겨 폐기했어요"); return }
        when {
            mode == "signed" && ok -> {
                if (!mock && durationMs > ConsentRules.RECORDING_MAX_MS) { discardAll("2분 30초를 넘어 녹화가 불완전해 폐기했어요"); phase = "failed"; vm.replace(Screen.AppResult(key)); return }
                if (!mock && file.length() > ApplicationLogic.VIDEO_MAX_BYTES) { discardAll("영상 용량이 60MB를 넘어 폐기했어요"); phase = "failed"; vm.replace(Screen.AppResult(key)); return }
                val playable = mock || isPlayable(file)
                if (!playable) { discardAll("녹화 파일을 재생할 수 없어 폐기했어요"); phase = "failed"; vm.replace(Screen.AppResult(key)); return }
                val start = recStartAt ?: System.currentTimeMillis()
                val endAt = if (mock) System.currentTimeMillis() else start + durationMs.coerceAtMost(ConsentRules.RECORDING_MAX_MS)
                vm.finalizeSigned(key, sig.toPng(), ttsMode, if (dualActive) "dual" else "single",
                    allSamples > 10 && weakSamples.toFloat() / allSamples > 0.8f, maxOf(endAt, (vm.app(key)?.signedAt ?: 0) + 1)) { saved ->
                    if (saved) vm.replace(Screen.AppReview(key)) else vm.replace(Screen.AppResult(key))
                }
            }
            mode == "refuse" -> { vm.updateApp(key) { it.copy(intent = "refuse", intentAt = System.currentTimeMillis()) }; discardAll("어르신이 원하지 않으셨어요. 녹화·녹음·서명을 모두 지웠어요."); vm.replace(Screen.AppResult(key)) }
            mode == "hold" -> { vm.updateApp(key) { it.copy(intent = "hold", intentAt = System.currentTimeMillis()) }; discardAll("보류하셨어요. 녹화·녹음·서명을 모두 지웠어요."); vm.replace(Screen.AppResult(key)) }
            else -> { discardAll(when (mode) {
                "timeout" -> "2분 30초를 넘어 녹화가 불완전해 폐기했어요"
                "lifecycle" -> "앱을 벗어나(홈·화면 잠금·전화 등) 녹화가 끊겨 폐기했어요"
                "camera" -> "카메라 연결이 끊겨 녹화가 불완전해 폐기했어요"
                else -> err ?: "녹화가 불완전해 폐기했어요" }); phase = "failed"; vm.replace(Screen.AppResult(key)) }
        }
    }

    fun stopRecording(mode: String) {
        if (!stopRequested.compareAndSet(false, true)) return // 중단은 한 번만
        finishMode = mode
        phase = "finishing"
        if (mock) { onFinalized(true, null, elapsed); return }
        val r = recording
        if (r == null) onFinalized(false, "녹화가 시작되지 않았어요", 0) else r.stop()
    }

    val controllerRef = remember { java.util.concurrent.atomic.AtomicReference<CameraSessionController?>(null) }
    val previewView = remember { PreviewView(ctx).apply { implementationMode = PreviewView.ImplementationMode.COMPATIBLE } }
    val controller = remember {
        if (mock) null else CameraSessionController(ctx, owner, previewView, { f -> renderer.draw(f) }, object : CameraSessionController.Listener {
            override fun onBound(dual: Boolean, dualSupported0: Boolean, dualError: String?, vc: VideoCapture<Recorder>) {
                dualActive = dual; dualSupported = dualSupported0; if (dualError != null) dualFailed = dualError
                videoCapture.value = vc; camReady = true; switching = false; camError = null
            }
            override fun onBindFailed(message: String) { camReady = false; switching = false; camError = message }
            override fun onCameraError(message: String) {
                if (phase in setOf("starting", "recording", "intent_agree")) stopRecording("camera")
                else { camError = message; camReady = false; switching = false }
            }
        })
    }.also { controllerRef.set(it) }

    fun startRecording() {
        if (phase != "prepare" || switching || !camReady) return // 시작 요청은 한 번만(Start 이벤트 전까지 잠금)
        val free = try { StatFs(vm.evidence.root.apply { mkdirs() }.absolutePath).availableBytes } catch (e: Exception) { Long.MAX_VALUE }
        if (!mock && free < ApplicationLogic.STORAGE_REQUIRED) { vm.msg("저장공간이 부족해 녹화할 수 없어요(필요 ${ApplicationLogic.STORAGE_REQUIRED / (1024 * 1024)}MB)."); return }
        phase = "starting"
        if (mock) {
            phase = "recording"; recStartAt = System.currentTimeMillis()
            vm.updateApp(key) { it.copy(state = "recording", recordingStartedAt = recStartAt) }
            return
        }
        val vc = videoCapture.value ?: run { phase = "prepare"; return }
        file.delete()
        val opts = FileOutputOptions.Builder(file)
            .setDurationLimitMillis(ConsentRules.RECORDING_MAX_MS - 500) // 서명 완료 꼬리까지 150초 이내
            .setFileSizeLimit(ApplicationLogic.VIDEO_FILE_LIMIT)          // 서버 60MiB보다 여유
            .build()
        recording = try {
            vc.output.prepareRecording(ctx, opts).withAudioEnabled().start(ContextCompat.getMainExecutor(ctx)) { ev ->
                when (ev) {
                    is VideoRecordEvent.Start -> {
                        phase = "recording"; recStartAt = System.currentTimeMillis()
                        vm.updateApp(key) { it.copy(state = "recording", recordingStartedAt = recStartAt) }
                    }
                    is VideoRecordEvent.Status -> {
                        elapsed = ev.recordingStats.recordedDurationNanos / 1_000_000
                        val au = ev.recordingStats.audioStats
                        val amp = au.audioAmplitude
                        val weak = au.audioState != AudioStats.AUDIO_STATE_ACTIVE || (amp != AudioStats.AUDIO_AMPLITUDE_NONE && amp < 0.015)
                        if (weak) weakSamples++
                        allSamples++
                        if (weak != weakNow) weakNow = weak
                    }
                    is VideoRecordEvent.Finalize -> {
                        recording = null
                        val ok = ev.error == VideoRecordEvent.Finalize.ERROR_NONE
                        val why = when (ev.error) {
                            VideoRecordEvent.Finalize.ERROR_NONE -> null
                            VideoRecordEvent.Finalize.ERROR_INSUFFICIENT_STORAGE -> "저장공간이 부족해 녹화가 멈췄어요(폐기)"
                            VideoRecordEvent.Finalize.ERROR_FILE_SIZE_LIMIT_REACHED -> "영상 용량 한도에 도달해 녹화가 불완전해요(폐기)"
                            VideoRecordEvent.Finalize.ERROR_DURATION_LIMIT_REACHED -> "2분 30초 제한에 도달해 녹화가 불완전해요(폐기)"
                            VideoRecordEvent.Finalize.ERROR_SOURCE_INACTIVE -> "카메라가 중간에 꺼져 녹화가 불완전해요(폐기)"
                            else -> "녹화 오류로 폐기했어요"
                        }
                        if (finishMode == null) finishMode = "abort"
                        onFinalized(ok && finishMode == "signed", why, ev.recordingStats.recordedDurationNanos / 1_000_000)
                        if (disposed.get()) controllerRef.get()?.release() // 화면 이탈 중이었다면 Finalize 뒤에 카메라 반환
                    }
                    else -> {}
                }
            }
        } catch (e: Exception) { phase = "prepare"; vm.msg("녹화를 시작하지 못했어요. 다시 시도해 주세요."); null }
    }

    // 카메라 연결: 권한이 생기면 한 번. 큰/작은 화면 전환은 아래 버튼에서 controller.bind로만(LaunchedEffect 재실행 없음)
    LaunchedEffect(permOk) { if (!mock && permOk) { camReady = false; controller?.bind(useFront) } }

    // 경과 시간·경고·제한 시간(서명 완료 꼬리 녹화까지 150초 이내가 되도록 서명 마감 시점에서 중단)
    LaunchedEffect(phase) {
        while (phase in setOf("recording", "intent_agree")) {
            if (mock) elapsed = System.currentTimeMillis() - (recStartAt ?: System.currentTimeMillis())
            overlay(if (phase == "intent_agree") "동의 · 신청서 서명" else "신청 의사 확인", showPad = phase == "intent_agree")
            if (elapsed >= ApplicationLogic.SIGN_DEADLINE_MS) { stopRecording("timeout"); break }
            delay(200)
        }
    }
    LaunchedEffect(phase) {
        if (phase == "recording" && !ttsSpoken) {
            ttsSpoken = true
            overlay("신청 의사 확인")
            tts.value?.speak(prompt, TextToSpeech.QUEUE_FLUSH, null, "kkudeok-consent") ?: run { ttsMode = "read_aloud" }
        }
    }
    // 앱 이탈(홈·잠금·전화 화면 등) 시 불완전 녹화 → 폐기. 준비 중이면 CameraX가 ON_STOP에서 카메라를 닫고 복귀 때 다시 엶.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_STOP && phase in setOf("starting", "recording", "intent_agree")) stopRecording("lifecycle")
            if (e == Lifecycle.Event.ON_RESUME && !mock) {
                val now = hasPerms(ctx)
                if (!now && phase in setOf("starting", "recording", "intent_agree")) stopRecording("lifecycle")
                if (now != permOk) permOk = now
            }
        }
        owner.lifecycle.addObserver(obs)
        onDispose {
            owner.lifecycle.removeObserver(obs)
            // 화면 이탈: 모든 상태에서 카메라·마이크·effect·스레드 반환. 녹화 중이면 Finalize 뒤 반환(순서 보장)
            disposed.set(true)
            val r = recording
            if (r != null) {
                finishMode = finishMode ?: "abort"
                val c = controller
                try { r.stop() } catch (_: Exception) {}
                // 정상 경로: Finalize 이벤트에서 release. 안전망: Finalize가 오지 않는 경우에도 카메라를 남기지 않음(release는 한 번만 동작)
                android.os.Handler(ctx.mainLooper).postDelayed({ c?.release() }, 3_000)
            } else controller?.release()
        }
    }
    BackHandler(enabled = phase in setOf("starting", "recording", "intent_agree", "finishing")) { if (phase != "finishing") stopRecording("abort") }

    val signing = phase == "intent_agree"
    val remain = (ConsentRules.RECORDING_MAX_MS - elapsed).coerceAtLeast(0)
    Column(
        Modifier.fillMaxSize().background(K.Bg).systemBarsPadding().verticalScroll(rememberScrollState(), enabled = !signing).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("동의와 서명 녹화", fontSize = 24.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
            if (phase in setOf("recording", "intent_agree")) Text("● ${fmt(elapsed)} · 남은 ${fmt(remain)}", color = Color.White, fontWeight = FontWeight.Bold,
                modifier = Modifier.background(if (elapsed >= ConsentRules.RECORDING_WARN_MS) K.Danger else K.Dark, RoundedCornerShape(16.dp)).padding(horizontal = 12.dp, vertical = 6.dp))
        }
        HintLine(when (phase) { "prepare" -> "두 분이 화면에 함께 보이게 하고 ‘녹화 시작’을 누르세요."; "starting" -> "녹화를 시작하는 중이에요…"; "recording" -> "어르신의 말씀을 듣고 동의·비동의·보류 중 하나를 고르세요."; "intent_agree" -> "어르신이 직접 확인하고 아래 칸에 서명하시게 해 주세요."; else -> "녹화를 마무리하는 중이에요." })
        if (mock) WarnBox("시연용 모의 미리보기 · 증빙 아님 (센터로 보낼 수 없어요)")
        if (elapsed >= ConsentRules.RECORDING_WARN_MS && phase in setOf("recording", "intent_agree")) WarnBox("종료 임박: 남은 시간 ${fmt(remain)}. 시간이 지나면 녹화가 폐기돼요. 서명을 서둘러 마쳐 주세요.")
        camError?.let {
            WarnBox(it)
            if (!mock && permOk && phase == "prepare") GhostButton("카메라 다시 준비") { camError = null; switching = true; camReady = false; controller?.bind(useFront) }
            GhostButton("신청 없이 센터에 문의하기") { vm.startInquiry(a.visitId, listOf(kr.kkudeok.app.model.InquiryItem(if (a.program != null) "program" else "help", a.program?.code, a.program?.name ?: a.helpItem, a.program?.source)), a.reason) }
        }
        Box(Modifier.fillMaxWidth().height(if (signing) 180.dp else 300.dp).background(K.Dark, RoundedCornerShape(20.dp))) {
            if (!mock) AndroidView({ previewView }, Modifier.fillMaxSize())
            else Text("시연용 모의 미리보기\n(카메라 없음 · 증빙 아님)", color = Color.White, modifier = Modifier.align(Alignment.Center))
            if (!mock && (!camReady || switching) && camError == null) Text("카메라 준비 중…", color = Color.White, modifier = Modifier.align(Alignment.Center))
        }
        if (phase == "prepare") {
            KCard {
                if (dualActive) {
                    Small("카메라: 전·후면 동시 촬영 — 큰 화면은 ${if (useFront) "전면(화면 쪽)" else "후면"}, 작은 화면은 ${if (useFront) "후면" else "전면(화면 쪽)"}이에요. 두 화면과 서명이 한 영상에 함께 녹화돼요.")
                } else {
                    Small("카메라: ${if (useFront) "전면(화면 쪽)" else "후면"} 단일 카메라 모드 — 두 분을 한 화면에 담아 주세요.")
                    Small(when {
                        dualFailed != null -> "이 기기에서 전·후면 동시 촬영을 켜지 못해 단일 카메라로 녹화해요."
                        dualSupported -> "전·후면 동시 촬영을 준비하는 중이에요."
                        else -> "이 기기는 전·후면 동시 촬영을 지원하지 않아 단일 카메라로 녹화해요."
                    })
                }
                if (!mock) GhostButton(if (switching) "전환하는 중…" else if (dualActive) "큰 화면·작은 화면 바꾸기" else "카메라 전환",
                    enabled = camReady && !switching && camError == null) {
                    // 연속 터치·비동기 재연결 충돌 방지: 전환 중 잠금, 이전 요청은 세대 번호로 무효화
                    switching = true; camReady = false; useFront = !useFront
                    controller?.bind(useFront)
                }
                Small("녹화가 시작되면 안내 음성이 한 번 나오고, 같은 문구가 큰 글씨로 보여요. 최대 2분 30초.")
            }
            PrimaryButton("녹화 시작", enabled = camReady && !switching && camError == null) { startRecording() }
            DarkButton("중단하고 폐기") { discardAll("녹화 전 중단"); vm.replace(Screen.AppResult(key)) }
        }
        if (phase == "starting") Small("녹화를 시작하는 중이에요…")
        if (phase == "recording") {
            KCard(K.BlueSoft) {
                Text(prompt, fontSize = 26.sp, fontWeight = FontWeight.Bold, lineHeight = 36.sp)
                Badge(if (ttsMode == "device_tts") "기기 내 한국어 음성 안내" else "한국어 음성 미지원 · 직접 읽어 주세요", if (ttsMode == "device_tts") K.Primary else K.Warn, if (ttsMode == "device_tts") K.BlueSoft else K.WarnBg)
            }
            if (weakNow) WarnBox("소리가 약해요. 가까이에서 또렷하게 말씀해 주세요.")
            Small("표정·고개 동작·침묵은 동의가 아니에요. 어르신이 직접 말씀하신 것을 듣고 고르세요.")
            PrimaryButton("동의 (‘동의합니다’라고 말씀하심)") {
                vm.updateApp(key) { it.copy(intent = "agree", intentAt = System.currentTimeMillis()) }
                phase = "intent_agree"; overlay("동의 · 신청서 서명", showPad = true)
            }
            DarkButton("비동의") { stopRecording("refuse") }
            GhostButton("보류 / 말씀이 분명하지 않음") { stopRecording("hold") }
        }
        if (signing) {
            KCard {
                Small("신청인 ${v?.client?.name ?: "-"} · 방문일 ${v?.date ?: vm.today?.todayKst ?: "-"}")
                Small("선택한 지원: $itemName${a.program?.code?.let { " ($it)" } ?: ""}")
                Small("확인된 사유: ${a.reason}")
            }
            Text("신청서 본인 서명", fontSize = 20.sp, fontWeight = FontWeight.Bold)
            SignaturePad(sig, onStrokesChanged = { overlay("동의 · 신청서 서명", showPad = true) })
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                GhostButton("지우기", modifier = Modifier.weight(1f)) { sig.clear(); overlay("동의 · 신청서 서명", showPad = true) }
                GhostButton("다시 서명", modifier = Modifier.weight(1f)) { sig.clear(); overlay("다시 서명", showPad = true) }
            }
            PrimaryButton("서명 마치고 녹화 종료") {
                if (sig.isEmpty) { vm.msg("빈 서명은 받을 수 없어요. 어르신이 직접 서명해 주세요."); return@PrimaryButton }
                if (elapsed >= ApplicationLogic.SIGN_DEADLINE_MS) { stopRecording("timeout"); return@PrimaryButton }
                vm.updateApp(key) { it.copy(signedAt = System.currentTimeMillis()) }
                phase = "finishing"
                renderer.snap = renderer.snap.copy(completed = true, strokes = sig.snapshot(), stage = "서명 완료", showPad = true)
            }
            DarkButton("중단하고 폐기") { stopRecording("abort") }
        }
        if (phase == "finishing") Small("완료 화면을 녹화에 남기는 중이에요…")
    }
    // 완료 화면이 녹화 파일에 실제로 남도록 꼬리 녹화 후 종료(전체 길이는 SIGN_DEADLINE + 꼬리 < 150초)
    LaunchedEffect(phase, finishMode) {
        if (phase == "finishing" && finishMode == null) {
            delay(ApplicationLogic.COMPLETION_TAIL_MS)
            stopRecording("signed")
        }
    }
}

private fun hasPerms(ctx: Context) = listOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO).all {
    ContextCompat.checkSelfPermission(ctx, it) == PackageManager.PERMISSION_GRANTED
}

/** 녹화 파일이 실제로 재생 가능한지(길이·영상 트랙) 확인 */
fun isPlayable(f: File): Boolean {
    if (!f.exists() || f.length() < 1024) return false
    return try {
        val r = MediaMetadataRetriever()
        r.setDataSource(f.absolutePath)
        val dur = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0
        val hasVideo = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_VIDEO) == "yes"
        r.release()
        dur > 0 && hasVideo
    } catch (e: Exception) { false }
}
