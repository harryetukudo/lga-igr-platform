package ng.gov.igr.field.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import ng.gov.igr.field.core.ApiErrorDetail
import ng.gov.igr.field.core.EventFactory
import ng.gov.igr.field.core.EventResult
import ng.gov.igr.field.core.EventStatus
import ng.gov.igr.field.core.FieldApi
import ng.gov.igr.field.core.Item
import ng.gov.igr.field.core.PayerRef
import ng.gov.igr.field.core.QueuedEvent
import ng.gov.igr.field.core.SyncEngine
import ng.gov.igr.field.core.SyncRequest
import ng.gov.igr.field.core.SyncResponse
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.time.Clock
import java.time.Instant
import java.time.ZoneId

/**
 * The real Room database (SQLite, via Robolectric) with the real sync engine, against a server
 * that answers the way app/modules/field.py does. Covers what core's in-memory tests can't: the
 * SQL in the DAOs, ordering on disk, results copied into the agent's records, and the purge rules.
 */
@RunWith(RobolectricTestRunner::class)
// A plain Application: these tests need only a Context, not FieldApp's WorkManager schedule.
@Config(sdk = [35], application = android.app.Application::class)
class RoomQueueTest {
    private lateinit var db: FieldDb
    private var now = 1_800_000_000_000L
    private lateinit var store: RoomEventStore
    private val server = ScriptedServer()
    private var tick = 0L
    // A clock that moves a second per event, so capture order is unambiguous.
    private val factory = EventFactory(clock = object : Clock() {
        override fun getZone(): ZoneId = ZoneId.of("Africa/Lagos")
        override fun withZone(zone: ZoneId?) = this
        override fun instant(): Instant = Instant.ofEpochMilli(now + 1000 * tick++)
    })
    private val daily = Item("MKT_DAILY", "Daily market ticket", "MKT", "flat", "daily", amountKobo = 20_000)

    @Before fun open() {
        db = Room.inMemoryDatabaseBuilder(ApplicationProvider.getApplicationContext<Context>(), FieldDb::class.java)
            .allowMainThreadQueries().build()
        store = RoomEventStore(db) { now }
    }

    @After fun close() = db.close()

    private suspend fun capturePayer(name: String): QueuedEvent {
        val e = factory.registerPayer("individual", name, phone = "08031234567")
        store.enqueue(e, "Register: $name")
        db.records().upsertPayer(PayerEntity(e.clientUuid, null, null, name, "+2348031234567", "individual", null, true, now))
        return e
    }

    private suspend fun captureTicket(payer: QueuedEvent, name: String): QueuedEvent {
        val e = factory.issueBill(PayerRef.Local(payer.clientUuid), daily)
        store.enqueue(e, "Ticket: $name")
        db.records().insertTicket(TicketEntity(e.clientUuid, payer.clientUuid, name, daily.code, daily.name, 20_000, createdAt = now))
        return e
    }

    private fun sync() = runBlocking { SyncEngine(server, store, "DEV-TEST-0001").run() }

    @Test fun offlineRegistrationAndTicketSyncAndFillInServerNumbers() = runBlocking {
        val payer = capturePayer("Ada Eze")
        val ticket = captureTicket(payer, "Ada Eze")
        // Captured in reverse insertion order must not matter: the queue is ordered by capture time.
        assertEquals(listOf(payer.clientUuid, ticket.clientUuid), store.pending(10).map { it.clientUuid })

        val outcome = sync()
        assertEquals(SyncEngine.Outcome.Done(applied = 2, rejected = 0, waiting = 0), outcome)
        assertEquals(listOf("register_payer", "issue_bill"), server.received.map { it.kind })

        val p = db.records().payer(payer.clientUuid)!!
        assertEquals(501L, p.serverId)
        assertEquals("PY-000501", p.payerNo)
        val t = db.records().observeTickets(0).first().single()
        assertEquals("LG26-00000001-3", t.billRef)
        assertEquals(20_000L, t.amountKobo)
        assertEquals(EventStatus.SYNCED, store.status(ticket.clientUuid))
        assertEquals(QueueCounts(0, 0), db.events().observeCounts().first())

        // Sending again is harmless: nothing pending, nothing sent.
        server.received.clear()
        sync()
        assertTrue(server.received.isEmpty())
    }

