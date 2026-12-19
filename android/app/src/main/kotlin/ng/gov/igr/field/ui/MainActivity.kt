package ng.gov.igr.field.ui

import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier

class MainActivity : ComponentActivity() {
    private val vm: AppViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Payer names and phone numbers: no screenshots, no previews in the recent-apps list.
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        setContent {
            FieldTheme {
                val snack = remember { SnackbarHostState() }
                LaunchedEffect(Unit) { vm.messageFlow.collect { snack.showSnackbar(it) } }
                Scaffold(snackbarHost = { SnackbarHost(snack) }) { pad ->
                    Box(Modifier.fillMaxSize().padding(pad)) {
                        BackHandler(enabled = vm.screen !is Screen.Home && vm.screen !is Screen.Login) { vm.home() }
                        when (val s = vm.screen) {
                            Screen.Login -> LoginScreen(vm)
                            Screen.Home -> HomeScreen(vm)
                            is Screen.RegisterPayer -> RegisterPayerScreen(vm, s.thenTicket)
                            is Screen.IssueTicket -> IssueTicketScreen(vm, s.payer)
                            is Screen.RegisterAsset -> RegisterAssetScreen(vm, s.payer)
                            Screen.Inspect -> InspectScreen(vm)
                            Screen.Queue -> QueueScreen(vm)
                        }
                    }
                }
            }
        }
    }
}
