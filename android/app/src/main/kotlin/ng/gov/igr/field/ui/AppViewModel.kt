package ng.gov.igr.field.ui

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import ng.gov.igr.field.FieldApp
import ng.gov.igr.field.core.SyncEngine
import ng.gov.igr.field.core.ValidationException
import ng.gov.igr.field.data.PayerEntity
import ng.gov.igr.field.data.UserMessage
import ng.gov.igr.field.sync.SyncWorker

sealed interface Screen {
    data object Login : Screen
    data object Home : Screen
    data class RegisterPayer(val thenTicket: Boolean) : Screen
    data class IssueTicket(val payer: PayerEntity? = null) : Screen
    data class RegisterAsset(val payer: PayerEntity? = null) : Screen
    data object Inspect : Screen
    data object Queue : Screen
}

class AppViewModel(app: Application) : AndroidViewModel(app) {
    val repo = (app as FieldApp).repository

    var screen by mutableStateOf<Screen>(if (repo.agent != null) Screen.Home else Screen.Login)
        private set
    var busy by mutableStateOf(false)
        private set
    private val messages = Channel<String>(Channel.BUFFERED)
    val messageFlow = messages.receiveAsFlow()

    fun go(s: Screen) { screen = s }
    fun home() = go(Screen.Home)
    fun say(m: String) { messages.trySend(m) }

    /** Runs an action with a busy flag, turning expected problems into plain messages. */
    fun act(block: suspend () -> Unit) = viewModelScope.launch {
        busy = true
        try {
            block()
        } catch (e: ValidationException) {
            say(e.message ?: "Check the form")
        } catch (e: UserMessage) {
            say(e.message ?: "")
        } catch (e: Exception) {
            say("Something went wrong: ${e.message}")
        } finally {
            busy = false
        }
    }

    /** After any capture: upload soon, in the background, whenever there is network. */
    fun captured() = SyncWorker.syncSoon(getApplication())

    fun login(username: String, password: String) = act {
        repo.login(username, password)
        go(Screen.Home)
        syncNowQuietly()
    }

    fun signOut() { repo.signOut(); go(Screen.Login) }

    fun syncNow() = act { say(describe(repo.sync())) }

    private suspend fun syncNowQuietly() { runCatching { repo.sync() } }

    private fun describe(o: SyncEngine.Outcome) = when (o) {
        is SyncEngine.Outcome.Done -> when {
            o.applied == 0 && o.rejected == 0 && o.waiting == 0 -> "Everything is uploaded"
            else -> "Uploaded ${o.applied}" + (if (o.rejected > 0) ", ${o.rejected} need attention" else "") +
                (if (o.waiting > 0) ", ${o.waiting} waiting" else "")
        }
        is SyncEngine.Outcome.NeedsLogin -> "Sign in again to upload. Your work is safe on the phone."
        is SyncEngine.Outcome.DeviceNotRegistered -> "This phone is not registered to you. Give your supervisor the code ${repo.deviceCode}."
        is SyncEngine.Outcome.Offline -> "No network. Work is saved and will upload automatically."
        is SyncEngine.Outcome.ServerProblem -> "The office server had a problem: ${o.message}. It will retry."
    }
}
