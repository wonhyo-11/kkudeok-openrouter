package kr.kkudeok.app.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.KSerializer
import kotlinx.serialization.serializer
import kr.kkudeok.app.model.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import okio.source
import java.io.File
import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** 서버 호출 결과. 네트워크 끊김(Network)은 절대 접수 성공으로 취급하지 않습니다. */
sealed class ApiResult<out T> {
    data class Ok<T>(val value: T) : ApiResult<T>()
    data class Http(val code: Int, val error: ApiError) : ApiResult<Nothing>()
    /** kind: connect(연결 실패) · timeout(응답 지연) · io(전송 중 끊김) */
    data class Network(val message: String, val kind: String = "connect") : ApiResult<Nothing>()

    val okValue: T? get() = (this as? Ok<T>)?.value
}

/** 서버 오류 코드를 쉬운 한국어로 바꿉니다. */
fun ApiResult<*>.userMessage(): String = when (this) {
    is ApiResult.Ok -> ""
    is ApiResult.Network -> when (kind) {
        "timeout" -> "서버 응답이 늦어요. 기록은 기기에 보관했고, 잠시 뒤 다시 시도할 수 있어요."
        "io" -> "전송 중 연결이 끊겼어요. 기기 사본은 그대로 있고, 다시 보내면 이어서 보내요."
        else -> "서버에 연결하지 못했어요(인터넷 연결 확인). 기록은 기기에 보관했고, 연결되면 다시 보낼 수 있어요."
    }
    is ApiResult.Http -> errorMessageKo(error.error, error.message, code)
}

/** 화면에 보여 줄 오류 분류: 연결·인증·응답 형식·서버 오류·요청 거절 */
fun ApiResult<*>.errorKind(): String = when (this) {
    is ApiResult.Ok -> "ok"
    is ApiResult.Network -> "network"
    is ApiResult.Http -> when {
        code == 401 -> "auth"
        error.error == "invalid_response" -> "format"
        code >= 500 -> "server"
        else -> "rejected"
    }
}

/** 같은 요청을 다시 시도해 볼 만한 오류인지(연결·지연·서버 오류) */
fun ApiResult<*>.isRetryable(): Boolean = when (this) {
    is ApiResult.Network -> true
    is ApiResult.Http -> code >= 500 || code == 429 || error.error == "invalid_response"
    else -> false
}

