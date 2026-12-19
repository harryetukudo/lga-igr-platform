package ng.gov.igr.field.core

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertInstanceOf
import java.io.IOException
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset

class MemoryStore : EventStore {
    val events = linkedMapOf<String, QueuedEvent>()
    fun add(vararg e: QueuedEvent) = e.forEach { events[it.clientUuid] = it }
    override suspend fun pending(limit: Int) =
        events.values.filter { it.status == EventStatus.PENDING }.sortedBy { it.capturedAt }.take(limit)
    override suspend fun status(clientUuid: String) = events[clientUuid]?.status
    override suspend fun markSynced(clientUuid: String, result: JsonElement?) {
        events.computeIfPresent(clientUuid) { _, e -> e.copy(status = EventStatus.SYNCED, result = result, error = null) }
    }
    override suspend fun markRejected(clientUuid: String, error: ApiErrorDetail) {
        events.computeIfPresent(clientUuid) { _, e -> e.copy(status = EventStatus.REJECTED, error = error) }
    }
    override suspend fun markRetry(clientUuid: String, error: ApiErrorDetail?) {
        events.computeIfPresent(clientUuid) { _, e -> e.copy(attempts = e.attempts + 1, error = error) }
    }
}

/** A fake server with the same idempotency and dependency behaviour as the real one. */
class FakeServer : FieldApi {
    val applied = mutableMapOf<String, JsonElement>()
    val rejectNames = mutableSetOf<String>()
    var failWith: Exception? = null
    var calls = 0
    val batchSizes = mutableListOf<Int>()

    override suspend fun login(username: String, password: String) = error("unused")
    override suspend fun bootstrap() = error("unused")
    override suspend fun searchPayers(query: String) = error("unused")

    override suspend fun sync(request: SyncRequest): SyncResponse {
        calls++
        failWith?.let { throw it }
        batchSizes += request.events.size
        return SyncResponse(request.events.sortedBy { it.capturedAt }.map { e ->
            applied[e.clientUuid]?.let { return@map EventResult(e.clientUuid, "already_applied", it) }
            val dep = e.payload.str("payer_client_uuid")
            when {
                dep != null && dep !in applied ->
                    EventResult(e.clientUuid, "rejected", error = ApiErrorDetail("unresolved", "sync registration first"))
                e.payload.str("name") in rejectNames ->
                    EventResult(e.clientUuid, "rejected", error = ApiErrorDetail("duplicate_tin", "Tax ID already registered"))
                else -> {
                    val r = buildJsonObject { put("ok", e.clientUuid); if (e.kind == "register_payer") put("payer_no", "P${applied.size}") }
                    applied[e.clientUuid] = r
                    EventResult(e.clientUuid, "applied", r)
                }
            }
        })
    }
}

class SyncEngineTest {
    private var t = 0L
    private var n = 0
    private fun factory() = EventFactory(Clock.fixed(Instant.parse("2026-12-19T08:00:00Z").plusSeconds(t++), ZoneOffset.UTC)) { "e${++n}" }
    private val item = Item("MKT_DAILY", "Daily", "DAILY_TICKET", "flat", "daily", amountKobo = 20000)

    @Test
    fun `registration and its bill go up together and record results`() = runTest {
        val store = MemoryStore(); val api = FakeServer()
        val p = factory().registerPayer("individual", "Ada Eze")
        val b = factory().issueBill(PayerRef.Local(p.clientUuid), item)
        store.add(b, p)   // inserted out of order on purpose
        val out = SyncEngine(api, store, "DEV-TEST-0001").run()
        assertEquals(SyncEngine.Outcome.Done(applied = 2, rejected = 0, waiting = 0), out)
        assertEquals("P0", Results.payerNo(store.events[p.clientUuid]!!.result))
    }

    @Test
    fun `sending twice is harmless`() = runTest {
        val store = MemoryStore(); val api = FakeServer()
        val p = factory().registerPayer("individual", "Ada Eze")
        store.add(p)
        SyncEngine(api, store, "D").run()
        store.add(p.copy())                      // e.g. app killed before it saved the result
        val out = SyncEngine(api, store, "D").run()
        assertEquals(SyncEngine.Outcome.Done(1, 0, 0), out)
        assertEquals(1, api.applied.size)
    }

    @Test
    fun `bill whose payer is rejected in the same batch is rejected in the same run`() = runTest {
        val store = MemoryStore(); val api = FakeServer().apply { rejectNames += "Dup Person" }
        val p = factory().registerPayer("individual", "Dup Person")
        val b = factory().issueBill(PayerRef.Local(p.clientUuid), item)
        store.add(p, b)
        val out = SyncEngine(api, store, "D").run()
        assertEquals(EventStatus.REJECTED, store.events[p.clientUuid]!!.status)
        assertEquals(EventStatus.REJECTED, store.events[b.clientUuid]!!.status)
        assertEquals("dependency_rejected", store.events[b.clientUuid]!!.error!!.code)
        assertEquals(SyncEngine.Outcome.Done(0, 2, 0), out)
    }

    @Test
    fun `bill captured after its payer was rejected is rejected without being sent`() = runTest {
        val store = MemoryStore(); val api = FakeServer().apply { rejectNames += "Dup Person" }
        val p = factory().registerPayer("individual", "Dup Person")
        store.add(p)
        SyncEngine(api, store, "D").run()
        val b = factory().issueBill(PayerRef.Local(p.clientUuid), item)
        store.add(b)
        val callsBefore = api.calls
        val out = SyncEngine(api, store, "D").run()
        assertEquals(SyncEngine.Outcome.Done(0, 1, 0), out)
        assertEquals("dependency_rejected", store.events[b.clientUuid]!!.error!!.code)
        assertEquals(callsBefore, api.calls)
    }

    @Test
    fun `bill waiting on a payer from another phone stays pending without looping`() = runTest {
        val store = MemoryStore(); val api = FakeServer()
        store.add(factory().issueBill(PayerRef.Local("registered-elsewhere"), item))
        val out = SyncEngine(api, store, "D").run()
        assertEquals(SyncEngine.Outcome.Done(0, 0, 1), out)
        assertEquals(1, api.calls)
    }

    @Test
    fun `large queues go in batches`() = runTest {
        val store = MemoryStore(); val api = FakeServer()
        repeat(250) { store.add(factory().registerPayer("individual", "Trader $it")) }
        val out = SyncEngine(api, store, "D", batchSize = 100).run()
        assertEquals(SyncEngine.Outcome.Done(250, 0, 0), out)
        assertEquals(listOf(100, 100, 50), api.batchSizes)
    }

    @Test
    fun `no network, expired login and unknown device keep everything pending`() = runTest {
        for ((err, expected) in listOf(
            IOException("timeout") to SyncEngine.Outcome.Offline::class,
            ApiException(401, ApiErrorDetail("unauthenticated", "expired")) to SyncEngine.Outcome.NeedsLogin::class,
            ApiException(403, ApiErrorDetail("device", "not yours")) to SyncEngine.Outcome.DeviceNotRegistered::class,
            ApiException(502, ApiErrorDetail("http_502", "bad gateway")) to SyncEngine.Outcome.ServerProblem::class,
        )) {
            val store = MemoryStore(); val api = FakeServer().apply { failWith = err }
            store.add(factory().registerPayer("individual", "Ada Eze"))
            val out = SyncEngine(api, store, "D").run()
            assertEquals(expected, out::class)
            assertEquals(1, store.pending(10).size)
        }
    }
}
