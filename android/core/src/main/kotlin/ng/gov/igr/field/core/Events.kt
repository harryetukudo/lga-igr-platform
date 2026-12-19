package ng.gov.igr.field.core

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.time.Clock
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.UUID

/** The four things an agent can do offline. Names match the server's event kinds. */
enum class EventKind(val wire: String) {
    REGISTER_PAYER("register_payer"),
    REGISTER_ASSET("register_asset"),
    ISSUE_BILL("issue_bill"),
    INSPECTION("inspection");

    companion object {
        fun fromWire(s: String) = entries.first { it.wire == s }
    }
}

enum class EventStatus { PENDING, SYNCED, REJECTED }

/** Something captured on the device, waiting to be (or already) applied by the server. */
data class QueuedEvent(
    val clientUuid: String,
    val kind: EventKind,
    val capturedAt: OffsetDateTime,
    val payload: JsonObject,
    val status: EventStatus = EventStatus.PENDING,
    val attempts: Int = 0,
    val error: ApiErrorDetail? = null,
    val result: JsonElement? = null,
) {
    fun toWire() = WireEvent(clientUuid, kind.wire, capturedAt.format(DateTimeFormatter.ISO_OFFSET_DATE_TIME), payload)

    /** Client UUIDs of earlier events this one needs the server to have applied first. */
    fun dependsOn(): List<String> =
        listOfNotNull(payload.str("payer_client_uuid"), payload.str("asset_client_uuid"))
}

internal fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull

/** A payer known to the server (by id) or registered on this device and maybe not synced yet. */
sealed interface PayerRef {
    data class Server(val id: Long) : PayerRef
    data class Local(val clientUuid: String) : PayerRef
}

sealed interface AssetRef {
    data class Server(val id: Long) : AssetRef
    data class Local(val clientUuid: String) : AssetRef
}

/**
 * Builds validated events. Everything the agent typed is checked here, on the device, so a
 * mistake is caught while the trader is still standing there rather than hours later at sync.
 */
