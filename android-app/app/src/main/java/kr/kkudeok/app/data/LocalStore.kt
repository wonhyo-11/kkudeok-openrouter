package kr.kkudeok.app.data

import kotlinx.serialization.KSerializer
import kotlinx.serialization.Serializable
import kr.kkudeok.app.logic.LocalAnalysis
import kr.kkudeok.app.logic.OutboxLogic
import kr.kkudeok.app.model.AppJson
import kr.kkudeok.app.model.CareStatuses
import kr.kkudeok.app.model.FollowupAnswer
import kr.kkudeok.app.model.Minutes
import kr.kkudeok.app.model.ProgramRef
import java.io.File
import java.security.MessageDigest

/** 로그인 세션(재시작 후 복구용). 앱 전용 내부 저장소에만 둡니다. */
@Serializable
data class SessionInfo(
    val serverUrl: String,
    val mode: String, // "local_demo" | "live"
    val username: String,
    val token: String,
    val displayName: String = "",
)

@Serializable
data class LocalMemoVersion(
    val localVersion: Int,
    val text: String,
    val followups: List<FollowupAnswer> = emptyList(),
    val savedAt: Long,
    val serverVersion: Int? = null,
    val synced: Boolean = false,
)

@Serializable
data class LocalCareRecord(
    val idempotencyKey: String,
    val minutes: Minutes,
    val statuses: CareStatuses,
    val specialNote: String,
    val caregiverSigSha: String,
    val recipientSigSha: String?,
    val recipientSkipped: Boolean,
    val demoAuto: Boolean,
    val signedAt: Long,
    val sent: Boolean = false,
)

@Serializable
data class LocalVisit(
    val visitId: String,
    val clientName: String = "",
    val clientId: String = "",
    /** 원본과 모든 변경 버전. 원본(첫 버전)은 덮어쓰지 않습니다. */
    val memoVersions: List<LocalMemoVersion> = emptyList(),
    val lastServerMemoVersion: Int = 0,
    val localAnalysis: LocalAnalysis? = null,
    val overrideVersion: Int = 0,
    val startMethod: String? = null,
    val startTagUid: String? = null,
    val startedAtMs: Long? = null,
    val endedAtMs: Long? = null,
    val careRecord: LocalCareRecord? = null,
    /** 현재 방문에서 ‘다음 방문으로 미루기’한 항목(되돌리기용) */
    val deferredKeys: List<String> = emptyList(),
)

@Serializable
data class OutboxItem(
    val id: String, // 멱등 키
    val kind: String, // memo | answer | topics | inquiry | recheck | care_record | application
    val visitId: String,
    val label: String,
    val payload: String,
    val createdAt: Long,
    val attempts: Int = 0,
    val lastError: String? = null,
    /** pending: 재시도 대상, attention: 서버가 거절(사람 확인 필요) */
    val status: String = "pending",
)

/** 신청 1건의 기기 상태(SPEC §4.4). 증빙 파일 경로는 앱 전용 noBackup 영역만 가리킵니다. */
@Serializable
data class LocalApplication(
    val key: String,
    val visitId: String,
    val helpItem: String,
    val program: ProgramRef? = null,
    val reason: String,
    val contentVersion: Int = 1,
    val state: String = "draft",
    val recordElderAt: Long? = null,
    val recordCaregiverAt: Long? = null,
    val explanationWeak: Boolean = false,
    val videoElderAt: Long? = null,
    val videoCaregiverAt: Long? = null,
    val recordingStartedAt: Long? = null,
    val recordingEndedAt: Long? = null,
    val intent: String? = null,
    val intentAt: Long? = null,
    val signedAt: Long? = null,
    val shareConsentAt: Long? = null,
    val videoWeak: Boolean = false,
    val ttsMode: String = "device_tts",
    val cameraMode: String = "single",
    val demoMock: Boolean = false,
    val caseId: String? = null,
    val uploaded: List<String> = emptyList(),
    val discardReason: String? = null,
    val receiptLabel: String? = null,
    /** 서버 전송 번호(멱등 키). 신청 내용이 바뀌면 새로 만듭니다. 비어 있으면 key 사용(이전 버전 호환). */
    val submitKey: String = "",
    /** 설명 녹음 검증 결과 — 파일 존재만으로 완료로 보지 않음 */
    val explanationMs: Long = 0,
    val explanationEndedNormally: Boolean = false,
    val explanationBytes: Long = 0,
    val explanationSha: String? = null,
    /** 서명 확정 때 계산한 파일 해시(전송 직전 다시 대조해 다른 자료가 섞이지 않게) */
    val videoSha: String? = null,
    val signatureSha: String? = null,
    val formSha: String? = null,
    /** 마지막 전송 결과 */
    val lastError: String? = null,
    val lastErrorRetryable: Boolean = false,
    val serverStatus: String? = null,
    val statusLabel: String? = null,
    val nextAction: String? = null,
) {
    val sendKey: String get() = submitKey.ifBlank { key }
}

