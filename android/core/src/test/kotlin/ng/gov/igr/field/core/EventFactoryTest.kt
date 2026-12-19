package ng.gov.igr.field.core

import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset

class EventFactoryTest {
    private var n = 0
    private val f = EventFactory(Clock.fixed(Instant.parse("2026-12-19T07:30:00Z"), ZoneOffset.ofHours(1))) { "uuid-${++n}" }
    private val daily = Item("MKT_DAILY", "Market daily ticket", "DAILY_TICKET", "flat", "daily", amountKobo = 20000)
    private val tenement = Item("TENEMENT", "Tenement rate", "PROPERTY_TAX", "percent_of_value", "annual", "property", rateBp = 50, minKobo = 500000)

    @Test
    fun `register payer normalises and validates`() {
        val e = f.registerPayer("individual", "  Mama   Nkechi ", phone = "+234 803 555 0101", locationId = 3)
        assertEquals(EventKind.REGISTER_PAYER, e.kind)
        assertEquals("Mama Nkechi", e.payload["name"]!!.jsonPrimitive.content)
        assertEquals("08035550101", e.payload["phone"]!!.jsonPrimitive.content)
        assertEquals("2026-12-19T08:30+01:00", e.capturedAt.toString())
        assertNull(e.payload["tin"])
        assertEquals("phone", assertThrows<ValidationException> { f.registerPayer("individual", "Ade", phone = "12345") }.field)
        assertEquals("name", assertThrows<ValidationException> { f.registerPayer("individual", " A ") }.field)
        assertEquals("tin", assertThrows<ValidationException> { f.registerPayer("business", "Ade Ltd", tin = "TIN-123") }.field)
    }

    @Test
    fun `bill for an unsynced payer references it by client uuid`() {
        val p = f.registerPayer("individual", "Musa Bello")
        val b = f.issueBill(PayerRef.Local(p.clientUuid), daily)
        assertEquals(p.clientUuid, b.payload["payer_client_uuid"]!!.jsonPrimitive.content)
        assertEquals("2026-12-19", b.payload["period_start"]!!.jsonPrimitive.content)
        assertEquals(listOf(p.clientUuid), b.dependsOn())
        assertTrue(f.issueBill(PayerRef.Server(42), daily).dependsOn().isEmpty())
    }

    @Test
    fun `asset-based items need an asset`() {
        assertEquals("asset", assertThrows<ValidationException> { f.issueBill(PayerRef.Server(1), tenement) }.field)
        val b = f.issueBill(PayerRef.Server(1), tenement, AssetRef.Local("a-1"))
        assertEquals(listOf("a-1"), b.dependsOn())
    }

    @Test
    fun `asset GPS must be inside Nigeria and complete`() {
        f.registerAsset(PayerRef.Server(1), "property", "prp-1", lat = 6.4550, lng = 3.3941)
        assertThrows<ValidationException> { f.registerAsset(PayerRef.Server(1), "property", "p2", lat = 51.5, lng = -0.1) }
        assertThrows<ValidationException> { f.registerAsset(PayerRef.Server(1), "property", "p3", lat = 6.4) }
        val e = f.registerAsset(PayerRef.Server(1), "vehicle", " abc 123 xy ")
        assertEquals("ABC 123 XY", e.payload["identifier"]!!.jsonPrimitive.content)
    }

    @Test
    fun `inspection records what the agent saw`() {
        assertEquals("no_receipt", f.inspection(null, null).payload["result"]!!.jsonPrimitive.content)
        assertEquals("invalid", f.inspection("junk", ReceiptVerifier.Verdict.Forged).payload["result"]!!.jsonPrimitive.content)
    }

    @Test
    fun `amount estimates match server rules`() {
        assertEquals(AmountEstimator.Estimate.Known(60000), AmountEstimator.estimate(daily, days = 3))
        assertEquals(AmountEstimator.Estimate.ServerComputed, AmountEstimator.estimate(tenement))
        assertEquals(AmountEstimator.Estimate.Known(10_000_000), AmountEstimator.estimate(tenement, assessedValueKobo = 2_000_000_000))
        assertEquals(AmountEstimator.Estimate.Known(500_000), AmountEstimator.estimate(tenement, assessedValueKobo = 1_000_000))
        assertEquals("₦1,234.50", Money.naira(123450))
    }

    @Test
    fun `device codes are unambiguous and well formed`() {
        repeat(200) { val c = DeviceCode.generate(); assertTrue(DeviceCode.isValid(c), c); assertFalse(c.contains(Regex("[01ILO]"))) }
        assertFalse(DeviceCode.isValid("DEV-0000-1111"))
    }
}
