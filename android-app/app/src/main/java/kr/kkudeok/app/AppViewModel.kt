package kr.kkudeok.app

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kr.kkudeok.app.data.*
import kr.kkudeok.app.logic.*
import kr.kkudeok.app.model.*
import java.io.File
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.UUID

sealed class Screen {
    data object Login : Screen()
    data object Today : Screen()
    data object Outbox : Screen()
    data class TagRegister(val clientId: String, val clientName: String) : Screen()
    data class StartTag(val visitId: String) : Screen()
    data class Handover(val visitId: String) : Screen()
    data class Visit(val visitId: String, val tab: Int = 0) : Screen()
    data class Inquiry(val visitId: String) : Screen()
    data class ProgramSearch(val visitId: String) : Screen()
    data class AppExplain(val key: String) : Screen()
    data class AppAudio(val key: String) : Screen()
    data class AppVideoConsent(val key: String) : Screen()
    data class AppRecord(val key: String) : Screen()
    data class AppReview(val key: String) : Screen()
    data class AppResult(val key: String) : Screen()
    data class Recheck(val visitId: String, val key: String?) : Screen()
    data class ConsentMgmt(val visitId: String) : Screen()
    data class EndFlow(val visitId: String) : Screen()
    data class Docs(val visitId: String, val target: String, val title: String) : Screen()
    data class Guardian(val visitId: String, val target: String, val title: String) : Screen()
}

/** NFC 태그를 기다리는 동작 */
sealed class TagWait {
    data class Start(val visitId: String) : TagWait()
    data class End(val visitId: String) : TagWait()
    data class Register(val clientId: String) : TagWait()
}

data class InquiryDraft(
    val visitId: String,
    val key: String,
    val items: List<InquiryItem>,
    val reason: String,
)

val KST: ZoneId = ZoneId.of("Asia/Seoul")
fun nowIso(ms: Long = System.currentTimeMillis()): String =
    OffsetDateTime.ofInstant(java.time.Instant.ofEpochMilli(ms), KST).format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
fun parseIsoMs(s: String?): Long? = try { s?.let { OffsetDateTime.parse(it).toInstant().toEpochMilli() } } catch (e: Exception) {
    try { s?.let { java.time.LocalDateTime.parse(it).atZone(KST).toInstant().toEpochMilli() } } catch (e2: Exception) { null }
}
fun kstTime(ms: Long?): String = ms?.let {
    OffsetDateTime.ofInstant(java.time.Instant.ofEpochMilli(it), KST).format(DateTimeFormatter.ofPattern("MM.dd HH:mm"))
} ?: "-"

class AppViewModel(app: Application) : AndroidViewModel(app) {
    val store = LocalStore(File(app.filesDir, "kkudeok"))
    val evidence = EvidenceStore(app.noBackupFilesDir)

    var session by mutableStateOf<SessionInfo?>(null); private set
    private var api: Api? = null
    private var ns: String = ""

    var meta by mutableStateOf<Meta?>(null); private set
    var today by mutableStateOf<TodayResponse?>(null); private set
    var local by mutableStateOf(LocalState()); private set

    val stack = mutableStateListOf<Screen>(Screen.Login)
    val current: Screen get() = stack.last()

    var toast by mutableStateOf<String?>(null)
    /** 오늘 일정을 못 불러온 이유(무한 로딩 대신 표시) */
    var todayError by mutableStateOf<String?>(null)
    var busy by mutableStateOf(false)

    val visitDetails = mutableStateMapOf<String, VisitDetail>()
    val handovers = mutableStateMapOf<String, Handover>()
    val analyses = mutableStateMapOf<String, Analysis>()
    val welfares = mutableStateMapOf<String, Welfare>()
    /** 방문별 메모 저장 단계 표시: saved / syncing / synced / offline */
    val memoPhase = mutableStateMapOf<String, String>()
    val localAnswers = mutableStateMapOf<String, AnswerInfo>() // "$visitId:$rqId"
    val missingRequired = mutableStateMapOf<String, List<RequiredQuestion>>()
    var tagWait by mutableStateOf<TagWait?>(null)
    var inquiryDraft by mutableStateOf<InquiryDraft?>(null)
    private val pollJobs = mutableMapOf<String, Job>()

    init {
        store.loadSession()?.let { s -> activate(s) }
    }

    // ------------------------------------------------------------------ 탐색
    fun push(s: Screen) { stack.add(s) }
    fun replace(s: Screen) { if (stack.size > 1) stack.removeAt(stack.lastIndex); stack.add(s) }
    fun back(): Boolean { if (stack.size <= 1) return false; stack.removeAt(stack.lastIndex); return true }
    fun resetTo(s: Screen) { stack.clear(); stack.add(s) }
    fun msg(m: String) { if (toast != m) toast = m }

    val isDemo: Boolean get() = (meta?.demoMode ?: today?.demoMode ?: false) && session?.mode == "local_demo"

    // ------------------------------------------------------------------ 로그인
    fun lastLogin() = store.loadLastLogin()

    fun login(server: String, mode: String, user: String, pass: String) {
        val url = server.trim().trimEnd('/')
        if (mode == "live" && !url.startsWith("https://")) { msg("실제 연동 모드는 https:// 주소만 쓸 수 있어요."); return }
        if (!url.startsWith("http://") && !url.startsWith("https://")) { msg("서버 주소는 http:// 또는 https://로 시작해야 해요."); return }
        if (url.startsWith("http://") && !BuildConfig.ALLOW_CLEARTEXT_DEV) { msg("이 빌드는 평문 HTTP를 허용하지 않아요."); return }
        viewModelScope.launch {
            busy = true
            val r = Api(url) { null }.login(user.trim(), pass)
            busy = false
            when (r) {
                is ApiResult.Ok -> {
                    if (r.value.role != "caregiver") { msg("요양보호사 계정으로 로그인해 주세요."); return@launch }
                    val s = SessionInfo(url, mode, user.trim(), r.value.token, r.value.displayName)
                    store.saveSession(s)
                    store.saveLastLogin(LocalStore.LastLogin(url, mode, user.trim()))
                    activate(s)
                }
                else -> msg(r.userMessage())
            }
        }
    }

    private fun activate(s: SessionInfo) {
        session = s
        ns = LocalStore.namespace(s.mode, s.serverUrl, s.username)
        api = Api(s.serverUrl) { session?.token }
        local = store.load(ns)
        cleanupEvidenceOnStart()
        resetTo(Screen.Today)
        viewModelScope.launch {
            api?.meta()?.okValue?.let { meta = it }
            refreshToday()
            flushOutbox(silent = true)
            resumePendingUploads()
        }
        tickJob?.cancel()
        tickJob = viewModelScope.launch { while (true) { delay(30_000); expireEvidenceTick() } }
    }
    private var tickJob: Job? = null

    fun logout() {
        viewModelScope.launch {
            api?.logout()
            store.saveSession(null)
            session = null; api = null; today = null
            visitDetails.clear(); analyses.clear(); welfares.clear(); handovers.clear()
            resetTo(Screen.Login)
        }
    }

