package ng.gov.igr.field.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.camera.core.ExperimentalGetImage
import com.google.mlkit.vision.barcode.BarcodeScannerOptions
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.common.InputImage
import ng.gov.igr.field.core.Money
import ng.gov.igr.field.core.ReceiptVerifier
import ng.gov.igr.field.data.Repository
import java.time.format.DateTimeFormatter
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

@Composable
fun InspectScreen(vm: AppViewModel) {
    val context = LocalContext.current
    var result by remember { mutableStateOf<Repository.Inspection?>(null) }
    var hasCamera by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { hasCamera = it }
    LaunchedEffect(Unit) { if (!hasCamera) permission.launch(Manifest.permission.CAMERA) }

    fun check(qr: String?) = vm.act {
        result = vm.repo.inspect(qr, vm.repo.agent?.locationId)
        vm.captured()
    }

    Page("Check a receipt", onBack = { vm.home() }) {
        val r = result
        if (r == null) {
            Muted("Point the camera at the QR code on the trader's receipt. Works without network.")
            if (hasCamera) QrScanner(Modifier.fillMaxWidth().height(320.dp)) { check(it) }
            else OutlinedButton(onClick = { permission.launch(Manifest.permission.CAMERA) }) { Text("Allow camera") }
            OutlinedButton(onClick = { check(null) }, modifier = Modifier.fillMaxWidth()) { Text("Trader has no receipt") }
        } else {
            Verdict(r)
            Row {
                OutlinedButton(onClick = { result = null }) { Text("Check another") }
                Spacer(Modifier.width(8.dp))
                OutlinedButton(onClick = { vm.home() }) { Text("Done") }
            }
        }
    }
}

@Composable
private fun Verdict(r: Repository.Inspection) {
    when (val v = r.verdict) {
        is ReceiptVerifier.Verdict.Genuine -> {
            val rc = v.receipt
            val today = r.paidToday == true
            InfoCard(color = if (today) Color(0xFFE8F5EC) else Color(0xFFFFF4E5)) {
                Text("GENUINE RECEIPT", fontSize = 26.sp, color = if (today) GoodGreen else Warn, style = MaterialTheme.typography.headlineSmall)
                if (!today) Text("Paid on another day. For a daily ticket, today is not covered.", color = Warn)
                Text(rc.payer, style = MaterialTheme.typography.titleMedium)
                Text("${rc.item} · ${Money.naira(rc.amountKobo)}")
                Text("Paid " + rc.paidAt.atZoneSameInstant(ReceiptVerifier.LAGOS).format(DateTimeFormatter.ofPattern("d MMM yyyy, HH:mm")) + " by ${rc.channel}")
                Muted("Receipt ${rc.receiptNo}" + (rc.billRef?.let { " · Bill $it" } ?: ""))
                Muted("The office re-checks this receipt when the phone uploads, in case the payment was reversed.")
            }
        }
        ReceiptVerifier.Verdict.Forged -> InfoCard(color = Color(0xFFFDECEA)) {
            Text("NOT GENUINE", fontSize = 26.sp, color = Danger, style = MaterialTheme.typography.headlineSmall)
            Text("This receipt has been altered or is fake. Do not accept it. Ask the trader to pay by bank, USSD or POS.")
        }
        ReceiptVerifier.Verdict.Unreadable -> InfoCard(color = Color(0xFFFDECEA)) {
            Text("NOT A VALID RECEIPT", fontSize = 24.sp, color = Danger, style = MaterialTheme.typography.headlineSmall)
            Text("This QR code is not an LGA receipt.")
        }
        null -> InfoCard(color = Color(0xFFFFF4E5)) {
            Text("No receipt recorded", style = MaterialTheme.typography.headlineSmall, color = Warn)
            Text("Issue a ticket so the trader can pay digitally.")
        }
    }
}

/** CameraX preview with ML Kit (bundled, offline) QR detection. Reports the first QR code once. */
@androidx.annotation.OptIn(ExperimentalGetImage::class)
@Composable
fun QrScanner(modifier: Modifier, onCode: (String) -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val executor = remember { Executors.newSingleThreadExecutor() }
    val scanner = remember {
        BarcodeScanning.getClient(BarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build())
    }
    val reported = remember { AtomicBoolean(false) }
    DisposableEffect(Unit) { onDispose { scanner.close(); executor.shutdown() } }

    AndroidView(modifier = modifier, factory = { ctx ->
        val view = PreviewView(ctx)
        val providerFuture = ProcessCameraProvider.getInstance(ctx)
        providerFuture.addListener({
            val provider = providerFuture.get()
            val preview = Preview.Builder().build().also { it.setSurfaceProvider(view.surfaceProvider) }
            val analysis = ImageAnalysis.Builder().setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build()
            analysis.setAnalyzer(executor) { proxy ->
                val media = proxy.image
                if (media == null || reported.get()) { proxy.close(); return@setAnalyzer }
                scanner.process(InputImage.fromMediaImage(media, proxy.imageInfo.rotationDegrees))
                    .addOnSuccessListener { codes ->
                        val raw = codes.firstOrNull()?.rawValue
                        if (raw != null && reported.compareAndSet(false, true)) ContextCompat.getMainExecutor(context).execute { onCode(raw) }
                    }
                    .addOnCompleteListener { proxy.close() }
            }
            provider.unbindAll()
            provider.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
        }, ContextCompat.getMainExecutor(ctx))
        view
    })
}
