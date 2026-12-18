package kr.kkudeok.app.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** 서버 응답은 필드가 늘어날 수 있으므로 모르는 키는 무시합니다. */
val AppJson = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
    explicitNulls = false
    encodeDefaults = true
    isLenient = true
}

// ---------- 인증 / 메타 ----------
@Serializable
data class LoginRequest(val username: String, val password: String)

@Serializable
data class LoginResponse(
    val token: String = "",
    val role: String = "",
    @SerialName("display_name") val displayName: String = "",
    @SerialName("center_id") val centerId: String? = null,
    @SerialName("expires_at") val expiresAt: String? = null,
)

@Serializable
data class AiMeta(
    @SerialName("memo_model") val memoModel: String? = null,
    @SerialName("recommend_model") val recommendModel: String? = null,
    @SerialName("key_configured") val keyConfigured: Boolean = false,
)

@Serializable
data class PublicDataMeta(@SerialName("key_configured") val keyConfigured: Boolean = false)

@Serializable
data class Meta(
    @SerialName("demo_mode") val demoMode: Boolean = false,
    @SerialName("now_kst") val nowKst: String? = null,
    @SerialName("today_kst") val todayKst: String? = null,
    @SerialName("server_mode") val serverMode: String? = null,
    val ai: AiMeta = AiMeta(),
    @SerialName("public_data") val publicData: PublicDataMeta = PublicDataMeta(),
)

// ---------- 오늘 방문 ----------
@Serializable
data class ClientInfo(
    val id: String = "",
    @SerialName("client_no") val clientNo: String = "",
    val name: String = "",
    val age: Int? = null,
    val grade: String? = null,
    val sido: String? = null,
    val sigungu: String? = null,
)

@Serializable
data class VisitSummary(
    @SerialName("visit_id") val visitId: String,
    val client: ClientInfo = ClientInfo(),
    @SerialName("sched_start") val schedStart: String = "",
    @SerialName("sched_end") val schedEnd: String = "",
    val status: String = "scheduled",
    @SerialName("support_count") val supportCount: Int = 0,
    @SerialName("has_center_reply") val hasCenterReply: Boolean = false,
    @SerialName("required_count") val requiredCount: Int = 0,
    val alerts: List<ClientAlert> = emptyList(),
)

/** 대상자별 중요 알림(갱신 D-day·서류·보호자 재안내·센터 재확인). 서버 계산, AI 호출 없음. */
@Serializable
data class ClientAlert(val kind: String = "", val level: String = "info", val label: String = "")

@Serializable
data class TodayResponse(
    @SerialName("today_kst") val todayKst: String = "",
    @SerialName("now_kst") val nowKst: String = "",
    @SerialName("demo_mode") val demoMode: Boolean = false,
    val visits: List<VisitSummary> = emptyList(),
)

// ---------- 인계 ----------
@Serializable
data class PrevNote(val text: String = "", @SerialName("from_visit_date") val fromVisitDate: String? = null)

@Serializable
data class UnresolvedTopic(
    val topic: String = "",
    val status: String = "",
    val evidence: String? = null,
    val since: String? = null,
)

@Serializable
data class DeferredItem(@SerialName("target_key") val targetKey: String = "", val label: String = "")

