package ng.gov.igr.field.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import ng.gov.igr.field.core.DeviceCode
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Session and identity on the phone. The login token is encrypted with an AES key that lives in
 * the Android Keystore (hardware-backed where the phone has it) and never leaves it, so a copy of
 * the app's files is useless on another device.
 */
class SecureStore(context: Context) {
    private val prefs = context.getSharedPreferences("igr_session", Context.MODE_PRIVATE)

    /** Made once per installation; the supervisor registers it to the agent in the portal. */
    val deviceCode: String
        get() = prefs.getString(KEY_DEVICE, null) ?: DeviceCode.generate().also { prefs.edit().putString(KEY_DEVICE, it).apply() }

    var token: String?
        get() = prefs.getString(KEY_TOKEN, null)?.let { runCatching { decrypt(it) }.getOrNull() }
        set(v) { prefs.edit().apply { if (v == null) remove(KEY_TOKEN) else putString(KEY_TOKEN, encrypt(v)) }.apply() }

    data class Agent(val id: Long, val username: String, val fullName: String, val locationId: Long?)

    var agent: Agent?
        get() = if (!prefs.contains("agent_id")) null else Agent(
            prefs.getLong("agent_id", 0), prefs.getString("agent_username", "")!!,
            prefs.getString("agent_name", "")!!, prefs.getLong("agent_location", -1).takeIf { it >= 0 })
        set(a) {
            prefs.edit().apply {
                if (a == null) listOf("agent_id", "agent_username", "agent_name", "agent_location").forEach(::remove)
                else putLong("agent_id", a.id).putString("agent_username", a.username).putString("agent_name", a.fullName)
                    .putLong("agent_location", a.locationId ?: -1)
            }.apply()
        }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build())
        }.generateKey()
    }

    private fun encrypt(plain: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val out = c.iv + c.doFinal(plain.toByteArray())
        return Base64.encodeToString(out, Base64.NO_WRAP)
    }

    private fun decrypt(stored: String): String {
        val raw = Base64.decode(stored, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, 12))
        }
        return String(c.doFinal(raw, 12, raw.size - 12))
    }

    private companion object {
        const val ALIAS = "igr_session_key"
        const val KEY_TOKEN = "token"
        const val KEY_DEVICE = "device_code"
    }
}
