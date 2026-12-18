package kr.kkudeok.app.ui.screens

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kr.kkudeok.app.*
import kr.kkudeok.app.logic.Labels
import kr.kkudeok.app.logic.MinutesLogic
import kr.kkudeok.app.model.CareStatuses
import kr.kkudeok.app.model.Minutes
import kr.kkudeok.app.ui.*

val ACTIVITY_LABELS = listOf("신체활동", "인지활동", "인지관리", "정서지원", "가사 및 일상생활")

@Composable
fun EndFlowScreen(vm: AppViewModel, visitId: String) {
    val lv = vm.localVisit(visitId)
    val v = vm.visitDetails[visitId]
    val startMs = lv?.startedAtMs ?: parseIsoMs(v?.startedAt)
    val endMs = lv?.endedAtMs ?: parseIsoMs(v?.endedAt)
    val total = if (startMs != null && endMs != null) MinutesLogic.totalMinutes(startMs, endMs) else 0
    var step by rememberSaveable(visitId) { mutableIntStateOf(0) }
    val mins = remember { mutableStateListOf("", "", "", "", "") }
    var demoAuto by rememberSaveable { mutableStateOf(false) }
    val statuses = remember { mutableStateMapOf("body" to "미확인", "meal" to "미확인", "cognition" to "미확인", "excretion" to "미확인") }
    val draft = vm.analyses[visitId]?.specialNoteDraft ?: lv?.localAnalysis?.specialNote ?: ""
    var note by rememberSaveable(visitId) { mutableStateOf(draft.take(180)) }
    val cgSig = remember { SignatureState() }
    val rcSig = remember { SignatureState() }
    var skipRecipient by rememberSaveable { mutableStateOf(false) }

    fun minutes() = Minutes(mins[0].toIntOrNull() ?: 0, mins[1].toIntOrNull() ?: 0, mins[2].toIntOrNull() ?: 0, mins[3].toIntOrNull() ?: 0, mins[4].toIntOrNull() ?: 0)

    val rec = lv?.careRecord
    if (rec != null) {
        ScreenScaffold("돌봄 기록", if (rec.sent) "기록이 서버에 반영되었어요." else "서명한 기록이 전송 대기 중이에요. 연결되면 다시 보내세요.", onBack = { vm.resetTo(Screen.Today) }) {
            KCard {
                Badge(if (rec.sent) "서버 반영 완료" else "서명 완료 · 전송 대기", if (rec.sent) K.Ok else K.Warn, if (rec.sent) K.BlueSoft else K.WarnBg)
                Small("총 ${rec.minutes.total()}분 · 특이사항: ${rec.specialNote}")
                Small("요양보호사 서명 완료 · 수급자/보호자 확인 ${if (rec.recipientSkipped) "생략" else "완료"}")
            }
            if (!rec.sent) PrimaryButton("다시 보내기(같은 기록은 한 번만 반영)") { vm.sendCareRecord(visitId) }
            GhostButton("오늘의 방문으로") { vm.resetTo(Screen.Today) }
        }
        return
    }

    val titles = listOf("필수 응답 확인", "활동별 시간 배분", "상태·특이사항 확인", "돌봄 기록 서명", "전송")
    ScreenScaffold("방문 마치기 ${step + 1}/5", "${titles[step]} 단계예요.", onBack = { if (step > 0) step-- else vm.back() }) {
        Badge("종료 태그 완료 · ${kstTime(startMs)} ~ ${kstTime(endMs)}")
        when (step) {
            0 -> {
                SectionTitle("필수 응답 확인")
                val qs = vm.handovers[visitId]?.requiredQuestions ?: v?.handover?.requiredQuestions.orEmpty()
                if (qs.isEmpty()) Small("필수 질문이 없었어요.")
                qs.forEach { q ->
                    val a = vm.localAnswers["$visitId:${q.rqId}"]
                    KCard { Body(q.text); Small("답: ${a?.answer ?: "미응답"} · ${if (a?.shareConsent == true) "센터 공유 허락" else "공유 보류(센터에 안 넘김)"}") }
                }
                PrimaryButton("다음: 시간 배분") { step = 1 }
            }
            1 -> {
                SectionTitle("활동별 시간 배분")
                KCard(K.BlueSoft) { Body("실제 총 제공 시간: ${total}분", bold = true) }
                ACTIVITY_LABELS.forEachIndexed { i, label ->
                    OutlinedTextField(mins[i], { s -> mins[i] = s.filter { it.isDigit() }.take(3); demoAuto = false }, label = { Text("$label (분)") },
                        singleLine = true, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                }
                val diff = MinutesLogic.diffMessage(total, minutes())
                if (diff != null) WarnBox(diff) else Badge("합계가 실제 제공 시간과 같아요", K.Ok)
                if (vm.isDemo) GhostButton("시연 시간 자동 배분(시연 모드 전용)") {
                    val m = MinutesLogic.demoAllocate(total)
                    listOf(m.physical, m.cognitiveActivity, m.cognitiveMgmt, m.emotional, m.household).forEachIndexed { i, x -> mins[i] = x.toString() }
                    demoAuto = true
                }
                PrimaryButton("다음: 상태 확인", enabled = diff == null && total > 0) { step = 2 }
                if (total == 0) Small("총 제공 시간이 0분이에요. 시작·종료 시각을 확인해 주세요.")
            }
            2 -> {
                SectionTitle("상태 확인")
                listOf("body" to "신체", "meal" to "식사", "cognition" to "인지", "excretion" to "배변").forEach { (k, l) ->
                    KCard {
                        Body(l, bold = true)
                        ChoiceGroup(Labels.CARE_STATUS.values.toList(), statuses[k]) { sel -> statuses[k] = sel }
                    }
                }
                SectionTitle("특이사항 (오늘 사실만, 180자 이내)", ai = vm.analyses[visitId]?.source == "ai")
                OutlinedTextField(note, { note = it.take(180) }, modifier = Modifier.fillMaxWidth().heightIn(min = 120.dp), label = { Text("${note.length}/180") })
                Expandable("원문과 대조하기") {
                    Small("오늘 메모 원문:")
                    Body(lv?.memoVersions?.lastOrNull()?.text?.ifBlank { "(빈 메모)" } ?: "(메모 없음)")
                    Small("초안: $draft")
                }
                PrimaryButton("다음: 돌봄 기록 서명") { step = 3 }
            }
            3 -> {
                SectionTitle("요양보호사 서명")
                Small("돌봄 기록 서명이에요. 신청서 본인 서명과는 별개예요.")
                SignaturePad(cgSig)
                GhostButton("지우기") { cgSig.clear() }
                SectionTitle("수급자·보호자 확인 서명 (생략 가능)")
                ConsentCheck("확인 서명 생략", skipRecipient) { skipRecipient = it; if (it) rcSig.clear() }
                if (!skipRecipient) { SignaturePad(rcSig); GhostButton("지우기") { rcSig.clear() } }
                PrimaryButton("다음: 전송", enabled = !cgSig.isEmpty && (skipRecipient || !rcSig.isEmpty)) { step = 4 }
            }
            else -> {
                SectionTitle("전송")
                KCard {
                    Small("총 ${minutes().total()}분 · ${ACTIVITY_LABELS.zip(mins).joinToString { "${it.first} ${it.second.ifBlank { "0" }}분" }}")
                    Small("상태: 신체 ${statuses["body"]} · 식사 ${statuses["meal"]} · 인지 ${statuses["cognition"]} · 배변 ${statuses["excretion"]}")
                    Small("특이사항: $note")
                }
                PrimaryButton(if (vm.busy) "보내는 중…" else "돌봄 기록 보내기", enabled = !vm.busy) {
                    vm.submitCareRecord(visitId, minutes(), CareStatuses(statuses["body"]!!, statuses["meal"]!!, statuses["cognition"]!!, statuses["excretion"]!!),
                        note, cgSig.toPng(), if (skipRecipient) null else rcSig.toPng(), demoAuto)
                }
                Small("연결이 끊겨도 서명한 기록은 기기에 남고 다음 방문을 막지 않아요.")
            }
        }
    }
}
