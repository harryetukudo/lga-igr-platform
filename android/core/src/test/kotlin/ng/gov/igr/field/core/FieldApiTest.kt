package ng.gov.igr.field.core

import kotlinx.coroutines.test.runTest
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows

class FieldApiTest {
    private val server = MockWebServer()
    private lateinit var api: OkHttpFieldApi

    @BeforeEach fun up() { server.start(); api = OkHttpFieldApi(server.url("/").toString(), { "tok123" }) }
    @AfterEach fun down() = server.close()

    private fun reply(code: Int, body: String) = server.enqueue(MockResponse.Builder().code(code).body(body).build())

    @Test
    fun `bootstrap parses and ignores fields it does not know`() = runTest {
        reply(200, """{"server_time":"2026-12-19T09:00:00+01:00","lga":"Demo","receipt_public_key":"abc",
            "items":[{"code":"MKT_DAILY","name":"Daily","head_code":"DAILY_TICKET","basis":"flat","frequency":"daily",
            "asset_type":null,"amount_kobo":20000,"rate_bp":null,"min_kobo":0,"future_field":1}],
            "locations":[{"id":1,"name":"Main Market","kind":"market","parent_id":null}],"my_location_id":1,"new_thing":true}""")
        val b = api.bootstrap()
        assertEquals(20000L, b.items.single().amountKobo)
        val req = server.takeRequest()
        assertEquals("/api/v1/field/bootstrap", req.url.encodedPath)
        assertEquals("Bearer tok123", req.headers["Authorization"])
    }

    @Test
    fun `sync posts the device code and events`() = runTest {
        reply(200, """{"results":[{"client_uuid":"u1","status":"rejected","error":{"code":"bad_item","message":"Unknown item"}}]}""")
        val ev = EventFactory().registerPayer("individual", "Ada Eze")
        val r = api.sync(SyncRequest("DEV-AAAA-BBBB", listOf(ev.toWire())))
        assertEquals("bad_item", r.results.single().error!!.code)
        val body = server.takeRequest().body!!.utf8()
        assertTrue(body.contains("\"device_code\":\"DEV-AAAA-BBBB\"") && body.contains("\"kind\":\"register_payer\""), body)
    }

    @Test
    fun `server errors become typed exceptions`() = runTest {
        reply(401, """{"detail":{"code":"unauthenticated","message":"Session expired or invalid"}}""")
        assertTrue(assertThrows<ApiException> { api.bootstrap() }.isUnauthorized)
        reply(403, """{"detail":{"code":"device","message":"This device is not registered to you"}}""")
        assertTrue(assertThrows<ApiException> { api.sync(SyncRequest("D", emptyList())) }.isDeviceProblem)
        reply(500, "<html>oops</html>")
        assertEquals("http_500", assertThrows<ApiException> { api.bootstrap() }.detail.code)
    }

    @Test
    fun `login sends no token`() = runTest {
        reply(200, """{"token":"t","user":{"id":5,"username":"agent1","full_name":"Aminu Agent","role":"field_agent","location_id":2},"permissions":["field.sync"]}""")
        assertEquals("field_agent", api.login("agent1", "pw").user.role)
        assertEquals(null, server.takeRequest().headers["Authorization"])
    }
}
