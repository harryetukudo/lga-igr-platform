package ng.gov.igr.field.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import ng.gov.igr.field.core.Location
import ng.gov.igr.field.data.PayerEntity

private val payerTypes = listOf("individual" to "Individual trader", "business" to "Business", "ngo" to "NGO / charity", "government" to "Government body")

@Composable
fun RegisterPayerScreen(vm: AppViewModel, thenTicket: Boolean) {
    var type by rememberSaveable { mutableStateOf("individual") }
    var name by rememberSaveable { mutableStateOf("") }
    var phone by rememberSaveable { mutableStateOf("") }
    var tin by rememberSaveable { mutableStateOf("") }
    var address by rememberSaveable { mutableStateOf("") }
    var consent by rememberSaveable { mutableStateOf(true) }
    val locations by produceState(emptyList<Location>()) { value = vm.repo.locations() }
    var location by remember { mutableStateOf<Location?>(null) }
    LaunchedEffect(locations) {
        if (location == null) location = locations.firstOrNull { it.id == vm.repo.agent?.locationId }
    }

    Page("Register a trader", onBack = { vm.home() }) {
        Muted("Check the trader is not already registered: search first under Issue a ticket.")
        Choice("Type", payerTypes, payerTypes.first { it.first == type }, { it.second }) { type = it.first }
        Field("Full name or business name", name, { name = it })
        Field("Phone number", phone, { phone = it }, keyboard = KeyboardType.Phone, placeholder = "080…")
        Field("Tax ID (if they have one)", tin, { tin = it }, keyboard = KeyboardType.Number)
        Field("Address or stall location", address, { address = it }, singleLine = false)
        Choice("Market / area", locations, location, { "${it.name} (${it.kind.replace('_', ' ')})" }) { location = it }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Switch(checked = consent, onCheckedChange = { consent = it })
            Text("  Send bills and receipts by SMS")
        }
        BigButton("Save trader", enabled = !vm.busy && name.isNotBlank()) {
            vm.act {
                val p = vm.repo.registerPayer(type, name, phone.ifBlank { null }, tin.ifBlank { null },
                    address.ifBlank { null }, location?.id, consent)
                vm.captured()
                vm.say("${p.name} saved")
                vm.go(if (thenTicket) Screen.IssueTicket(p) else Screen.Home)
            }
        }
    }
}

/**
 * Finds the payer to bill: first on the phone (registered here, or found before), then in office
 * records when there is network. Office results are kept so the agent can bill them offline later.
 */
@Composable
fun PayerPicker(vm: AppViewModel, onPick: (PayerEntity) -> Unit) {
    var q by rememberSaveable { mutableStateOf("") }
    val results by remember(q) { vm.repo.searchLocal(q) }.collectAsState(emptyList())
    Field("Search name, phone or payer number", q, { q = it })
    results.forEach { p ->
        InfoCard(onClick = { onPick(p) }) {
            Text(p.name, style = MaterialTheme.typography.titleMedium)
            Muted(listOfNotNull(p.payerNo ?: "not yet uploaded", p.phone).joinToString(" · "))
        }
    }
    if (results.isEmpty()) Muted(if (q.isBlank()) "No traders on this phone yet." else "Not found on this phone.")
    Row {
        OutlinedButton(onClick = {
            vm.act { val n = vm.repo.searchOnline(q); vm.say(if (n == 0) "No match in office records" else "$n found in office records") }
        }, enabled = !vm.busy, modifier = Modifier.fillMaxWidth()) { Text("Search office records (needs network)") }
    }
    OutlinedButton(onClick = { vm.go(Screen.RegisterPayer(thenTicket = true)) }, modifier = Modifier.fillMaxWidth()) {
        Text("Not found: register a new trader")
    }
}
