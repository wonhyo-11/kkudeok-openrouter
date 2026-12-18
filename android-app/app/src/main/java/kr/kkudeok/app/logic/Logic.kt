package kr.kkudeok.app.logic

import kotlinx.serialization.Serializable
import kr.kkudeok.app.data.OutboxItem
import kr.kkudeok.app.model.Minutes
import java.security.MessageDigest

// ---------------------------------------------------------------------------
// 활동별 시간 배분
// ---------------------------------------------------------------------------
object MinutesLogic {
    /** 실제 총 제공 시간(분, 내림) */
    fun totalMinutes(startMs: Long, endMs: Long): Int = (((endMs - startMs).coerceAtLeast(0)) / 60_000L).toInt()

    /** 입력 합계와 실제 시간의 차이 안내 문구. 일치하면 null. */
    fun diffMessage(total: Int, entered: Minutes): String? {
        val diff = total - entered.total()
        return when {
            diff > 0 -> "${diff}분 더 입력하세요"
            diff < 0 -> "${-diff}분 초과했어요. 줄여 주세요"
            else -> null
        }
    }

    /** 시연 모드 전용 자동 배분(합계를 정확히 맞춤). */
    fun demoAllocate(total: Int): Minutes {
        if (total <= 0) return Minutes()
        val physical = total * 40 / 100
        val cogAct = total * 15 / 100
        val cogMgmt = total * 10 / 100
        val emotional = total * 15 / 100
        val household = total - physical - cogAct - cogMgmt - emotional
        return Minutes(physical, cogAct, cogMgmt, emotional, household)
    }
}

// ---------------------------------------------------------------------------
// 로컬 규칙 정리(오프라인·AI 오류 대비). 원본을 덮어쓰지 않고 별도 결과로만 보관합니다.
// ---------------------------------------------------------------------------
@Serializable
data class LocalTopic(val topic: String, val status: String, val evidence: String)

@Serializable
data class LocalAnalysis(
    val memoLocalVersion: Int,
    val summary: String,
    val topics: List<LocalTopic>,
    val nextVisitNotes: List<String>,
    val specialNote: String,
    val createdAt: Long,
)

object LocalRules {
    val TOPIC_LABELS = linkedMapOf(
        "fall" to "낙상",
        "walk" to "이동",
        "meal" to "식사",
        "home" to "주거·설비",
        "cost" to "생활비",
        "care" to "돌봄 공백",
        "mood" to "정서",
        "medical" to "건강·의료",
    )

    private val KEYWORDS: Map<String, List<String>> = mapOf(
        "fall" to listOf("넘어", "낙상", "미끄러", "손잡이", "주저앉"),
        "walk" to listOf("걷기", "보행", "지팡이", "휠체어", "보행기", "거동", "계단"),
        "meal" to listOf("식사", "밥", "도시락", "끼니", "점심", "저녁", "아침", "드심", "드셨", "거르"),
        "home" to listOf("보일러", "난방", "추웠", "춥", "수도", "전기", "고장", "곰팡이"),
        "cost" to listOf("생활비", "돈이", "월세", "요금", "부담", "체납", "공과금"),
        "care" to listOf("방문이 어렵", "돌봐", "돌볼", "혼자", "해외", "출장", "도와줄", "보호자"),
        "mood" to listOf("불안", "우울", "외로", "기분", "눈물", "말동무", "적적"),
        "medical" to listOf("병원", "약", "통증", "아프", "진료", "수술", "입원", "투석", "치매"),
    )

    private val NEGATION = listOf("없었", "않았", "안 했", "아니", "괜찮")
    private val WORSE = listOf("심해", "악화", "더 ", "못 드", "절반", "거르", "고장")
    private val BETTER = listOf("좋아", "나아", "호전")
    private val RESOLVED = listOf("해결", "고쳤", "수리 완료", "설치했", "다 나")

    fun sentences(text: String): List<String> =
        text.split(Regex("(?<=[.!?。])\\s+|\\n+")).map { it.trim() }.filter { it.isNotEmpty() }

