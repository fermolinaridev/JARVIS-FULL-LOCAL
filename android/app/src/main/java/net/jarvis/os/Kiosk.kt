package net.jarvis.os

import android.app.Activity
import android.app.ActivityManager
import android.app.admin.DeviceAdminReceiver
import android.app.admin.DevicePolicyManager
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import org.json.JSONObject
import java.security.SecureRandom
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec

/** Admin do aparelho. Inerte até o usuário torná-lo Device Owner pelo adb (docs/KIOSK.md). */
class JarvisAdmin : DeviceAdminReceiver()

/**
 * Início automático: com o JARVIS como tela inicial o Android já abre o app no boot;
 * este receptor cobre o caso sem launcher padrão quando o sistema permitir.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        // Religar ou atualizar apaga os agendamentos do sistema: refaz antes de tudo, com ou sem início automático.
        runCatching { net.jarvis.os.local.AlarmBell.schedule(context) }.onFailure { android.util.Log.e("JarvisAlarm", "não reagendado", it) }
        val prefs = context.getSharedPreferences(Kiosk.PREFS, Context.MODE_PRIVATE)
        if (!prefs.getBoolean("autostart", true)) return
        runCatching {
            context.startActivity(Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }
}

/**
 * Modo quiosque (Lock Task). Com Device Owner: travamento completo, só o JARVIS (e o
 * Spotify oficial, se instalado). Sem ele: fixação de tela do Android, que o próprio
 * sistema deixa desfazer. Saída sempre por PIN; o menu de energia continua disponível.
 */
class Kiosk(private val activity: Activity) {
    private val ctx = activity.applicationContext
    private val dpm = ctx.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
    private val am = ctx.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
    private val admin = ComponentName(ctx, JarvisAdmin::class.java)
    private val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    val isDeviceOwner: Boolean get() = dpm.isDeviceOwnerApp(ctx.packageName)

    val locked: Boolean get() = am.lockTaskModeState != ActivityManager.LOCK_TASK_MODE_NONE

    val wanted: Boolean get() = prefs.getBoolean("kiosk", false)

    fun hasPin() = prefs.contains("pin_hash")

    fun setPin(pin: String): Boolean {
        if (!PIN_RE.matches(pin)) return false
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        prefs.edit().putString("pin_salt", salt.toHex()).putString("pin_hash", hash(pin, salt).toHex())
            .putInt("pin_fails", 0).apply()
        return true
    }

    /** Confere o PIN com atraso crescente após erros (contra tentativa e erro). */
    fun checkPin(pin: String): Boolean {
        val until = prefs.getLong("pin_block_until", 0)
        if (System.currentTimeMillis() < until) return false
        val salt = prefs.getString("pin_salt", null)?.fromHex() ?: return false
        val ok = hash(pin, salt).toHex() == prefs.getString("pin_hash", "")
        val fails = if (ok) 0 else prefs.getInt("pin_fails", 0) + 1
        val ed = prefs.edit().putInt("pin_fails", fails)
        if (fails >= 3) ed.putLong("pin_block_until", System.currentTimeMillis() + 30_000L * (1 shl minOf(fails - 3, 5)))
        ed.apply()
        return ok
    }

    fun blockedSeconds(): Int = ((prefs.getLong("pin_block_until", 0) - System.currentTimeMillis()) / 1000).toInt().coerceAtLeast(0)

    /** Entra no quiosque (precisa de PIN definido). Chamado também ao abrir o app se estava ativo. */
    fun enter(): Boolean {
        if (!hasPin()) return false
        prefs.edit().putBoolean("kiosk", true).apply()
        if (isDeviceOwner) {
            val pkgs = mutableListOf(ctx.packageName)
            if (runCatching { ctx.packageManager.getPackageInfo(SPOTIFY, 0) }.isSuccess) pkgs.add(SPOTIFY)
            dpm.setLockTaskPackages(admin, pkgs.toTypedArray())
            if (Build.VERSION.SDK_INT >= 28) {
                // mantém o menu de energia e a barra de status mínima: nunca prender o usuário
                dpm.setLockTaskFeatures(admin, DevicePolicyManager.LOCK_TASK_FEATURE_GLOBAL_ACTIONS or
                    DevicePolicyManager.LOCK_TASK_FEATURE_SYSTEM_INFO)
            }
        }
        if (!locked) runCatching { activity.startLockTask() }
        return true
    }

    fun exit() {
        prefs.edit().putBoolean("kiosk", false).apply()
        if (locked) runCatching { activity.stopLockTask() }
    }

    /** Recuperação: devolve o aparelho ao normal (sai do quiosque e larga o Device Owner). */
    @Suppress("DEPRECATION")
    fun releaseOwner(): Boolean {
        exit()
        if (!isDeviceOwner) return false
        return runCatching { dpm.clearDeviceOwnerApp(ctx.packageName) }.isSuccess
    }

    fun state(): JSONObject = JSONObject()
        .put("wanted", wanted).put("locked", locked).put("device_owner", isDeviceOwner)
        .put("has_pin", hasPin()).put("autostart", prefs.getBoolean("autostart", true))
        .put("blocked_s", blockedSeconds())
        .put("version", runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: "?")

    fun setAutostart(on: Boolean) = prefs.edit().putBoolean("autostart", on).apply()

    companion object {
        const val PREFS = "jarvis_kiosk"
        const val SPOTIFY = "com.spotify.music"
        val PIN_RE = Regex("^[0-9]{4,8}$")

        fun hash(pin: String, salt: ByteArray): ByteArray =
            SecretKeyFactory.getInstance("PBKDF2WithHmacSHA1")
                .generateSecret(PBEKeySpec(pin.toCharArray(), salt, 20000, 256)).encoded

        private fun ByteArray.toHex() = joinToString("") { "%02x".format(it) }
        private fun String.fromHex() = chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    }
}
