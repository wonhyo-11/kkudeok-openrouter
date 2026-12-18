package kr.kkudeok.app.ui.screens

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import kr.kkudeok.app.*
import kr.kkudeok.app.logic.Labels
import kr.kkudeok.app.logic.LocalRules
import kr.kkudeok.app.model.FollowupAnswer
import kr.kkudeok.app.ui.*

val TAB_NAMES = listOf("꼭 확인할 일", "오늘 있었던 일", "복지 지원", "마치기")

@Composable
fun VisitScreen(vm: AppViewModel, visitId: String, tab: Int) {
    val v = vm.visitDetails[visitId]
    var curTab by rememberSaveable(visitId, tab) { mutableIntStateOf(tab) }
    val hints = listOf(
        "질문마다 버튼으로 답하고, 센터에 알려도 되는지 따로 여쭤 보세요.",
        "있었던 일을 적고 ‘저장하고 정리’를 누르세요. 사업 검색은 필요 없어요.",
        "AI가 찾은 후보와 확인할 일을 보고 문의·신청 준비를 고르세요.",
        "동의를 관리하거나 ‘종료 태그 찍기’로 방문을 마치세요.",
    )
    ScreenScaffold("${v?.client?.name ?: ""} 어르신 방문", hints[curTab], onBack = { vm.resetTo(Screen.Today) }) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Badge(statusLabel(v?.status ?: "in_progress"))
            v?.client?.let { Badge("${it.age ?: "-"}세 · ${it.grade ?: "-"}") }
        }
        ChoiceGroup(TAB_NAMES, TAB_NAMES[curTab]) { curTab = TAB_NAMES.indexOf(it) }
        HorizontalDivider()
        when (curTab) {
            0 -> RequiredQuestionsSection(vm, visitId)
            1 -> MemoSection(vm, visitId)
            2 -> WelfareSection(vm, visitId)
            else -> FinishSection(vm, visitId)
        }
    }
}

@Composable
fun RequiredQuestionsSection(vm: AppViewModel, visitId: String) {
    val qs = vm.handovers[visitId]?.requiredQuestions ?: vm.visitDetails[visitId]?.handover?.requiredQuestions.orEmpty()
    val missing = vm.missingRequired[visitId].orEmpty().map { it.rqId }.toSet()
    SectionTitle("오늘 꼭 확인할 일")
    if (qs.isEmpty()) KCard { Body("센터가 지정한 필수 질문이 없어요.") }
    if (missing.isNotEmpty()) WarnBox("종료 전에 답해야 하는 질문이 ${missing.size}개 있어요. ‘확인 못함’도 답이 돼요.")
    qs.forEach { q ->
        val ans = vm.localAnswers["$visitId:${q.rqId}"]
        var share by remember(q.rqId, ans?.shareConsent) { mutableStateOf(ans?.shareConsent ?: false) }
        KCard(if (q.rqId in missing) K.WarnBg else K.Gray) {
            Body(q.text, bold = true)
            ChoiceGroup(q.options, ans?.answer) { vm.answer(visitId, q, it, share) }
            ConsentCheck("어르신이 이 답을 센터에 알려도 된다고 허락하셨어요", share) {
                share = it
                ans?.answer?.let { a -> vm.answer(visitId, q, a, it) }
            }
            when {
                ans?.answer == null -> Badge("미응답", K.Warn, K.WarnBg)
                ans.stale -> Badge("옛 질문의 답(센터 회신에 반영 안 됨)", K.Warn, K.WarnBg)
                ans.shareConsent -> Badge("답함 · 센터 공유 허락")
                else -> Badge("답함 · 공유 보류(센터에 안 넘김)", K.Text2, K.Gray)
            }
        }
    }
}

