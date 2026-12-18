package kr.kkudeok.app.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kr.kkudeok.app.*
import kr.kkudeok.app.data.ApiResult
import kr.kkudeok.app.data.userMessage
import kr.kkudeok.app.logic.Labels
import kr.kkudeok.app.model.*
import kr.kkudeok.app.ui.*

val HELP_ITEMS = listOf("도시락 지원", "장기요양 인정 갱신", "안전 손잡이 지원", "이동 보조기구 지원", "난방비 지원", "생활비 지원", "의료비 지원", "말벗 서비스", "돌봄 서비스")

/** 실제 사업 이름·요약에서 신청 도움 항목을 고릅니다. 불명확하면 null → 문의부터 진행 */
fun inferHelpItem(text: String): String? {
    val rules = listOf(
        "도시락 지원" to listOf("도시락", "식사", "급식", "반찬", "대체식", "경로식당"),
        "장기요양 인정 갱신" to listOf("인정 갱신", "갱신"),
        "안전 손잡이 지원" to listOf("손잡이", "안전바", "낙상", "주거환경"),
        "이동 보조기구 지원" to listOf("보조기", "보행", "휠체어", "복지용구"),
        "난방비 지원" to listOf("난방", "에너지", "연료", "보일러", "연탄"),
        "생활비 지원" to listOf("생계", "생활비", "긴급복지"),
        "의료비 지원" to listOf("의료비", "진료비", "치료비", "수술비"),
        "말벗 서비스" to listOf("말벗", "안부", "정서"),
        "돌봄 서비스" to listOf("돌봄", "요양", "보호서비스"),
    )
    return rules.firstOrNull { (_, ws) -> ws.any { text.contains(it) } }?.first
}

@Composable
fun WelfareSection(vm: AppViewModel, visitId: String) {
    val w = vm.welfares[visitId]
    val ctx = LocalContext.current
    LaunchedEffect(visitId) { vm.refreshWelfare(visitId) }
    SectionTitle("오늘 확인할 복지 지원")
    KCard(K.BlueSoft) {
        Body(w?.reasonLine ?: "오늘 기록과 지난 미해결 항목, 인정 만료일을 바탕으로 확인할 지원이에요.")
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Badge(Labels.aiStatus(w?.ai?.status ?: "running"))
        }
        w?.ai?.message?.let { if (it.isNotBlank()) Small(it) }
        DataBasisLines(w?.ai?.dataBasis)
        GhostButton("새로 고침") { vm.refreshWelfare(visitId) }
    }

    // ① 오늘 필요한 지원과 갱신
    SectionTitle("① 오늘 필요한 지원과 갱신")
    val needs = w?.todayNeeds.orEmpty()
    if (needs.isEmpty()) KCard { Small("오늘 기록에서 확인된 필요가 아직 없어요.") }
    needs.forEach { n -> NeedCard(vm, visitId, n) }
    w?.statusChecks?.forEach { s -> KCard(K.WarnBg) { Body(s.label, bold = true); Small(s.message) } }

    // ② AI 상담 후보
    SectionTitle("② AI가 실제 사업과 대조한 상담 후보", ai = true)
    val ai = w?.ai
    if (ai == null || ai.status == "running") KCard { Body("복지사업 비교 중…"); Small("공공 복지사업 전체 목록과 비교하고 있어요. 다른 일을 하셔도 돼요.") }
    ai?.counts?.let { c -> Expandable("비교 범위 보기(개발 진단)") { c.forEach { (k, v) -> Small("$k: $v") } } }
    if (ai != null && ai.status != "running") {
        if (ai.candidates.isEmpty()) KCard { Body("AI 상담 후보 0건"); Small(if (ai.status == "no_match") "적합한 근거가 있는 사업을 찾지 못했어요. 아래 확인표와 직접 검색은 계속 쓸 수 있어요." else Labels.aiStatus(ai.status)) }
        ai.candidates.take(5).forEach { ProgramResultCard(vm, visitId, it, "AI 상담 후보", ai = true) }
        ResultGroup(vm, visitId, "추가 확인", ai.extraCheck, "자료나 당사자 사실이 부족해요")
        ResultGroup(vm, visitId, "현재 조건과 불일치", ai.mismatch, "명백한 조건 충돌이 있어요")
        ResultGroup(vm, visitId, "명세서 대조", ai.statementCheck, "기존 감면·적용 내역을 먼저 확인해요")
        ResultGroup(vm, visitId, "상세 자료 미확인", ai.detailUnverified, "상세 조회 또는 일치 확인에 실패했어요")
        ResultGroup(vm, visitId, "직접 문의한 사업 확인 결과", ai.requestedLookup, "추천 가능 여부와 찾은 사실을 구분해 보여 드려요")
        ai.seoulMealNotice?.let { n ->
            SectionTitle("서울시 공식 안내 (AI 후보 아님)")
            KCard {
                Body(n.title, bold = true)
                n.note?.let { Small(it) }
                GhostButton("공식 안내 열기") { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(n.url))) }
            }
        }
    }
    GhostButton("공공 복지사업 직접 검색") { vm.push(Screen.ProgramSearch(visitId)) }
    vm.inquiryDraft?.takeIf { it.visitId == visitId && it.items.isNotEmpty() }?.let { d ->
        DarkButton("센터 문의 초안 보기 (${d.items.size}건)") { vm.push(Screen.Inquiry(visitId)) }
    }

    // ③ 변경 신고와 추가 확인
    SectionTitle("③ 변경 신고와 추가 확인")
    val cl = w?.checklist
    Body("먼저 확인할 항목", bold = true)
    if (cl?.first.isNullOrEmpty()) Small("기록에서 근거가 확인된 항목이 없어요.")
    cl?.first?.forEach { ChecklistCard(vm, visitId, it) }
    if (!cl?.also.isNullOrEmpty()) Expandable("함께 확인할 다른 항목 (${cl!!.also.size})") { cl.also.forEach { ChecklistCard(vm, visitId, it) } }
    ChecklistSearch(vm, visitId)
    if (!cl?.done.isNullOrEmpty()) Expandable("확인을 마친 항목 (${cl!!.done.size})") { cl.done.forEach { ChecklistCard(vm, visitId, it, done = true) } }
}