    fun analyze(localVersion: Int, text: String, now: Long): LocalAnalysis {
        val topics = mutableListOf<LocalTopic>()
        val sents = sentences(text)
        for ((topic, words) in KEYWORDS) {
            val hit = sents.firstOrNull { s -> words.any { s.contains(it) } } ?: continue
            // ‘손잡이가 없어서’처럼 필요를 말하는 부정은 그대로 두고, 사건 자체의 부정만 제외
            val negatedEvent = NEGATION.any { hit.contains(it) } && !hit.contains("없어서") && !hit.contains("어렵")
            val status = when {
                RESOLVED.any { hit.contains(it) } -> "resolved"
                negatedEvent -> "unknown"
                BETTER.any { hit.contains(it) } -> "better"
                WORSE.any { hit.contains(it) } -> "worse"
                else -> "new"
            }
            topics += LocalTopic(topic, status, hit.take(70))
        }
        val summary = if (topics.isEmpty()) {
            if (text.isBlank()) "오늘 메모가 비어 있어요. 이전 미해결 사항은 그대로 이어집니다." else "규칙으로 찾은 주제가 없어요. 원문을 확인해 주세요."
        } else {
            "로컬 규칙 정리: " + topics.joinToString(", ") { (TOPIC_LABELS[it.topic] ?: it.topic) + " " + statusLabel(it.status) }
        }
        val notes = topics.filter { it.status != "resolved" }.take(3).map { "${TOPIC_LABELS[it.topic]} 다시 확인: ${it.evidence.take(40)}" }
        val special = sents.joinToString(" ").take(180)
        return LocalAnalysis(localVersion, summary, topics, notes, special, now)
    }

    fun statusLabel(s: String) = when (s) {
        "new" -> "새로 확인"
        "ongoing" -> "지속"
        "worse" -> "악화"
        "better" -> "호전"
        "resolved" -> "해결"
        else -> "미확인"
    }
}

// ---------------------------------------------------------------------------
// 미전송 보관함: 같은 멱등 키는 한 번만 보관
// ---------------------------------------------------------------------------
object OutboxLogic {
    fun enqueue(list: List<OutboxItem>, item: OutboxItem): List<OutboxItem> {
        val existing = list.indexOfFirst { it.id == item.id }
        return if (existing >= 0) list // 같은 키는 중복으로 넣지 않음
        else list + item
    }

    /** 같은 방문의 메모는 최신 버전만 보내면 되므로 이전 메모 대기 건을 대체 */
    fun enqueueLatestMemo(list: List<OutboxItem>, item: OutboxItem): List<OutboxItem> =
        list.filterNot { it.kind == "memo" && it.visitId == item.visitId } + item

    fun remove(list: List<OutboxItem>, id: String) = list.filterNot { it.id == id }

    fun markAttempt(list: List<OutboxItem>, id: String, error: String?, attention: Boolean) = list.map {
        if (it.id == id) it.copy(attempts = it.attempts + 1, lastError = error, status = if (attention) "attention" else "pending") else it
    }
}

// ---------------------------------------------------------------------------
// 동의·증빙 규칙
// ---------------------------------------------------------------------------
object ConsentRules {
    const val EVIDENCE_VALID_MS = 30 * 60 * 1000L
    const val EXPLANATION_MAX_MS = 2 * 60 * 1000L
    const val RECORDING_MAX_MS = 150 * 1000L
    const val RECORDING_WARN_MS = 130 * 1000L

    data class Times(
        val recordElder: Long?, val recordCaregiver: Long?,
        val videoElder: Long?, val videoCaregiver: Long?,
        val recStart: Long?, val intent: Long?, val signed: Long?, val recEnd: Long?, val share: Long?,
    )

    /** 녹음 허락 ≤ 촬영 허락 ≤ 녹화 시작 ≤ 의사 ≤ 서명 ≤ 녹화 종료 ≤ 공유 허락. 위반 목록을 돌려줍니다. */
    fun orderViolations(t: Times): List<String> {
        val v = mutableListOf<String>()
        val named = listOf(
            "녹음 허락(어르신)" to t.recordElder, "녹음 허락(요양보호사)" to t.recordCaregiver,
            "촬영 허락(어르신)" to t.videoElder, "촬영 허락(요양보호사)" to t.videoCaregiver,
            "녹화 시작" to t.recStart, "신청 의사" to t.intent, "서명" to t.signed, "녹화 종료" to t.recEnd, "공유 허락" to t.share,
        )
        named.forEach { (n, x) -> if (x == null) v += "$n 시점 없음" }
        if (v.isNotEmpty()) return v
        // 서버와 같은 순서 사슬: 녹음 허락(어르신→요양보호사) ≤ 촬영 허락(어르신→요양보호사) ≤ 녹화 시작 ≤ 의사 ≤ 서명 ≤ 녹화 종료 ≤ 공유 허락
        val msgs = listOf(
            "요양보호사 녹음 허락이 어르신 허락보다 먼저입니다", "녹음 허락보다 촬영 허락이 먼저입니다", "요양보호사 촬영 허락이 어르신 허락보다 먼저입니다",
            "촬영 허락 전에 녹화가 시작되었습니다", "녹화 시작 전에 의사가 기록되었습니다", "의사 확인 전에 서명했습니다",
            "녹화 종료 후 서명했습니다", "녹화 종료 전에 공유 허락을 받았습니다",
        )
        val chain = named.map { it.second!! }
        for (i in 0 until chain.size - 1) if (chain[i + 1] < chain[i]) v += msgs[i]
        return v
    }