fun errorMessageKo(code: String, serverMessage: String, http: Int): String {
    val known = when (code) {
        "unauthenticated", "session_expired" -> "로그인이 만료되었어요. 다시 로그인해 주세요."
        "forbidden" -> "이 정보를 볼 수 있는 권한이 없어요."
        "not_found" -> "찾을 수 없어요."
        "already_started" -> "이미 시작한 방문이에요."
        "wrong_order" -> "앞선 방문을 먼저 마쳐야 해요."
        "another_visit_in_progress" -> "진행 중인 다른 방문이 있어요. 먼저 종료해 주세요."
        "already_ended" -> "이미 종료한 방문이에요."
        "method_mismatch" -> "시작할 때와 같은 방식(NFC 또는 시연 태그)으로 종료해 주세요."
        "missing_required" -> "꼭 확인할 일에 아직 답하지 않은 질문이 있어요."
        "tag_unknown", "unknown_tag" -> "등록되지 않은 태그예요. 시연 모드에서 테스트 태그를 먼저 등록하세요."
        "tag_other_client" -> "다른 어르신의 태그예요."
        "tag_taken" -> "이미 다른 어르신에게 등록된 태그예요."
        "share_consent_required" -> "센터 공유 허락을 받아야 보낼 수 있어요."
        "intent_not_agree" -> "본인의 신청 의사(동의)가 확인되지 않았어요."
        "consent_order" -> "허락·녹화·의사·서명·공유 허락의 순서가 맞지 않아요."
        "consent_expired" -> "공유 허락 후 유효시간이 지났어요. 다시 허락을 받아 주세요."
        "demo_mock" -> "시연용 모의 미리보기는 보낼 수 없어요."
        "hash_mismatch" -> "보낸 자료가 접수 내용과 달라요. 다시 보내 주세요."
        "content_mismatch" -> "신청 내용 버전이 달라요. 설명부터 다시 진행해 주세요."
        "expired" -> "서버 보관 시간이 지나 자료를 받을 수 없어요. 본인 재확인이 필요해요."
        "recording_too_long" -> "녹화가 2분 30초를 넘어 보낼 수 없어요."
        "signature_required" -> "요양보호사 서명이 필요해요."
        "version_conflict" -> "다른 곳에서 먼저 바뀌었어요. 새로 불러온 뒤 다시 해 주세요."
        "idempotency_conflict" -> "같은 전송 번호로 다른 내용이 이미 접수되었어요."
        "duplicate_active" -> "같은 지원이 이미 진행 중이에요. 상태를 정정하기 전에는 다시 신청할 수 없어요."
        "ledger_conflict" -> "센터 기록과 현장 답이 달라요. 센터 확인 전까지 신청할 수 없어요."
        "terminal_state" -> "이미 끝난 건이에요."
        "minutes_mismatch" -> "활동별 시간의 합이 실제 제공 시간과 달라요."
        "weak_signal" -> "소리가 약해 의사를 확실히 확인할 수 없어 서명본을 보낼 수 없어요."
        "too_large" -> "파일이 너무 커요."
        "locked" -> "로그인 시도가 많아 잠시 잠겼어요. 잠시 후 다시 해 주세요."
        "too_many_uploads" -> "동시에 보내는 자료가 많아요. 잠시 후 다시 해 주세요."
        "invalid" -> "입력값을 확인해 주세요."
        "invalid_response" -> "서버 응답 형식이 앱과 맞지 않아요. 앱을 최신으로 업데이트하거나 센터에 알려 주세요."
        "clock_skew" -> "휴대폰 시각이 서버와 달라요. 설정에서 ‘자동 날짜 및 시간’을 켠 뒤 다시 보내 주세요."
        "duplicate_receiving" -> "같은 지원의 다른 신청 자료가 지금 전송 중이에요. 먼저 보낸 신청을 마치거나 취소해 주세요."
        "not_receiving" -> "이 접수는 더 이상 자료를 받지 않아요."
        "tag_invalid" -> "태그를 제대로 읽지 못했어요. 휴대폰 뒷면에 태그를 다시 대 주세요."
        "tag_mismatch" -> "시작할 때 찍은 태그와 달라요. 같은 태그로 종료해 주세요."
        "tag_in_use" -> "이 태그로 시작한 방문이 진행 중이에요."
        "minutes_not_integer" -> "활동 시간은 정수 분 단위로 입력해 주세요."
        "http_500", "http_502", "http_503", "http_504" -> "서버에 일시적인 오류가 있어요. 잠시 뒤 다시 시도해 주세요."
        else -> null
    }
    return when {
        known != null -> known  // 내부 오류 코드·서버 원문을 겹쳐 보여 주지 않음(중복 문구 제거)
        serverMessage.isNotBlank() -> serverMessage
        http >= 500 -> "서버에 일시적인 오류가 있어요. 잠시 뒤 다시 시도해 주세요."
        http == 401 -> "로그인이 만료되었어요. 다시 로그인해 주세요."
        else -> "요청을 처리하지 못했어요. 다시 시도해 주세요."
    }
}

class Api(baseUrl: String, private val tokenProvider: () -> String?) {
    val base = baseUrl.trimEnd('/')
    private val jsonType = "application/json; charset=utf-8".toMediaType()

    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .build()

