package kr.kkudeok.app.ui.screens

import android.content.Intent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import kr.kkudeok.app.AppViewModel
import kr.kkudeok.app.model.GuardianRequest
import kr.kkudeok.app.model.GuideDoc
import kr.kkudeok.app.ui.*

/** ‘준비할 서류 및 지참 사항’: 공식 근거가 있는 항목만 보여 주고 준비 상태만 저장합니다(서류 자체는 받지 않음). */
@Composable
fun DocsScreen(vm: AppViewModel, visitId: String, target: String, title: String) {
    val k = "$visitId|$target"
    val g = vm.guides[k]
    LaunchedEffect(k) { if (g == null) vm.loadGuide(visitId, target) }
    ScreenScaffold("준비할 서류 및 지참 사항", title, onBack = { vm.back() }) {
        vm.guideErrors[k]?.let { e -> WarnBox(e); PrimaryButton("다시 불러오기") { vm.loadGuide(visitId, target) } }
        if (g == null) { if (vm.guideErrors[k] == null) Small("안내를 불러오는 중…"); return@ScreenScaffold }
        KCard(K.BlueSoft) {
            Body(g.title, bold = true)
            g.code?.let { Small("사업코드 $it") }
            Badge(g.progress.label.ifBlank { "준비 현황" }, if (g.progress.pending == 0) K.Ok else K.Primary)
            if (!g.verified) Small("공식 상세 자료를 확인하지 못했어요. ‘기관 확인 필요’ 항목을 먼저 확인하세요.", K.Warn)
        }
        PrimaryButton("보호자에게 안내하기") { vm.openGuardian(visitId, g.targetKey, g.title) }
        SectionTitle("신청 기본 정보")
        KCard {
            LabeledValue("신청 대상·핵심 자격", g.eligibility)
            LabeledValue("신청 기간·마감", g.period + (g.periodState?.let { "\n$it" } ?: ""))
            LabeledValue("신청 장소·담당 기관", g.agency)
            LabeledValue("신청 방법", g.method)
            LabeledValue("문의처", g.contact)
        }
        SectionTitle("준비할 서류")
        g.privacyNote?.let { Small(it) }
        val groups = g.documents.groupBy { it.who }
        listOf("self" to "본인이 준비할 서류", "guardian" to "보호자가 준비할 서류", "proxy" to "대리 신청 시 추가 서류", "situational" to "상황별 추가 증빙")
            .forEach { (who, label) ->
                val docs = groups[who].orEmpty()
                if (docs.isNotEmpty()) {
                    Small(label)
                    docs.forEach { d -> DocCard(d) { st -> vm.setDocState(visitId, target, d.id, st) } }
                }
            }
        if (g.beforeVisit.isNotEmpty()) {
            SectionTitle("방문 전 확인할 사항")
            KCard { g.beforeVisit.forEach { Body("• $it") } }
        }
        if (g.unknowns.isNotEmpty()) {
            SectionTitle("아직 확인되지 않은 사항")
            KCard(K.WarnBg) { g.unknowns.forEach { Body("• $it") } }
        }
        Expandable("담당 기관에 확인하는 방법") { g.howToCheck.forEach { Body("• $it") } }
        SectionTitle("공식 출처")
        KCard {
            g.sources.forEach { Small("${it.name}${it.url?.let { u -> " · $u" } ?: ""}") }
            Small("정보 확인 날짜: ${g.infoDate ?: "확인 필요"}")
            g.infoNote?.let { Small(it) }
        }
    }
}

@Composable
private fun DocCard(d: GuideDoc, onState: (String) -> Unit) {
    KCard(if (d.state == "ready") K.BlueSoft else K.Gray) {
        Body(d.name, bold = true)
        Small("${d.requirementLabel} · ${d.original} · 발급: ${d.issuer}")
        if (d.basis.isNotBlank()) Small("근거: ${d.basis}")
        val opts = listOf("need" to "□ 준비 필요", "ready" to "■ 준비 완료", "na" to "해당 없음", "check" to "기관 확인 필요")
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            opts.take(2).forEach { (st, lab) ->
                if (d.state == st) PrimaryButton(lab, modifier = Modifier.weight(1f)) {} else GhostButton(lab, modifier = Modifier.weight(1f)) { onState(st) }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            opts.drop(2).forEach { (st, lab) ->
                if (d.state == st) PrimaryButton(lab, modifier = Modifier.weight(1f)) {} else GhostButton(lab, modifier = Modifier.weight(1f)) { onState(st) }
            }
        }
    }
}

