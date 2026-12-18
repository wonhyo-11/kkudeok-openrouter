package kr.kkudeok.app.ui.screens

import android.content.Intent
import android.nfc.NfcAdapter
import android.provider.Settings
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import kr.kkudeok.app.*
import kr.kkudeok.app.data.unsentCount
import kr.kkudeok.app.logic.Labels
import kr.kkudeok.app.ui.*

@Composable
fun LoginScreen(vm: AppViewModel) {
    val last = remember { vm.lastLogin() }
    var server by rememberSaveable { mutableStateOf(last?.serverUrl ?: BuildConfig.DEFAULT_SERVER) }
    var mode by rememberSaveable { mutableStateOf(last?.mode ?: "local_demo") }
    var user by rememberSaveable { mutableStateOf(last?.username ?: "") }
    var pass by remember { mutableStateOf("") }
    ScreenScaffold("끄덕", "요양보호사 계정으로 로그인하세요. 센터 담당자 계정은 센터 웹에서 씁니다.") {
        KCard(K.BlueSoft) {
            Body("방문요양 행정 지원 시연 서비스", bold = true)
            Small("모든 정보는 가상 정보입니다. 실제 기관에 신청·제출하지 않습니다.")
        }
        SectionTitle("연결 방식")
        ChoiceGroup(listOf("로컬 시연", "실제 연동"), if (mode == "live") "실제 연동" else "로컬 시연") {
            mode = if (it == "실제 연동") "live" else "local_demo"
        }
        Small(if (mode == "live") "실제 연동: https:// 서버만 연결합니다. 시연 데이터·대기열과 섞이지 않아요."
              else "로컬 시연: 개발 서버(에뮬레이터 기본 http://10.0.2.2:8000)에 연결합니다.")
        OutlinedTextField(server, { server = it }, label = { Text("서버 주소") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(user, { user = it }, label = { Text("아이디") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(pass, { pass = it }, label = { Text("비밀번호") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
            visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
        PrimaryButton(if (vm.busy) "로그인 중…" else "로그인", enabled = !vm.busy && user.isNotBlank() && pass.isNotBlank()) {
            vm.login(server, mode, user, pass)
        }
        Small("실기기는 PC와 같은 네트워크에서 PC 주소(예: http://192.168.x.x:8000, 디버그 빌드)나 https 주소를 입력하세요.")
    }
}

@Composable
fun TodayScreen(vm: AppViewModel) {
    val t = vm.today
    LaunchedEffect(Unit) { vm.refreshToday() }
    ScreenScaffold("오늘의 방문", "방문할 어르신을 골라 ‘시작 태그’를 찍으세요.", trailing = {
        Text("로그아웃", Modifier.clickable { vm.logout() }.padding(8.dp), color = K.Text2)
    }) {
        val s = vm.session
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Badge(if (s?.mode == "live") "실제 연동" else "로컬 시연")
            if (vm.isDemo) Badge("시연 모드", K.Warn, K.WarnBg)
        }
        Small("${s?.displayName ?: ""} · 한국 시간 ${t?.todayKst ?: "-"} ${t?.nowKst?.let { it.substringAfter('T').take(5) } ?: ""}")
        val outboxN = vm.local.outbox.size
        if (outboxN > 0) {
            KCard(K.WarnBg) {
                Body("미전송 ${outboxN}건이 기기에 보관되어 있어요", bold = true)
                DarkButton("미전송 보관함 열기") { vm.push(Screen.Outbox) }
            }
        } else GhostButton("미전송 보관함") { vm.push(Screen.Outbox) }
        if (t == null && vm.todayError == null) Small("일정을 불러오는 중…")
        vm.todayError?.let { e ->
            WarnBox(e)
            PrimaryButton("다시 불러오기") { vm.todayError = null; vm.refreshToday() }
            if (t == null) Small("연결이 안 돼도 기기에 보관한 메모·돌봄 기록은 그대로 있어요. ‘미전송 보관함’에서 확인할 수 있어요.")
        }
        t?.visits?.forEach { v ->
            val unsent = vm.local.unsentCount(v.visitId)
            KCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(v.schedStart, style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(end = 12.dp))
                    Column(Modifier.weight(1f)) {
                        Body("${v.client.name} 어르신", bold = true)
                        Small("${v.client.age ?: "-"}세 · ${v.client.grade ?: "등급 확인 필요"} · ${v.client.sido ?: ""} ${v.client.sigungu ?: ""}")
                    }
                }
                FlowRowBadges(listOfNotNull(
                    statusLabel(v.status),
                    if (v.supportCount > 0) "확인할 지원 ${v.supportCount}건" else "확인할 지원 0건",
                    if (v.hasCenterReply) "센터 회신 있음" else null,
                    if (v.requiredCount > 0) "꼭 확인할 일 ${v.requiredCount}" else null,
                    if (unsent > 0) "미전송 ${unsent}건" else null,
                ))
                if (v.alerts.isNotEmpty()) Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    v.alerts.take(3).forEach { al ->
                        when (al.level) {
                            "danger" -> Badge(al.label, K.Danger, K.DangerBg)
                            "warn" -> Badge(al.label, K.Warn, K.WarnBg)
                            else -> Badge(al.label)
                        }
                    }
                }
                when (v.status) {
                    "scheduled" -> PrimaryButton("시작 태그 찍기") { vm.push(Screen.StartTag(v.visitId)) }
                    "in_progress" -> PrimaryButton("방문 이어서 하기") { vm.openVisit(v.visitId) }
                    "ended" -> PrimaryButton("돌봄 기록 마무리") { vm.push(Screen.EndFlow(v.visitId)); vm.loadVisit(v.visitId) }
                    else -> Small("이 일정은 종료되었어요.")
                }
                if (vm.isDemo) GhostButton("테스트 태그 등록(시연)") { vm.push(Screen.TagRegister(v.client.id, v.client.name)) }
            }
        }
        if (vm.isDemo) GhostButton("오늘(KST) 시연 일정 다시 만들기") { vm.demoReset() }
        GhostButton("새로 고침") { vm.refreshToday() }
    }
}

fun statusLabel(s: String) = when (s) {
    "scheduled" -> "예정"
    "in_progress" -> "방문 중"
    "ended" -> "종료 태그 완료 · 기록 대기"
    "recorded" -> "기록 완료"
    else -> s
}

@Composable
fun FlowRowBadges(items: List<String>) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        items.chunked(2).forEach { row -> Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { row.forEach { Badge(it) } } }
    }
}

