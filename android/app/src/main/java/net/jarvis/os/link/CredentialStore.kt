package net.jarvis.os.link

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Tudo o que o app guarda do pareamento. O token nunca vai para a WebView nem para logs. */
data class Pairing(
    val deviceId: String,
    val token: String,
    val pin: String,
    val usbPort: Int,
    val lanPort: Int?,
    val lanHosts: List<String>,
    val coreId: String,
) {
    fun transports(): List<Transport> = buildList {
        add(Transport("usb", "127.0.0.1", usbPort))
        if (lanPort != null) lanHosts.forEach { add(Transport("wifi", it, lanPort)) }
    }
}

/** Endereços do Wi-Fi que o Core informou (ou digitados). Só IPv4 privado, fora o próprio aparelho; null = nada a mudar. */
fun Pairing.learnLan(port: Int, hosts: List<String>): Pairing? {
    val ok = hosts.filter { PairingUri.isPrivateIpv4(it) && !it.startsWith("127.") }.distinct().take(8)
    if (port !in 1..65535 || ok.isEmpty() || port == lanPort && ok == lanHosts) return null
    return copy(lanPort = port, lanHosts = ok)
}

/**
 * SharedPreferences privadas do app + token cifrado com AES-GCM cuja chave fica no
 * Android Keystore (não exportável). Backup do app está desligado no manifesto.
 */
class CredentialStore(context: Context) {
    private val prefs = context.getSharedPreferences("jarvis_link", Context.MODE_PRIVATE)

    fun load(): Pairing? {
        val enc = prefs.getString("token_enc", null) ?: return null
        val token = runCatching { decrypt(enc) }.getOrNull() ?: return null
        return Pairing(
            deviceId = prefs.getString("device_id", "") ?: "",
            token = token,
            pin = prefs.getString("pin", "") ?: "",
            usbPort = prefs.getInt("usb_port", 8775),
            lanPort = prefs.getInt("lan_port", -1).takeIf { it > 0 },
            lanHosts = (prefs.getString("lan_hosts", "") ?: "").split(',').filter { it.isNotBlank() },
            coreId = prefs.getString("core_id", "") ?: "",
        ).takeIf { PinnedTls.isValidPin(it.pin) }
    }

    fun save(p: Pairing) {
        prefs.edit()
            .putString("device_id", p.deviceId)
            .putString("token_enc", encrypt(p.token))
            .putString("pin", p.pin)
            .putInt("usb_port", p.usbPort)
            .putInt("lan_port", p.lanPort ?: -1)
            .putString("lan_hosts", p.lanHosts.joinToString(","))
            .putString("core_id", p.coreId)
            .apply()
    }

    fun clear() {
        prefs.edit().clear().apply()
        runCatching { keyStore().deleteEntry(KEY_ALIAS) }
    }

    private fun keyStore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun key(): SecretKey {
        (keyStore().getEntry(KEY_ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    private fun encrypt(plain: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, key())
        val out = c.iv + c.doFinal(plain.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(out, Base64.NO_WRAP)
    }

    private fun decrypt(enc: String): String {
        val raw = Base64.decode(enc, Base64.NO_WRAP)
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, 12))
        return String(c.doFinal(raw, 12, raw.size - 12), Charsets.UTF_8)
    }

    private companion object {
        const val KEY_ALIAS = "jarvis_link_token"
    }
}
