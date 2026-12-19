package ng.gov.igr.field.ui

import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.sp

@Composable
fun LoginScreen(vm: AppViewModel) {
    val known = vm.repo.agent
    var username by rememberSaveable { mutableStateOf(known?.username ?: "") }
    var password by rememberSaveable { mutableStateOf("") }
    Page("Sign in", onBack = if (known != null) ({ vm.home() }) else null) {
        Text("Revenue field app", style = MaterialTheme.typography.headlineSmall)
        if (known != null) Muted("Signing in again only uploads your work. Anything you captured is safe on this phone.")
        InfoCard {
            Muted("This phone's device code. Your supervisor must register it to you before your first upload:")
            SelectionContainer {
                Text(vm.repo.deviceCode, fontFamily = FontFamily.Monospace, fontSize = 26.sp, fontWeight = FontWeight.Bold)
            }
        }
        Field("Username", username, { username = it.trim() })
        Field("Password", password, { password = it }, keyboard = KeyboardType.Password)
        BigButton(if (vm.busy) "Signing in…" else "Sign in", enabled = !vm.busy && username.isNotBlank() && password.isNotEmpty()) {
            vm.login(username, password)
            password = ""
        }
        Muted("You need network to sign in the first time. After that, you can work all day offline.")
        if (known != null) TextButton(onClick = { vm.home() }) { Text("Continue offline without uploading") }
    }
}