@Composable
fun NeedCard(vm: AppViewModel, visitId: String, n: TodayNeed) {
    val isRenew = n.renew != null || n.helpItem == "장기요양 인정 갱신"
    val deferredNow = n.deferred || vm.localVisit(visitId)?.deferredKeys?.contains(n.needKey) == true
    KCard {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Body(n.label, bold = true)
            if (deferredNow) Badge("다음 방문으로 미룸", K.Text2, K.Gray)
        }
        n.renew?.let { Badge("인정 만료 ${it.expiry ?: "확인 필요"} · D-${it.dDay ?: "?"}", K.Warn, K.WarnBg) }
        n.reason?.let { Small(it) }
        val guideTarget = if (isRenew) "renew" else n.linkedPrograms.firstOrNull()?.let { "program:${it.source}:${it.code}:${it.name}" }
            ?: n.helpItem?.let { "help:$it" }
        guideTarget?.let { GuideButtons(vm, visitId, it, n.linkedPrograms.firstOrNull()?.name ?: n.label) }
        n.evidence?.let { Small("근거: “$it”") }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Column(Modifier.weight(1f)) { Small("센터 원장"); Body(n.ledger?.label ?: "등록 없음(미수급으로 보지 않음)") }
            Column(Modifier.weight(1f)) { Small("오늘 현장 답"); Body(n.fieldAnswer ?: "아직 안 여쭘") }
        }
        Expandable(if (isRenew) "갱신 상태 확인" else "받고 있는지 확인") {
            val opts = n.fieldOptions.ifEmpty { if (isRenew) listOf("아직 신청 전", "갱신 진행 중", "갱신 완료", "확인 못함") else listOf("이용하지 않음", "일부만 이용 중", "이미 이용 중", "확인 못함") }
            ChoiceGroup(opts, n.fieldAnswer) { vm.fieldStatus(visitId, n.needKey, it) }
            Small("현장 답은 이번 방문에만 저장되고 센터 원장을 바꾸지 않아요.")
        }
        n.linkedPrograms.takeIf { it.isNotEmpty() }?.let { lp -> Small("연결된 사업: " + lp.joinToString { "${it.name}(${it.code ?: "코드 확인 필요"})" }) }
        n.blocked?.let { WarnBox(it.message) }
        val helpItem = n.helpItem
        val program = n.linkedPrograms.firstOrNull()
        if (n.carriedFromDeferral) Badge("지난 방문에서 미룬 항목", K.Text2, K.Gray)
        if (!deferredNow) {
            PrimaryButton("신청 준비하기", enabled = n.blocked == null && helpItem != null) {
                vm.newApplication(visitId, helpItem!!, program, n.reason ?: n.label)
            }
            if (helpItem == null) Small("신청 도움 항목이 불명확해 문의부터 진행해요.")
            GhostButton("신청 없이 센터에 문의하기") {
                vm.startInquiry(visitId, listOf(InquiryItem(if (isRenew) "renew" else if (program != null) "program" else "help", program?.code, program?.name ?: n.label, program?.source)), n.reason ?: "")
            }
            GhostButton("다음 방문으로 미루기") { vm.deferral(visitId, n.needKey, "defer") }
        } else GhostButton("오늘 다시 보기") { vm.deferral(visitId, n.needKey, "undo") }
        Expandable("해결·철회·재안내 중지") {
            GhostButton("해결됨으로 표시") { vm.deferral(visitId, n.needKey, "resolved") }
            GhostButton("본인이 철회함") { vm.deferral(visitId, n.needKey, "withdrawn") }
            Small("재안내 중지는 어르신의 별도 허락을 받은 경우에만 설정하세요.")
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                GhostButton("7일", modifier = Modifier.weight(1f)) { vm.deferral(visitId, n.needKey, "stop", 7) }
                GhostButton("30일", modifier = Modifier.weight(1f)) { vm.deferral(visitId, n.needKey, "stop", 30) }
            }
            GhostButton("본인 요청 시까지 중지") { vm.deferral(visitId, n.needKey, "stop", null) }
        }
    }
}