    suspend fun <T> call(
        method: String,
        path: String,
        body: RequestBody? = null,
        resSer: KSerializer<T>,
        extraHeaders: Map<String, String> = emptyMap(),
    ): ApiResult<T> = withContext(Dispatchers.IO) {
        val builder = Request.Builder().url(base + path)
        tokenProvider()?.let { builder.header("Authorization", "Bearer $it") }
        extraHeaders.forEach { (k, v) -> builder.header(k, v) }
        val reqBody = body ?: if (method == "GET" || method == "DELETE") null else "{}".toRequestBody(jsonType)
        builder.method(method, reqBody)
        try {
            client.newCall(builder.build()).execute().use { resp ->
                val text = resp.body?.string().orEmpty()
                if (resp.isSuccessful) {
                    try {
                        ApiResult.Ok(AppJson.decodeFromString(resSer, text.ifBlank { "{}" }))
                    } catch (e: Exception) {
                        // 응답 형식 오류: 연결·인증·서버 오류와 구분 (내용은 로그에 남기지 않음)
                        android.util.Log.w("kkudeok", "response format mismatch on ${path.substringBefore('?')}: ${e.javaClass.simpleName}")
                        ApiResult.Http(resp.code, ApiError("invalid_response", ""))
                    }
                } else {
                    val err = try {
                        AppJson.decodeFromString(ApiError.serializer(), text)
                    } catch (e: Exception) {
                        ApiError(if (resp.code == 401) "unauthenticated" else "http_${resp.code}", "")
                    }
                    ApiResult.Http(resp.code, err)
                }
            }
        } catch (e: java.net.SocketTimeoutException) {
            ApiResult.Network("timeout", "timeout")
        } catch (e: java.net.UnknownHostException) {
            ApiResult.Network("connect", "connect")
        } catch (e: java.net.ConnectException) {
            ApiResult.Network("connect", "connect")
        } catch (e: IOException) {
            ApiResult.Network("io", "io")
        }
    }

    suspend inline fun <reified Req, reified Res> send(method: String, path: String, req: Req): ApiResult<Res> =
        call(method, path, AppJson.encodeToString(serializer<Req>(), req).toRequestBody(jsonTypePublic), serializer<Res>())

    suspend inline fun <reified Res> get(path: String): ApiResult<Res> = call("GET", path, null, serializer<Res>())

    val jsonTypePublic get() = jsonType

    // ----- 인증 / 메타 -----
    suspend fun login(u: String, p: String) = send<LoginRequest, LoginResponse>("POST", "/api/auth/login", LoginRequest(u, p))
    suspend fun logout() = call("POST", "/api/auth/logout", null, kotlinx.serialization.json.JsonObject.serializer())
    suspend fun meta() = get<Meta>("/api/meta")

    // ----- 방문 -----
    suspend fun today() = get<TodayResponse>("/api/app/today")
    suspend fun demoReset() = call("POST", "/api/app/demo/reset", null, kotlinx.serialization.json.JsonObject.serializer())
    suspend fun registerTag(uid: String, clientId: String) =
        send<TagRegisterRequest, kotlinx.serialization.json.JsonObject>("POST", "/api/app/tags/register", TagRegisterRequest(uid, clientId))
    suspend fun startVisit(id: String, method: String, uid: String) =
        send<StartRequest, StartResponse>("POST", "/api/app/visits/$id/start", StartRequest(method, uid))
    suspend fun visit(id: String) = get<VisitDetail>("/api/app/visits/$id")
    suspend fun putAnswer(visitId: String, rqId: String, req: AnswerRequest) =
        send<AnswerRequest, kotlinx.serialization.json.JsonObject>("PUT", "/api/app/visits/$visitId/answers/$rqId", req)
    suspend fun postMemo(visitId: String, req: MemoRequest) = send<MemoRequest, MemoResponse>("POST", "/api/app/visits/$visitId/memo", req)
    suspend fun analysis(visitId: String) = get<Analysis>("/api/app/visits/$visitId/analysis")
    suspend fun putTopics(visitId: String, req: TopicsRequest) = send<TopicsRequest, Analysis>("PUT", "/api/app/visits/$visitId/topics", req)
    suspend fun welfare(visitId: String) = get<Welfare>("/api/app/visits/$visitId/welfare")
    suspend fun fieldStatus(visitId: String, req: FieldStatusRequest) =
        send<FieldStatusRequest, kotlinx.serialization.json.JsonObject>("PUT", "/api/app/visits/$visitId/field-status", req)
    suspend fun deferral(visitId: String, req: DeferralRequest) =
        send<DeferralRequest, kotlinx.serialization.json.JsonObject>("POST", "/api/app/visits/$visitId/deferrals", req)
    suspend fun checklistState(visitId: String, itemNo: Int, req: ChecklistStateRequest) =
        send<ChecklistStateRequest, kotlinx.serialization.json.JsonObject>("PUT", "/api/app/visits/$visitId/checklist/$itemNo", req)
    suspend fun searchPrograms(q: String, visitId: String) =
        get<ProgramSearchResponse>("/api/app/programs/search?q=${enc(q)}&visit_id=$visitId")
    suspend fun searchChecklist(q: String, visitId: String) =
        get<ChecklistSearchResponse>("/api/app/checklist/search?q=${enc(q)}&visit_id=$visitId")

