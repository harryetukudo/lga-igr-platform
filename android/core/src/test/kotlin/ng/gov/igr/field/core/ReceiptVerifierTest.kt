package ng.gov.igr.field.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.TestFactory
import org.junit.jupiter.api.assertInstanceOf
import java.time.LocalDate

/** Vectors are produced by the server's own signing code: scripts/make_receipt_vectors.py. */
class ReceiptVerifierTest {
    private val vectors = Json.parseToJsonElement(
        javaClass.getResource("/receipt_vectors.json")!!.readText(Charsets.UTF_8)).jsonObject
    private val verifier = ReceiptVerifier(vectors["public_key"]!!.jsonPrimitive.content)

    @TestFactory
    fun `every server vector gets the expected verdict`() = vectors["cases"]!!.jsonArray.map { c ->
        val case = c.jsonObject
        DynamicTest.dynamicTest(case["name"]!!.jsonPrimitive.content) {
            val verdict = verifier.verify(case["qr"]!!.jsonPrimitive.content)
            val expected = case["expect"]!!.jsonPrimitive.content
            val actual = when (verdict) {
                is ReceiptVerifier.Verdict.Genuine -> "genuine"
                ReceiptVerifier.Verdict.Forged -> "forged"
                ReceiptVerifier.Verdict.Unreadable -> "unreadable"
            }
            assertEquals(expected, actual)
        }
    }

    @Test
    fun `genuine receipt decodes every field, including non-ASCII names`() {
        val case = vectors["cases"]!!.jsonArray.first().jsonObject
        val payload = case["payload"] as JsonObject
        val r = assertInstanceOf<ReceiptVerifier.Verdict.Genuine>(verifier.verify(case["qr"]!!.jsonPrimitive.content)).receipt
        assertEquals(payload["payer"]!!.jsonPrimitive.content, r.payer)
        assertEquals("Ọlá Adébáyọ̀ & Sons", r.payer)
        assertEquals(20000L, r.amountKobo)
        assertEquals("LG26-00000042-7", r.billRef)
        assertEquals("RC26000000913", r.receiptNo)
        assertTrue(r.paidOn(LocalDate.of(2026, 12, 17)))
        assertFalse(r.paidOn(LocalDate.of(2026, 12, 18)))
    }

    @Test
    fun `paid date is judged in Nigerian time, not the phone's zone`() {
        val qr = vectors["cases"]!!.jsonArray.first().jsonObject["qr"]!!.jsonPrimitive.content
        val r = (verifier.verify(qr) as ReceiptVerifier.Verdict.Genuine).receipt
        // 10:15 +01:00 on the 17th is still the 17th in Lagos
        assertEquals(LocalDate.of(2026, 12, 17), r.paidAt.atZoneSameInstant(ReceiptVerifier.LAGOS).toLocalDate())
    }

    @Test
    fun `whitespace around a scanned code is tolerated`() {
        val qr = vectors["cases"]!!.jsonArray.first().jsonObject["qr"]!!.jsonPrimitive.content
        assertInstanceOf<ReceiptVerifier.Verdict.Genuine>(verifier.verify("  $qr\n"))
    }
}