@Composable
fun ResultGroup(vm: AppViewModel, visitId: String, title: String, items: List<ProgramResult>, sub: String) {
    if (items.isEmpty()) return
    Expandable("$title (${items.size}) — $sub") { items.forEach { ProgramResultCard(vm, visitId, it, title, ai = false) } }
}

@Composable
fun ProgramResultCard(vm: AppViewModel, visitId: String, r: ProgramResult, category: String, ai: Boolean) {
    val ctx = LocalContext.current
    KCard(if (ai) K.BlueSoft else K.Gray) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { Badge((if (ai) "✨ " else "") + category) }
        Body(r.name, bold = true)
        Small("사업코드 ${r.code} · ${if (r.source == "local") "지자체" else if (r.source == "central") "중앙부처" else r.source ?: "출처 확인 필요"} · 조회 ${r.fetchedAt ?: "확인 필요"}")
        r.reason?.let { Body(it) }
        r.evidence?.let { Small("근거(${r.visitDate ?: if (r.record == 0) "오늘" else "지난 방문"}): “$it”") }
        r.difference?.let { Small("기존 지원과 다른 점: $it") }
        r.exclusionReason?.let { Small("제외·불일치 이유: $it", K.Warn) }
        r.mealDays?.let { m ->
            Small("식사 요일 — 기존: ${m.existing.joinToString("·").ifEmpty { "없음" }} / 필요: ${m.needed.joinToString("·").ifEmpty { "확인 필요" }} / 후보 지원: ${m.candidate.joinToString("·").ifEmpty { "확인 필요" }}")
            Small("겹치는 날: ${m.overlap.joinToString("·").ifEmpty { "없음" }} · 보완 가능한 날: ${m.fillable.joinToString("·").ifEmpty { "확인 필요" }}")
        }
        if (r.missingFacts.isNotEmpty() || r.questions.isNotEmpty()) {
            Small("확인할 것: " + (r.missingFacts + r.questions).distinct().joinToString(" / "))
        }
        Expandable("지원 대상·신청 방법·조건 자세히") {
            LabeledValue("지원 대상", r.target)
            LabeledValue("신청 방법", r.applyMethod)
            r.conditions.forEach { c ->
                Small("[${when (c.kind) { "required" -> "필수"; "any_of" -> "하나 이상"; "exclusion" -> "제외"; else -> "예외" }}] ${c.text} → ${when (c.verdict) { "met" -> "충족"; "unmet" -> "불충족"; else -> "미확인" }}${c.basis?.let { " ($it)" } ?: ""}")
            }
            r.link?.let { l -> GhostButton("검증한 원문 열기") { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(l))) } }
        }
        if (r.source != null) GuideButtons(vm, visitId, "program:${r.source}:${r.code}:${r.name}", r.name)
        GhostButton("센터 문의에 담기") { vm.addToInquiry(visitId, InquiryItem("program", r.code, r.name, r.source)) }
        r.targetKey?.let { tk ->
            if (r.deferred) GhostButton("오늘 다시 보기") { vm.deferral(visitId, tk, "undo") }
            else GhostButton("다음 방문으로 미루기") { vm.deferral(visitId, tk, "defer") }
        }
        val help = inferHelpItem(r.name + " " + (r.target ?: ""))
        if (category == "AI 상담 후보") {
            if (help != null) PrimaryButton("신청 준비하기") {
                vm.newApplication(visitId, help, ProgramRef(r.source, r.code, r.name), r.reason ?: r.name)
            } else Small("신청 도움 항목과 연결이 불명확해 문의부터 진행해요.")
        }
    }
}

