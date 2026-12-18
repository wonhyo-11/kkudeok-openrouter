package kr.kkudeok.app.ui.screens

import android.Manifest
import android.content.pm.PackageManager
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import android.widget.MediaController
import android.widget.VideoView
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import kotlinx.coroutines.delay
import kr.kkudeok.app.*
import kr.kkudeok.app.logic.ApplicationLogic
import kr.kkudeok.app.logic.ConsentRules
import kr.kkudeok.app.ui.*

@Composable
fun AppExplainScreen(vm: AppViewModel, key: String) {
    val a = vm.app(key) ?: run { vm.back(); return }
    var item by rememberSaveable(key, a.contentVersion) { mutableStateOf(a.helpItem) }
    var reason by rememberSaveable(key, a.contentVersion) { mutableStateOf(a.reason) }
    var editing by remember { mutableStateOf(false) }
    val name = a.program?.name ?: a.helpItem
    ScreenScaffold("설명할 내용 보기", "아래 내용을 어르신께 쉬운 말로 직접 설명해 주세요.", onBack = { vm.back() }) {
        KCard(K.BlueSoft) {
            Body(name, bold = true)
            a.program?.code?.let { Small("사업코드 $it · ${if (a.program.source == "local") "지자체" else "중앙부처"}") }
            Small("신청 도움 항목: ${a.helpItem} · 내용 버전 ${a.contentVersion}")
        }
        GuideButtons(vm, a.visitId, if (a.helpItem == "장기요양 인정 갱신") "renew" else a.program?.let { "program:${it.source}:${it.code}:${it.name}" } ?: "help:${a.helpItem}", name)
        ExplainRow("무엇을 위한 건가요", "오늘 확인한 사유: ${a.reason.ifBlank { "확인 필요" }}")
        ExplainRow("어떤 지원인가요", if (a.program != null) "공공 복지사업 ‘${a.program.name}’. 구체적인 지원 내용·횟수는 센터가 원문으로 다시 확인해 알려 드려요." else "‘${a.helpItem}’. 구체적인 지원 내용은 확인 필요예요.")
        ExplainRow("센터가 돕는 범위", "센터가 자격·서류를 확인하고 신청을 도와 드려요. 선정과 승인은 기관이 정해요.")
        ExplainRow("센터에 전달되는 정보와 이유", "이름·대상자 번호·방문일·선택한 지원·확인된 사유, 설명 녹음, 동의와 서명 영상. 신청을 도와 드리기 위해서예요.")
        ExplainRow("비용·자격", "비용과 자격은 센터가 다시 확인해야 해요. 지금 받으실 수 있다고 정해진 것은 아니에요.")
        ExplainRow("실제 제출 여부", "이 앱은 기관에 직접 제출하지 않아요. 센터 접수까지만 해요.")
        ExplainRow("거절하셔도", "신청하지 않으셔도 돌봄 서비스는 똑같이 받으세요.")
        ExplainRow("중단", "언제든지 ‘그만할래요’라고 말씀하시면 바로 멈춰요.")
        Expandable("항목·사유 고치기(고치면 이전 녹음·영상·서명은 지워져요)") {
            ChoiceGroup(HELP_ITEMS, item) { item = it }
            OutlinedTextField(reason, { reason = it; editing = true }, modifier = Modifier.fillMaxWidth(), label = { Text("확인된 사유") })
            GhostButton("고친 내용 적용") { vm.changeAppContent(key, item, reason) }
        }
        SectionTitle("녹음 허락 (각각 받기)")
        Small("어르신 허락을 먼저 받고, 이어서 요양보호사 본인의 동의를 표시하세요.")
        ConsentCheck("어르신이 설명 녹음을 허락하셨어요", a.recordElderAt != null) { c -> vm.updateApp(key) { it.copy(recordElderAt = if (c) System.currentTimeMillis() else null, recordCaregiverAt = if (c) it.recordCaregiverAt else null) } }
        ConsentCheck("요양보호사(나)도 설명 녹음에 동의해요", a.recordCaregiverAt != null) { c ->
            if (c && a.recordElderAt == null) vm.msg("어르신 허락을 먼저 받아 주세요.")
            else vm.updateApp(key) { it.copy(recordCaregiverAt = if (c) System.currentTimeMillis() else null) }
        }
        PrimaryButton("설명 녹음 시작하기", enabled = a.recordElderAt != null && a.recordCaregiverAt != null) { vm.push(Screen.AppAudio(key)) }
        DarkButton("중단하고 폐기") { vm.discardApp(key, "설명 전 중단"); vm.back() }
    }
}

