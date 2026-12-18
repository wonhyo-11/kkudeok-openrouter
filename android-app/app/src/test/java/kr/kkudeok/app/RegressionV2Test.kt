package kr.kkudeok.app

import kr.kkudeok.app.logic.ApplicationLogic
import kr.kkudeok.app.logic.ConsentRules
import kr.kkudeok.app.logic.NfcUid
import kr.kkudeok.app.model.AppJson
import kr.kkudeok.app.model.CaseResponse
import kr.kkudeok.app.model.GuardianNotice
import kr.kkudeok.app.model.Guide
import org.junit.Assert.*
import org.junit.Test

/** 외부 검증(Android 15)에서 발견된 기대 결과 차이의 재발 방지 */
class NfcUidTest {
    @Test fun sameRulesAsServer() {
        listOf("25:5A:D7:00", "25-5a-d7-00", " 255ad700 ", "25 5A D7 00").forEach { assertEquals("255AD700", NfcUid.normalize(it)) }
        assertEquals("5946DE8B", NfcUid.normalize("59:46:DE:8B"))
        assertEquals("FA714C19", NfcUid.normalize("fa:71:4c:19"))
        assertEquals("000A0B0C", NfcUid.normalize("00:0A:0B:0C")) // 앞자리 0 보존
        listOf("", "25:5A:D7", "GG5AD700", "255AD70", "255AD700255AD700255AD700").forEach { assertNull(it, NfcUid.normalize(it)) }
    }

    @Test fun byteOrderKeptAsRead() {
        val bytes = byteArrayOf(0x25, 0x5A, 0xD7.toByte(), 0x00)
        assertEquals("255AD700", NfcUid.fromBytes(bytes))
        assertNotEquals("00D75A25", NfcUid.fromBytes(bytes))
        assertEquals("25:5A:D7:00", NfcUid.pretty("255AD700"))
    }
}

class ApplicationLogicTest {
    @Test fun contentHashMatchesServerFormula() {
        // 값은 backend app.applications.content_hash_of 로 계산한 것
        assertEquals("9a27fcede3df6ecf9414ea5c57ba78fc7148a239b770d7850b031a2e7bff5944",
            ApplicationLogic.contentHash("도시락 지원", null, null, "주말 끼니 공백", 1))
        assertEquals("a687d3d4e91e2da679ff6ba505020bb1696e5e1e6b90ad3dc1baf9766a10dccf",
            ApplicationLogic.contentHash("도시락 지원", "WLF1", "어르신 도시락", "사유", 2))
    }

    @Test fun silentOrBrokenExplanationNeverPasses() {
        assertNotNull(ApplicationLogic.explanationBlock(true, 30_000, weak = true, fileOk = true, hashOk = true))   // 무음
        assertNotNull(ApplicationLogic.explanationBlock(true, 0, weak = false, fileOk = true, hashOk = true))       // 0:00
        assertNotNull(ApplicationLogic.explanationBlock(false, 30_000, weak = false, fileOk = true, hashOk = true))  // 비정상 종료
        assertNotNull(ApplicationLogic.explanationBlock(true, 30_000, weak = false, fileOk = false, hashOk = false)) // 파일 없음
        assertNotNull(ApplicationLogic.explanationBlock(true, 30_000, weak = false, fileOk = true, hashOk = false))  // 파일 바뀜
        assertNull(ApplicationLogic.explanationBlock(true, 30_000, weak = false, fileOk = true, hashOk = true))
        assertTrue(ApplicationLogic.isWeak(0, 0))
        assertTrue(ApplicationLogic.isWeak(100, 90))
        assertFalse(ApplicationLogic.isWeak(100, 20))
    }