@Serializable
data class CenterReply(
    @SerialName("reply_id") val replyId: String = "",
    val version: Int = 0,
    val text: String = "",
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class RequiredQuestion(
    @SerialName("rq_id") val rqId: String,
    @SerialName("rq_version") val rqVersion: Int = 1,
    val qtype: String = "",
    val text: String = "",
    val options: List<String> = emptyList(),
)

@Serializable
data class Handover(
    @SerialName("previous_notes") val previousNotes: List<PrevNote> = emptyList(),
    val unresolved: List<UnresolvedTopic> = emptyList(),
    val deferred: List<DeferredItem> = emptyList(),
    @SerialName("center_replies") val centerReplies: List<CenterReply> = emptyList(),
    @SerialName("required_questions") val requiredQuestions: List<RequiredQuestion> = emptyList(),
)

@Serializable
data class AnswerInfo(
    @SerialName("rq_id") val rqId: String,
    val answer: String? = null,
    @SerialName("share_consent") val shareConsent: Boolean = false,
    val stale: Boolean = false,
    @SerialName("rq_version") val rqVersion: Int = 1,
)

@Serializable
data class MemoInfo(val version: Int = 0, val text: String = "")

@Serializable
data class VisitDetail(
    @SerialName("visit_id") val visitId: String = "",
    val status: String = "",
    val date: String? = null,
    val client: ClientInfo = ClientInfo(),
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("ended_at") val endedAt: String? = null,
    @SerialName("start_method") val startMethod: String? = null,
    val handover: Handover = Handover(),
    val answers: List<AnswerInfo> = emptyList(),
    val memo: MemoInfo? = null,
    @SerialName("care_record_submitted") val careRecordSubmitted: Boolean = false,
)

@Serializable
data class StartRequest(val method: String, @SerialName("tag_uid") val tagUid: String)

@Serializable
data class StartResponse(val visit: VisitDetail = VisitDetail(), val handover: Handover = Handover())

@Serializable
data class EndResponse(val visit: VisitDetail = VisitDetail())

@Serializable
data class TagRegisterRequest(val uid: String, @SerialName("client_id") val clientId: String)

@Serializable
data class AnswerRequest(
    @SerialName("rq_version") val rqVersion: Int,
    val answer: String,
    @SerialName("share_consent") val shareConsent: Boolean,
)

// ---------- 메모 / 분석 ----------
@Serializable
data class FollowupAnswer(val question: String, val answer: String)

@Serializable
data class MemoRequest(
    @SerialName("base_version") val baseVersion: Int,
    val text: String,
    @SerialName("followup_answers") val followupAnswers: List<FollowupAnswer> = emptyList(),
    @SerialName("client_saved_at") val clientSavedAt: String,
)

@Serializable
data class JobState(
    val status: String = "",
    @SerialName("job_id") val jobId: String? = null,
)

@Serializable
data class MemoResponse(
    @SerialName("memo_version") val memoVersion: Int = 0,
    val analysis: JobState = JobState(),
    val recommend: JobState = JobState(),
)

@Serializable
data class TopicResult(
    val topic: String = "",
    val status: String = "unknown",
    val evidence: String? = null,
    val record: Int? = null,
    val subject: String? = null,
    @SerialName("user_set") val userSet: Boolean = false,
)

@Serializable
data class Analysis(
    @SerialName("memo_version") val memoVersion: Int = 0,
    @SerialName("override_version") val overrideVersion: Int = 0,
    val status: String = "running",
    val source: String? = null,
    val message: String? = null,
    val summary: String? = null,
    val topics: List<TopicResult> = emptyList(),
    @SerialName("followup_questions") val followupQuestions: List<String> = emptyList(),
    @SerialName("next_visit_notes") val nextVisitNotes: List<String> = emptyList(),
    @SerialName("special_note_draft") val specialNoteDraft: String? = null,
    @SerialName("external_scope_notice") val externalScopeNotice: String? = null,
)

@Serializable
data class TopicSet(val topic: String, val status: String)

@Serializable
data class TopicsRequest(
    @SerialName("memo_version") val memoVersion: Int,
    @SerialName("override_version") val overrideVersion: Int,
    val topics: List<TopicSet>,
)

// ---------- 복지 ----------
@Serializable
data class LedgerBrief(val status: String? = null, val label: String? = null)

@Serializable
data class Blocked(val code: String = "", val message: String = "")

@Serializable
data class ProgramRef(val source: String? = null, val code: String? = null, val name: String = "")

@Serializable
data class RenewInfo(val expiry: String? = null, @SerialName("d_day") val dDay: Int? = null)

@Serializable
data class TodayNeed(
    @SerialName("need_key") val needKey: String = "",
    @SerialName("help_item") val helpItem: String? = null,
    val label: String = "",
    val reason: String? = null,
    val evidence: String? = null,
    val ledger: LedgerBrief? = null,
    @SerialName("field_answer") val fieldAnswer: String? = null,
    val blocked: Blocked? = null,
    val deferred: Boolean = false,
    @SerialName("linked_programs") val linkedPrograms: List<ProgramRef> = emptyList(),
    val renew: RenewInfo? = null,
    @SerialName("field_options") val fieldOptions: List<String> = emptyList(),
    @SerialName("carried_from_deferral") val carriedFromDeferral: Boolean = false,
)

@Serializable
data class StatusCheck(val key: String = "", val label: String = "", val message: String = "")

@Serializable
data class DataBasis(
    @SerialName("fetched_at") val fetchedAt: String? = null,
    val source: String? = null,
    val mode: String? = null,
    val live: Boolean? = null,
)

@Serializable
data class ConditionResult(
    val kind: String = "",
    val text: String = "",
    val verdict: String = "unknown",
    val basis: String? = null,
)

@Serializable
data class MealDays(
    val existing: List<String> = emptyList(),
    val needed: List<String> = emptyList(),
    val candidate: List<String> = emptyList(),
    val overlap: List<String> = emptyList(),
    val fillable: List<String> = emptyList(),
)

@Serializable
data class ProgramResult(
    val source: String? = null,
    val code: String = "",
    val name: String = "",
    @SerialName("fetched_at") val fetchedAt: String? = null,
    val record: Int? = null,
    @SerialName("visit_date") val visitDate: String? = null,
    val evidence: String? = null,
    val reason: String? = null,
    val difference: String? = null,
    @SerialName("missing_facts") val missingFacts: List<String> = emptyList(),
    val questions: List<String> = emptyList(),
    val target: String? = null,
    @SerialName("apply_method") val applyMethod: String? = null,
    val link: String? = null,
    val conditions: List<ConditionResult> = emptyList(),
    @SerialName("meal_days") val mealDays: MealDays? = null,
    @SerialName("exclusion_reason") val exclusionReason: String? = null,
    @SerialName("target_key") val targetKey: String? = null,
    val deferred: Boolean = false,
    @SerialName("field_answer") val fieldAnswer: String? = null,
)

@Serializable
data class SeoulMealNotice(val url: String = "", val title: String = "", val note: String? = null)

@Serializable
data class AiSection(
    val status: String = "running",
    val message: String? = null,
    @SerialName("job_id") val jobId: String? = null,
    @SerialName("memo_version") val memoVersion: Int? = null,
    @SerialName("data_basis") val dataBasis: JsonObject? = null,
    val counts: JsonObject? = null,
    val candidates: List<ProgramResult> = emptyList(),
    @SerialName("extra_check") val extraCheck: List<ProgramResult> = emptyList(),
    val mismatch: List<ProgramResult> = emptyList(),
    @SerialName("statement_check") val statementCheck: List<ProgramResult> = emptyList(),
    @SerialName("detail_unverified") val detailUnverified: List<ProgramResult> = emptyList(),
    @SerialName("requested_lookup") val requestedLookup: List<ProgramResult> = emptyList(),
    @SerialName("seoul_meal_notice") val seoulMealNotice: SeoulMealNotice? = null,
)

@Serializable
data class ChecklistEvidence(
    @SerialName("visit_date") val visitDate: String? = null,
    val quote: String? = null,
    val ledger: String? = null,
    val record: Int? = null,
)

@Serializable
data class OfficialSource(val url: String = "", @SerialName("checked_at") val checkedAt: String? = null)

@Serializable
data class ChecklistItem(
    val no: Int = 0,
    val title: String = "",
    val change: String? = null,
    @SerialName("evidence_key") val evidenceKey: String? = null,
    val evidence: List<ChecklistEvidence> = emptyList(),
    val reason: String? = null,
    val question: String? = null,
    val method: String? = null,
    val agency: String? = null,
    @SerialName("official_source") val officialSource: OfficialSource? = null,
    val state: String? = null,
)

@Serializable
data class ChecklistGroups(
    val first: List<ChecklistItem> = emptyList(),
    val also: List<ChecklistItem> = emptyList(),
    val done: List<ChecklistItem> = emptyList(),
)

@Serializable
data class Welfare(
    @SerialName("reason_line") val reasonLine: String? = null,
    @SerialName("memo_version") val memoVersion: Int? = null,
    @SerialName("today_needs") val todayNeeds: List<TodayNeed> = emptyList(),
    @SerialName("status_checks") val statusChecks: List<StatusCheck> = emptyList(),
    val ai: AiSection = AiSection(),
    val checklist: ChecklistGroups = ChecklistGroups(),
)

@Serializable
data class FieldStatusRequest(@SerialName("target_key") val targetKey: String, val answer: String)

@Serializable
data class DeferralRequest(
    @SerialName("target_key") val targetKey: String,
    val action: String,
    @SerialName("stop_days") val stopDays: Int? = null,
)

@Serializable
data class ChecklistStateRequest(@SerialName("evidence_key") val evidenceKey: String?, val state: String)

@Serializable
data class ProgramSearchItem(
    val source: String? = null,
    val code: String = "",
    val name: String = "",
    val summary: String? = null,
    val link: String? = null,
)

@Serializable
data class ProgramSearchResponse(
    val items: List<ProgramSearchItem> = emptyList(),
    @SerialName("data_basis") val dataBasis: JsonObject? = null,
    val note: String? = null,
    val status: String? = null,
    val message: String? = null,
)

@Serializable
data class ChecklistSearchResponse(val items: List<ChecklistItem> = emptyList())

// ---------- 문의 / 신청 ----------
@Serializable
data class InquiryItem(
    val kind: String = "",
    val code: String? = null,
    val name: String = "",
    val source: String? = null,
)

@Serializable
data class InquiryRequest(
    @SerialName("idempotency_key") val idempotencyKey: String,
    @SerialName("visit_id") val visitId: String,
    val items: List<InquiryItem>,
    val reason: String,
    @SerialName("share_consent") val shareConsent: Boolean,
)

@Serializable
data class CaseResponse(
    @SerialName("case_id") val caseId: String = "",
    val status: String = "",
    @SerialName("receipt_label") val receiptLabel: String? = null,
    @SerialName("evidence_state") val evidenceState: String? = null,
    @SerialName("missing_parts") val missingParts: List<String> = emptyList(),
    val received: List<String> = emptyList(),
    val missing: List<String> = emptyList(),
    /** 서버가 실제로 모든 자료를 인수한 경우에만 true. 이 값 없이 접수 완료로 표시하지 않습니다. */
    val accepted: Boolean = false,
    @SerialName("status_label") val statusLabel: String? = null,
    @SerialName("next_action") val nextAction: String? = null,
    val retryable: Boolean = false,
    @SerialName("evidence_note") val evidenceNote: String? = null,
    val duplicate: Boolean = false,
)

@Serializable
data class Consents(
    @SerialName("record_elder_at") val recordElderAt: String?,
    @SerialName("record_caregiver_at") val recordCaregiverAt: String?,
    @SerialName("video_elder_at") val videoElderAt: String?,
    @SerialName("video_caregiver_at") val videoCaregiverAt: String?,
    val intent: String?,
    @SerialName("intent_at") val intentAt: String?,
    @SerialName("signed_at") val signedAt: String?,
    @SerialName("share_consent_at") val shareConsentAt: String?,
    @SerialName("share_scope") val shareScope: List<String>,
)

@Serializable
data class RecordingInfo(
    @SerialName("started_at") val startedAt: String?,
    @SerialName("ended_at") val endedAt: String?,
    @SerialName("weak_signal") val weakSignal: Boolean,
    @SerialName("tts_mode") val ttsMode: String,
    @SerialName("camera_mode") val cameraMode: String,
    @SerialName("demo_mock") val demoMock: Boolean,
)

@Serializable
data class PartInfo(val kind: String, val sha256: String, val size: Long, val mime: String)

@Serializable
data class ApplicationRequest(
    @SerialName("idempotency_key") val idempotencyKey: String,
    @SerialName("visit_id") val visitId: String,
    @SerialName("help_item") val helpItem: String,
    val program: ProgramRef?,
    val reason: String,
    @SerialName("content_version") val contentVersion: Int,
    @SerialName("content_hash") val contentHash: String,
    val consents: Consents,
    val recording: RecordingInfo,
    val parts: List<PartInfo>,
)

@Serializable
data class RecheckRequest(
    @SerialName("idempotency_key") val idempotencyKey: String,
    @SerialName("visit_id") val visitId: String,
    @SerialName("help_item") val helpItem: String,
    val program: ProgramRef?,
    val reason: String,
    @SerialName("share_consent") val shareConsent: Boolean,
)

@Serializable
data class CaseActionRequest(val action: String)

// ---------- 종료 / 돌봄 기록 ----------
@Serializable
data class EndRequest(val method: String, @SerialName("tag_uid") val tagUid: String)

@Serializable
data class Minutes(
    val physical: Int = 0,
    @SerialName("cognitive_activity") val cognitiveActivity: Int = 0,
    @SerialName("cognitive_mgmt") val cognitiveMgmt: Int = 0,
    val emotional: Int = 0,
    val household: Int = 0,
) {
    fun total() = physical + cognitiveActivity + cognitiveMgmt + emotional + household
}

@Serializable
data class CareStatuses(
    val body: String = "미확인",
    val meal: String = "미확인",
    val cognition: String = "미확인",
    val excretion: String = "미확인",
)

@Serializable
data class VisitCase(
    @SerialName("case_id") val caseId: String = "",
    val ctype: String = "",
    val status: String = "",
    @SerialName("evidence_state") val evidenceState: String? = null,
    val accepted: Boolean = false,
    @SerialName("status_label") val statusLabel: String? = null,
    @SerialName("next_action") val nextAction: String? = null,
    val items: List<InquiryItem> = emptyList(),
    @SerialName("created_at") val createdAt: String? = null,
)

@Serializable
data class VisitCasesResponse(val items: List<VisitCase> = emptyList())

@Serializable
data class CareRecordRequest(
    @SerialName("idempotency_key") val idempotencyKey: String,
    val minutes: Minutes,
    val statuses: CareStatuses,
    @SerialName("special_note") val specialNote: String,
    @SerialName("caregiver_signature_sha256") val caregiverSignatureSha256: String,
    @SerialName("recipient_signature_sha256") val recipientSignatureSha256: String?,
    @SerialName("recipient_sign_skipped") val recipientSignSkipped: Boolean,
    @SerialName("demo_auto_allocated") val demoAutoAllocated: Boolean,
)

@Serializable
data class CareRecordResponse(val ok: Boolean = false, val duplicate: Boolean = false)

@Serializable
data class ApiError(
    val error: String = "",
    val message: String = "",
    val fields: List<String> = emptyList(),
    val case: CaseResponse? = null,
    val missing: List<RequiredQuestion> = emptyList(),
    val diff: Int? = null,
    val extra: JsonElement? = null,
)


// ---------- 준비 서류 · 보호자 안내 ----------
@Serializable
data class SourceRef(val name: String = "", val url: String? = null)

@Serializable
data class GuideDoc(
    val id: String = "",
    val name: String = "",
    val who: String = "self",
    @SerialName("who_label") val whoLabel: String = "",
    val requirement: String = "check",
    @SerialName("requirement_label") val requirementLabel: String = "",
    val original: String = "확인 필요",
    val issuer: String = "",
    val basis: String = "",
    val state: String = "need",
    @SerialName("state_label") val stateLabel: String = "",
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class GuideProgress(
    val need: Int = 0, val ready: Int = 0, val na: Int = 0, val check: Int = 0, val total: Int = 0, val pending: Int = 0,
    val label: String = "",
)

@Serializable
data class DocStateOption(val state: String = "", val label: String = "")

@Serializable
data class Guide(
    @SerialName("target_key") val targetKey: String = "",
    val kind: String = "",
    val title: String = "",
    val code: String? = null,
    val eligibility: String = "확인 필요",
    val period: String = "확인 필요",
    @SerialName("period_state") val periodState: String? = null,
    val deadline: String? = null,
    @SerialName("d_day") val dDay: Int? = null,
    val agency: String = "확인 필요",
    val method: String = "확인 필요",
    val contact: String = "확인 필요",
    val sources: List<SourceRef> = emptyList(),
    @SerialName("info_date") val infoDate: String? = null,
    @SerialName("info_note") val infoNote: String? = null,
    val verified: Boolean = false,
    val documents: List<GuideDoc> = emptyList(),
    @SerialName("before_visit") val beforeVisit: List<String> = emptyList(),
    val unknowns: List<String> = emptyList(),
    @SerialName("how_to_check") val howToCheck: List<String> = emptyList(),
    val progress: GuideProgress = GuideProgress(),
    @SerialName("doc_states") val docStates: List<DocStateOption> = emptyList(),
    @SerialName("privacy_note") val privacyNote: String? = null,
)

@Serializable
data class DocStateRequest(@SerialName("target_key") val targetKey: String, @SerialName("doc_id") val docId: String, val state: String)

@Serializable
data class GuardianConsent(
    @SerialName("share_allowed") val shareAllowed: Boolean = false,
    val relation: String? = null,
    val scope: String = "basic",
    @SerialName("consent_at") val consentAt: String? = null,
)

@Serializable
data class ScopeOption(val key: String = "", val label: String = "")

@Serializable
data class GuardianNotice(
    @SerialName("target_key") val targetKey: String = "",
    val title: String = "",
    val consent: GuardianConsent = GuardianConsent(),
    val relations: List<String> = emptyList(),
    val scopes: List<ScopeOption> = emptyList(),
    @SerialName("read_aloud") val readAloud: String? = null,
    val message: String? = null,
    val detailed: String? = null,
    val internal: String = "",
    val blocked: String? = null,
    @SerialName("delivered_at") val deliveredAt: String? = null,
    @SerialName("remind_on") val remindOn: String? = null,
    val progress: GuideProgress = GuideProgress(),
    @SerialName("auto_send") val autoSend: Boolean = false,
    val notice: String? = null,
)

@Serializable
data class GuardianRequest(
    @SerialName("target_key") val targetKey: String,
    val action: String,
    @SerialName("share_allowed") val shareAllowed: Boolean? = null,
    val relation: String? = null,
    val scope: String? = null,
    val days: Int? = null,
)