@Composable
private fun ExplainRow(title: String, body: String) {
    KCard { Small(title); Body(body) }
}

@Composable
fun AppAudioScreen(vm: AppViewModel, key: String) {
    val ctx = LocalContext.current
    val owner = androidx.lifecycle.compose.LocalLifecycleOwner.current
    val a = vm.app(key) ?: run { vm.back(); return }
    val file = remember { vm.evidence.audio(key) }
    var recorder by remember { mutableStateOf<MediaRecorder?>(null) }
    var player by remember { mutableStateOf<MediaPlayer?>(null) }
    var elapsed by remember { mutableLongStateOf(0L) }
    var level by remember { mutableIntStateOf(0) }
    var samples by remember { mutableIntStateOf(0) }
    var lowSamples by remember { mutableIntStateOf(0) }
    var permDenied by remember { mutableStateOf(false) }
    val recording = recorder != null
    // 완료 여부는 파일 존재가 아니라 저장된 길이·신호·정상 종료·파일 크기로 매번 다시 검증
    val block = if (recording) "녹음 중" else vm.explanationBlock(key)
    val hasAttempt = a.explanationMs > 0 || file.exists()
    val shownMs = if (recording) elapsed else a.explanationMs

    fun hasMic() = ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    fun stop(normal: Boolean = true) {
        val r = recorder ?: return
        var ok = normal
        try { r.stop() } catch (e: Exception) { ok = false }
        r.release()
        recorder = null
        val dur = elapsed
        val weak = ApplicationLogic.isWeak(samples, lowSamples)
        if (!ok || !file.exists() || file.length() == 0L) {
            vm.clearExplanation(key); vm.msg("녹음이 정상적으로 끝나지 않았어요. 다시 녹음해 주세요."); return
        }
        vm.saveExplanation(key, dur, weak, ok)
        if (dur < ApplicationLogic.EXPLANATION_MIN_MS) vm.msg("설명이 너무 짧아요(5초 미만). 다시 녹음해 주세요.")
        else if (weak) vm.msg("소리가 약하거나 무음이에요. 다시 녹음해 주세요.")
    }

    fun start() {
        player?.release(); player = null
        vm.clearExplanation(key)
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(ctx) else @Suppress("DEPRECATION") MediaRecorder()
        try {
            r.setAudioSource(MediaRecorder.AudioSource.MIC)
            r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            r.setAudioSamplingRate(44100); r.setAudioEncodingBitRate(96_000)
            r.setMaxDuration(ConsentRules.EXPLANATION_MAX_MS.toInt() + 1000)
            r.setOutputFile(file.absolutePath)
            r.prepare(); r.start()
        } catch (e: Exception) {
            r.release(); file.delete()
            vm.msg(if (!hasMic()) "마이크 권한이 없어요." else "마이크를 시작하지 못했어요. 통화 중이거나 다른 앱이 마이크를 쓰는지 확인해 주세요."); return
        }
        elapsed = 0; samples = 0; lowSamples = 0; permDenied = false
        recorder = r
    }

    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> permDenied = !ok; if (ok) start() }
    // 설정에서 권한을 다시 허용하고 돌아오면 거절 경고를 지움 / 화면을 벗어나면 녹음 중단(불완전 → 폐기)
    DisposableEffect(owner) {
        val obs = androidx.lifecycle.LifecycleEventObserver { _, e ->
            if (e == androidx.lifecycle.Lifecycle.Event.ON_RESUME && hasMic()) permDenied = false
            if (e == androidx.lifecycle.Lifecycle.Event.ON_STOP && recorder != null) { stop(normal = false) }
        }
        owner.lifecycle.addObserver(obs)
        onDispose { owner.lifecycle.removeObserver(obs) }
    }

    LaunchedEffect(recording) {
        val t0 = System.currentTimeMillis()
        while (recorder != null) {
            delay(100)
            elapsed = System.currentTimeMillis() - t0
            val amp = try { recorder?.maxAmplitude ?: 0 } catch (e: Exception) { 0 }
            level = amp; samples++; if (amp < 1200) lowSamples++
            if (elapsed >= ConsentRules.EXPLANATION_MAX_MS) { stop(); vm.msg("최대 2분이 되어 녹음을 멈췄어요.") }
        }
    }
    DisposableEffect(Unit) {
        onDispose {
            recorder?.let { try { it.stop() } catch (_: Exception) {}; it.release(); vm.clearExplanation(key) } // 끊긴 녹음은 남기지 않음
            recorder = null
            player?.release(); player = null
        }
    }
    BackHandler(enabled = recording) { stop() }

    ScreenScaffold("설명 녹음", "요양보호사가 직접 설명하세요. 최대 2분이에요.", onBack = { if (!recording) vm.back() }) {
        KCard(K.BlueSoft) { Body(a.program?.name ?: a.helpItem, bold = true); Small("마이크만 켜요. 카메라는 켜지 않아요.") }
        if (permDenied && !hasMic()) WarnBox("마이크 권한이 없어 녹음할 수 없어요. 설정에서 허용하거나 ‘신청 없이 센터에 문의하기’를 이용하세요.")
        KCard {
            Body(when {
                recording -> "● 녹음 중 ${fmt(shownMs)} / 2:00"
                block == null -> "녹음 완료 ${fmt(shownMs)}"
                hasAttempt -> "다시 녹음이 필요해요 ${fmt(shownMs)}"
                else -> "녹음 전"
            }, bold = true)
            LinearProgressIndicator(progress = { (level / 20000f).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth().height(14.dp))
            Small("입력 강도")
            if (recording && level < 1200 && elapsed > 1500) WarnBox("소리가 약해요. 휴대폰을 가까이 두고 말씀해 주세요.")
            if (!recording && hasAttempt && block != null) WarnBox(block)
        }
        if (!recording) PrimaryButton(if (hasAttempt) "다시 설명 녹음" else "녹음 시작") {
            if (hasMic()) start() else perm.launch(Manifest.permission.RECORD_AUDIO)
        } else DarkButton("녹음 마치기") { stop() }
        if (block == null && !recording) {
            GhostButton(if (player?.isPlaying == true) "들어보기 멈춤" else "들어보기") {
                val p = player
                if (p != null && p.isPlaying) { p.stop(); p.release(); player = null }
                else { player?.release(); player = try { MediaPlayer().apply { setDataSource(file.absolutePath); prepare(); start() } } catch (e: Exception) { vm.msg("녹음을 재생하지 못했어요."); null } }
            }
            PrimaryButton("설명을 마쳤어요 · 촬영 허락 받기") {
                if (vm.explanationBlock(key) != null) { vm.msg(vm.explanationBlock(key)!!); return@PrimaryButton }
                player?.release(); player = null
                vm.updateApp(key) { it.copy(state = "explained") }
                vm.push(Screen.AppVideoConsent(key))
            }
        }
        DarkButton("중단하고 폐기", enabled = !recording) { vm.discardApp(key, "설명 녹음 중 중단"); vm.back(); vm.back() }
    }
}

