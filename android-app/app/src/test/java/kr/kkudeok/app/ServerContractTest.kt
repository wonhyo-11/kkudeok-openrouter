package kr.kkudeok.app

import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kr.kkudeok.app.model.*
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** 백엔드 테스트 서버에서 실제로 받은 응답(server_responses.json)을 앱 모델이 그대로 읽는지 확인합니다. */
class ServerContractTest {
    private val samples: JsonObject = Json.parseToJsonElement(
        javaClass.classLoader!!.getResource("server_responses.json")!!.readText(Charsets.UTF_8)) as JsonObject

    private fun <T> all(name: String, ser: KSerializer<T>): List<T> =
        samples.getValue(name).jsonArray.map { Json { ignoreUnknownKeys = true }.decodeFromJsonElement(ser, it) }

    @Test fun loginCenterIdIsString() {
        val r = all("login", LoginResponse.serializer()).single()
        // Never commit session credentials copied from a test server.
        assertTrue("Replace captured tokens with DEMO_ONLY", r.token == "DEMO_ONLY")
        assertEquals("ct-1", r.centerId)
        assertEquals("caregiver", r.role)
    }

    @Test fun everyAppResponseDecodesWithStrictTypes() {
        val map: Map<String, KSerializer<*>> = mapOf(
            "meta" to Meta.serializer(), "today" to TodayResponse.serializer(), "visit" to VisitDetail.serializer(),
            "memo" to MemoResponse.serializer(), "analysis" to Analysis.serializer(), "topics" to Analysis.serializer(),
            "welfare" to Welfare.serializer(), "progsearch" to ProgramSearchResponse.serializer(),
            "clsearch" to ChecklistSearchResponse.serializer(), "inquiry" to CaseResponse.serializer(),
            "cases" to VisitCasesResponse.serializer(), "bykey" to CaseResponse.serializer(), "start" to StartResponse.serializer(),
            "end" to EndResponse.serializer(), "end_err" to ApiError.serializer(), "field" to ApiError.serializer(),
            "application" to CaseResponse.serializer(), "part" to CaseResponse.serializer(), "caseaction" to CaseResponse.serializer(),
        )
        map.forEach { (k, ser) -> assertTrue(k, all(k, ser).isNotEmpty()) }
        val w = all("welfare", Welfare.serializer())
        assertEquals("L-WKND", w.first { it.ai.status == "success" }.ai.candidates.single().code)
        val cl = all("welfare", Welfare.serializer()).flatMap { it.checklist.first }.flatMap { it.evidence }
        assertTrue(cl.any { it.record != null })
        val v = all("end", EndResponse.serializer()).single().visit
        assertEquals(1, v.answers.single().rqVersion)
        assertEquals("already_ended", all("end_err", ApiError.serializer()).single().error)
    }
}
