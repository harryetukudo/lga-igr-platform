package ng.gov.igr.field.core

import java.security.SecureRandom

/**
 * Each phone makes its own code on first start (e.g. DEV-K7Q2-M9XA). A supervisor registers it to
 * the agent in the portal; the server then accepts that agent's uploads only from that phone.
 * Unambiguous letters only: no 0/O, 1/I/L, so it reads correctly over a phone call.
 */
object DeviceCode {
    private const val ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

    fun generate(random: SecureRandom = SecureRandom()): String {
        val c = CharArray(8) { ALPHABET[random.nextInt(ALPHABET.length)] }
        return "DEV-" + String(c, 0, 4) + "-" + String(c, 4, 4)
    }

    fun isValid(code: String) = Regex("^DEV-[$ALPHABET]{4}-[$ALPHABET]{4}$").matches(code)
}
