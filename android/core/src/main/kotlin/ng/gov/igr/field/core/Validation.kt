package ng.gov.igr.field.core

import java.text.NumberFormat
import java.util.Locale

/** A field-level problem the agent can fix on the spot, before anything is queued. */
class ValidationException(val field: String, message: String) : IllegalArgumentException(message)

object Phone {
    /** Same rule as the server: Nigerian numbers stored as 11 digits starting with 0. */
    fun normalise(input: String?): String? {
        if (input.isNullOrBlank()) return null
        var d = input.filter { it.isDigit() }
        if (d.startsWith("234")) d = "0" + d.removePrefix("234")
        if (d.length != 11 || !d.startsWith("0")) {
            throw ValidationException("phone", "Enter a Nigerian phone number, e.g. 08031234567")
        }
        return d
    }
}

object Money {
    private val fmt = NumberFormat.getNumberInstance(Locale.forLanguageTag("en-NG")).apply {
        minimumFractionDigits = 2
        maximumFractionDigits = 2
    }

    fun naira(kobo: Long): String = (if (kobo < 0) "-" else "") + "₦" + fmt.format(kotlin.math.abs(kobo) / 100.0)

    /** amount × basis points / 10000, rounded half up, as the server does. */
    fun mulBp(amountKobo: Long, bp: Int): Long = (amountKobo * bp + 5000) / 10000
}

/** Nigeria's bounding box: the server rejects GPS points outside it. */
object Geo {
    fun check(lat: Double?, lng: Double?) {
        if ((lat == null) != (lng == null)) throw ValidationException("location", "GPS fix is incomplete")
        if (lat != null && lng != null && (lat !in 4.0..14.0 || lng !in 2.6..14.7)) {
            throw ValidationException("location", "GPS position is outside Nigeria. Wait for a better fix.")
        }
    }
}

/**
 * What a bill will probably come to, so the agent can tell the trader before the server confirms.
 * The server's figure (after exemptions) is authoritative and replaces this once synced.
 */
object AmountEstimator {
    sealed interface Estimate {
        data class Known(val kobo: Long) : Estimate
        /** Depends on data only the server has (assessed value, exemptions). */
        data object ServerComputed : Estimate
        data object NoRate : Estimate
    }

    fun estimate(item: Item, days: Int = 1, units: Double = 1.0, assessedValueKobo: Long? = null): Estimate {
        val base = when (item.basis) {
            "flat" -> item.amountKobo
            "per_unit" -> item.amountKobo?.let { Math.round(it * units) }
            "percent_of_value" -> {
                val bp = item.rateBp ?: return Estimate.NoRate
                val v = assessedValueKobo ?: return Estimate.ServerComputed
                maxOf(item.minKobo, Money.mulBp(v, bp))
            }
            else -> null
        } ?: return Estimate.NoRate
        return Estimate.Known(if (item.frequency == "daily") base * days.coerceIn(1, 31) else base)
    }
}