fun fmt(ms: Long): String { val s = ms / 1000; return "%d:%02d".format(s / 60, s % 60) }

@Composable
fun AppVideoConsentScreen(vm: AppViewModel, key: String) {
    val ctx = LocalContext.current
    val a = vm.app(key) ?: run { vm.back(); return }
    val hasCamera = remember { ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY) }
    ScreenScaffold("촬영 허락", "녹화 전에 어르신과 요양보호사 각각의 촬영 허락을 받으세요.", onBack = { vm.back() }) {
        KCard(K.BlueSoft) {
            Body("동의 말씀부터 신청서 서명까지 한 번에 이어서 녹화해요.", bold = true)
            Small("최대 2분 30초. 중간에 그만두시면 녹화와 서명은 모두 지워져요. 영상은 기기 갤러리에 저장되지 않아요.")
        }
        Small("녹음 허락과 별개예요. 어르신 허락을 먼저 받고 요양보호사 동의를 표시하세요.")
        ConsentCheck("어르신이 촬영을 허락하셨어요", a.videoElderAt != null) { c -> vm.updateApp(key) { it.copy(videoElderAt = if (c) System.currentTimeMillis() else null, videoCaregiverAt = if (c) it.videoCaregiverAt else null) } }
        ConsentCheck("요양보호사(나)도 촬영에 동의해요", a.videoCaregiverAt != null) { c ->
            if (c && a.videoElderAt == null) vm.msg("어르신 허락을 먼저 받아 주세요.")
            else vm.updateApp(key) { it.copy(videoCaregiverAt = if (c) System.currentTimeMillis() else null) }
        }
        val explainBlock = vm.explanationBlock(key)
        if (explainBlock != null) {
            WarnBox("설명 녹음을 다시 확인해야 해요: $explainBlock")
            PrimaryButton("설명 녹음으로 돌아가기") { vm.replace(Screen.AppAudio(key)) }
            return@ScreenScaffold
        }
        val ok = a.videoElderAt != null && a.videoCaregiverAt != null
        val freeBytes = remember { try { android.os.StatFs(vm.evidence.root.apply { mkdirs() }.absolutePath).availableBytes } catch (e: Exception) { Long.MAX_VALUE } }
        val lowStorage = freeBytes < ApplicationLogic.STORAGE_REQUIRED
        if (lowStorage) WarnBox("저장공간이 부족해요(남은 공간 ${freeBytes / (1024 * 1024)}MB, 필요 ${ApplicationLogic.STORAGE_REQUIRED / (1024 * 1024)}MB 이상). 공간을 확보한 뒤 녹화하세요.")
        if (hasCamera) PrimaryButton("카메라 준비하기", enabled = ok && !lowStorage) {
            vm.updateApp(key) { it.copy(state = "video_ready", demoMock = false) }
            vm.push(Screen.AppRecord(key))
        } else {
            WarnBox("이 기기에서는 촬영할 수 없어요. 신청 대신 센터 문의로 진행할 수 있어요.")
        }
        if (!hasCamera || vm.isDemo) GhostButton("신청 없이 센터에 문의하기") {
            vm.startInquiry(a.visitId, listOf(kr.kkudeok.app.model.InquiryItem(if (a.program != null) "program" else "help", a.program?.code, a.program?.name ?: a.helpItem, a.program?.source)), a.reason)
        }
        if (vm.isDemo) GhostButton("시연용 모의 미리보기(증빙 아님 · 전송 불가)", enabled = ok) {
            vm.updateApp(key) { it.copy(state = "video_ready", demoMock = true) }
            vm.push(Screen.AppRecord(key))
        }
    }
}