/** NFC 상태 확인(미지원·꺼짐 안내) */
@Composable
fun NfcStatusCard(onDemo: (() -> Unit)?) {
    val ctx = LocalContext.current
    val adapter = remember { NfcAdapter.getDefaultAdapter(ctx) }
    var tick by remember { mutableIntStateOf(0) }
    val enabled = remember(tick) { adapter?.isEnabled == true }
    KCard(K.BlueSoft) {
        when {
            adapter == null -> {
                Body("이 기기는 NFC를 지원하지 않아요.", bold = true)
                Small("아래 ‘시연 태그’ 경로로 진행할 수 있어요.")
            }
            !enabled -> {
                Body("NFC가 꺼져 있어요.", bold = true)
                Small("설정에서 NFC를 켜거나 ‘시연 태그’로 진행하세요.")
                GhostButton("NFC 설정 열기") {
                    try { ctx.startActivity(Intent(Settings.ACTION_NFC_SETTINGS)) } catch (e: Exception) { ctx.startActivity(Intent(Settings.ACTION_SETTINGS)) }
                }
                GhostButton("다시 확인") { tick++ }
            }
            else -> {
                Body("실물 NFC 태그를 휴대폰 뒷면 가운데에 1~2초 대 주세요.", bold = true)
                Small("센터에 배정된 테스트 태그만 연결해요. 공단 인증 태그가 아닙니다.")
            }
        }
    }
    if (onDemo != null) DarkButton("시연 태그로 찍기", onClick = onDemo)
}

@Composable
fun StartTagScreen(vm: AppViewModel, visitId: String) {
    val v = vm.today?.visits?.firstOrNull { it.visitId == visitId }
    DisposableEffect(visitId) { vm.tagWait = TagWait.Start(visitId); onDispose { if (vm.tagWait == TagWait.Start(visitId)) vm.tagWait = null } }
    ScreenScaffold("시작 태그", "어르신 댁 실물 NFC 태그를 휴대폰 뒷면에 대 주세요.", onBack = { vm.back() }) {
        KCard { Body("${v?.client?.name ?: ""} 어르신 · ${v?.schedStart ?: ""} 방문", bold = true) }
        SectionTitle("① 실물 NFC 태그")
        NfcStatusCard(onDemo = null)
        if (vm.busy) KCard(K.BlueSoft) { Body("태그 확인 중…", bold = true); Small("서버 응답을 기다리고 있어요. 태그를 다시 대지 않아도 돼요.") }
        vm.nfcResult?.let { (ok, m) -> if (ok) KCard(K.BlueSoft) { Badge("확인 완료", K.Ok); Body(m) } else WarnBox(m) }
        Small("시연용 방문 확인 기능이에요. 공단 공식 태그 인증·급여 청구 인증이 아니며, 로그인(사용자 인증)을 대신하지 않아요.")
        if (vm.isDemo) {
            SectionTitle("② 시연 버튼 (실물 태그 없이)")
            DarkButton(if (vm.busy) "확인 중…" else "시작 태그 찍기 (시연 버튼)", enabled = !vm.busy) {
                vm.startVisit(visitId, "demo", vm.demoTagUid(visitId))
            }
            Small("시연 버튼으로 시작하면 종료도 시연 버튼으로 해야 해요. 실물 태그 기록과 구분해 저장돼요.")
        }
    }
}