@Composable
fun MemoSection(vm: AppViewModel, visitId: String) {
    val ctx = LocalContext.current
    val lv = vm.localVisit(visitId)
    val lastMemo = lv?.memoVersions?.lastOrNull()
    var text by rememberSaveable(visitId) { mutableStateOf(lastMemo?.text ?: vm.visitDetails[visitId]?.memo?.text ?: "") }
    val phase = vm.memoPhase[visitId] ?: if (lastMemo == null) null else if (lastMemo.synced) "synced" else "offline"
    val an = vm.analyses[visitId]
    val wf = vm.welfares[visitId]

    SectionTitle("오늘 있었던 일")
    OutlinedTextField(text, { text = it }, modifier = Modifier.fillMaxWidth().heightIn(min = 160.dp),
        label = { Text("있었던 일을 평소 말로 적어 주세요(비워도 돼요)") })
    VoiceInput(onText = { text = (text + " " + it).trim() })
    PrimaryButton("저장하고 정리") { vm.saveMemo(visitId, text, lastMemo?.followups.orEmpty()) }
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        when (phase) {
            "saved", "syncing" -> { Badge("기록 저장됨", K.Ok); Badge("서버에 보내는 중") }
            "synced" -> Badge("기록 저장됨 · 서버 동기화", K.Ok)
            "offline" -> Badge("기록 저장됨 · 미전송(기기 보관)", K.Warn, K.WarnBg)
            "error" -> Badge("기록 저장됨 · 서버 거절", K.Warn, K.WarnBg)
        }
    }
    if (phase != null) Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Badge(when (an?.status) { null, "running" -> "메모 정리 중"; "done" -> "메모 정리 완료"; "local_rules" -> "로컬 규칙 정리"; "blocked_pii" -> "외부 분석 중지(식별 정보)"; else -> "메모 정리 오류" })
        Badge(Labels.aiStatus(wf?.ai?.status ?: "running"))
    }
    if (phase != null) Small("정리와 비교는 따로 진행돼요. 기다리지 말고 다른 돌봄 일을 하셔도 돼요.")
    lv?.memoVersions?.takeIf { it.size > 1 }?.let { vs ->
        Expandable("저장한 버전 ${vs.size}개 (원본 보존)") {
            vs.forEach { mv -> Small("v${mv.localVersion} ${kstTime(mv.savedAt)} ${if (mv.synced) "서버 v${mv.serverVersion}" else "미전송"} · ${mv.text.take(40)}") ; mv.followups.forEach { Small("   추가 답: ${it.question} → ${it.answer}") } }
        }
    }

    // 서버 결과는 메모가 서버에 반영된 경우에만 표시(로컬 미전송 버전이 더 새로우면 로컬 규칙 정리 표시)
    val useServer = an != null && an.status != "none" && (lastMemo == null || lastMemo.synced) && an.memoVersion >= (lv?.lastServerMemoVersion ?: 0)
    if (useServer && an != null) {
        if (an.status == "blocked_pii") WarnBox(an.message ?: "식별 정보가 남아 외부 분석을 멈췄어요. 이름·전화·주소를 지우고 다시 저장하거나 수동으로 확인해 주세요.")
        an.externalScopeNotice?.let { Small("ℹ $it") }
        SectionTitle("오늘의 기록 요약", ai = an.source == "ai")
        KCard(K.BlueSoft) {
            Badge(when (an.source) { "ai" -> "✨ AI 정리"; "user" -> "직접 정정 반영"; else -> "로컬 규칙 정리" })
            if (an.status == "running") Badge("AI 정리 중 · 먼저 로컬 규칙 결과를 보여 줘요", K.Text2, K.Gray)
            Body(an.summary ?: "요약 없음")
            an.message?.let { Small(it) }
        }
        SectionTitle("주제별 상태")
        if (an.topics.isEmpty()) Small("확인된 주제가 없어요.")
        an.topics.forEach { t ->
            KCard {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { Body(Labels.topic(t.topic), bold = true); Badge(Labels.status(t.status)); if (t.userSet) Badge("직접 수정", K.Text2, K.Gray) }
                t.evidence?.let { Small("근거: “$it”") }
                Expandable("상태 고치기") {
                    ChoiceGroup(Labels.TOPIC_STATUSES.map { Labels.status(it) }, Labels.status(t.status)) { lbl ->
                        val st = Labels.TOPIC_STATUSES.first { Labels.status(it) == lbl }
                        vm.setTopic(visitId, t.topic, st)
                    }
                }
            }
        }
        if (an.followupQuestions.isNotEmpty()) {
            SectionTitle("추가 확인 질문 (선택)")
            val answers = remember(an.memoVersion) { mutableStateMapOf<String, String>() }
            an.followupQuestions.take(2).forEach { q ->
                KCard {
                    Body(q)
                    OutlinedTextField(answers[q] ?: "", { answers[q] = it }, modifier = Modifier.fillMaxWidth(), label = { Text("답(선택)") })
                }
            }
            GhostButton("답 추가하고 다시 정리") {
                val fa = answers.filter { it.value.isNotBlank() }.map { FollowupAnswer(it.key, it.value) }
                if (fa.isEmpty()) vm.msg("추가한 답이 없어요.") else vm.saveMemo(visitId, text, (lastMemo?.followups.orEmpty() + fa).distinctBy { it.question })
            }
        }
        SectionTitle("다음 방문 주의사항")
        KCard { if (an.nextVisitNotes.isEmpty()) Small("없음"); an.nextVisitNotes.forEach { Body("• $it") } }
    } else lv?.localAnalysis?.let { la ->
        SectionTitle("오늘의 기록 요약 (로컬 규칙 정리)")
        KCard {
            Badge("로컬 규칙 정리 · AI 아님", K.Text2, K.Gray)
            Body(la.summary)
            la.topics.forEach { Small("• ${Labels.topic(it.topic)} ${LocalRules.statusLabel(it.status)}: “${it.evidence}”") }
            if (la.nextVisitNotes.isNotEmpty()) { Small("다음 방문 주의사항"); la.nextVisitNotes.forEach { Small("• $it") } }
        }
        if (phase == "offline") GhostButton("지금 다시 보내기") { vm.flushOutbox() }
    }
}

