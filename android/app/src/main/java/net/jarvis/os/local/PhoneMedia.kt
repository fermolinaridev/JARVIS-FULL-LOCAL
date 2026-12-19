package net.jarvis.os.local

import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.util.Base64
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import kotlin.concurrent.thread

/**
 * O Android só mostra a música de outros apps (título, capa, botões) a quem tem "acesso a
 * notificações". O JARVIS precisa dessa chave, mas não das notificações: ao ser conectado, o
 * serviço se desliga na hora e nunca recebe nenhuma.
 */
class MediaAccess : NotificationListenerService() {
    override fun onListenerConnected() = requestUnbind()
}

/** O que está tocando no celular (Spotify etc.), pela API pública de sessões de mídia. Só com a tela do JARVIS aberta. */
class PhoneMedia(private val context: Context, private val emit: (String, JSONObject) -> Unit) {
    private val component = ComponentName(context, MediaAccess::class.java)
    private val manager = context.getSystemService(MediaSessionManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private var current: MediaController? = null
    private var controllers: List<MediaController> = emptyList()
    private var started = false
    private var coverKey = ""

    val granted: Boolean
        get() = Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners").orEmpty()
            .split(':').any { ComponentName.unflattenFromString(it) == component }

    private val sessions = MediaSessionManager.OnActiveSessionsChangedListener { attach(it.orEmpty()) }

    private val callback = object : MediaController.Callback() {
        override fun onMetadataChanged(metadata: MediaMetadata?) = choose()
        override fun onPlaybackStateChanged(state: PlaybackState?) = choose()
        override fun onSessionDestroyed() = choose()
    }

    /** Chamar na thread principal. */
    fun start() {
        if (started || !granted) { publish(); return }
        try {
            manager.addOnActiveSessionsChangedListener(sessions, component, main)
            started = true
            attach(manager.getActiveSessions(component))
        } catch (_: SecurityException) { // permissão retirada entre a checagem e o uso
            publish()
        }
    }

    fun stop() {
        if (!started) return
        started = false
        manager.removeOnActiveSessionsChangedListener(sessions)
        controllers.forEach { it.unregisterCallback(callback) }
        controllers = emptyList()
        current = null
    }

    private fun attach(list: List<MediaController>) {
        controllers.forEach { it.unregisterCallback(callback) }
        controllers = list.filter { it.packageName != context.packageName }
        controllers.forEach { it.registerCallback(callback, main) }
        choose()
    }

    private fun playing(c: MediaController) = c.playbackState?.state in setOf(PlaybackState.STATE_PLAYING, PlaybackState.STATE_BUFFERING)

    private fun choose() {
        current = controllers.firstOrNull(::playing) ?: controllers.firstOrNull { it.metadata?.getString(MediaMetadata.METADATA_KEY_TITLE) != null }
        publish()
    }

    private fun publish() {
        val out = JSONObject().put("granted", granted).put("active", false)
        val c = current
        val m = c?.metadata
        val title = m?.getString(MediaMetadata.METADATA_KEY_TITLE)
        if (c != null && m != null && title != null) {
            val st = c.playbackState
            val on = playing(c)
            var pos = st?.position ?: 0L
            if (on && st != null) pos += ((SystemClock.elapsedRealtime() - st.lastPositionUpdateTime) * st.playbackSpeed).toLong()
            val artist = m.getString(MediaMetadata.METADATA_KEY_ARTIST) ?: m.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST) ?: ""
            val album = m.getString(MediaMetadata.METADATA_KEY_ALBUM) ?: ""
            val key = "$title|$artist|$album"
            val label = runCatching {
                context.packageManager.run { getApplicationLabel(getApplicationInfo(c.packageName, 0)).toString() }
            }.getOrDefault("")
            out.put("active", true).put("app", label).put("title", title).put("artist", artist).put("album", album)
                .put("playing", on).put("position_ms", pos.coerceAtLeast(0))
                .put("duration_ms", m.getLong(MediaMetadata.METADATA_KEY_DURATION)).put("cover", key)
            // a capa pode chegar um instante depois do título
            val art = m.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) ?: m.getBitmap(MediaMetadata.METADATA_KEY_ART)
            if (art != null && key != coverKey) {
                coverKey = key
                thread(isDaemon = true) { runCatching { emit("cover", JSONObject().put("src", "phone").put("id", key).put("data", dataUri(art))) } }
            }
        }
        emit("phone_media", out)
    }

    private fun dataUri(b: Bitmap): String {
        val side = maxOf(b.width, b.height)
        val s = if (side > MAX_SIDE) Bitmap.createScaledBitmap(b, b.width * MAX_SIDE / side, b.height * MAX_SIDE / side, true) else b
        val bytes = ByteArrayOutputStream().also { s.compress(Bitmap.CompressFormat.JPEG, 85, it) }.toByteArray()
        return "data:image/jpeg;base64," + Base64.encodeToString(bytes, Base64.NO_WRAP)
    }

    /** Botões da tela (só pelo toque). false = nenhuma sessão para controlar. */
    fun control(cmd: String): Boolean {
        val c = current ?: return false
        val t = c.transportControls
        when (cmd) {
            "toggle" -> if (playing(c)) t.pause() else t.play()
            "next" -> t.skipToNext()
            "prev" -> t.skipToPrevious()
            else -> return false
        }
        return true
    }

    private companion object { const val MAX_SIDE = 640 }
}