@Composable
fun AppReviewScreen(vm: AppViewModel, key: String) {
    val a = vm.app(key) ?: run { vm.back(); return }
    var player by remember { mutableStateOf<MediaPlayer?>(null) }
    DisposableEffect(Unit) { onDispose { player?.release() } }
    val now = System.currentTimeMillis()
    val block = ConsentRules.canSubmit(a.intent, a.shareConsentAt ?: now, a.videoWeak || a.explanationWeak, a.demoMock, a.signedAt, now)
    ScreenScaffold("보내기 전 확인", "녹음과 영상을 다시 보고, 센터 공유 허락을 따로 받아 주세요.", onBack = { vm.back() }) {
        KCard(K.BlueSoft) {
            Body(a.program?.name ?: a.helpItem, bold = true)
            a.program?.code?.let { Small("사업코드 $it") }
            Small("확인된 사유: ${a.reason}")
        }
        if (a.demoMock) WarnBox("시연용 모의 미리보기예요. 실제 증빙이 아니어서 센터에 보낼 수 없어요.")
        SectionTitle("서로 다른 허락")
        KCard {
            Small("녹음 허락: 어르신 ${kstTime(a.recordElderAt)} · 요양보호사 ${kstTime(a.recordCaregiverAt)}")
            Small("촬영 허락: 어르신 ${kstTime(a.videoElderAt)} · 요양보호사 ${kstTime(a.videoCaregiverAt)}")
            Small("본인 신청 의사: ${if (a.intent == "agree") "동의" else a.intent ?: "-"} ${kstTime(a.intentAt)}")
            Small("신청서 본인 서명: ${kstTime(a.signedAt)} · 녹화 ${kstTime(a.recordingStartedAt)}~${kstTime(a.recordingEndedAt)}")
            Small("안내 음성: ${if (a.ttsMode == "device_tts") "기기 내 한국어 음성" else "요양보호사가 직접 읽음"} · 카메라: ${if (a.cameraMode == "dual") "전·후면 동시" else "단일 카메라"}")
        }
        if (!a.demoMock) {
            SectionTitle("설명 녹음 다시 듣기")
            GhostButton("설명 녹음 재생") {
                player?.release()
                player = try { MediaPlayer().apply { setDataSource(vm.evidence.audio(key).absolutePath); prepare(); start() } } catch (e: Exception) { vm.msg("녹음을 재생하지 못했어요."); null }
            }
            SectionTitle("동의·서명 영상 다시 보기")
            val f = vm.evidence.video(key)
            if (f.exists()) AndroidView(factory = { c ->
                VideoView(c).apply {
                    setVideoURI(Uri.fromFile(f))
                    val mc = MediaController(c); mc.setAnchorView(this); setMediaController(mc)
                    setOnPreparedListener { it.isLooping = false; seekTo(1) }
                }
            }, modifier = Modifier.fillMaxWidth().height(320.dp).background(K.Dark, RoundedCornerShape(20.dp)))
            else WarnBox("영상 파일이 없어요.")
        }
        if (a.videoWeak) {
            WarnBox("녹화 소리가 약해 의사를 확실히 확인할 수 없어요. 서명본은 보낼 수 없어요.")
            GhostButton("첨부 없이 센터에 재확인 요청(어르신이 원하고 허락한 경우)") { vm.push(Screen.Recheck(a.visitId, key)) }
        }
        SectionTitle("센터 공유 허락")
        ConsentCheck("어르신이 설명 녹음·영상·전자 신청 내역·서명을 센터에 보내는 것을 허락하셨어요", a.shareConsentAt != null) { c ->
            vm.updateApp(key) { it.copy(shareConsentAt = if (c) System.currentTimeMillis() else null, state = if (c) "share_consented" else "signed") }
        }
        Small("유효시간: 서명 후 30분 안에 보내야 해요. 지나면 자동으로 지우고 다시 보내지 않아요.")
        block?.let { if (a.shareConsentAt != null || a.demoMock || a.videoWeak) WarnBox(it) }
        val prog = vm.uploadProgress[key]
        val sending = vm.isSubmitting(key)
        if (prog != null) KCard(K.BlueSoft) {
            Body("보내는 중 (${prog.index}/${prog.count}) · ${prog.label}", bold = true)
            LinearProgressIndicator(progress = { if (prog.total > 0) (prog.sent.toFloat() / prog.total).coerceIn(0f, 1f) else 0f },
                modifier = Modifier.fillMaxWidth().height(12.dp))
            Small("${prog.sent / 1024}KB / ${prog.total / 1024}KB · 아직 접수 완료가 아니에요. 모든 자료가 도착해야 접수돼요.")
        } else if (sending) Small("접수 상태를 확인하는 중…")
        if (a.state == "upload_failed" && !sending) KCard(K.WarnBg) {
            Badge("전송 실패 · 접수 안 됨", K.Warn, K.WarnBg)
            Body(a.lastError ?: "전송하지 못했어요.")
            a.statusLabel?.let { Small("서버 상태: $it") }
            if (a.uploaded.isNotEmpty()) Small("서버 도착 확인: " + a.uploaded.joinToString { mapOf("explanation_audio" to "설명 녹음", "consent_video" to "영상", "form" to "전자 신청 내역", "signature" to "서명")[it] ?: it })
            Small(if (a.lastErrorRetryable) "다시 보내면 같은 전송 번호로 빠진 자료만 보내요. 기기 사본은 유효시간까지 보관돼요."
                  else "이 상태로는 다시 보낼 수 없어요. 설명부터 다시 진행하거나 센터에 문의하세요.")
        }
        val remainMin = a.signedAt?.let { ((ConsentRules.EVIDENCE_VALID_MS - (now - it)) / 60_000).coerceAtLeast(0) }
        remainMin?.let { Small("기기 사본 유효시간: 약 ${it}분 남음") }
        PrimaryButton(when { sending -> "보내는 중…"; a.state == "upload_failed" -> "다시 보내기"; else -> "센터에 신청 도움 요청 보내기" },
            enabled = a.shareConsentAt != null && block == null && !sending && (a.state != "upload_failed" || a.lastErrorRetryable)) {
            vm.submitApplication(key)
        }
        DarkButton("중단하고 폐기", enabled = !sending) {
            a.caseId?.let { cid -> vm.cancelServerCase(cid) }
            vm.discardApp(key, "보내기 전 폐기"); vm.resetTo(Screen.Visit(a.visitId, 2)); vm.loadVisit(a.visitId)
        }
    }
}