@Serializable
data class LocalState(
    val visits: Map<String, LocalVisit> = emptyMap(),
    val outbox: List<OutboxItem> = emptyList(),
    val applications: Map<String, LocalApplication> = emptyMap(),
    /** 서버가 실제로 접수 번호를 돌려준 건만 기록(네트워크 끊김은 기록하지 않음) */
    val cases: List<LocalCase> = emptyList(),
)

@Serializable
data class LocalCase(
    val caseId: String,
    val key: String,
    val visitId: String,
    val kind: String, // inquiry | application | recheck
    val label: String,
    val status: String,
    val evidenceState: String? = null,
    /** 서버가 실제 인수(accepted)를 확인한 건만 true — 미전송·전송 중과 구분 */
    val accepted: Boolean = false,
    val statusLabel: String? = null,
)

/** 원자적 파일 쓰기: 임시 파일에 쓴 뒤 rename. */
object AtomicFile {
    fun write(file: File, text: String) = writeBytes(file, text.toByteArray(Charsets.UTF_8))

    fun writeBytes(file: File, bytes: ByteArray) {
        file.parentFile?.mkdirs()
        val tmp = File(file.parentFile, file.name + ".tmp")
        tmp.outputStream().use { out ->
            out.write(bytes)
            out.fd.sync()
        }
        if (!tmp.renameTo(file)) {
            file.delete()
            if (!tmp.renameTo(file)) throw java.io.IOException("rename failed")
        }
    }

    fun read(file: File): String? = if (file.exists()) file.readText(Charsets.UTF_8) else null
}

/**
 * (모드, 서버 주소, 사용자) 단위로 저장 공간을 분리합니다.
 * 로컬 시연과 실제 연동의 대기열·계정·데이터가 섞이지 않게 합니다.
 */
class LocalStore(private val root: File) {
    private val lock = Any()

    fun sessionFile() = File(root, "session.json")

    fun loadSession(): SessionInfo? = try {
        AtomicFile.read(sessionFile())?.let { AppJson.decodeFromString(SessionInfo.serializer(), it) }
    } catch (e: Exception) { null }

    fun saveSession(s: SessionInfo?) {
        if (s == null) sessionFile().delete() else AtomicFile.write(sessionFile(), AppJson.encodeToString(SessionInfo.serializer(), s))
    }

    fun lastLoginFile() = File(root, "last_login.json")

    @Serializable
    data class LastLogin(val serverUrl: String, val mode: String, val username: String)

    fun loadLastLogin(): LastLogin? = try {
        AtomicFile.read(lastLoginFile())?.let { AppJson.decodeFromString(LastLogin.serializer(), it) }
    } catch (e: Exception) { null }

    fun saveLastLogin(l: LastLogin) = AtomicFile.write(lastLoginFile(), AppJson.encodeToString(LastLogin.serializer(), l))

    private fun nsDir(ns: String) = File(root, "ns/" + namespaceHash(ns))

    fun load(ns: String): LocalState = synchronized(lock) {
        try {
            AtomicFile.read(File(nsDir(ns), "state.json"))?.let { AppJson.decodeFromString(LocalState.serializer(), it) }
        } catch (e: Exception) { null } ?: LocalState()
    }

    fun save(ns: String, st: LocalState) = synchronized(lock) {
        AtomicFile.write(File(nsDir(ns), "state.json"), AppJson.encodeToString(LocalState.serializer(), st))
    }

    fun update(ns: String, f: (LocalState) -> LocalState): LocalState = synchronized(lock) {
        val next = f(load(ns))
        save(ns, next)
        next
    }

    companion object {
        fun namespace(mode: String, server: String, user: String) = "$mode|${server.trimEnd('/')}|$user"
        fun namespaceHash(ns: String): String =
            MessageDigest.getInstance("SHA-256").digest(ns.toByteArray()).joinToString("") { "%02x".format(it) }.take(24)
    }
}

fun LocalState.visit(id: String) = visits[id.toString()]
fun LocalState.withVisit(id: String, f: (LocalVisit) -> LocalVisit): LocalState {
    val cur = visits[id.toString()] ?: LocalVisit(visitId = id)
    return copy(visits = visits + (id.toString() to f(cur)))
}
fun LocalState.enqueue(item: OutboxItem): LocalState = copy(outbox = OutboxLogic.enqueue(outbox, item))
/** 미전송 건수: 대기열(메모 동기화 포함) + 서명했지만 아직 보내지 못한 돌봄 기록 */
fun LocalState.unsentCount(visitId: String): Int {
    val queued = outbox.count { it.visitId == visitId }
    val careUnsent = visit(visitId)?.careRecord?.let { !it.sent && outbox.none { o -> o.id == it.idempotencyKey } } ?: false
    return queued + if (careUnsent) 1 else 0
}

inline fun <reified T> encode(ser: KSerializer<T>, v: T) = AppJson.encodeToString(ser, v)
