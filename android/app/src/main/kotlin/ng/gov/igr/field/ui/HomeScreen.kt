package ng.gov.igr.field.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import ng.gov.igr.field.core.Money
import ng.gov.igr.field.data.QueueCounts
import java.text.DateFormat
import java.util.Date

@Composable
fun HomeScreen(vm: AppViewModel) {
    val agent = vm.repo.agent
    val counts by remember { vm.repo.counts() }.collectAsState(QueueCounts(0, 0))
    val last by remember { vm.repo.lastSync() }.collectAsState(null)
    val tickets by remember { vm.repo.ticketsToday() }.collectAsState(emptyList())
    val inspections by remember { vm.repo.inspectionsToday() }.collectAsState(emptyList())
    val registered by remember { vm.repo.registeredToday() }.collectAsState(0)

    Page("IGR Field", onBack = null) {
        Text("Hello, ${agent?.fullName ?: "agent"}", style = MaterialTheme.typography.headlineSmall)

        if (!vm.repo.hasToken) InfoCard(color = Color(0xFFFFF4E5), onClick = { vm.go(Screen.Login) }) {
            Text("Sign in to upload", style = MaterialTheme.typography.titleMedium, color = Warn)
            Muted("You can keep working. Your captures are saved and upload after you sign in. Tap to sign in.")
        }
        if (counts.rejected > 0) InfoCard(color = Color(0xFFFDECEA), onClick = { vm.go(Screen.Queue) }) {
            Text("${counts.rejected} need your attention", style = MaterialTheme.typography.titleMedium, color = Danger)
            Muted("The office could not accept these. Tap to see why.")
        }

        InfoCard {
            Text("Today", style = MaterialTheme.typography.titleMedium)
            val billed = tickets.sumOf { it.amountKobo ?: it.estimateKobo ?: 0 }
            Text("${tickets.size} tickets issued · ${Money.naira(billed)}")
            Text("$registered traders registered")
            val bad = inspections.count { it.verdict != "valid" || it.paidToday == false }
            Text("${inspections.size} receipts checked" + if (bad > 0) " · $bad problems" else "")
            Muted(
                (if (counts.pending > 0) "${counts.pending} waiting to upload. " else "All uploaded. ") +
                    "Last upload: " + (last?.let { DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(it)) } ?: "never")
            )
        }

        BigButton("Issue a ticket") { vm.go(Screen.IssueTicket()) }
        BigButton("Register a trader") { vm.go(Screen.RegisterPayer(thenTicket = true)) }
        Button(onClick = { vm.go(Screen.Inspect) }, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp),
            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.secondary)) { Text("Check a receipt") }
        OutlinedButton(onClick = { vm.go(Screen.RegisterAsset()) }, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp)) {
            Text("Map a shop, property or vehicle")
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { vm.syncNow() }, enabled = !vm.busy, modifier = Modifier.weight(1f).heightIn(min = 52.dp)) {
                Text(if (vm.busy) "Uploading…" else "Upload now")
            }
            OutlinedButton(onClick = { vm.go(Screen.Queue) }, modifier = Modifier.weight(1f).heightIn(min = 52.dp)) { Text("My work") }
        }
        Muted("Never collect cash. Traders pay by bank, USSD, transfer or POS using the reference.")
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Muted("Device ${vm.repo.deviceCode}")
            TextButton(onClick = { vm.signOut() }) { Text("Sign out") }
        }
    }
}