    @Test fun rejectedRegistrationRejectsItsTicketWithAReason() = runBlocking {
        server.rejectNames += "Duplicate Trader"
        val bad = capturePayer("Duplicate Trader")
        val ticket = captureTicket(bad, "Duplicate Trader")
        val good = capturePayer("Bola Ade")

        val outcome = sync() as SyncEngine.Outcome.Done
        assertEquals(1, outcome.applied)
        assertEquals(2, outcome.rejected)

        val badRow = db.events().get(bad.clientUuid)!!
        assertEquals("REJECTED", badRow.status)
        assertEquals("duplicate_tin", badRow.errorCode)
        assertEquals("dependency_rejected", db.events().get(ticket.clientUuid)!!.errorCode)
        assertEquals("SYNCED", db.events().get(good.clientUuid)!!.status)
        assertEquals(QueueCounts(0, 2), db.events().observeCounts().first())
        // Both went up in one batch; the server's "unresolved" became a clear reason, in one sync.
        assertEquals(listOf(bad.clientUuid, ticket.clientUuid, good.clientUuid), server.received.map { it.clientUuid })

        // The agent can dismiss a rejected item from the queue.
        db.events().dismissRejected(ticket.clientUuid)
        assertNull(db.events().get(ticket.clientUuid))
    }

    @Test fun networkFailureLeavesEverythingPending() = runBlocking {
        val payer = capturePayer("Chinedu Obi")
        captureTicket(payer, "Chinedu Obi")
        server.failWith = java.io.IOException("no route to host")

        assertTrue(sync() is SyncEngine.Outcome.Offline)
        assertEquals(QueueCounts(2, 0), db.events().observeCounts().first())

        server.failWith = null
        assertEquals(SyncEngine.Outcome.Done(2, 0, 0), sync())
    }

    @Test fun purgeRemovesOldSyncedPersonalDataButNeverUnsyncedWork() = runBlocking {
        val day = 24 * 3600 * 1000L
        val synced = capturePayer("Old Synced")
        captureTicket(synced, "Old Synced")
        sync()
        val unsynced = capturePayer("Still Waiting")
        val unsyncedTicket = captureTicket(unsynced, "Still Waiting")
        val onlineOnly = PayerEntity("srv-77", 77, "PY-000077", "Looked Up Online", null, "individual", null, false, now)
        db.records().upsertPayer(onlineOnly)

        now += 40 * day
        val records = db.records()
        assertEquals(1, records.purgeTickets(now - 7 * day))
        assertEquals(2, db.events().purgeSynced(now - 7 * day))     // the registration and its ticket
        // The synced payer's ticket is gone, so the payer can go too; the online lookup as well.
        assertEquals(2, records.purgePayers(now - 30 * day))

        assertNull(records.payer(synced.clientUuid))
        assertNull(records.payer("srv-77"))
        assertNotNull(records.payer(unsynced.clientUuid))
        assertEquals(listOf(unsyncedTicket.clientUuid), records.observeTickets(0).first().map { it.clientUuid })
        assertEquals(QueueCounts(2, 0), db.events().observeCounts().first())
    }

    @Test fun searchFindsByNamePhoneAndPayerNumber() = runBlocking {
        val e = capturePayer("Ngozi Market Stores")
        sync()
        val r = db.records()
        assertEquals(e.clientUuid, r.searchPayers("market").first().single().key)
        assertEquals(e.clientUuid, r.searchPayers("+234803").first().single().key)
        assertEquals(e.clientUuid, r.searchPayers("py-000501").first().single().key)
        assertTrue(r.searchPayers("nobody").first().isEmpty())
    }
}

/** Answers like the platform's /api/v1/field/sync, including "unresolved" for unknown dependencies. */
private class ScriptedServer : FieldApi {
    val received = mutableListOf<ng.gov.igr.field.core.WireEvent>()
    val rejectNames = mutableSetOf<String>()
    var failWith: Exception? = null
    private val payers = mutableMapOf<String, Long>()
    private var bills = 0

    override suspend fun login(username: String, password: String) = error("unused")
    override suspend fun bootstrap() = error("unused")
    override suspend fun searchPayers(query: String) = error("unused")

    override suspend fun sync(request: SyncRequest): SyncResponse {
        failWith?.let { throw it }
        assertEquals("DEV-TEST-0001", request.deviceCode)
        return SyncResponse(request.events.map { e ->
            received += e
            fun field(k: String) = (e.payload[k] as? JsonPrimitive)?.contentOrNull
            when (e.kind) {
                "register_payer" -> if (field("name") in rejectNames) {
                    EventResult(e.clientUuid, "rejected", error = ApiErrorDetail("duplicate_tin", "Tax ID already registered"))
                } else {
                    val id = 501L + payers.size
                    payers[e.clientUuid] = id
                    EventResult(e.clientUuid, "applied", buildJsonObject {
                        put("payer_id", id); put("payer_no", "PY-%06d".format(id))
                    })
                }
                "issue_bill" -> if (field("payer_client_uuid")?.let { it !in payers } == true) {
                    EventResult(e.clientUuid, "rejected", error = ApiErrorDetail("unresolved", "payer not synced yet"))
                } else {
                    bills++
                    EventResult(e.clientUuid, "applied", buildJsonObject {
                        put("bill_ref", "LG26-%08d-3".format(bills)); put("amount_kobo", 20_000)
                    })
                }
                else -> EventResult(e.clientUuid, "applied", buildJsonObject {})
            }
        })
    }
}