@Composable
fun ChecklistCard(vm: AppViewModel, visitId: String, it: ChecklistItem, done: Boolean = false) {
    KCard {
        Body("%02d. %s".format(it.no, it.title), bold = true)
        it.change?.let { c -> Badge(c, K.Text2, K.Gray) }
        it.state?.let { s -> Badge(checklistStateLabel(s)) }
        it.reason?.let { Small(it) }
        it.question?.let { q -> Body("질문: $q") }
        it.evidence.forEach { e -> Small("근거: ${e.visitDate ?: ""} ${e.quote?.let { "“$it”" } ?: e.ledger ?: ""}") }
        Expandable("확인 방법·담당 기관") {
            LabeledValue("확인 방법", it.method)
            LabeledValue("담당 기관", it.agency)
            Small(it.officialSource?.let { s -> "공식 출처: ${s.url} (기준일 ${s.checkedAt ?: "확인 필요"})" } ?: "공식 출처: 확인 필요")
        }
        if (!done) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                GhostButton("이미 처리함", modifier = Modifier.weight(1f)) { vm.checklistState(visitId, it, "done") }
                GhostButton("해당 없음", modifier = Modifier.weight(1f)) { vm.checklistState(visitId, it, "not_applicable") }
            }
        } else GhostButton("다시 보기") { vm.checklistState(visitId, it, "review") }
        GhostButton("센터에 문의하기") {
            vm.checklistState(visitId, it, "inquiry")
            vm.startInquiry(visitId, listOf(InquiryItem("checklist", "%02d".format(it.no), it.title, null)), "")
        }
    }
}

fun checklistStateLabel(s: String) = when (s) {
    "done" -> "이미 처리함"; "not_applicable" -> "해당 없음"; "review" -> "다시 보기"; "inquiry" -> "센터 문의"; "center_checking" -> "센터 확인 중"
    "center_done" -> "센터 확인 완료"; "withdrawn" -> "철회"; "stopped" -> "재안내 중지"; else -> s
}