    @Test fun restartPolicy() {
        val now = 10_000_000L
        val fresh = now - 5 * 60_000
        val old = now - 31 * 60_000
        // 진행 중(서명 전) 자료는 복구하지 않음 — video_ready의 explanation.m4a 포함
        listOf("draft", "explained", "video_ready", "recording").forEach { assertEquals(it, "discard", ApplicationLogic.restartAction(it, null, now, true)) }
        assertEquals("keep", ApplicationLogic.restartAction("submitting", fresh, now, true))
        assertEquals("keep", ApplicationLogic.restartAction("upload_failed", fresh, now, true))
        assertEquals("discard", ApplicationLogic.restartAction("upload_failed", old, now, true))
        assertEquals("discard", ApplicationLogic.restartAction("share_consented", fresh, now, false))
    }

    @Test fun onlyAcceptedServerStateDeletesCopyAsSuccess() {
        assertEquals("done", ApplicationLogic.copyActionFor("pending", true, "held"))
        assertEquals("keep", ApplicationLogic.copyActionFor("receiving", false, "receiving"))
        assertEquals("keep", ApplicationLogic.copyActionFor("receiving", false, "lost"))
        for (st in listOf("reconfirm_needed", "cancelled", "rejected", "withdrawn")) assertEquals(st, "delete", ApplicationLogic.copyActionFor(st, false, "lost"))
        assertEquals("delete", ApplicationLogic.copyActionFor("pending", false, "lost"))
    }

    @Test fun recordingLimitsFitServer() {
        assertTrue(ApplicationLogic.SIGN_DEADLINE_MS + ApplicationLogic.COMPLETION_TAIL_MS < ConsentRules.RECORDING_MAX_MS)
        assertTrue(ApplicationLogic.VIDEO_FILE_LIMIT < 60L * 1024 * 1024)
        // 2.5Mbps 영상 + 128kbps 음성 × 150초가 파일 제한 안
        assertTrue((2_500_000L + 128_000L) / 8 * 150 < ApplicationLogic.VIDEO_FILE_LIMIT)
    }
}

class ContractV2Test {
    @Test fun caseViewNotAcceptedIsNotReceipt() {
        val r = AppJson.decodeFromString(CaseResponse.serializer(),
            """{"case_id":"c1","status":"reconfirm_needed","evidence_state":"lost","ctype":"application","accepted":false,"status_label":"센터 재확인 필요 · 자료 소실 또는 만료","next_action":"…","retryable":false,"evidence_note":"","receipt_label":null,"received":[],"missing":[]}""")
        assertFalse(r.accepted); assertNull(r.receiptLabel); assertEquals("reconfirm_needed", r.status)
        val old = AppJson.decodeFromString(CaseResponse.serializer(), """{"case_id":"c1","status":"pending","receipt_label":"센터 접수 완료 · 기관 미제출"}""")
        assertFalse("accepted 필드가 없으면 성공으로 보지 않음", old.accepted)
    }

    @Test fun guideAndGuardianDecodeFromServer() {
        val samples = kotlinx.serialization.json.Json.parseToJsonElement(
            javaClass.classLoader!!.getResource("server_responses.json")!!.readText(Charsets.UTF_8)) as kotlinx.serialization.json.JsonObject
        val g = AppJson.decodeFromJsonElement(Guide.serializer(), samples.getValue("guide_renew"))
        assertEquals("renew", g.kind); assertTrue(g.documents.isNotEmpty()); assertTrue(g.documents.any { it.state == "check" })
        val n = AppJson.decodeFromJsonElement(GuardianNotice.serializer(), samples.getValue("guardian_blocked"))
        assertNull(n.message); assertNotNull(n.blocked); assertFalse(n.autoSend)
        val n2 = AppJson.decodeFromJsonElement(GuardianNotice.serializer(), samples.getValue("guardian_ok"))
        assertNotNull(n2.message)
        for (k in listOf("bykey_receiving_lost", "bykey_reconfirm", "part_pending")) {
            val c = AppJson.decodeFromJsonElement(CaseResponse.serializer(), samples.getValue(k))
            assertEquals(k, k == "part_pending", c.accepted)
        }
        val t = AppJson.decodeFromJsonElement(kr.kkudeok.app.model.TodayResponse.serializer(), samples.getValue("today_alerts"))
        assertTrue(t.visits.any { v -> v.alerts.any { it.kind == "renew" } })
    }
}
