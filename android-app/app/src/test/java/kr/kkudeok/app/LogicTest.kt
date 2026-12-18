package kr.kkudeok.app

import kr.kkudeok.app.data.OutboxItem
import kr.kkudeok.app.logic.*
import kr.kkudeok.app.model.AppJson
import kr.kkudeok.app.model.Minutes
import kr.kkudeok.app.model.Welfare
import org.junit.Assert.*
import org.junit.Test

class MinutesTest {
    @Test fun diffMessages() {
        assertEquals("15분 더 입력하세요", MinutesLogic.diffMessage(60, Minutes(20, 10, 5, 5, 5)))
        assertEquals("10분 초과했어요. 줄여 주세요", MinutesLogic.diffMessage(60, Minutes(30, 10, 10, 10, 10)))
        assertNull(MinutesLogic.diffMessage(60, Minutes(20, 10, 10, 10, 10)))
    }
    @Test fun totalFloorsToMinutes() {
        assertEquals(90, MinutesLogic.totalMinutes(0, 90 * 60_000L + 59_000))
        assertEquals(0, MinutesLogic.totalMinutes(10, 5))
    }
    @Test fun demoAllocateMatchesTotal() {
        for (t in listOf(1, 7, 60, 91, 180)) assertEquals(t, MinutesLogic.demoAllocate(t).total())
    }
}

class LocalRulesTest {
    private val memo = "어제 화장실에서 넘어질 뻔했고 손잡이가 없어서 불안하다고 하심. 최근 3일간 식사를 절반만 드심. 아드님이 해외출장으로 한 달간 방문이 어렵고 보일러도 고장 나서 집이 추웠음."
    @Test fun detectsTopicsFromExampleMemo() {
        val a = LocalRules.analyze(1, memo, 0)
        val topics = a.topics.map { it.topic }.toSet()
        assertTrue(topics.containsAll(listOf("fall", "meal", "home", "care", "mood")))
        a.topics.forEach { assertTrue("근거는 원문 구절이어야 함", memo.contains(it.evidence)) }
        assertEquals("worse", a.topics.first { it.topic == "meal" }.status)
        assertTrue(a.summary.startsWith("로컬 규칙 정리"))
        assertTrue(a.specialNote.length <= 180)
    }
    @Test fun emptyMemoKeepsHandoverMessage() {
        val a = LocalRules.analyze(2, "", 0)
        assertTrue(a.topics.isEmpty())
        assertTrue(a.summary.contains("이전 미해결"))
    }
    @Test fun resolvedStatus() {
        val a = LocalRules.analyze(3, "보일러는 어제 고쳤음.", 0)
        assertEquals("resolved", a.topics.first { it.topic == "home" }.status)
    }
}

class OutboxTest {
    private fun item(id: String, kind: String = "inquiry", v: String = "v1") = OutboxItem(id, kind, v, "l", "{}", 0)
    @Test fun sameKeyIsNotDuplicated() {
        var list = OutboxLogic.enqueue(emptyList(), item("k1"))
        list = OutboxLogic.enqueue(list, item("k1"))
        list = OutboxLogic.enqueue(list, item("k2"))
        assertEquals(listOf("k1", "k2"), list.map { it.id })
    }
    @Test fun latestMemoReplacesOlderForSameVisit() {
        var list = OutboxLogic.enqueueLatestMemo(emptyList(), item("memo-1-1", "memo", "v1"))
        list = OutboxLogic.enqueueLatestMemo(list, item("memo-2-1", "memo", "v2"))
        list = OutboxLogic.enqueueLatestMemo(list, item("memo-1-2", "memo", "v1"))
        assertEquals(setOf("memo-2-1", "memo-1-2"), list.map { it.id }.toSet())
    }
    @Test fun attemptMarksAttention() {
        val l = OutboxLogic.markAttempt(listOf(item("a")), "a", "거절", true)
        assertEquals("attention", l[0].status); assertEquals(1, l[0].attempts)
        assertTrue(OutboxLogic.remove(l, "a").isEmpty())
    }
}

