package ng.gov.igr.field.data

import androidx.room.withTransaction
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import ng.gov.igr.field.core.AmountEstimator
import ng.gov.igr.field.core.ApiException
import ng.gov.igr.field.core.AssetRef
import ng.gov.igr.field.core.Bootstrap
import ng.gov.igr.field.core.EventFactory
import ng.gov.igr.field.core.FieldApi
import ng.gov.igr.field.core.FieldJson
import ng.gov.igr.field.core.Item
import ng.gov.igr.field.core.Location
import ng.gov.igr.field.core.Money
import ng.gov.igr.field.core.PayerRef
import ng.gov.igr.field.core.ReceiptVerifier
import ng.gov.igr.field.core.SyncEngine
import ng.gov.igr.field.core.Phone
import java.io.IOException
import java.time.LocalDate
import java.time.ZoneId
import java.util.concurrent.TimeUnit

class UserMessage(message: String) : Exception(message)

/** Everything the screens do goes through here. Capture always works offline; only sync needs a network. */
class Repository(
    private val api: FieldApi,
    private val db: FieldDb,
    private val store: RoomEventStore,
    private val secure: SecureStore,
    private val factory: EventFactory = EventFactory(),
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val records = db.records()
    private val syncLock = Mutex()
    @Volatile private var cachedBootstrap: Bootstrap? = null

    val deviceCode get() = secure.deviceCode
    val agent get() = secure.agent
    val hasToken get() = secure.token != null

    // ---------------------------------------------------------------- session
    suspend fun login(username: String, password: String) {
        val previous = secure.agent
        val waiting = store.pending(1).isNotEmpty()
        if (previous != null && waiting && !previous.username.equals(username.trim(), ignoreCase = true)) {
            throw UserMessage("${previous.fullName} has work waiting to upload on this phone. " +
                "They must sign in and sync before anyone else can use it.")
        }
        val r = try {
            api.login(username.trim(), password)
        } catch (e: ApiException) {
            throw UserMessage(if (e.status == 401) "Wrong username or password" else e.detail.message)
        } catch (e: IOException) {
            throw UserMessage("No connection to the revenue office. Signing in needs network once.")
        }
        if (r.user.role != "field_agent") throw UserMessage("This app is for field agents. Use the web portal.")
        if (previous != null && previous.id != r.user.id) records.wipePersonalData()   // new agent on a reissued phone
        secure.token = r.token
        secure.agent = SecureStore.Agent(r.user.id, r.user.username, r.user.fullName, r.user.locationId)
        refreshBootstrap()
    }

    /** Signing out keeps unsent work on the phone; the same agent uploads it after signing in again. */
    fun signOut() { secure.token = null }

    // ---------------------------------------------------------------- reference data
    suspend fun bootstrap(): Bootstrap? = cachedBootstrap ?: records.kv(KV_BOOTSTRAP)
        ?.let { FieldJson.decodeFromString(Bootstrap.serializer(), it) }?.also { cachedBootstrap = it }

    suspend fun refreshBootstrap(): Bootstrap {
        val b = api.bootstrap()
        records.putKv(KvEntity(KV_BOOTSTRAP, FieldJson.encodeToString(Bootstrap.serializer(), b)))
        records.putKv(KvEntity(KV_BOOTSTRAP_AT, now().toString()))
        cachedBootstrap = b
        return b
    }

    suspend fun items(): List<Item> = bootstrap()?.items.orEmpty()
    suspend fun locations(): List<Location> = bootstrap()?.locations.orEmpty()

    // ---------------------------------------------------------------- capture (offline)
    suspend fun registerPayer(payerType: String, name: String, phone: String?, tin: String?, address: String?,
                              locationId: Long?, consentSms: Boolean): PayerEntity {
        val e = factory.registerPayer(payerType, name, phone, tin, address, locationId, consentSms)
        val payer = PayerEntity(e.clientUuid, null, null, e.payload.str("name")!!, Phone.normalise(phone), payerType,
            locationId, registeredHere = true, createdAt = now())
        db.runInTransactionSuspend {
            store.enqueue(e, "Register ${payer.name}")
            records.upsertPayer(payer)
        }
        return payer
    }

    suspend fun registerAsset(payer: PayerEntity, assetType: String, identifier: String, description: String?,
                              assessedValueKobo: Long?, units: Double?, locationId: Long?, lat: Double?, lng: Double?): AssetEntity {
        val e = factory.registerAsset(ref(payer), assetType, identifier, description, assessedValueKobo, units, locationId, lat, lng)
        val asset = AssetEntity(e.clientUuid, payer.key, null, assetType, e.payload.str("identifier")!!, now())
        db.runInTransactionSuspend {
            store.enqueue(e, "Register $assetType ${asset.identifier} for ${payer.name}")
            records.insertAsset(asset)
        }
        return asset
    }

    suspend fun assetsOf(payer: PayerEntity) = records.assetsOf(payer.key)

    suspend fun issueTicket(payer: PayerEntity, item: Item, asset: AssetEntity?, days: Int): TicketEntity {
        val assetRef = asset?.let { a -> a.serverId?.let { AssetRef.Server(it) } ?: AssetRef.Local(a.key) }
        val e = factory.issueBill(ref(payer), item, assetRef, days = days)
        val estimate = (AmountEstimator.estimate(item, days) as? AmountEstimator.Estimate.Known)?.kobo
        val t = TicketEntity(e.clientUuid, payer.key, payer.name, item.code, item.name, estimate, createdAt = now())
        db.runInTransactionSuspend {
            store.enqueue(e, "${item.name}: ${payer.name}" + (estimate?.let { " (${Money.naira(it)})" } ?: ""))
            records.insertTicket(t)
        }
        return t
    }

    data class Inspection(val verdict: ReceiptVerifier.Verdict?, val paidToday: Boolean?)

    /** Verifies offline with the cached public key, and records the inspection for upload. */
    suspend fun inspect(qr: String?, locationId: Long?): Inspection {
        val key = bootstrap()?.receiptPublicKey ?: throw UserMessage("Sign in once with network to load the receipt key.")
        val verdict = qr?.let { ReceiptVerifier(key).verify(it) }
        val genuine = (verdict as? ReceiptVerifier.Verdict.Genuine)?.receipt
        val paidToday = genuine?.paidOn(LocalDate.now(ReceiptVerifier.LAGOS))
        val e = factory.inspection(qr, verdict, locationId)
        db.runInTransactionSuspend {
            store.enqueue(e, "Inspection: " + (genuine?.let { "${it.receiptNo} ${it.payer}" } ?: e.payload.str("result")!!))
            records.insertInspection(InspectionEntity(e.clientUuid, e.payload.str("result")!!, genuine?.receiptNo,
                genuine?.payer, genuine?.amountKobo, paidToday, createdAt = now()))
        }
        return Inspection(verdict, paidToday)
    }

    // ---------------------------------------------------------------- payers
    fun searchLocal(q: String): Flow<List<PayerEntity>> = records.searchPayers(q.trim())

    /** Looks up office records (needs network). Results are kept on the phone for offline billing. */
    suspend fun searchOnline(q: String): Int {
        if (q.trim().length < 2) throw UserMessage("Type at least 2 letters, a payer number or a phone number")
        val found = try {
            api.searchPayers(q.trim())
        } catch (e: ApiException) {
            if (e.isUnauthorized) throw UserMessage("Sign in again to search office records") else throw UserMessage(e.detail.message)
        } catch (e: IOException) {
            throw UserMessage("No network. You can still register the trader as new.")
        }
        records.upsertPayers(found.filter { it.status == "active" }.map {
            PayerEntity("srv-${it.id}", it.id, it.payerNo, it.name, it.phone, it.payerType, it.locationId, false, now())
        })
        return found.size
    }

    private fun ref(p: PayerEntity): PayerRef = p.serverId?.let { PayerRef.Server(it) } ?: PayerRef.Local(p.key)

    // ---------------------------------------------------------------- sync
    suspend fun sync(): SyncEngine.Outcome = syncLock.withLock {
        if (secure.token == null) return SyncEngine.Outcome.NeedsLogin(0)
        val out = SyncEngine(api, store, secure.deviceCode).run()
        when (out) {
            is SyncEngine.Outcome.Done -> {
                records.putKv(KvEntity(KV_LAST_SYNC, now().toString()))
                // Refresh rates and the receipt key about once a day.
                val at = records.kv(KV_BOOTSTRAP_AT)?.toLongOrNull() ?: 0
                if (now() - at > TimeUnit.HOURS.toMillis(12)) runCatching { refreshBootstrap() }
                purgeOld()
            }
            is SyncEngine.Outcome.NeedsLogin -> secure.token = null
            else -> {}
        }
        out
    }

    /** Personal data is kept on the phone only while it is useful to the agent (NDPA minimisation). */
    suspend fun purgeOld() {
        val day = TimeUnit.DAYS.toMillis(1)
        db.runInTransactionSuspend {
            records.purgeTickets(now() - 7 * day)
            records.purgeInspections(now() - 7 * day)
            records.purgeAssets(now() - 30 * day)
            records.purgePayers(now() - 30 * day)
            db.events().purgeSynced(now() - 7 * day)
        }
    }

    suspend fun dismissRejected(clientUuid: String) = db.events().dismissRejected(clientUuid)

    // ---------------------------------------------------------------- observation for screens
    fun queue() = db.events().observeQueue()
    fun counts() = db.events().observeCounts().map { it ?: QueueCounts(0, 0) }
    fun lastSync() = records.observeKv(KV_LAST_SYNC).map { it?.toLongOrNull() }
    private fun startOfToday() = LocalDate.now().atStartOfDay(ZoneId.systemDefault()).toInstant().toEpochMilli()
    fun ticketsToday() = records.observeTickets(startOfToday())
    fun inspectionsToday() = records.observeInspections(startOfToday())
    fun registeredToday() = records.observeRegistered(startOfToday())

    private fun kotlinx.serialization.json.JsonObject.str(k: String) =
        (this[k] as? kotlinx.serialization.json.JsonPrimitive)?.content

    companion object {
        const val KV_BOOTSTRAP = "bootstrap"
        const val KV_BOOTSTRAP_AT = "bootstrap_at"
        const val KV_LAST_SYNC = "last_sync"
    }
}

/** Room's suspending transaction, named plainly. */
suspend fun <T> FieldDb.runInTransactionSuspend(block: suspend () -> T): T = withTransaction(block)