    // ----- 문의 / 신청 -----
    suspend fun inquiry(req: InquiryRequest) = send<InquiryRequest, CaseResponse>("POST", "/api/app/inquiries", req)
    suspend fun byKey(key: String) = get<CaseResponse>("/api/app/submissions/by-key/${enc(key)}")
    suspend fun application(req: ApplicationRequest) = send<ApplicationRequest, CaseResponse>("POST", "/api/app/applications", req)
    /** 파일을 메모리에 통째로 올리지 않고 64KiB 단위로 흘려 보냅니다. onProgress(보낸 바이트). */
    suspend fun uploadPart(caseId: String, kind: String, file: File, mime: String, onProgress: (Long) -> Unit = {}): ApiResult<CaseResponse> {
        val body = object : RequestBody() {
            override fun contentType() = "application/octet-stream".toMediaType()
            override fun contentLength() = file.length()
            override fun writeTo(sink: BufferedSink) {
                file.source().use { src ->
                    val buf = okio.Buffer()
                    var sent = 0L
                    while (true) {
                        val n = src.read(buf, 64 * 1024L)
                        if (n == -1L) break
                        sink.write(buf, n)
                        sent += n
                        onProgress(sent)
                    }
                }
            }
        }
        return call("PUT", "/api/app/applications/$caseId/parts/$kind", body, CaseResponse.serializer(), mapOf("X-Part-Mime" to mime))
    }
    suspend fun recheck(req: RecheckRequest) = send<RecheckRequest, CaseResponse>("POST", "/api/app/recheck-requests", req)
    suspend fun visitCases(visitId: String) = get<VisitCasesResponse>("/api/app/visits/$visitId/cases")
    suspend fun caseAction(caseId: String, action: String) =
        send<CaseActionRequest, CaseResponse>("POST", "/api/app/cases/$caseId/actions", CaseActionRequest(action))

    // ----- 준비 서류 · 보호자 안내 -----
    suspend fun guide(visitId: String, target: String) = get<Guide>("/api/app/visits/$visitId/guide?target=${enc(target)}")
    suspend fun setDocState(visitId: String, req: DocStateRequest) = send<DocStateRequest, Guide>("PUT", "/api/app/visits/$visitId/guide/docs", req)
    suspend fun guardian(visitId: String, target: String) = get<GuardianNotice>("/api/app/visits/$visitId/guardian-notice?target=${enc(target)}")
    suspend fun guardianUpdate(visitId: String, req: GuardianRequest) =
        send<GuardianRequest, GuardianNotice>("POST", "/api/app/visits/$visitId/guardian-notice", req)

    // ----- 종료 -----
    suspend fun endVisit(id: String, method: String, uid: String) =
        send<EndRequest, EndResponse>("POST", "/api/app/visits/$id/end", EndRequest(method, uid))
    suspend fun careRecord(id: String, req: CareRecordRequest) =
        send<CareRecordRequest, CareRecordResponse>("POST", "/api/app/visits/$id/care-record", req)

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
}