@Composable
fun TagRegisterScreen(vm: AppViewModel, clientId: String, name: String) {
    DisposableEffect(clientId) { vm.tagWait = TagWait.Register(clientId); onDispose { vm.tagWait = null } }
    ScreenScaffold("테스트 태그 등록", "등록할 NFC 태그를 휴대폰 뒷면에 대 주세요.", onBack = { vm.back() }) {
        KCard { Body("$name 어르신 댁 테스트 태그", bold = true); Small("시연 모드에서만 등록돼요. 공단 인증과 무관합니다.") }
        NfcStatusCard(onDemo = null)
    }
}

@Composable
fun HandoverScreen(vm: AppViewModel, visitId: String) {
    val h = vm.handovers[visitId]
    ScreenScaffold("방문 시작", "인계 내용을 먼저 확인하고 ‘방문 시작하기’를 누르세요.") {
        Badge("시작 태그 완료")
        SectionTitle("이전 방문 주의사항")
        KCard {
            val notes = h?.previousNotes.orEmpty()
            val unresolved = h?.unresolved.orEmpty()
            if (notes.isEmpty() && unresolved.isEmpty()) Small("이전 방문 주의사항이 없어요.")
            notes.forEach { Body("• ${it.text}"); it.fromVisitDate?.let { d -> Small("  $d 방문") } }
            unresolved.forEach { Body("• 미해결 ${Labels.topic(it.topic)} (${Labels.status(it.status)})"); it.evidence?.let { e -> Small("  “$e”") } }
            h?.deferred.orEmpty().forEach { Body("• 지난번 미룬 항목: ${it.label}") }
        }
        SectionTitle("센터 담당자 회신")
        KCard(K.BlueSoft) {
            val rs = h?.centerReplies.orEmpty()
            if (rs.isEmpty()) Small("새 회신이 없어요.")
            rs.forEach { Body(it.text); Small("회신 ${it.version}판 · ${it.updatedAt ?: ""}") }
        }
        SectionTitle("오늘 꼭 확인할 일")
        KCard {
            val q = h?.requiredQuestions.orEmpty()
            if (q.isEmpty()) Small("센터가 지정한 필수 질문이 없어요.")
            q.forEach { Body("• ${it.text}") }
        }
        PrimaryButton("방문 시작하기") { vm.replace(Screen.Visit(visitId, 0)); vm.loadVisit(visitId) }
    }
}

@Composable
fun OutboxScreen(vm: AppViewModel) {
    ScreenScaffold("미전송 보관함", "연결이 되면 ‘모두 다시 보내기’를 누르세요. 전송 전에는 접수되지 않은 상태예요.", onBack = { vm.back() }) {
        val items = vm.local.outbox
        if (items.isEmpty()) KCard { Body("보관 중인 미전송 건이 없어요.") }
        items.forEach { o ->
            KCard(if (o.status == "attention") K.WarnBg else K.Gray) {
                Body(o.label, bold = true)
                Badge(if (o.status == "attention") "확인 필요(서버 거절)" else "전송 대기 · 접수 안 됨", if (o.status == "attention") K.Warn else K.Primary)
                Small("보관 ${kstTime(o.createdAt)} · 시도 ${o.attempts}회")
                o.lastError?.let { Small(it, K.Warn) }
                if (o.status == "attention") GhostButton("보관함에서 지우기") { vm.dropOutbox(o.id) }
            }
        }
        val pendingApps = vm.local.applications.values.filter { it.state == "share_consented" || it.state == "submitting" || it.state == "upload_failed" }
        pendingApps.forEach { a ->
            KCard(K.WarnBg) {
                Body("신청 도움 요청: ${a.program?.name ?: a.helpItem}", bold = true)
                Small("증빙 유효시간: 서명 후 30분. 지나면 자동 폐기되고 다시 보내지 않아요.")
                Badge("접수 안 됨", K.Warn)
                a.lastError?.let { Small(it, K.Warn) }
                val canRetry = a.state != "upload_failed" || a.lastErrorRetryable
                if (canRetry) PrimaryButton("이 신청 다시 보내기", enabled = a.state != "submitting") { vm.submitApplication(a.key) }
                else Small("다시 보낼 수 없는 상태예요. 센터에 확인해 주세요.")
            }
        }
        PrimaryButton("모두 다시 보내기", enabled = items.isNotEmpty()) { vm.flushOutbox() }
    }
}
