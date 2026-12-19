package ng.gov.igr.field.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.util.Base64

/**
 * Checks a receipt QR code with no network, using the platform's Ed25519 public key cached at
 * bootstrap. QR format: `IGR1.<base64url(canonical JSON payload)>.<base64url(signature)>`.
 *
 * The signature covers the exact payload bytes carried in the QR, so nothing is re-serialised
 * here: any change to any byte (amount, date, name) makes it fail.
 *
 * Offline we can prove a receipt is genuine, but not that it was not reversed since it was issued;
 * the inspection is recorded and the server re-checks it on sync.
 */
class ReceiptVerifier(publicKeyBase64Url: String) {
    private val publicKey = Ed25519PublicKeyParameters(b64(publicKeyBase64Url), 0)

    sealed interface Verdict {
        data class Genuine(val receipt: Receipt) : Verdict
        /** Looks like one of ours but the signature fails: altered or fake. */
        data object Forged : Verdict
        /** Not a receipt QR at all, or damaged beyond reading. */
        data object Unreadable : Verdict
    }

    data class Receipt(
        val receiptNo: String,
        val payer: String,
        val payerNo: String?,
        val item: String,
        val billRef: String?,
        val amountKobo: Long,
        val channel: String,
        val paidAt: OffsetDateTime,
        val lga: String?,
    ) {
        /** For daily tickets: was this paid on the given day, in Nigerian time? */
        fun paidOn(day: LocalDate): Boolean = paidAt.atZoneSameInstant(LAGOS).toLocalDate() == day
    }

    fun verify(qr: String): Verdict {
        val parts = qr.trim().split(".")
        if (parts.size != 3 || parts[0] != "IGR1") return Verdict.Unreadable
        val body: ByteArray
        val sig: ByteArray
        try {
            body = b64(parts[1])
            sig = b64(parts[2])
        } catch (e: IllegalArgumentException) {
            return Verdict.Unreadable
        }
        val payload = try {
            Json.parseToJsonElement(body.toString(Charsets.UTF_8)) as? JsonObject ?: return Verdict.Unreadable
        } catch (e: Exception) {
            return Verdict.Unreadable
        }
        if (sig.size != 64) return Verdict.Forged
        val signer = Ed25519Signer().apply {
            init(false, publicKey)
            update(body, 0, body.size)
        }
        if (!signer.verifySignature(sig)) return Verdict.Forged
        return try {
            Verdict.Genuine(payload.toReceipt())
        } catch (e: Exception) {
            Verdict.Unreadable   // correctly signed but a payload version this app does not understand
        }
    }

    private fun JsonObject.str(k: String) = this[k]?.jsonPrimitive?.contentOrNull

    private fun JsonObject.toReceipt() = Receipt(
        receiptNo = str("rn")!!,
        payer = str("payer")!!,
        payerNo = str("pno"),
        item = str("item")!!,
        billRef = str("ref"),
        amountKobo = this["amt"]!!.jsonPrimitive.longOrNull!!,
        channel = str("ch")!!,
        paidAt = OffsetDateTime.parse(str("paid")!!),
        lga = str("lga"),
    )

    companion object {
        val LAGOS: ZoneId = ZoneId.of("Africa/Lagos")
        private fun b64(s: String): ByteArray = Base64.getUrlDecoder().decode(s.trimEnd('='))
    }
}
