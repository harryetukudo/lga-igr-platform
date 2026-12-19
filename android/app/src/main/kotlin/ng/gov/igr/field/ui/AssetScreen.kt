package ng.gov.igr.field.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.core.content.ContextCompat
import kotlinx.coroutines.launch
import ng.gov.igr.field.core.Location
import ng.gov.igr.field.data.LocationFix
import ng.gov.igr.field.data.PayerEntity
import java.math.BigDecimal

private val assetTypes = listOf("shop" to "Shop", "stall" to "Market stall", "property" to "Property / building",
    "vehicle" to "Vehicle", "signage" to "Signage / billboard", "other" to "Other")

@Composable
fun RegisterAssetScreen(vm: AppViewModel, preselected: PayerEntity?) {
    var payer by remember { mutableStateOf(preselected) }
    Page("Map an asset", onBack = { vm.home() }) {
        val p = payer
        if (p == null) {
            Text("Whose is it?", style = MaterialTheme.typography.titleMedium)
            PayerPicker(vm) { payer = it }
        } else AssetForm(vm, p) { payer = null }
    }
}

@Composable
private fun AssetForm(vm: AppViewModel, payer: PayerEntity, onChangePayer: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var type by remember { mutableStateOf("shop") }
    var identifier by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var assessedValue by remember { mutableStateOf("") }
    var units by remember { mutableStateOf("") }
    var fix by remember { mutableStateOf<LocationFix.Fix?>(null) }
    var locating by remember { mutableStateOf(false) }
    val locations by produceState(emptyList<Location>()) { value = vm.repo.locations() }
    var location by remember { mutableStateOf<Location?>(null) }

    fun locate() {
        locating = true
        scope.launch {
            fix = LocationFix.current(context)
            locating = false
            if (fix == null) vm.say("No GPS fix. Step outside, check location is on, and try again.")
        }
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) locate() else vm.say("Location permission is needed to put the asset on the map")
    }

    InfoCard {
        Text(payer.name, style = MaterialTheme.typography.titleMedium)
        OutlinedButton(onClick = onChangePayer) { Text("Change owner") }
    }
    Choice("Type", assetTypes, assetTypes.first { it.first == type }, { it.second }) { type = it.first }
    Field(when (type) { "vehicle" -> "Plate number"; "property" -> "Property ID / house number"; else -> "Shop / stall number" },
        identifier, { identifier = it })
    Field("Description", description, { description = it }, singleLine = false)
    if (type == "property") Field("Assessed value (₦), if known", assessedValue, { assessedValue = it }, keyboard = KeyboardType.Decimal)
    if (type == "signage") Field("Size (square metres)", units, { units = it }, keyboard = KeyboardType.Decimal)
    Choice("Market / area", locations, location, { it.name }) { location = it }
    OutlinedButton(onClick = {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED) locate()
        else permission.launch(Manifest.permission.ACCESS_FINE_LOCATION)
    }, enabled = !locating) {
        Text(when { locating -> "Getting GPS fix…"; fix != null -> "GPS captured (±${fix!!.accuracyM.toInt()} m). Retake"; else -> "Capture GPS position" })
    }
    if (fix != null && fix!!.accuracyM > 50) Muted("Accuracy is poor. Move to open sky and retake if you can.")
    BigButton("Save", enabled = !vm.busy && identifier.isNotBlank()) {
        vm.act {
            val valueKobo = assessedValue.trim().takeIf { it.isNotEmpty() }?.let { BigDecimal(it.replace(",", "")).movePointRight(2).toLong() }
            val a = vm.repo.registerAsset(payer, type, identifier, description.ifBlank { null }, valueKobo,
                units.trim().toDoubleOrNull(), location?.id ?: payer.locationId, fix?.lat, fix?.lng)
            vm.captured()
            vm.say("${a.identifier} saved")
            vm.go(Screen.IssueTicket(payer))
        }
    }
}