@Composable
fun ChecklistSearch(vm: AppViewModel, visitId: String) {
    var q by rememberSaveable { mutableStateOf("") }
    var items by remember { mutableStateOf<List<ChecklistItem>?>(null) }
    val scope = rememberCoroutineScope()
    Expandable("다른 확인 사항 찾아보기") {
        OutlinedTextField(q, { q = it }, label = { Text("예: 이사, 보청기, 연금") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        GhostButton("찾기") {
            scope.launch {
                val r = vm.searchChecklist(visitId, q)
                if (r is ApiResult.Ok) items = r.value.items else vm.msg(r.userMessage())
            }
        }
        items?.let { list -> if (list.isEmpty()) Small("해당 지역에서 찾은 항목이 없어요.") ; list.forEach { ChecklistCard(vm, visitId, it) } }
    }
}

@Composable
fun ProgramSearchScreen(vm: AppViewModel, visitId: String) {
    var q by rememberSaveable { mutableStateOf("") }
    var res by remember { mutableStateOf<ProgramSearchResponse?>(null) }
    val scope = rememberCoroutineScope()
    ScreenScaffold("공공 복지사업 직접 검색", "검색어를 넣고 ‘검색’을 누르세요. AI 연결이 없어도 쓸 수 있어요.", onBack = { vm.back() }) {
        OutlinedTextField(q, { q = it }, label = { Text("검색어") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        PrimaryButton("검색") {
            scope.launch {
                val r = vm.searchPrograms(visitId, q)
                if (r is ApiResult.Ok) res = r.value else vm.msg(r.userMessage())
            }
        }
        res?.let { r ->
            r.message?.let { WarnBox(it) }
            r.note?.let { Small(it) }
            DataBasisLines(r.dataBasis)
            if (r.items.isEmpty()) Small("검색 결과가 없어요.")
            r.items.forEach { p ->
                KCard {
                    Body(p.name, bold = true)
                    Small("사업코드 ${p.code} · ${if (p.source == "local") "지자체" else "중앙부처"}")
                    p.summary?.let { Small(it) }
                    Small("직접 검색 결과예요(AI 추천 아님).")
                    GhostButton("센터 문의에 담기") { vm.addToInquiry(visitId, InquiryItem("program", p.code, p.name, p.source)) }
                }
            }
        }
    }
}

@Composable
fun InquiryScreen(vm: AppViewModel, visitId: String) {
    val d = vm.inquiryDraft
    if (d == null || d.visitId != visitId) { ScreenScaffold("센터 문의", "문의 초안이 없어요.", onBack = { vm.back() }) {}; return }
    var reason by rememberSaveable(d.key) { mutableStateOf(d.reason) }
    var consent by rememberSaveable(d.key) { mutableStateOf(false) }
    ScreenScaffold("신청 없이 센터에 문의하기", "보낼 내용을 확인·수정하고 어르신께 공유 허락을 받은 뒤 보내세요.", onBack = { vm.back() }) {
        KCard(K.BlueSoft) { Small("녹음·영상·서명은 필요 없어요. 메모 원문은 자동으로 붙지 않아요. 문의만으로 신청·수혜가 생기지 않아요.") }
        SectionTitle("문의할 항목")
        d.items.forEach { it ->
            KCard {
                Body(it.name, bold = true)
                Small(listOfNotNull(it.code?.let { c -> "코드 $c" }, it.source).joinToString(" · ").ifEmpty { "항목" })
                GhostButton("이 항목 빼기") { vm.inquiryDraft = d.copy(items = d.items - it, reason = reason) }
            }
        }
        SectionTitle("센터에 알릴 사유(직접 확인·수정)")
        OutlinedTextField(reason, { reason = it }, modifier = Modifier.fillMaxWidth().heightIn(min = 120.dp), label = { Text("불필요한 내용은 지워 주세요") })
        ConsentCheck("어르신이 위 항목과 사유를 센터에 공유하는 것을 허락하셨어요", consent) { consent = it }
        PrimaryButton(if (vm.busy) "보내는 중…" else "센터에 문의 보내기", enabled = consent && d.items.isNotEmpty() && !vm.busy) {
            vm.submitInquiry(d.copy(reason = reason), consent)
        }
        DarkButton("문의 초안 버리기") { vm.inquiryDraft = null; vm.back() }
    }
}

@Composable
fun RecheckScreen(vm: AppViewModel, visitId: String, key: String?) {
    val a = key?.let { vm.app(it) }
    var reason by rememberSaveable { mutableStateOf(a?.reason ?: "") }
    var consent by rememberSaveable { mutableStateOf(false) }
    ScreenScaffold("첨부 없이 센터에 재확인 요청", "어르신이 따로 문의를 원하고 허락하신 경우에만 보내세요.", onBack = { vm.back() }) {
        KCard(K.WarnBg) { Small("원래 신청과 구별된 새 요청이에요. 녹음·영상·서명은 보내지 않아요. 명시적으로 거절하신 경우에는 보내지 마세요.") }
        LabeledValue("항목", a?.program?.name ?: a?.helpItem)
        OutlinedTextField(reason, { reason = it }, modifier = Modifier.fillMaxWidth(), label = { Text("센터에 알릴 사유") })
        ConsentCheck("어르신이 첨부 없는 재확인 요청을 원하고 공유를 허락하셨어요", consent) { consent = it }
        PrimaryButton("재확인 요청 보내기", enabled = consent) {
            vm.submitRecheck(visitId, a?.helpItem ?: "돌봄 서비스", a?.program, reason, consent, key)
        }
    }
}

@Composable
fun DataBasisLines(b: kotlinx.serialization.json.JsonObject?) {
    if (b == null) { Small("자료 기준: 확인 필요"); return }
    b.forEach { (k, v) ->
        val o = v as? kotlinx.serialization.json.JsonObject ?: return@forEach
        fun f(n: String) = (o[n] as? kotlinx.serialization.json.JsonPrimitive)?.content?.takeIf { it != "null" }
        val mode = when (f("mode")) { "live" -> "실시간 조회"; "stored" -> "당일 저장 자료"; "cache" -> "15분 캐시"; "mock" -> "모의 자료"; null -> "확인 필요"; else -> f("mode")!! }
        Small("${if (k == "central") "중앙부처" else if (k == "local") "지자체" else k}: ${f("fetched_at") ?: "기준 시각 확인 필요"} · $mode · ${f("status") ?: ""}${f("total")?.let { " · ${it}건" } ?: ""}")
    }
}

@Composable
fun ConsentMgmtScreen(vm: AppViewModel, visitId: String) {
    LaunchedEffect(visitId) { vm.loadVisitCases(visitId) }
    ScreenScaffold("동의 관리", "삭제·취소·중단할 건을 고르세요. 외부 기관 처리와 무관합니다.", onBack = { vm.back() }) {
        KCard(K.BlueSoft) { Small("여기서의 삭제·취소·중단은 센터 안의 처리예요. 외부 기관 처리와 무관합니다.") }
        val known = vm.local.cases.filter { it.visitId == visitId }
        val server = vm.visitCases[visitId].orEmpty()
        val cases = server.map { sc ->
            val lc = known.firstOrNull { it.caseId == sc.caseId }
            kr.kkudeok.app.data.LocalCase(sc.caseId, lc?.key ?: sc.caseId, visitId, sc.ctype, sc.items.joinToString { it.name }.ifBlank { lc?.label ?: sc.ctype }, sc.status, sc.evidenceState, sc.accepted, sc.statusLabel)
        }.ifEmpty { known }
        if (cases.isEmpty()) KCard { Small("이 방문에서 센터에 접수된 건이 없어요.") }
        cases.forEach { c ->
            KCard {
                Body(c.label, bold = true)
                Badge(c.statusLabel ?: Labels.caseStatus(c.status))
                c.evidenceState?.let { Small("증빙 상태: $it") }
                if (c.kind == "application") GhostButton("녹음·영상·서명본 삭제") { vm.caseAction(c, "delete_evidence") }
                GhostButton("상담 요청 취소") { vm.caseAction(c, "cancel") }
                if (c.kind == "application") DarkButton("신청 진행 중단 요청") { vm.caseAction(c, "stop") }
            }
        }
        val drafts = vm.local.applications.values.filter { it.visitId == visitId && it.state !in setOf("submitted", "discarded") }
        drafts.forEach { a ->
            KCard(K.WarnBg) {
                Body("기기에 있는 신청 준비: ${a.program?.name ?: a.helpItem}", bold = true)
                Small("상태: ${a.state}")
                DarkButton("기기 자료 폐기") { vm.discardApp(a.key, "요양보호사가 폐기") }
            }
        }
    }
}