/** 선택형 음성 입력. 기기 내 인식이 없으면 외부 인식 사용을 미리 알리고 별도 허락을 받습니다. */
@Composable
fun VoiceInput(onText: (String) -> Unit) {
    val ctx = LocalContext.current
    val available = remember { SpeechRecognizer.isRecognitionAvailable(ctx) }
    val onDevice = remember { Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(ctx) }
    var externalOk by rememberSaveable { mutableStateOf(false) }
    var listening by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<String?>(null) }
    var recognizer by remember { mutableStateOf<SpeechRecognizer?>(null) }
    DisposableEffect(Unit) { onDispose { recognizer?.destroy() } }

    fun start() {
        val r = if (onDevice && Build.VERSION.SDK_INT >= 31) SpeechRecognizer.createOnDeviceSpeechRecognizer(ctx) else SpeechRecognizer.createSpeechRecognizer(ctx)
        recognizer?.destroy(); recognizer = r
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(p: Bundle?) { status = "말씀해 주세요…" }
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(v: Float) {}
            override fun onBufferReceived(b: ByteArray?) {}
            override fun onEndOfSpeech() { status = "인식 중…" }
            override fun onError(e: Int) { listening = false; status = "음성 인식이 안 됐어요(오류 $e). 타이핑으로 적어 주세요." }
            override fun onResults(b: Bundle?) {
                listening = false; status = null
                b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let(onText)
            }
            override fun onPartialResults(b: Bundle?) {}
            override fun onEvent(t: Int, b: Bundle?) {}
        })
        val i = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        }
        listening = true
        r.startListening(i)
    }

    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) start() else status = "마이크 권한이 없어 음성 입력을 쓸 수 없어요. 타이핑으로 적어 주세요."
    }

    if (!available) { Small("이 기기는 음성 입력을 지원하지 않아요. 타이핑으로 적어 주세요."); return }
    if (!onDevice) {
        Small("이 기기의 음성 인식은 외부 서버(음성 인식 제공사)를 쓸 수 있어요. 어르신 이름·주소는 말하지 마세요.")
        ConsentCheck("외부 음성 인식 사용을 안내받고 허락했어요", externalOk) { externalOk = it }
    }
    GhostButton(if (listening) "듣는 중… (누르면 멈춤)" else "🎤 음성으로 입력(선택)", enabled = onDevice || externalOk) {
        if (listening) { recognizer?.stopListening(); listening = false }
        else if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) start()
        else perm.launch(Manifest.permission.RECORD_AUDIO)
    }
    status?.let { Small(it) }
}

@Composable
fun FinishSection(vm: AppViewModel, visitId: String) {
    val lv = vm.localVisit(visitId)
    SectionTitle("동의 관리")
    GhostButton("동의 관리 열기(삭제·취소·중단)") { vm.push(Screen.ConsentMgmt(visitId)) }
    SectionTitle("방문 마치기")
    Small("필수 질문 답 → 시간 배분 → 상태·특이사항 → 돌봄 기록 서명 → 전송 순서로 진행해요.")
    val waiting = vm.tagWait == TagWait.End(visitId)
    if (lv?.startMethod == "nfc") {
        if (!waiting) PrimaryButton("종료 태그 찍기 (NFC)") { vm.beginEnd(visitId) }
        else { NfcStatusCard(onDemo = null); GhostButton("종료 태그 취소") { vm.tagWait = null } }
    } else {
        PrimaryButton(if (vm.busy) "확인 중…" else "종료 태그 찍기 (시연)", enabled = !vm.busy) {
            vm.endVisit(visitId, "demo", vm.demoTagUid(visitId))
        }
    }
}
