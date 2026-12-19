package ng.gov.igr.field.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** Wire formats of the platform's field API (see docs/INTEGRATION.md in the repository root). */

@Serializable
data class LoginRequest(val username: String, val password: String)

@Serializable
data class StaffUser(
    val id: Long,
    val username: String,
    @SerialName("full_name") val fullName: String,
    val role: String,
    @SerialName("location_id") val locationId: Long? = null,
)

@Serializable
data class LoginResponse(val token: String, val user: StaffUser, val permissions: List<String> = emptyList())

/** A revenue item with its rate as of today, cached on the device for offline use. */
@Serializable
data class Item(
    val code: String,
    val name: String,
    @SerialName("head_code") val headCode: String,
    val basis: String,                       // flat | per_unit | percent_of_value
    val frequency: String,                   // daily | monthly | quarterly | annual | one_off
    @SerialName("asset_type") val assetType: String? = null,
    @SerialName("amount_kobo") val amountKobo: Long? = null,
    @SerialName("rate_bp") val rateBp: Int? = null,
    @SerialName("min_kobo") val minKobo: Long = 0,
)

@Serializable
data class Location(
    val id: Long,
    val name: String,
    val kind: String,
    @SerialName("parent_id") val parentId: Long? = null,
)

@Serializable
data class Bootstrap(
    @SerialName("server_time") val serverTime: String,
    val lga: String? = null,
    @SerialName("receipt_public_key") val receiptPublicKey: String,
    val items: List<Item>,
    val locations: List<Location>,
    @SerialName("my_location_id") val myLocationId: Long? = null,
)

@Serializable
data class PayerSummary(
    val id: Long,
    @SerialName("payer_no") val payerNo: String,
    val name: String,
    @SerialName("payer_type") val payerType: String,
    val phone: String? = null,
    val tin: String? = null,
    @SerialName("location_id") val locationId: Long? = null,
    val status: String = "active",
)

@Serializable
data class WireEvent(
    @SerialName("client_uuid") val clientUuid: String,
    val kind: String,
    @SerialName("captured_at") val capturedAt: String,
    val payload: JsonObject,
)

@Serializable
data class SyncRequest(@SerialName("device_code") val deviceCode: String, val events: List<WireEvent>)

@Serializable
data class ApiErrorDetail(val code: String = "error", val message: String = "Unknown error")

@Serializable
data class EventResult(
    @SerialName("client_uuid") val clientUuid: String,
    val status: String,                      // applied | already_applied | rejected
    val result: JsonElement? = null,
    val error: ApiErrorDetail? = null,
)

@Serializable
data class SyncResponse(val results: List<EventResult>)
