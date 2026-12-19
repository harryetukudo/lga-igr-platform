package ng.gov.igr.field.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import ng.gov.igr.field.core.Results
import ng.gov.igr.field.data.EventEntity
import kotlinx.serialization.json.Json

/** Everything captured recently, with what the office did with it. */
@Composable
fun QueueScreen(vm: AppViewModel) {
    val rows by remember { vm.repo.queue() }.collectAsState(emptyList())
    Page("My work", onBack = { vm.home() }) {
        BigButton(if (vm.busy) "Uploading…" else "Upload now", enabled = !vm.busy) { vm.syncNow() }
        if (rows.isEmpty()) Muted("Nothing captured yet.")
        rows.forEach { QueueRow(vm, it) }
        Muted("Uploaded work is cleared from the phone after 7 days.")
    }
}

@Composable
private fun QueueRow(vm: AppViewModel, e: EventEntity) {
    val (label, color) = when (e.status) {
        "REJECTED" -> "Not accepted" to Danger
        "PENDING" -> (if (e.errorCode == "unresolved") "Waiting for the trader's registration" else "Waiting to upload") to Warn
        else -> "Uploaded" to GoodGreen
    }
    InfoCard(color = if (e.status == "REJECTED") Color(0xFFFDECEA) else Color.White) {
        Text(e.summary, style = MaterialTheme.typography.titleMedium)
        Text(label, color = color)
        if (e.status == "REJECTED") {
            Text(e.errorMessage ?: "Rejected")
            Muted("Fix the details and capture it again, or ask your supervisor.")
            TextButton(onClick = { vm.act { vm.repo.dismissRejected(e.clientUuid) } }) { Text("Remove from list") }
        }
        if (e.status == "SYNCED") {
            val r = e.result?.let { Json.parseToJsonElement(it) }
            listOfNotNull(
                Results.payerNo(r)?.let { "Payer number $it" },
                Results.billRef(r)?.let { "Bill $it" },
                if (Results.hasPossibleDuplicates(r)) "Office will check: may already be registered" else null,
                when (Results.serverCheckValid(r)) { false -> "Office check: receipt NOT valid (reversed or unknown)"; else -> null },
            ).forEach { Muted(it) }
        }
    }
}