    /** 서명 후 30분이 지나면 기기 증빙도 만료(재전송 금지) */
    fun isEvidenceValid(signedAt: Long?, now: Long): Boolean = signedAt != null && now - signedAt in 0..EVIDENCE_VALID_MS

    fun canSubmit(intent: String?, shareConsentAt: Long?, weak: Boolean, demoMock: Boolean, signedAt: Long?, now: Long): String? = when {
        intent != "agree" -> "본인의 신청 의사(동의)가 확인되지 않았어요."
        weak -> "소리가 약해 의사를 확실히 확인할 수 없어 서명본을 보낼 수 없어요."
        demoMock -> "시연용 모의 미리보기는 증빙으로 보낼 수 없어요."
        shareConsentAt == null -> "센터 공유 허락을 받아야 보낼 수 있어요."
        !isEvidenceValid(signedAt, now) -> "증빙 유효시간(30분)이 지나 폐기되었어요. 설명부터 다시 진행해 주세요."
        else -> null
    }
}

object Hash {
    fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
    fun sha256(text: String) = sha256(text.toByteArray(Charsets.UTF_8))
    fun sha256File(f: java.io.File): String {
        val md = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { ins ->
            val buf = ByteArray(64 * 1024)
            while (true) { val n = ins.read(buf); if (n <= 0) break; md.update(buf, 0, n) }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}

object Labels {
    fun topic(t: String) = LocalRules.TOPIC_LABELS[t] ?: t
    fun status(s: String) = LocalRules.statusLabel(s)
    val TOPIC_STATUSES = listOf("new", "ongoing", "worse", "better", "resolved", "unknown")
    val CARE_STATUS = linkedMapOf("미확인" to "미확인", "유지" to "유지", "호전" to "호전", "악화" to "악화")
    fun aiStatus(s: String) = when (s) {
        "no_key" -> "AI 키가 설정되지 않아 사업 비교를 하지 않았어요"
        "disabled" -> "AI 사업 비교가 꺼져 있어요"
        "running", "queued" -> "복지사업 비교 중"
        "success" -> "AI 사업 비교 완료"
        "no_match" -> "AI 사업 비교 완료 · 적합한 근거가 있는 사업 없음"
        "partial" -> "일부 자료만 비교했어요(전수 비교 아님)"
        "model_error" -> "AI 모델 오류로 비교하지 못했어요"
        "timeout" -> "AI 응답 시간이 초과됐어요"
        "verification_hold" -> "AI 결과 검증 보류"
        "model_unavailable" -> "설정한 AI 모델을 쓸 수 없어요"
        "public_data_error" -> "공공자료를 불러오지 못했어요"
        "blocked_pii" -> "식별 정보가 남아 외부 분석을 멈췄어요"
        "stale", "superseded" -> "이전 버전 결과(무시됨)"
        else -> s
    }
    fun caseStatus(s: String) = when (s) {
        "receiving" -> "자료 수신 중"
        "pending" -> "센터 접수 완료 · 기관 미제출"
        "reviewing" -> "센터 검토 중"
        "recheck" -> "재확인·보완 요청"
        "reconfirm_needed" -> "센터 재확인 필요 · 접수 아님"
        "in_progress" -> "신청·승인 진행(센터 기록)"
        "done" -> "완료"
        "withdrawn" -> "철회됨"
        "cancelled" -> "접수 취소"
        "rejected" -> "센터 반려"
        else -> s
    }
}

// ---------------------------------------------------------------------------
// NFC UID 정규화 — 서버 backend/app/nfc.py normalize_uid 와 같은 규칙
// ---------------------------------------------------------------------------
object NfcUid {
    /** Android Tag.id 바이트를 읽힌 순서 그대로 대문자 16진수로(앞자리 0 보존, 순서 뒤집지 않음). */
    fun fromBytes(id: ByteArray): String = id.joinToString("") { "%02X".format(it) }

    /** 공백·콜론·하이픈 제거, 대문자, 16진수·짝수 자리·4~10바이트 검사. 잘못되면 null. */
    fun normalize(raw: String?): String? {
        val s = (raw ?: "").replace(Regex("[\\s:\\-]"), "").uppercase()
        if (s.isEmpty() || !s.matches(Regex("^[0-9A-F]+$")) || s.length % 2 != 0) return null
        if (s.length / 2 !in 4..10) return null
        return s
    }

    fun pretty(uid: String): String = uid.chunked(2).joinToString(":")
}

// ---------------------------------------------------------------------------
// 신청 자료 규칙(앱 쪽 기본 검증) — 최종 판정은 서버
// ---------------------------------------------------------------------------
object ApplicationLogic {
    const val EXPLANATION_MIN_MS = 5_000L
    const val WEAK_RATIO = 0.7f
    /** 서버 PART_LIMITS 와 동일 */
    const val VIDEO_MAX_BYTES = 60L * 1024 * 1024
    /** 녹화 파일 크기 제한(서버 60MiB보다 2MiB 여유) */
    const val VIDEO_FILE_LIMIT = VIDEO_MAX_BYTES - 2L * 1024 * 1024
    /** 녹화 전에 남아 있어야 하는 저장공간(최대 영상 + 여유) */
    const val STORAGE_REQUIRED = VIDEO_MAX_BYTES + 40L * 1024 * 1024
    /** 서명 완료 표시를 남기는 꼬리 녹화 시간 */
    const val COMPLETION_TAIL_MS = 1_800L
    /** 서명 완료 꼬리 녹화까지 포함해 150초를 넘지 않도록 서명 종료를 받는 마지막 시점 */
    const val SIGN_DEADLINE_MS = ConsentRules.RECORDING_MAX_MS - COMPLETION_TAIL_MS - 1_200L

    /** 서버 content_hash_of 와 같은 공식(코드·이름이 없으면 빈 문자열) */
    fun contentHash(helpItem: String, programCode: String?, programName: String?, reason: String, version: Int): String =
        Hash.sha256("$helpItem|${programCode.orEmpty()}|${programName.orEmpty()}|$reason|$version")

    /** 설명 녹음이 다음 단계로 갈 수 있는지: 정상 종료 + 길이 + 신호 + 파일 해시 일치 */
    fun explanationBlock(endedNormally: Boolean, durationMs: Long, weak: Boolean, fileOk: Boolean, hashOk: Boolean): String? = when {
        !fileOk -> "녹음 파일이 없어요. 다시 녹음해 주세요."
        !endedNormally -> "녹음이 정상적으로 끝나지 않았어요. 다시 녹음해 주세요."
        durationMs < EXPLANATION_MIN_MS -> "설명이 너무 짧아요(5초 미만). 다시 녹음해 주세요."
        weak -> "소리가 약하거나 무음이에요. 다시 녹음해야 영상 단계로 갈 수 있어요."
        !hashOk -> "녹음 파일이 바뀌었어요. 다시 녹음해 주세요."
        else -> null
    }

    fun isWeak(samples: Int, lowSamples: Int): Boolean = samples == 0 || lowSamples.toFloat() / samples > WEAK_RATIO

    /** 앱 재시작 때 처리: keep(보관·재전송 가능) / discard(즉시 폐기) */
    fun restartAction(state: String, signedAt: Long?, now: Long, filesOk: Boolean): String = when {
        state in setOf("discarded", "submitted", "closed") -> "keep"
        state in setOf("signed", "share_consented", "submitting", "upload_failed") ->
            if (ConsentRules.isEvidenceValid(signedAt, now) && filesOk) "keep" else "discard"
        else -> "discard" // draft·explained·video_ready·recording: 진행 중이던 녹음·녹화는 복구하지 않음
    }

    /** 서버 상태 → 기기 사본 처리: delete(폐기) / keep(보관·재시도) / done(접수 완료 후 삭제) */
    fun copyActionFor(status: String, accepted: Boolean, evidenceState: String?): String = when {
        accepted && status == "pending" && evidenceState == "held" -> "done"
        accepted -> "done"
        status == "receiving" -> "keep"
        else -> "delete" // reconfirm_needed·cancelled·rejected·withdrawn: 정책상 폐기
    }

    /** 서버가 이 오류를 돌려주면 기기 자료로 다시 보내도 소용없음 → 폐기 */
    val FATAL_ERRORS = setOf("weak_signal", "duplicate_active", "duplicate_receiving", "ledger_conflict", "consent_expired", "demo_mock",
        "intent_not_agree", "consent_order", "recording_too_long", "content_mismatch", "expired", "terminal_state", "not_receiving",
        "idempotency_conflict", "hash_mismatch", "too_large", "unsupported_type")
}