    private fun handleAuth(r: ApiResult<*>): Boolean {
        if (r is ApiResult.Http && r.code == 401) {
            store.saveSession(null); session = null
            resetTo(Screen.Login)
            msg("로그인이 만료되었어요. 다시 로그인해 주세요. 기기에 보관한 기록은 그대로 있어요.")
            return true
        }
        return false
    }

    private fun updateLocal(f: (LocalState) -> LocalState) { local = store.update(ns, f) }

    // ------------------------------------------------------------------ 오늘 방문
    fun refreshToday() {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.today()
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> { today = r.value.copy(visits = r.value.visits.sortedBy { it.schedStart }); todayError = null }
                else -> todayError = r.userMessage() // 화면에 한 번만 표시(토스트와 중복하지 않음)
            }
        }
    }

    fun demoReset() {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.demoReset()
            if (r is ApiResult.Ok) { msg("오늘(KST) 시연 일정을 다시 만들었어요."); refreshToday() } else msg(r.userMessage())
        }
    }

    fun registerTag(uid: String, clientId: String) {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.registerTag(uid, clientId)
            if (r is ApiResult.Ok) { hapticTick++; msg("테스트 태그를 등록했어요: ${NfcUid.pretty(uid)} (시연용 · 공단 인증 아님)"); tagWait = null; back() } else tagFail(r)
        }
    }

    /** NFC 상태: unsupported(미지원 단말) · off(꺼짐) · on */
    var nfcState by mutableStateOf("on")
    /** 마지막 태그 처리 결과(화면 안내용): ok / error + 문구 */
    var nfcResult by mutableStateOf<Pair<Boolean, String>?>(null)
    /** 정상 인식 시 진동을 울리도록 MainActivity가 지켜보는 신호 */
    var hapticTick by mutableStateOf(0)
    private var lastTagUid: String? = null
    private var lastTagAt = 0L
    private var tagInFlight = false

    /** NFC로 읽은 태그 UID 처리. 같은 태그 연속 인식(2.5초 안)과 처리 중 중복 요청을 막습니다. */
    fun onNfcTag(raw: String) {
        val uid = NfcUid.normalize(raw) ?: run { nfcResult = false to "태그를 제대로 읽지 못했어요. 휴대폰 뒷면 가운데에 다시 대 주세요."; return }
        val now = System.currentTimeMillis()
        if (tagInFlight || (uid == lastTagUid && now - lastTagAt < 2_500)) return
        lastTagUid = uid; lastTagAt = now
        when (val w = tagWait) {
            is TagWait.Start -> startVisit(w.visitId, "nfc", uid)
            is TagWait.End -> endVisit(w.visitId, "nfc", uid)
            is TagWait.Register -> registerTag(uid, w.clientId)
            null -> msg("태그(${NfcUid.pretty(uid)})를 읽었어요. 먼저 대상자를 고르고 ‘시작 태그 찍기’를 눌러 주세요.")
        }
    }

    private fun tagFail(r: ApiResult<*>) {
        val m = when {
            r is ApiResult.Network -> r.userMessage() + " 연결을 확인한 뒤 태그를 다시 대 주세요."
            r is ApiResult.Http && r.error.error == "tag_other_client" -> "다른 어르신의 태그예요. 지금 방문하는 어르신 댁의 태그를 대 주세요."
            r is ApiResult.Http && r.error.error == "tag_unknown" -> "등록되지 않은 태그예요. 센터 관리자에게 태그 배정을 요청하거나 시연 버튼을 쓰세요."
            else -> r.userMessage()
        }
        nfcResult = false to m
        msg(m)
    }

    fun demoTagUid(visitId: String): String {
        val v = today?.visits?.firstOrNull { it.visitId == visitId }
        val no = v?.client?.clientNo ?: visitDetails[visitId]?.client?.clientNo ?: ""
        return "DEMO-$no"
    }

    fun startVisit(visitId: String, method: String, uid: String) {
        val a = api ?: return
        if (busy || tagInFlight) return
        viewModelScope.launch {
            busy = true; tagInFlight = true; nfcResult = null
            val r = a.startVisit(visitId, method, uid)
            busy = false; tagInFlight = false
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    tagWait = null
                    visitDetails[visitId] = r.value.visit
                    handovers[visitId] = r.value.handover
                    updateLocal { st -> st.withVisit(visitId) { it.copy(startMethod = method, startTagUid = uid,
                        startedAtMs = parseIsoMs(r.value.visit.startedAt) ?: System.currentTimeMillis(),
                        clientName = r.value.visit.client.name, clientId = r.value.visit.client.id) } }
                    hapticTick++
                    nfcResult = true to (if (method == "nfc") "실물 태그 확인 · 방문을 시작했어요 (시연용 방문 확인 · 공단 인증 아님)" else "시연 태그로 방문을 시작했어요")
                    msg(nfcResult!!.second)
                    replace(Screen.Handover(visitId))
                    refreshToday()
                }
                else -> tagFail(r)
            }
        }
    }

    fun openVisit(visitId: String) {
        push(Screen.Visit(visitId))
        loadVisit(visitId)
    }

    fun loadVisit(visitId: String) {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.visit(visitId)
            if (handleAuth(r)) return@launch
            r.okValue?.let { v ->
                visitDetails[visitId] = v
                if (handovers[visitId] == null) handovers[visitId] = v.handover
                v.answers.forEach { ans -> if (!localAnswers.containsKey("$visitId:${ans.rqId}")) localAnswers["$visitId:${ans.rqId}"] = ans }
                if (v.memo != null && v.memo.version > 0) {
                    updateLocal { st -> st.withVisit(visitId) { lv -> lv.copy(lastServerMemoVersion = maxOf(lv.lastServerMemoVersion, v.memo.version)) } }
                    refreshAnalysis(visitId)
                }
            } ?: msg(r.userMessage())
            refreshWelfare(visitId)
        }
    }

    // ------------------------------------------------------------------ 필수 질문
    fun answer(visitId: String, q: RequiredQuestion, answer: String, share: Boolean) {
        localAnswers["$visitId:${q.rqId}"] = AnswerInfo(q.rqId, answer, share, false)
        missingRequired[visitId] = missingRequired[visitId].orEmpty().filterNot { it.rqId == q.rqId }
        val a = api ?: return
        val req = AnswerRequest(q.rqVersion, answer, share)
        viewModelScope.launch {
            val r = a.putAnswer(visitId, q.rqId, req)
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    val stale = r.value["stale"]?.toString() == "true"
                    if (stale) msg("이 질문은 센터가 바꾸거나 해제했어요. 답은 보관하지만 새 회신을 덮어쓰지 않아요.")
                    localAnswers["$visitId:${q.rqId}"] = AnswerInfo(q.rqId, answer, share, stale)
                    updateLocal { st -> st.copy(outbox = st.outbox.filterNot { it.kind == "answer" && it.id.startsWith("ans-$visitId-${q.rqId}-") }) }
                }
                is ApiResult.Network -> updateLocal { st ->
                    st.copy(outbox = st.outbox.filterNot { it.kind == "answer" && it.id.startsWith("ans-$visitId-${q.rqId}-") } +
                        OutboxItem("ans-$visitId-${q.rqId}-${q.rqVersion}", "answer", visitId, "꼭 확인할 일 답: ${q.text}",
                            AppJson.encodeToString(AnswerRequest.serializer(), req) + "\u0000${q.rqId}", System.currentTimeMillis()))
                }.also { msg("답을 기기에 보관했어요. 연결되면 보내요.") }
                else -> msg(r.userMessage())
            }
        }
    }

    // ------------------------------------------------------------------ 메모
    fun localVisit(visitId: String) = local.visit(visitId)

    fun saveMemo(visitId: String, text: String, followups: List<FollowupAnswer>) {
        // 1) 기기에 먼저 영속 저장(원본·변경 버전 모두 보존)
        val now = System.currentTimeMillis()
        var newLocalVersion = 0
        updateLocal { st ->
            st.withVisit(visitId) { lv ->
                val last = lv.memoVersions.lastOrNull()
                if (last != null && last.text == text && last.followups == followups) { newLocalVersion = last.localVersion; lv }
                else {
                    newLocalVersion = (last?.localVersion ?: 0) + 1
                    lv.copy(
                        memoVersions = lv.memoVersions + LocalMemoVersion(newLocalVersion, text, followups, now),
                        localAnalysis = LocalRules.analyze(newLocalVersion, text, now),
                    )
                }
            }
        }
        memoPhase[visitId] = "saved"
        syncMemo(visitId)
    }

    private fun syncMemo(visitId: String) {
        val a = api ?: return
        val lv = local.visit(visitId) ?: return
        val mv = lv.memoVersions.lastOrNull() ?: return
        val req = MemoRequest(lv.lastServerMemoVersion, mv.text, mv.followups, nowIso(mv.savedAt))
        memoPhase[visitId] = "syncing"
        viewModelScope.launch {
            val r = a.postMemo(visitId, req)
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    updateLocal { st ->
                        st.withVisit(visitId) { v ->
                            v.copy(lastServerMemoVersion = r.value.memoVersion,
                                memoVersions = v.memoVersions.map { if (it.localVersion == mv.localVersion) it.copy(serverVersion = r.value.memoVersion, synced = true) else it })
                        }.copy(outbox = st.outbox.filterNot { it.kind == "memo" && it.visitId == visitId })
                    }
                    memoPhase[visitId] = "synced"
                    startPolling(visitId)
                }
                is ApiResult.Network -> {
                    memoPhase[visitId] = "offline"
                    updateLocal { st -> st.copy(outbox = OutboxLogic.enqueueLatestMemo(st.outbox,
                        OutboxItem("memo-$visitId-${mv.localVersion}", "memo", visitId, "메모 동기화 (${lv.clientName})", "", System.currentTimeMillis()))) }
                }
                is ApiResult.Http -> {
                    memoPhase[visitId] = "error"
                    if (r.error.error == "version_conflict") {
                        // 서버 최신 버전을 받아 기반 버전을 맞춘 뒤 다시 보냄(원본은 그대로 보존)
                        api?.visit(visitId)?.okValue?.memo?.let { m ->
                            updateLocal { st -> st.withVisit(visitId) { it.copy(lastServerMemoVersion = m.version) } }
                            syncMemo(visitId)
                        }
                    } else msg(r.userMessage())
                }
            }
        }
    }

    private fun startPolling(visitId: String) {
        pollJobs[visitId]?.cancel()
        pollJobs[visitId] = viewModelScope.launch {
            var tries = 0
            while (tries < 120) {
                val aDone = refreshAnalysisNow(visitId)
                val wDone = refreshWelfareNow(visitId)
                if (aDone && wDone) break
                tries++
                delay(if (tries < 10) 1500 else 3000)
            }
        }
    }

    fun refreshAnalysis(visitId: String) { viewModelScope.launch { refreshAnalysisNow(visitId) } }
    fun refreshWelfare(visitId: String) { viewModelScope.launch { refreshWelfareNow(visitId) } }

    /** 뒤늦은 응답이 최신 버전(메모·사용자 정정)을 덮지 않도록 버전을 비교합니다. */
    private suspend fun refreshAnalysisNow(visitId: String): Boolean {
        val r = api?.analysis(visitId) ?: return true
        val an = r.okValue ?: return true
        val lv = local.visit(visitId)
        val cur = analyses[visitId]
        val minMemo = lv?.lastServerMemoVersion ?: 0
        val minOverride = lv?.overrideVersion ?: 0
        if (an.memoVersion < minMemo || an.overrideVersion < minOverride) return false
        if (cur != null && (an.memoVersion < cur.memoVersion || (an.memoVersion == cur.memoVersion && an.overrideVersion < cur.overrideVersion))) return false
        analyses[visitId] = an
        return an.status != "running"
    }

    private suspend fun refreshWelfareNow(visitId: String): Boolean {
        val r = api?.welfare(visitId) ?: return true
        val w = r.okValue ?: return true
        val minMemo = local.visit(visitId)?.lastServerMemoVersion ?: 0
        if ((w.memoVersion ?: minMemo) < minMemo) return false
        welfares[visitId] = w
        return w.ai.status != "running" && w.ai.status != "queued"
    }

    fun setTopic(visitId: String, topic: String, status: String) {
        val a = api ?: return
        val an = analyses[visitId] ?: return
        val newTopics = (an.topics.map { if (it.topic == topic) it.copy(status = status, userSet = true) else it } +
            if (an.topics.none { it.topic == topic }) listOf(TopicResult(topic, status, userSet = true)) else emptyList())
        val req = TopicsRequest(an.memoVersion, an.overrideVersion, newTopics.map { TopicSet(it.topic, it.status) })
        analyses[visitId] = an.copy(topics = newTopics, source = "user")
        viewModelScope.launch {
            val r = a.putTopics(visitId, req)
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    updateLocal { st -> st.withVisit(visitId) { it.copy(overrideVersion = r.value.overrideVersion) } }
                    analyses[visitId] = r.value
                    startPolling(visitId)
                }
                is ApiResult.Http -> { msg(r.userMessage()); refreshAnalysis(visitId) }
                is ApiResult.Network -> {
                    msg("상태 정정을 기기에 보관했어요. 연결되면 보내요.")
                    updateLocal { st -> st.copy(outbox = st.outbox.filterNot { it.kind == "topics" && it.visitId == visitId } +
                        OutboxItem("topics-$visitId-${UUID.randomUUID()}", "topics", visitId, "주제 상태 정정", AppJson.encodeToString(TopicsRequest.serializer(), req), System.currentTimeMillis())) }
                }
            }
        }
    }

    // ------------------------------------------------------------------ 복지 지원
    fun fieldStatus(visitId: String, targetKey: String, answer: String) = simpleAction(visitId) { it.fieldStatus(visitId, FieldStatusRequest(targetKey, answer)) }

    fun deferral(visitId: String, targetKey: String, action: String, stopDays: Int? = null) {
        if (action == "defer") updateLocal { st -> st.withVisit(visitId) { it.copy(deferredKeys = (it.deferredKeys + targetKey).distinct()) } }
        if (action == "undo") updateLocal { st -> st.withVisit(visitId) { it.copy(deferredKeys = it.deferredKeys - targetKey) } }
        simpleAction(visitId) { it.deferral(visitId, DeferralRequest(targetKey, action, stopDays)) }
    }

    fun checklistState(visitId: String, item: ChecklistItem, state: String) =
        simpleAction(visitId) { it.checklistState(visitId, item.no, ChecklistStateRequest(item.evidenceKey, state)) }

    private fun simpleAction(visitId: String, call: suspend (Api) -> ApiResult<*>) {
        val a = api ?: return
        viewModelScope.launch {
            val r = call(a)
            if (handleAuth(r)) return@launch
            if (r is ApiResult.Ok) startPolling(visitId) else msg(r.userMessage())
        }
    }

    suspend fun searchPrograms(visitId: String, q: String): ApiResult<ProgramSearchResponse> = api?.searchPrograms(q, visitId) ?: ApiResult.Network("no api")
    suspend fun searchChecklist(visitId: String, q: String): ApiResult<ChecklistSearchResponse> = api?.searchChecklist(q, visitId) ?: ApiResult.Network("no api")

    // ------------------------------------------------------------------ 문의
    fun startInquiry(visitId: String, items: List<InquiryItem>, reason: String) {
        val cur = inquiryDraft
        inquiryDraft = if (cur != null && cur.visitId == visitId) cur.copy(items = (cur.items + items).distinctBy { it.kind + it.code + it.name })
        else InquiryDraft(visitId, "inq-" + UUID.randomUUID(), items, reason)
        push(Screen.Inquiry(visitId))
    }

    /** ‘센터 문의에 담기’: 확인된 사업명과 코드만 담고 메모 원문은 담지 않습니다. */
    fun addToInquiry(visitId: String, item: InquiryItem) {
        val cur = inquiryDraft
        inquiryDraft = if (cur != null && cur.visitId == visitId) cur.copy(items = (cur.items + item).distinctBy { it.kind + it.code + it.name })
        else InquiryDraft(visitId, "inq-" + UUID.randomUUID(), listOf(item), "")
        msg("센터 문의 초안에 담았어요: ${item.name}")
    }

    fun submitInquiry(draft: InquiryDraft, consent: Boolean) {
        if (!consent) { msg("어르신의 센터 공유 허락을 먼저 받아 주세요."); return }
        if (draft.items.isEmpty()) { msg("문의할 항목이 없어요."); return }
        val req = InquiryRequest(draft.key, draft.visitId, draft.items, draft.reason.trim(), true)
        val a = api ?: return
        viewModelScope.launch {
            busy = true
            val r = a.inquiry(req)
            busy = false
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    recordCase(LocalCase(r.value.caseId, draft.key, draft.visitId, "inquiry", draft.items.joinToString { it.name }, r.value.status,
                        r.value.evidenceState, r.value.accepted, r.value.statusLabel))
                    inquiryDraft = null
                    msg(if (r.value.accepted) r.value.receiptLabel ?: "센터 접수 완료 · 기관 미제출" else r.value.statusLabel ?: "접수 상태를 확인해 주세요.")
                    back(); startPolling(draft.visitId)
                }
                is ApiResult.Network -> {
                    updateLocal { st -> st.enqueue(OutboxItem(draft.key, "inquiry", draft.visitId, "센터 문의: " + draft.items.joinToString { it.name },
                        AppJson.encodeToString(InquiryRequest.serializer(), req), System.currentTimeMillis())) }
                    inquiryDraft = null
                    msg("전송하지 못했어요(접수 안 됨). 미전송 보관함에 보관했어요.")
                    back()
                }
                else -> msg(r.userMessage())
            }
        }
    }

    private fun recordCase(c: LocalCase) = updateLocal { st -> st.copy(cases = st.cases.filterNot { it.key == c.key } + c) }

    // ------------------------------------------------------------------ 신청(설명·녹음·영상·서명)
    fun app(key: String) = local.applications[key]
    fun updateApp(key: String, f: (LocalApplication) -> LocalApplication) =
        updateLocal { st -> st.applications[key]?.let { st.copy(applications = st.applications + (key to f(it))) } ?: st }

    /** 전송 진행 표시: 현재 자료·보낸 바이트·전체 바이트 */
    data class UploadProgress(val kind: String, val label: String, val index: Int, val count: Int, val sent: Long, val total: Long)
    val uploadProgress = mutableStateMapOf<String, UploadProgress>()
    private val submitting = mutableSetOf<String>()
    fun isSubmitting(key: String) = key in submitting || uploadProgress.containsKey(key)

    fun newApplication(visitId: String, helpItem: String, program: ProgramRef?, reason: String) {
        val key = "app-" + UUID.randomUUID()
        updateLocal { st -> st.copy(applications = st.applications + (key to LocalApplication(key, visitId, helpItem, program, reason, submitKey = "sub-" + UUID.randomUUID()))) }
        push(Screen.AppExplain(key))
    }

    /** 신청 항목·사유가 바뀌면 이전 녹음·영상·서명을 무효화하고, 서버의 이전 전송은 취소한 뒤 새 전송 번호로 다시 시작 */
    fun changeAppContent(key: String, helpItem: String, reason: String) {
        val a = app(key) ?: return
        if (a.helpItem == helpItem && a.reason == reason) return
        a.caseId?.let { cid -> viewModelScope.launch { api?.caseAction(cid, "cancel") } }
        evidence.deleteAll(key)
        updateApp(key) { LocalApplication(it.key, it.visitId, helpItem, it.program, reason, contentVersion = it.contentVersion + 1,
            submitKey = "sub-" + UUID.randomUUID()) }
        msg("내용이 바뀌어 이전 녹음·영상·서명을 지웠어요. 설명부터 다시 진행해 주세요.")
    }

    fun discardApp(key: String, reason: String) {
        evidence.deleteAll(key)
        uploadProgress.remove(key)
        updateApp(key) { it.copy(state = "discarded", discardReason = reason, uploaded = emptyList()) }
    }

    /** 설명 녹음 결과 저장(길이·신호·정상 종료·파일 크기·해시) */
    fun saveExplanation(key: String, durationMs: Long, weak: Boolean, endedNormally: Boolean) {
        val f = evidence.audio(key)
        viewModelScope.launch {
            val sha = if (f.exists() && f.length() > 0) kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { Hash.sha256File(f) } else null
            updateApp(key) { it.copy(explanationMs = durationMs, explanationWeak = weak, explanationEndedNormally = endedNormally && sha != null,
                explanationBytes = if (sha != null) f.length() else 0, explanationSha = sha,
                state = if (it.state in setOf("draft", "explained")) "draft" else it.state) }
        }
    }

    fun clearExplanation(key: String) {
        evidence.audio(key).delete()
        updateApp(key) { it.copy(explanationMs = 0, explanationWeak = false, explanationEndedNormally = false, explanationBytes = 0, explanationSha = null) }
    }

    /** 화면 재진입 때도 저장된 값과 실제 파일로 다시 검증합니다. null이면 다음 단계 가능. */
    fun explanationBlock(key: String): String? {
        val a = app(key) ?: return "신청 정보가 없어요."
        val f = evidence.audio(key)
        val fileOk = f.exists() && f.length() > 0
        return ApplicationLogic.explanationBlock(a.explanationEndedNormally, a.explanationMs, a.explanationWeak, fileOk,
            fileOk && a.explanationBytes == f.length() && a.explanationSha != null)
    }

    /** 서명 확정: 서명 이미지·전자 신청 내역을 쓰고 모든 자료의 해시를 IO 스레드에서 계산해 고정 */
    fun finalizeSigned(key: String, signaturePng: ByteArray, ttsMode: String, cameraMode: String, videoWeak: Boolean, recordingEndedAt: Long, onDone: (Boolean) -> Unit) {
        viewModelScope.launch {
            val ok = try {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    AtomicFile.writeBytes(evidence.signature(key), signaturePng)
                    true
                }
            } catch (e: Exception) { false }
            if (!ok) { discardApp(key, "서명 이미지를 저장하지 못해 폐기했어요(저장공간 확인)"); onDone(false); return@launch }
            updateApp(key) { it.copy(state = "signed", recordingEndedAt = recordingEndedAt, ttsMode = ttsMode, cameraMode = cameraMode, videoWeak = videoWeak) }
            writeForm(key)
            val shas = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                listOf(evidence.video(key), evidence.signature(key), evidence.form(key)).map { if (it.exists()) Hash.sha256File(it) else null }
            }
            updateApp(key) { it.copy(videoSha = shas[0], signatureSha = shas[1], formSha = shas[2]) }
            onDone(true)
        }
    }

    private var startupCleanupDone = false

    /** 재시작·재로그인 때 자료 정리. 복구 가능: 서명 후 30분 안 + 파일·해시 정상. 그 외 진행 중 자료는 즉시 폐기. */
    fun cleanupEvidenceOnStart() {
        val now = System.currentTimeMillis()
        val firstRun = !startupCleanupDone
        startupCleanupDone = true
        local.applications.values.forEach { a ->
            val filesOk = listOf(evidence.audio(a.key), evidence.video(a.key), evidence.signature(a.key), evidence.form(a.key)).all { it.exists() && it.length() > 0 }
            when (ApplicationLogic.restartAction(a.state, a.signedAt, now, filesOk || a.demoMock)) {
                "discard" -> if (firstRun || a.state in setOf("signed", "share_consented", "submitting", "upload_failed"))
                    discardApp(a.key, if (a.state in setOf("signed", "share_consented", "submitting", "upload_failed"))
                        "유효시간(서명 후 30분)이 지났거나 자료가 손상되어 폐기했어요" else "앱이 종료되어 진행 중이던 설명·녹화 자료를 지웠어요. 처음부터 다시 진행해 주세요.")
                "keep" -> if (firstRun && a.state == "submitting")
                    updateApp(a.key) { it.copy(state = "upload_failed", lastError = "앱이 종료되어 전송이 중단됐어요. 같은 전송 번호로 이어서 보내요.", lastErrorRetryable = true) }
            }
        }
        val active = local.applications.values.filter { it.state !in setOf("discarded", "submitted", "closed") }.map { it.key }.toSet()
        evidence.sweep(active)
        // 30일 넘은 끝난 신청 기록은 목록에서 정리(자료 파일은 이미 없음)
        updateLocal { st -> st.copy(applications = st.applications.filterValues { it.state !in setOf("discarded", "submitted") || (it.signedAt ?: now) > now - 30L * 86_400_000 }) }
    }

    /** 실행 중 주기 점검: 유효시간이 지난 기기 사본 폐기 */
    private fun expireEvidenceTick() {
        val now = System.currentTimeMillis()
        local.applications.values.filter { it.state in setOf("signed", "share_consented", "upload_failed") && !ConsentRules.isEvidenceValid(it.signedAt, now) }
            .forEach { if (!isSubmitting(it.key)) discardApp(it.key, "유효시간(서명 후 30분)이 지나 기기 사본을 폐기했어요") }
    }

    /** 끊긴 전송 자동 재개(유효시간 안, 화면 이동 없음) */
    private fun resumePendingUploads() {
        local.applications.values.filter { it.state == "upload_failed" && it.lastErrorRetryable && ConsentRules.isEvidenceValid(it.signedAt, System.currentTimeMillis()) }
            .forEach { submitApplication(it.key, navigate = false) }
    }

    fun writeForm(key: String): File {
        val a = app(key)!!
        val v = visitDetails[a.visitId]
        val form = buildJsonObject {
            put("type", "센터에 신청 도움 요청 · 기관 미제출")
            put("applicant_client_no", v?.client?.clientNo ?: "")
            put("applicant_name", v?.client?.name ?: "")
            v?.client?.age?.let { put("applicant_age", it) } ?: put("applicant_age", kotlinx.serialization.json.JsonNull)
            put("visit_date", v?.date ?: today?.todayKst ?: "")
            put("help_item", a.helpItem)
            put("program_code", a.program?.code ?: "")
            put("program_name", a.program?.name ?: "")
            put("reason", a.reason)
            put("content_version", a.contentVersion)
            put("signed_at", nowIso(a.signedAt ?: System.currentTimeMillis()))
        }
        val f = evidence.form(key)
        AtomicFile.write(f, form.toString())
        return f
    }

    fun contentHash(a: LocalApplication) = ApplicationLogic.contentHash(a.helpItem, a.program?.code, a.program?.name, a.reason, a.contentVersion)

    private val partLabel = mapOf("explanation_audio" to "설명 녹음", "consent_video" to "동의·서명 영상", "form" to "전자 신청 내역", "signature" to "신청서 서명")

    /**
     * 신청 자료 전송. 서버가 accepted=true(모든 자료 인수)를 돌려준 경우에만 접수 완료로 표시하고 기기 사본을 지웁니다.
     * 전송 실패·끊김에는 사본을 보관하고 같은 전송 번호로 빠진 자료만 다시 보냅니다.
     */
    fun submitApplication(key: String, navigate: Boolean = true) {
        if (key in submitting) return // 중복 터치 방지
        val a0 = app(key) ?: return
        val now = System.currentTimeMillis()
        ConsentRules.canSubmit(a0.intent, a0.shareConsentAt, a0.videoWeak || a0.explanationWeak, a0.demoMock, a0.signedAt, now)?.let { reason ->
            if (!ConsentRules.isEvidenceValid(a0.signedAt, now)) discardApp(key, reason)
            if (navigate) msg(reason); return
        }
        val violations = ConsentRules.orderViolations(ConsentRules.Times(a0.recordElderAt, a0.recordCaregiverAt, a0.videoElderAt, a0.videoCaregiverAt,
            a0.recordingStartedAt, a0.intentAt, a0.signedAt, a0.recordingEndedAt, a0.shareConsentAt))
        if (violations.isNotEmpty()) { msg("동의 순서가 맞지 않아 보낼 수 없어요: " + violations.first()); return }
        val apiC = api ?: return
        submitting += key
        updateApp(key) { it.copy(state = "submitting", lastError = null) }
        val files = linkedMapOf(
            "explanation_audio" to (evidence.audio(key) to "audio/mp4"),
            "consent_video" to (evidence.video(key) to "video/mp4"),
            "form" to (evidence.form(key) to "application/json"),
            "signature" to (evidence.signature(key) to "image/png"),
        )
        fun fail(message: String, retryable: Boolean) {
            updateApp(key) { it.copy(state = "upload_failed", lastError = message, lastErrorRetryable = retryable) }
            if (navigate) msg(message)
        }
        viewModelScope.launch {
            try {
                // 0) 기기 자료가 서명 때 고정한 것과 같은지(다른 신청 자료와 섞이지 않게)
                val a = app(key)!!
                val shaNow = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    files.mapValues { (_, v) -> if (v.first.exists()) Hash.sha256File(v.first) else null }
                }
                val expected = mapOf("explanation_audio" to a.explanationSha, "consent_video" to a.videoSha, "form" to a.formSha, "signature" to a.signatureSha)
                if (shaNow.values.any { it == null } || expected.any { (k, v) -> v != null && v != shaNow[k] }) {
                    discardApp(key, "기기 자료가 서명 당시와 달라 보낼 수 없어 폐기했어요. 설명부터 다시 진행해 주세요.")
                    if (navigate) replace(Screen.AppResult(key)); return@launch
                }
                // 1) 응답이 끊겼던 경우를 대비해 같은 전송 번호의 접수 여부를 먼저 조회
                var view: CaseResponse? = null
                when (val bk = apiC.byKey(a.sendKey)) {
                    is ApiResult.Ok -> view = bk.value
                    is ApiResult.Http -> if (handleAuth(bk)) { fail("로그인이 만료되어 전송을 멈췄어요. 다시 로그인하면 이어서 보내요.", true); return@launch }
                        else if (bk.code != 404) { fail(bk.userMessage(), bk.isRetryable()); return@launch }
                    is ApiResult.Network -> { fail(bk.userMessage(), true); return@launch }
                }
                if (view != null && view.status != "receiving") { finishWith(key, view, navigate); return@launch }
                // 2) 접수 시작(처음 한 번)
                if (view == null) {
                    val req = ApplicationRequest(
                        a.sendKey, a.visitId, a.helpItem, a.program, a.reason, a.contentVersion, contentHash(a),
                        Consents(nowIso(a.recordElderAt!!), nowIso(a.recordCaregiverAt!!), nowIso(a.videoElderAt!!), nowIso(a.videoCaregiverAt!!),
                            a.intent, nowIso(a.intentAt!!), nowIso(a.signedAt!!), nowIso(a.shareConsentAt!!),
                            listOf("explanation_audio", "consent_video", "form", "signature")),
                        RecordingInfo(nowIso(a.recordingStartedAt!!), nowIso(a.recordingEndedAt!!), a.videoWeak || a.explanationWeak, a.ttsMode, a.cameraMode, a.demoMock),
                        files.map { (k, v) -> PartInfo(k, shaNow[k]!!, v.first.length(), v.second) },
                    )
                    when (val r = apiC.application(req)) {
                        is ApiResult.Ok -> view = r.value
                        is ApiResult.Network -> { fail("접수를 시작하지 못했어요(접수 안 됨). " + r.userMessage(), true); return@launch }
                        is ApiResult.Http -> {
                            if (handleAuth(r)) { fail("로그인이 만료되어 전송을 멈췄어요. 다시 로그인하면 이어서 보내요.", true); return@launch }
                            if (r.error.error in ApplicationLogic.FATAL_ERRORS) {
                                discardApp(key, r.userMessage())
                                if (navigate) { msg(r.userMessage()); replace(Screen.AppResult(key)) }
                            } else fail(r.userMessage(), r.isRetryable())
                            return@launch
                        }
                    }
                }
                updateApp(key) { it.copy(caseId = view!!.caseId) }
                if (view!!.status != "receiving") { finishWith(key, view!!, navigate); return@launch }
                // 3) 빠진 자료만 순서대로(이미 도착한 자료는 다시 보내지 않음)
                val todo = files.keys.filter { it in view!!.missing || view!!.missing.isEmpty() && it !in view!!.received }
                todo.forEachIndexed { i, kind ->
                    val (f, mime) = files.getValue(kind)
                    val total = f.length()
                    var lastPct = -1
                    uploadProgress[key] = UploadProgress(kind, partLabel[kind] ?: kind, i + 1, todo.size, 0, total)
                    val r = apiC.uploadPart(view!!.caseId, kind, f, mime) { sent ->
                        val pct = if (total > 0) (sent * 100 / total).toInt() else 100
                        if (pct != lastPct) { lastPct = pct; uploadProgress[key] = UploadProgress(kind, partLabel[kind] ?: kind, i + 1, todo.size, sent, total) }
                    }
                    when (r) {
                        is ApiResult.Ok -> { view = r.value; updateApp(key) { it.copy(uploaded = (it.uploaded + kind).distinct()) } }
                        is ApiResult.Network -> { fail("${partLabel[kind]} 전송 중 끊겼어요(접수 안 됨). 기기 사본은 그대로 있고, 다시 보내면 빠진 자료만 보내요.", true); return@launch }
                        is ApiResult.Http -> {
                            if (handleAuth(r)) { fail("로그인이 만료되어 전송을 멈췄어요. 다시 로그인하면 이어서 보내요.", true); return@launch }
                            r.error.case?.let { finishWith(key, it, navigate); return@launch }
                            if (r.error.error in ApplicationLogic.FATAL_ERRORS) {
                                discardApp(key, r.userMessage()); updateApp(key) { it.copy(statusLabel = "접수 안 됨", nextAction = r.userMessage()) }
                                if (navigate) { msg(r.userMessage()); replace(Screen.AppResult(key)) }
                            } else fail(r.userMessage(), r.isRetryable())
                            return@launch
                        }
                    }
                    if (view!!.status != "receiving") { finishWith(key, view!!, navigate); return@launch }
                }
                if (view!!.status == "receiving") apiC.byKey(a.sendKey).okValue?.let { view = it }
                if (view!!.status == "receiving") fail("서버가 아직 모든 자료를 확인하지 못했어요(접수 안 됨). 다시 보내 주세요.", true)
                else finishWith(key, view!!, navigate)
            } finally {
                submitting -= key
                uploadProgress.remove(key)
            }
        }
    }

    /** 서버 상태 계약에 따라 결과를 반영. accepted=false면 절대 접수 완료로 표시하지 않음. */
    private fun finishWith(key: String, v: CaseResponse, navigate: Boolean) {
        val a = app(key) ?: return
        val label = v.statusLabel ?: v.status
        recordCase(LocalCase(v.caseId, a.sendKey, a.visitId, "application", a.program?.name ?: a.helpItem, v.status, v.evidenceState, v.accepted, label))
        when (ApplicationLogic.copyActionFor(v.status, v.accepted, v.evidenceState)) {
            "done" -> {
                evidence.deleteAll(key) // 서버 인수 확인 후에만 기기 사본 삭제
                updateApp(key) { it.copy(state = "submitted", receiptLabel = v.receiptLabel, serverStatus = v.status, statusLabel = label, nextAction = v.nextAction, lastError = null) }
                if (navigate) replace(Screen.AppResult(key)) else msg("${a.program?.name ?: a.helpItem}: $label")
            }
            "keep" -> updateApp(key) { it.copy(state = "upload_failed", serverStatus = v.status, statusLabel = label, nextAction = v.nextAction,
                lastError = v.nextAction ?: "남은 자료를 다시 보내 주세요.", lastErrorRetryable = v.retryable) }
            else -> {
                evidence.deleteAll(key) // 취소·만료·소실·반려·철회: 정책상 즉시 폐기
                updateApp(key) { it.copy(state = "discarded", discardReason = listOfNotNull(label, v.evidenceNote?.takeIf { n -> n.isNotBlank() }).joinToString(" · "),
                    serverStatus = v.status, statusLabel = label, nextAction = v.nextAction, uploaded = emptyList()) }
                if (navigate) replace(Screen.AppResult(key)) else msg("${a.program?.name ?: a.helpItem}: $label")
            }
        }
    }

    fun submitRecheck(visitId: String, helpItem: String, program: ProgramRef?, reason: String, consent: Boolean, fromKey: String?) {
        if (!consent) { msg("‘첨부 없이 센터에 재확인 요청’에 대한 어르신의 별도 허락이 필요해요."); return }
        val key = "rck-" + UUID.randomUUID()
        val req = RecheckRequest(key, visitId, helpItem, program, reason, true)
        val a = api ?: return
        viewModelScope.launch {
            val r = a.recheck(req)
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> { recordCase(LocalCase(r.value.caseId, key, visitId, "recheck", "재확인 요청: " + (program?.name ?: helpItem), r.value.status,
                    r.value.evidenceState, r.value.accepted, r.value.statusLabel)); msg(if (r.value.accepted) "첨부 없는 재확인 요청: 센터 접수 완료 · 기관 미제출" else r.value.statusLabel ?: "접수 상태를 확인해 주세요."); back() }
                is ApiResult.Network -> { updateLocal { st -> st.enqueue(OutboxItem(key, "recheck", visitId, "재확인 요청: $helpItem", AppJson.encodeToString(RecheckRequest.serializer(), req), System.currentTimeMillis())) }; msg("전송하지 못했어요(접수 안 됨). 미전송 보관함에 보관했어요."); back() }
                else -> msg(r.userMessage())
            }
        }
        fromKey?.let { /* 원래 신청과 구별된 새 요청. 원래 신청 상태는 바꾸지 않음 */ }
    }

    val visitCases = mutableStateMapOf<String, List<VisitCase>>()
    fun loadVisitCases(visitId: String) {
        val a = api ?: return
        viewModelScope.launch { a.visitCases(visitId).okValue?.let { visitCases[visitId] = it.items } }
    }

    /** 폐기한 신청의 서버 전송(receiving)을 취소 — 실패해도 서버가 유효시간 뒤 스스로 취소함 */
    fun cancelServerCase(caseId: String) { viewModelScope.launch { api?.caseAction(caseId, "cancel") } }

    fun caseAction(c: LocalCase, action: String) {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.caseAction(c.caseId, action)
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    recordCase(c.copy(status = r.value.status, evidenceState = r.value.evidenceState, accepted = r.value.accepted, statusLabel = r.value.statusLabel))
                    local.applications.values.filter { it.caseId == c.caseId || it.sendKey == c.key }.forEach { discardApp(it.key, "본인 요청으로 자료를 지웠어요") }
                    loadVisitCases(c.visitId)
                    msg(when (action) { "delete_evidence" -> "녹음·영상·서명본과 전자 신청 내역을 지웠어요. 일반 상담은 유지돼요."; "cancel" -> "상담 요청을 취소했어요."; else -> "신청 진행 중단을 요청했어요." })
                }
                else -> msg(r.userMessage())
            }
        }
    }

    // ------------------------------------------------------------------ 준비 서류 · 보호자 안내
    val guides = mutableStateMapOf<String, Guide>()          // "$visitId|$target"
    val guardianNotices = mutableStateMapOf<String, GuardianNotice>()
    val guideErrors = mutableStateMapOf<String, String>()

    fun openGuide(visitId: String, target: String, title: String) { push(Screen.Docs(visitId, target, title)); loadGuide(visitId, target) }
    fun openGuardian(visitId: String, target: String, title: String) { push(Screen.Guardian(visitId, target, title)); loadGuardian(visitId, target) }

    fun loadGuide(visitId: String, target: String) {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.guide(visitId, target)
            if (handleAuth(r)) return@launch
            r.okValue?.let { guides["$visitId|$target"] = it; guideErrors.remove("$visitId|$target") } ?: run { guideErrors["$visitId|$target"] = r.userMessage() }
        }
    }

    fun setDocState(visitId: String, target: String, docId: String, state: String) {
        val a = api ?: return
        val k = "$visitId|$target"
        guides[k]?.let { g -> guides[k] = g.copy(documents = g.documents.map { if (it.id == docId) it.copy(state = state) else it }) }
        viewModelScope.launch {
            val r = a.setDocState(visitId, DocStateRequest(guides[k]?.targetKey ?: target, docId, state))
            if (handleAuth(r)) return@launch
            r.okValue?.let { guides[k] = it } ?: run { msg(r.userMessage()); loadGuide(visitId, target) }
        }
    }

    fun loadGuardian(visitId: String, target: String) {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.guardian(visitId, target)
            if (handleAuth(r)) return@launch
            r.okValue?.let { guardianNotices["$visitId|$target"] = it; guideErrors.remove("g|$visitId|$target") } ?: run { guideErrors["g|$visitId|$target"] = r.userMessage() }
        }
    }

    fun guardianAction(visitId: String, target: String, req: GuardianRequest, done: String? = null) {
        val a = api ?: return
        viewModelScope.launch {
            val r = a.guardianUpdate(visitId, req)
            if (handleAuth(r)) return@launch
            r.okValue?.let { guardianNotices["$visitId|$target"] = it; done?.let(::msg) } ?: msg(r.userMessage())
        }
    }

    // ------------------------------------------------------------------ 종료·돌봄 기록
    fun beginEnd(visitId: String) {
        val lv = local.visit(visitId)
        tagWait = TagWait.End(visitId)
        if (lv?.startMethod == "demo") msg("시작 때 ‘시연 태그’를 썼어요. 종료도 시연 태그로 해 주세요.")
    }

    fun endVisit(visitId: String, method: String, uid: String) {
        val a = api ?: return
        val lv = local.visit(visitId)
        if (lv?.startMethod != null && lv.startMethod != method) { msg(errorMessageKo("method_mismatch", "", 409)); return }
        if (busy || tagInFlight) return
        viewModelScope.launch {
            busy = true; tagInFlight = true; nfcResult = null
            val r = a.endVisit(visitId, method, uid)
            busy = false; tagInFlight = false
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    tagWait = null
                    visitDetails[visitId] = r.value.visit
                    updateLocal { st -> st.withVisit(visitId) { it.copy(endedAtMs = parseIsoMs(r.value.visit.endedAt) ?: System.currentTimeMillis(),
                        startedAtMs = parseIsoMs(r.value.visit.startedAt) ?: it.startedAtMs) } }
                    hapticTick++
                    nfcResult = true to "방문을 종료했어요. 돌봄 기록을 작성해 주세요."
                    push(Screen.EndFlow(visitId))
                }
                is ApiResult.Http -> {
                    if (r.error.error == "missing_required") {
                        missingRequired[visitId] = r.error.missing
                        tagWait = null
                        msg("아직 답하지 않은 ‘꼭 확인할 일’이 ${r.error.missing.size}개 있어요. ‘확인 못함’도 답이 돼요.")
                        if (current !is Screen.Visit) push(Screen.Visit(visitId, 0)) else replace(Screen.Visit(visitId, 0))
                    } else tagFail(r)
                }
                else -> tagFail(r)
            }
        }
    }

    fun submitCareRecord(visitId: String, minutes: Minutes, statuses: CareStatuses, note: String, cgSig: ByteArray, rcSig: ByteArray?, demoAuto: Boolean) {
        val lv = local.visit(visitId) ?: return
        val key = lv.careRecord?.idempotencyKey ?: ("care-$visitId-" + UUID.randomUUID())
        val rec = LocalCareRecord(key, minutes, statuses, note.take(180), Hash.sha256(cgSig), rcSig?.let { Hash.sha256(it) }, rcSig == null, demoAuto, System.currentTimeMillis())
        updateLocal { st -> st.withVisit(visitId) { it.copy(careRecord = rec) } }
        sendCareRecord(visitId)
    }

    private fun careReq(rec: LocalCareRecord) = CareRecordRequest(rec.idempotencyKey, rec.minutes, rec.statuses, rec.specialNote,
        rec.caregiverSigSha, rec.recipientSigSha, rec.recipientSkipped, rec.demoAuto)

    fun sendCareRecord(visitId: String) {
        val a = api ?: return
        val rec = local.visit(visitId)?.careRecord ?: return
        viewModelScope.launch {
            busy = true
            val r = a.careRecord(visitId, careReq(rec))
            busy = false
            if (handleAuth(r)) return@launch
            when (r) {
                is ApiResult.Ok -> {
                    updateLocal { st -> st.withVisit(visitId) { it.copy(careRecord = rec.copy(sent = true)) }.copy(outbox = OutboxLogic.remove(st.outbox, rec.idempotencyKey)) }
                    msg(if (r.value.duplicate) "이미 반영된 기록이에요(한 번만 반영)." else "돌봄 기록을 보냈어요.")
                    resetTo(Screen.Today); refreshToday()
                }
                is ApiResult.Network -> {
                    updateLocal { st -> st.enqueue(OutboxItem(rec.idempotencyKey, "care_record", visitId, "돌봄 기록 (${local.visit(visitId)?.clientName})", "", System.currentTimeMillis())) }
                    msg("서명한 기록을 기기에 보관했어요(전송 대기). 다음 방문은 계속할 수 있어요.")
                    resetTo(Screen.Today); refreshToday()
                }
                is ApiResult.Http -> msg(r.userMessage() + (r.error.diff?.let { " (차이 ${it}분)" } ?: ""))
            }
        }
    }

    // ------------------------------------------------------------------ 미전송 보관함
    fun flushOutbox(silent: Boolean = false) {
        val a = api ?: return
        viewModelScope.launch {
            var sent = 0
            for (item in local.outbox.toList()) {
                val r: ApiResult<*> = when (item.kind) {
                    "memo" -> {
                        val lv = local.visit(item.visitId)
                        val mv = lv?.memoVersions?.lastOrNull()
                        if (lv == null || mv == null) ApiResult.Ok(Unit) else a.postMemo(item.visitId, MemoRequest(lv.lastServerMemoVersion, mv.text, mv.followups, nowIso(mv.savedAt))).also { res ->
                            res.okValue?.let { ok -> updateLocal { st -> st.withVisit(item.visitId) { v -> v.copy(lastServerMemoVersion = ok.memoVersion,
                                memoVersions = v.memoVersions.map { if (it.localVersion == mv.localVersion) it.copy(synced = true, serverVersion = ok.memoVersion) else it }) } }
                                memoPhase[item.visitId] = "synced"; startPolling(item.visitId) }
                        }
                    }
                    "answer" -> {
                        val (json, rq) = item.payload.split("\u0000")
                        a.putAnswer(item.visitId, rq, AppJson.decodeFromString(AnswerRequest.serializer(), json))
                    }
                    "topics" -> a.putTopics(item.visitId, AppJson.decodeFromString(TopicsRequest.serializer(), item.payload))
                    "inquiry" -> {
                        val bk = a.byKey(item.id)
                        if (bk is ApiResult.Ok) bk else a.inquiry(AppJson.decodeFromString(InquiryRequest.serializer(), item.payload)).also { res ->
                            res.okValue?.let { recordCase(LocalCase(it.caseId, item.id, item.visitId, "inquiry", item.label, it.status, it.evidenceState, it.accepted, it.statusLabel)) }
                        }
                    }
                    "recheck" -> {
                        val bk = a.byKey(item.id)
                        if (bk is ApiResult.Ok) bk else a.recheck(AppJson.decodeFromString(RecheckRequest.serializer(), item.payload)).also { res ->
                            res.okValue?.let { recordCase(LocalCase(it.caseId, item.id, item.visitId, "recheck", item.label, it.status, it.evidenceState, it.accepted, it.statusLabel)) }
                        }
                    }
                    "care_record" -> {
                        val rec = local.visit(item.visitId)?.careRecord
                        if (rec == null) ApiResult.Ok(Unit) else a.careRecord(item.visitId, careReq(rec)).also { res ->
                            if (res is ApiResult.Ok) updateLocal { st -> st.withVisit(item.visitId) { it.copy(careRecord = rec.copy(sent = true)) } }
                        }
                    }
                    else -> ApiResult.Ok(Unit)
                }
                if (handleAuth(r)) return@launch
                when (r) {
                    is ApiResult.Ok -> { updateLocal { st -> st.copy(outbox = OutboxLogic.remove(st.outbox, item.id)) }; sent++ }
                    is ApiResult.Network -> { updateLocal { st -> st.copy(outbox = OutboxLogic.markAttempt(st.outbox, item.id, "연결 안 됨", false)) }; break }
                    is ApiResult.Http -> updateLocal { st -> st.copy(outbox = OutboxLogic.markAttempt(st.outbox, item.id, r.userMessage(), true)) }
                }
            }
            if (!silent) msg(if (sent > 0) "${sent}건을 보냈어요." else if (local.outbox.isEmpty()) "보낼 건이 없어요." else "아직 보내지 못한 건이 있어요.")
            refreshToday()
        }
    }

    fun dropOutbox(id: String) = updateLocal { st -> st.copy(outbox = OutboxLogic.remove(st.outbox, id)) }
}
