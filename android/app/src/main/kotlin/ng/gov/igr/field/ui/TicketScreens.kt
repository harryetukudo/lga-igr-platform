package ng.gov.igr.field.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import ng.gov.igr.field.core.AmountEstimator
import ng.gov.igr.field.core.Item
import ng.gov.igr.field.core.Money
import ng.gov.igr.field.data.AssetEntity
import ng.gov.igr.field.data.PayerEntity
import ng.gov.igr.field.data.TicketEntity

@Composable
fun IssueTicketScreen(vm: AppViewModel, preselected: PayerEntity?) {
    var payer by remember { mutableStateOf(preselected) }
    var done by remember { mutableStateOf<TicketEntity?>(null) }
    Page("Issue a ticket", onBack = { vm.home() }) {
        val p = payer
        val d = done
        when {
            d != null && p != null -> TicketIssued(vm, d, p) { done = null; payer = null }
            p == null -> {
                Text("Who is paying?", style = MaterialTheme.typography.titleMedium)
                PayerPicker(vm) { payer = it }
            }
            else -> TicketForm(vm, p, onChangePayer = { payer = null }) { done = it }
        }
    }
}

@Composable
private fun TicketForm(vm: AppViewModel, payer: PayerEntity, onChangePayer: () -> Unit, onDone: (TicketEntity) -> Unit) {
    val items by produceState(emptyList<Item>()) {
        // Daily tickets first: they are most of what agents issue.
        value = vm.repo.items().sortedWith(compareBy({ it.frequency != "daily" }, { it.name }))
    }
    val assets by produceState(emptyList<AssetEntity>(), payer.key) { value = vm.repo.assetsOf(payer) }
    var item by remember { mutableStateOf<Item?>(null) }
    var asset by remember { mutableStateOf<AssetEntity?>(null) }
    var days by remember { mutableStateOf(1) }
    val chosen = item ?: items.firstOrNull()

    InfoCard {
        Text(payer.name, style = MaterialTheme.typography.titleMedium)
        Muted(payer.payerNo ?: "Registered on this phone, not yet uploaded")
        OutlinedButton(onClick = onChangePayer) { Text("Change trader") }
    }
    if (items.isEmpty()) {
        Muted("No revenue items loaded. Sign in with network once to download them.")
        return
    }
    Choice("What for", items, chosen, { "${it.name} · " + rateText(it) }) { item = it; asset = null }
    if (chosen?.assetType != null) {
        val matching = assets.filter { it.assetType == chosen.assetType }
        if (matching.isEmpty()) {
            Muted("${chosen.name} is billed per ${chosen.assetType}. Map one for this trader first.")
            OutlinedButton(onClick = { vm.go(Screen.RegisterAsset(payer)) }) { Text("Map a ${chosen.assetType}") }
            return
        }
        Choice("Which ${chosen.assetType}", matching, asset, { it.identifier }) { asset = it }
    }
    if (chosen?.frequency == "daily") {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Days covered: ", style = MaterialTheme.typography.bodyLarge)
            OutlinedButton(onClick = { if (days > 1) days-- }) { Text("–") }
            Text("  $days  ", style = MaterialTheme.typography.titleMedium)
            OutlinedButton(onClick = { if (days < 31) days++ }) { Text("+") }
        }
    }
    if (chosen != null) {
        val est = AmountEstimator.estimate(chosen, days)
        Text(
            when (est) {
                is AmountEstimator.Estimate.Known -> "Amount: ${Money.naira(est.kobo)}"
                AmountEstimator.Estimate.ServerComputed -> "Amount is worked out by the office from the assessed value"
                AmountEstimator.Estimate.NoRate -> "No approved rate for this item"
            },
            style = MaterialTheme.typography.headlineSmall,
        )
        Muted("Exemptions, if any, are applied by the office. The SMS shows the final amount.")
    }
    BigButton("Issue ticket", enabled = !vm.busy && chosen != null && (chosen.assetType == null || asset != null)) {
        vm.act {
            val t = vm.repo.issueTicket(payer, chosen!!, asset, days)
            vm.captured()
            onDone(t)
        }
    }
}

@Composable
private fun TicketIssued(vm: AppViewModel, t: TicketEntity, payer: PayerEntity, onAnother: () -> Unit) {
    InfoCard(color = Color(0xFFE8F5EC)) {
        Text("Ticket recorded", style = MaterialTheme.typography.headlineSmall, color = GoodGreen)
        Text("${t.itemName} for ${t.payerName}")
        t.estimateKobo?.let { Text(Money.naira(it), fontSize = 32.sp, fontWeight = FontWeight.Bold) }
    }
    InfoCard {
        Text("Tell the trader how to pay", style = MaterialTheme.typography.titleMedium)
        if (payer.payerNo != null) {
            Text("They can pay now by bank USSD, transfer or POS, quoting their payer number:")
            SelectionContainer { Text(payer.payerNo, fontFamily = FontFamily.Monospace, fontSize = 30.sp, fontWeight = FontWeight.Bold) }
        } else {
            Text("Their payer number and payment reference arrive by SMS when this phone uploads.")
        }
        Muted("Never take cash. A genuine receipt has a QR code you can check with this app.")
    }
    Row {
        OutlinedButton(onClick = onAnother) { Text("Another ticket") }
        Spacer(Modifier.width(8.dp))
        OutlinedButton(onClick = { vm.home() }) { Text("Done") }
    }
}

fun rateText(i: Item): String = when (i.basis) {
    "flat" -> i.amountKobo?.let { Money.naira(it) + if (i.frequency == "daily") "/day" else "" } ?: "no rate"
    "per_unit" -> i.amountKobo?.let { Money.naira(it) + " per unit" } ?: "no rate"
    else -> i.rateBp?.let { "%.2f%% of value".format(it / 100.0) } ?: "no rate"
}