@Composable
fun AppResultScreen(vm: AppViewModel, key: String) {
    val a = vm.app(key)
    ScreenScaffold("전송 결과", "결과를 확인하고 방문으로 돌아가세요.") {
        if (a?.state == "submitted") {
            KCard(K.BlueSoft) {
                Badge(a.receiptLabel ?: a.statusLabel ?: "센터 접수 완료 · 기관 미제출", K.Ok)
                Body(a.program?.name ?: a.helpItem, bold = true)
                Small("서버가 설명 녹음·영상·전자 신청 내역·서명 4가지를 모두 받았어요. 기기의 사본은 지웠어요.")
                a.nextAction?.let { Small("다음 할 일: $it") }
            }
        } else if (a?.state == "discarded") {
            KCard(K.Gray) {
                Badge(if (a.serverStatus != null) (a.statusLabel ?: "접수 안 됨") else "신청하지 않음 · 자료 폐기", K.Text2, K.Gray)
                Body(a.discardReason ?: "녹화와 서명을 모두 지웠어요.")
                a.nextAction?.let { Small("다음 할 일: $it") }
                Small("돌봄 서비스는 그대로예요. 센터에 자동으로 연락하지 않아요.")
            }
            StopReminder(vm, a.visitId, a.helpItem)
            if (a.intent == "hold") GhostButton("첨부 없이 센터에 재확인 요청(어르신이 원하고 허락한 경우)") { vm.push(Screen.Recheck(a.visitId, key)) }
        }
        PrimaryButton("방문으로 돌아가기") { val v = a?.visitId ?: return@PrimaryButton; vm.resetTo(Screen.Visit(v, 2)); vm.loadVisit(v) }
    }
}

/** 재안내 중지: 별도 허락을 받은 경우에만 */
@Composable
fun StopReminder(vm: AppViewModel, visitId: String, helpItem: String) {
    var consent by rememberSaveable { mutableStateOf(false) }
    Expandable("재안내 중지 설정(선택)") {
        ConsentCheck("어르신이 이 지원을 당분간 다시 안내하지 않기를 원하고 허락하셨어요", consent) { consent = it }
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            GhostButton("7일", enabled = consent, modifier = Modifier.weight(1f)) { vm.deferral(visitId, "help:$helpItem", "stop", 7); vm.msg("7일 동안 다시 안내하지 않아요.") }
            GhostButton("30일", enabled = consent, modifier = Modifier.weight(1f)) { vm.deferral(visitId, "help:$helpItem", "stop", 30); vm.msg("30일 동안 다시 안내하지 않아요.") }
        }
        GhostButton("본인 요청 시까지", enabled = consent) { vm.deferral(visitId, "help:$helpItem", "stop", null); vm.msg("본인이 요청하실 때까지 안내하지 않아요.") }
    }
}