class EventFactory(
    private val clock: Clock = Clock.systemDefaultZone(),
    private val newId: () -> String = { UUID.randomUUID().toString() },
) {
    private fun now() = OffsetDateTime.now(clock).truncatedTo(ChronoUnit.SECONDS)

    private fun event(kind: EventKind, payload: JsonObject) = QueuedEvent(newId(), kind, now(), payload)

    fun registerPayer(
        payerType: String,
        name: String,
        phone: String? = null,
        tin: String? = null,
        address: String? = null,
        locationId: Long? = null,
        consentSms: Boolean = true,
    ): QueuedEvent {
        require(payerType in PAYER_TYPES) { "bad payer type" }
        val n = name.trim().replace(Regex("\\s+"), " ")
        if (n.length < 2) throw ValidationException("name", "Enter the trader's full name or business name")
        if (n.length > 200) throw ValidationException("name", "Name is too long")
        val p = Phone.normalise(phone)
        val t = tin?.trim()?.takeIf { it.isNotEmpty() }
        if (t != null && !TIN.matches(t)) throw ValidationException("tin", "Tax ID should be 8 to 13 digits")
        return event(EventKind.REGISTER_PAYER, buildJsonObject {
            put("payer_type", payerType)
            put("name", n)
            p?.let { put("phone", it) }
            t?.let { put("tin", it) }
            address?.trim()?.takeIf { it.isNotEmpty() }?.let { put("address", it) }
            locationId?.let { put("location_id", it) }
            put("consent_sms", consentSms)
        })
    }

    fun registerAsset(
        payer: PayerRef,
        assetType: String,
        identifier: String,
        description: String? = null,
        assessedValueKobo: Long? = null,
        units: Double? = null,
        locationId: Long? = null,
        lat: Double? = null,
        lng: Double? = null,
    ): QueuedEvent {
        require(assetType in ASSET_TYPES) { "bad asset type" }
        val id = identifier.trim().uppercase()
        if (id.isEmpty() || id.length > 80) throw ValidationException("identifier", "Enter the plate, shop or property number")
        if (assessedValueKobo != null && assessedValueKobo <= 0) throw ValidationException("value", "Assessed value must be positive")
        if (units != null && units <= 0) throw ValidationException("units", "Units must be positive")
        Geo.check(lat, lng)
        return event(EventKind.REGISTER_ASSET, buildJsonObject {
            putPayer(payer)
            put("asset_type", assetType)
            put("identifier", id)
            description?.trim()?.takeIf { it.isNotEmpty() }?.let { put("description", it) }
            put("attributes", buildJsonObject {
                assessedValueKobo?.let { put("assessed_value_kobo", it) }
                units?.let { put("units", it) }
            })
            locationId?.let { put("location_id", it) }
            lat?.let { put("lat", Math.round(it * 1e6) / 1e6) }
            lng?.let { put("lng", Math.round(it * 1e6) / 1e6) }
        })
    }

    fun issueBill(payer: PayerRef, item: Item, asset: AssetRef? = null, periodStart: LocalDate? = null, days: Int = 1): QueuedEvent {
        if (item.assetType != null && asset == null) {
            throw ValidationException("asset", "${item.name} must be billed against a ${item.assetType}")
        }
        if (days !in 1..31) throw ValidationException("days", "Days must be between 1 and 31")
        val start = periodStart ?: now().toLocalDate()
        if (start.isAfter(now().toLocalDate().plusDays(31))) throw ValidationException("period", "Period starts too far ahead")
        return event(EventKind.ISSUE_BILL, buildJsonObject {
            putPayer(payer)
            put("item_code", item.code)
            when (asset) {
                is AssetRef.Server -> put("asset_id", asset.id)
                is AssetRef.Local -> put("asset_client_uuid", asset.clientUuid)
                null -> {}
            }
            put("period_start", start.toString())
            put("days", days)
        })
    }

    /** Records an inspection. `result` is what the agent saw: valid, invalid or no_receipt. */
    fun inspection(qr: String?, verdict: ReceiptVerifier.Verdict?, locationId: Long? = null, note: String? = null): QueuedEvent {
        val result = when (verdict) {
            is ReceiptVerifier.Verdict.Genuine -> "valid"
            ReceiptVerifier.Verdict.Forged, ReceiptVerifier.Verdict.Unreadable -> "invalid"
            null -> "no_receipt"
        }
        return event(EventKind.INSPECTION, buildJsonObject {
            qr?.let { put("qr", it.trim()) }
            put("result", result)
            if (verdict is ReceiptVerifier.Verdict.Genuine) put("receipt_no", verdict.receipt.receiptNo)
            locationId?.let { put("location_id", it) }
            note?.trim()?.takeIf { it.isNotEmpty() }?.let { put("note", it) }
        })
    }

    private fun kotlinx.serialization.json.JsonObjectBuilder.putPayer(p: PayerRef) = when (p) {
        is PayerRef.Server -> put("payer_id", p.id)
        is PayerRef.Local -> put("payer_client_uuid", p.clientUuid)
    }

    companion object {
        val PAYER_TYPES = setOf("individual", "business", "government", "ngo")
        val ASSET_TYPES = setOf("property", "shop", "stall", "vehicle", "signage", "other")
        private val TIN = Regex("^[0-9]{8,13}(-[0-9]{4})?$")
    }
}

/** Device storage for the queue. The Android app implements it with Room; tests use memory. */
interface EventStore {
    /** Pending events, oldest capture first. */
    suspend fun pending(limit: Int): List<QueuedEvent>
    suspend fun status(clientUuid: String): EventStatus?
    suspend fun markSynced(clientUuid: String, result: JsonElement?)
    suspend fun markRejected(clientUuid: String, error: ApiErrorDetail)
    /** A try that should be repeated later (e.g. waiting on another event). */
    suspend fun markRetry(clientUuid: String, error: ApiErrorDetail?)
}

/** Reads the useful bits out of a server result, e.g. the payer number or bill reference. */
object Results {
    fun payerNo(r: JsonElement?) = (r as? JsonObject)?.str("payer_no")
    fun payerId(r: JsonElement?) = (r as? JsonObject)?.str("payer_id")?.toLongOrNull()
    fun assetId(r: JsonElement?) = (r as? JsonObject)?.str("asset_id")?.toLongOrNull()
    fun billRef(r: JsonElement?) = (r as? JsonObject)?.str("bill_ref")
    fun amountKobo(r: JsonElement?) = (r as? JsonObject)?.str("amount_kobo")?.toLongOrNull()
    fun hasPossibleDuplicates(r: JsonElement?) =
        (r as? JsonObject)?.get("possible_duplicates")?.let { it !is kotlinx.serialization.json.JsonNull } ?: false
    fun serverCheckValid(r: JsonElement?): Boolean? =
        ((r as? JsonObject)?.get("server_check") as? JsonObject)?.get("valid")?.jsonPrimitive?.contentOrNull?.toBooleanStrictOrNull()
}