class ConsentRulesTest {
    private val ok = ConsentRules.Times(1, 2, 3, 4, 5, 6, 7, 8, 9)
    @Test fun validOrder() = assertTrue(ConsentRules.orderViolations(ok).isEmpty())
    @Test fun missingTimes() = assertTrue(ConsentRules.orderViolations(ok.copy(share = null)).isNotEmpty())
    @Test fun signAfterRecordingEndIsRejected() =
        assertTrue(ConsentRules.orderViolations(ok.copy(signed = 9, recEnd = 8, share = 10)).any { it.contains("녹화 종료 후") })
    @Test fun videoConsentBeforeRecordConsentIsRejected() =
        assertTrue(ConsentRules.orderViolations(ok.copy(recordCaregiver = 1, recordElder = 2)).any { it.contains("어르신 허락보다") })
    @Test fun evidenceExpiresAfter30Min() {
        assertTrue(ConsentRules.isEvidenceValid(0, 30 * 60_000L))
        assertFalse(ConsentRules.isEvidenceValid(0, 30 * 60_000L + 1))
        assertFalse(ConsentRules.isEvidenceValid(null, 0))
    }
    @Test fun submitBlocks() {
        assertNotNull(ConsentRules.canSubmit("hold", 1, false, false, 0, 1))
        assertNotNull(ConsentRules.canSubmit("agree", null, false, false, 0, 1))
        assertNotNull(ConsentRules.canSubmit("agree", 1, true, false, 0, 1))
        assertNotNull(ConsentRules.canSubmit("agree", 1, false, true, 0, 1))
        assertNotNull(ConsentRules.canSubmit("agree", 1, false, false, 0, 31 * 60_000L))
        assertNull(ConsentRules.canSubmit("agree", 1, false, false, 0, 1))
    }
}

class WelfareJsonTest {
    @Test fun parsesSampleWithUnknownFields() {
        val json = """
        {"reason_line":"오늘 기록에서 식사 공백이 확인됐어요","memo_version":2,"extra_field":true,
         "today_needs":[{"need_key":"meal","help_item":"도시락 지원","label":"식사","ledger":{"status":"providing","label":"제공 중"},
            "blocked":null,"linked_programs":[{"source":"local","code":"WLF-NEW-9","name":"주말 대체식"}]},
            {"need_key":"renew","help_item":"장기요양 인정 갱신","label":"장기요양 인정 갱신","renew":{"expiry":"2027-02-15","d_day":58}}],
         "status_checks":[],
         "ai":{"status":"success","data_basis":{"fetched_at":"2026-12-19T09:00:00+09:00","source":"central+local","mode":"mock"},
               "counts":{"central_count":3,"sent_unique":5},
               "candidates":[{"source":"local","code":"WLF-NEW-9","name":"주말 대체식","record":0,"evidence":"토요일과 일요일에는 점심을 거르세요",
                  "missing_facts":["거주기간"],"conditions":[{"kind":"required","text":"65세 이상","verdict":"met"}],
                  "meal_days":{"existing":["월","수","금"],"needed":["토","일"],"candidate":["월","화","수","목","금","토","일"],"overlap":["월","수","금"],"fillable":["토","일"]}}],
               "extra_check":[],"mismatch":[],"statement_check":[],"detail_unverified":[],"seoul_meal_notice":null},
         "checklist":{"first":[{"no":2,"title":"본인 신청과 가족 연락 방법 확인","evidence":[{"visit_date":"오늘","quote":"해외출장"}]}],"also":[],"done":[]}}
        """.trimIndent()
        val w = AppJson.decodeFromString(Welfare.serializer(), json)
        assertEquals(2, w.todayNeeds.size)
        assertEquals(58, w.todayNeeds[1].renew?.dDay)
        assertEquals("WLF-NEW-9", w.ai.candidates[0].code)
        assertEquals(listOf("토", "일"), w.ai.candidates[0].mealDays?.fillable)
        assertEquals(2, w.checklist.first[0].no)
        assertNull(w.ai.seoulMealNotice)
    }
}