/** ‘보호자에게 안내하기’: 어르신 허락 → 미리보기 → 수정 → 복사·공유(사용자가 직접) → 안내 완료·재안내 */
@Composable
fun GuardianScreen(vm: AppViewModel, visitId: String, target: String, title: String) {
    val ctx = LocalContext.current
    val clip = LocalClipboardManager.current
    val k = "$visitId|$target"
    val n = vm.guardianNotices[k]
    LaunchedEffect(k) { vm.loadGuardian(visitId, target) }
    var variant by rememberSaveable(k) { mutableStateOf("read_aloud") }
    var edited by rememberSaveable(k, variant, n?.message, n?.detailed, n?.readAloud) { mutableStateOf<String?>(null) }
    var allow by rememberSaveable(k) { mutableStateOf(false) }
    var relation by rememberSaveable(k) { mutableStateOf<String?>(null) }
    var scope by rememberSaveable(k) { mutableStateOf("basic") }
    LaunchedEffect(n?.consent) { n?.consent?.let { allow = it.shareAllowed; relation = it.relation; scope = it.scope } }
    ScreenScaffold("보호자에게 안내하기", title, onBack = { vm.back() }) {
        vm.guideErrors["g|$k"]?.let { e -> WarnBox(e); PrimaryButton("다시 불러오기") { vm.loadGuardian(visitId, target) } }
        if (n == null) { if (vm.guideErrors["g|$k"] == null) Small("안내문을 준비하는 중…"); return@ScreenScaffold }
        n.notice?.let { Small(it) }
        SectionTitle("① 어르신 허락과 전달 범위")
        KCard {
            ConsentCheck("어르신이 보호자에게 이 내용을 알리는 것을 허락하셨어요", allow) { allow = it }
            if (allow) {
                Small("보호자와의 관계")
                ChoiceGroup(n.relations, relation) { relation = it }
                Small("전달 범위(건강 정보는 기본적으로 빼요)")
                ChoiceGroup(n.scopes.map { it.label }, n.scopes.firstOrNull { it.key == scope }?.label) { lab -> scope = n.scopes.first { it.label == lab }.key }
            }
            PrimaryButton("허락 내용 저장", enabled = !allow || relation != null) {
                vm.guardianAction(visitId, target, GuardianRequest(n.targetKey, "consent", shareAllowed = allow, relation = relation, scope = scope), "허락 내용을 저장했어요.")
            }
        }
        if (n.blocked != null) { WarnBox(n.blocked); InternalCard(n.internal); return@ScreenScaffold }
        SectionTitle("② 안내문 미리보기·수정")
        val opts = listOf("read_aloud" to "직접 읽어드리기", "message" to "문자·카카오톡용", "detailed" to "자세한 안내")
        ChoiceGroup(opts.map { it.second }, opts.first { it.first == variant }.second) { lab -> variant = opts.first { it.second == lab }.first }
        val base = when (variant) { "message" -> n.message; "detailed" -> n.detailed; else -> n.readAloud }.orEmpty()
        val text = edited ?: base
        OutlinedTextField(text, { edited = it }, modifier = Modifier.fillMaxWidth().heightIn(min = 160.dp), label = { Text("안내문(고칠 수 있어요)") })
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            GhostButton("문구 복사", modifier = Modifier.weight(1f)) { clip.setText(AnnotatedString(text)); vm.msg("안내문을 복사했어요.") }
            PrimaryButton("공유하기", modifier = Modifier.weight(1f), enabled = text.isNotBlank()) {
                // 사용자가 직접 앱을 골라 보내는 경우에만 전달됨(자동 발송 없음)
                val send = Intent(Intent.ACTION_SEND).apply { type = "text/plain"; putExtra(Intent.EXTRA_TEXT, text) }
                ctx.startActivity(Intent.createChooser(send, "보호자에게 안내문 보내기"))
            }
        }
        GhostButton("준비 서류 함께 보기 (${n.progress.label})") { vm.openGuide(visitId, n.targetKey, n.title) }
        SectionTitle("③ 안내 기록")
        KCard {
            Small("안내 완료: ${n.deliveredAt?.take(16)?.replace('T', ' ') ?: "아직 안 함"} · 재안내 예정: ${n.remindOn ?: "없음"}")
            PrimaryButton("보호자 안내 완료로 표시") { vm.guardianAction(visitId, target, GuardianRequest(n.targetKey, "delivered"), "안내 완료로 표시했어요.") }
            Small("추후 재안내")
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf(3, 7, 14).forEach { d -> GhostButton("${d}일 뒤", modifier = Modifier.weight(1f)) {
                    vm.guardianAction(visitId, target, GuardianRequest(n.targetKey, "remind", days = d), "${d}일 뒤 다시 안내하도록 표시했어요.") } }
            }
            if (n.remindOn != null) GhostButton("재안내 취소") { vm.guardianAction(visitId, target, GuardianRequest(n.targetKey, "remind", days = null), "재안내를 취소했어요.") }
        }
        InternalCard(n.internal)
    }
}

@Composable
private fun InternalCard(text: String) {
    Expandable("요양보호사·센터 담당자용 내부 확인 사항") { Small(text) }
}

/** 복지 지원·갱신 카드에서 쓰는 두 버튼 */
@Composable
fun GuideButtons(vm: AppViewModel, visitId: String, target: String, title: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        GhostButton("준비 서류", modifier = Modifier.weight(1f)) { vm.openGuide(visitId, target, title) }
        GhostButton("보호자 안내", modifier = Modifier.weight(1f)) { vm.openGuardian(visitId, target, title) }
    }
}

