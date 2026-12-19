package net.jarvis.os.local

import android.content.ContentUris
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Build
import android.provider.MediaStore
import org.json.JSONArray
import org.json.JSONObject
import java.text.Normalizer

/**
 * Player das músicas guardadas no próprio aparelho (funciona sem o PC).
 * Lê a biblioteca pelo MediaStore (só leitura) e toca com MediaPlayer, pedindo
 * foco de áudio como qualquer player. Fila: a biblioteca toda ou o que casar
 * com uma busca ("tocar Legião Urbana").
 */
class LocalPlayer(context: Context, private val onChange: (JSONObject) -> Unit) {
    data class Track(val id: Long, val title: String, val artist: String, val album: String, val durationMs: Long, val folder: String)

    private val app = context.applicationContext
    private val audio = app.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var player: MediaPlayer? = null
    private var library: List<Track>? = null
    private var queue: List<Track> = emptyList()
    private var index = -1
    private var focus: AudioFocusRequest? = null

    @Volatile var playing = false
        private set

    val active: Boolean get() = index >= 0 && queue.isNotEmpty()

    @Synchronized fun library(reload: Boolean = false): List<Track> {
        library?.let { if (!reload) return it }
        val out = ArrayList<Track>()
        val cols = arrayOf(
            MediaStore.Audio.Media._ID, MediaStore.Audio.Media.TITLE, MediaStore.Audio.Media.ARTIST,
            MediaStore.Audio.Media.ALBUM, MediaStore.Audio.Media.DURATION, MediaStore.Audio.Media.DATA,
        )
        runCatching {
            app.contentResolver.query(
                MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, cols,
                "${MediaStore.Audio.Media.IS_MUSIC} != 0", null, "${MediaStore.Audio.Media.TITLE} ASC",
            )?.use { c ->
                while (c.moveToNext() && out.size < 5000) {
                    out.add(Track(c.getLong(0), c.getString(1) ?: "?", clean(c.getString(2)), clean(c.getString(3)), c.getLong(4),
                        c.getString(5)?.let { java.io.File(it).parentFile?.name }.orEmpty()))
                }
            }
        }
        library = out
        return out
    }

    private fun clean(s: String?) = if (s == null || s == "<unknown>") "" else s

    /** Busca por título, artista ou álbum (sem acento, sem maiúsculas). */
    fun search(query: String): List<Track> {
        val q = fold(query)
        if (q.isEmpty()) return library()
        val words = q.split(" ").filter { it.length > 1 }
        return library().filter { t ->
            val hay = fold("${t.title} ${t.artist} ${t.album}")
            words.all { hay.contains(it) }
        }
    }

    @Synchronized fun playQuery(query: String, shuffle: Boolean = false): Int {
        val found = search(query)
        if (found.isEmpty()) return 0
        queue = if (shuffle) found.shuffled() else found
        startAt(0)
        return found.size
    }

    /** Playlists locais = pastas com música (Music/Churrasco → "Churrasco"). */
    fun folders(): List<Pair<String, Int>> =
        library().filter { it.folder.isNotEmpty() }.groupingBy { it.folder }.eachCount().toList().sortedBy { fold(it.first) }

    /** Toca a pasta em ordem; devolve o nome dela, ou null se não existir. */
    @Synchronized fun playFolder(name: String): String? {
        val q = fold(name)
        if (q.isEmpty()) return null
        val names = folders().map { it.first }
        val folder = names.firstOrNull { it == name } ?: names.firstOrNull { fold(it) == q } ?: names.firstOrNull { fold(it).contains(q) } ?: return null
        queue = library().filter { it.folder == folder }
        startAt(0)
        return folder
    }

    @Synchronized fun playId(id: Long) {
        val all = library()
        val i = all.indexOfFirst { it.id == id }
        if (i < 0) return
        queue = all
        startAt(i)
    }

    @Synchronized fun toggle() { if (playing) pause() else resume() }

    @Synchronized fun pause() {
        player?.takeIf { it.isPlaying }?.pause()
        playing = false
        publish()
    }

    @Synchronized fun resume() {
        val p = player ?: run { if (queue.isNotEmpty()) startAt(maxOf(index, 0)); return }
        if (!requestFocus()) return
        p.start()
        playing = true
        publish()
    }

    @Synchronized fun next() { if (queue.isNotEmpty()) startAt((index + 1) % queue.size) }

    @Synchronized fun previous() {
        val p = player
        if (p != null && p.currentPosition > 3000) { p.seekTo(0); publish(); return }
        if (queue.isNotEmpty()) startAt(if (index <= 0) queue.size - 1 else index - 1)
    }

    @Synchronized fun stop() {
        player?.release()
        player = null
        playing = false
        index = -1
        queue = emptyList()
        abandonFocus()
        publish()
    }

    private fun startAt(i: Int) {
        player?.release()
        player = null
        index = i
        val t = queue[i]
        if (!requestFocus()) { playing = false; publish(); return }
        val uri = ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, t.id)
        val p = MediaPlayer()
        p.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
        try {
            p.setDataSource(app, uri)
            p.setOnCompletionListener { synchronized(this) { next() } }
            p.prepare()
            p.start()
            player = p
            playing = true
        } catch (_: Exception) {
            p.release()
            playing = false
        }
        publish()
    }

    private val focusListener = AudioManager.OnAudioFocusChangeListener { change ->
        synchronized(this) {
            when (change) {
                AudioManager.AUDIOFOCUS_LOSS, AudioManager.AUDIOFOCUS_LOSS_TRANSIENT -> pause()
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> player?.setVolume(0.3f, 0.3f)
                AudioManager.AUDIOFOCUS_GAIN -> player?.setVolume(1f, 1f)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun requestFocus(): Boolean {
        val r = if (Build.VERSION.SDK_INT >= 26) {
            val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).build())
                .setOnAudioFocusChangeListener(focusListener).build()
            focus = req
            audio.requestAudioFocus(req)
        } else audio.requestAudioFocus(focusListener, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN)
        return r == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
    }

    @Suppress("DEPRECATION")
    private fun abandonFocus() {
        if (Build.VERSION.SDK_INT >= 26) focus?.let { audio.abandonAudioFocusRequest(it) }
        else audio.abandonAudioFocus(focusListener)
    }

    @Synchronized fun state(): JSONObject {
        val t = queue.getOrNull(index)
        val p = player
        return JSONObject()
            .put("active", t != null)
            .put("playing", playing)
            .put("title", t?.title ?: JSONObject.NULL)
            .put("artist", t?.artist ?: JSONObject.NULL)
            .put("album", t?.album ?: JSONObject.NULL)
            .put("position_ms", runCatching { p?.currentPosition?.toLong() }.getOrNull() ?: JSONObject.NULL)
            .put("duration_ms", t?.durationMs ?: JSONObject.NULL)
            .put("queue", queue.size)
            .put("index", index)
    }

    fun libraryJson(query: String, limit: Int = 150): JSONObject {
        val found = search(query)
        val arr = JSONArray()
        found.take(limit).forEach {
            arr.put(JSONObject().put("id", it.id).put("title", it.title).put("artist", it.artist).put("duration_ms", it.durationMs))
        }
        return JSONObject().put("total", library().size).put("found", found.size).put("items", arr)
            .put("folders", JSONArray().apply { folders().forEach { (f, n) -> put(JSONObject().put("name", f).put("count", n)) } })
    }

    private fun publish() = onChange(state())

    companion object {
        fun fold(s: String): String =
            Normalizer.normalize(s.lowercase(), Normalizer.Form.NFD).replace(Regex("\\p{Mn}+"), "")
                .replace(Regex("[^a-z0-9 ]"), " ").replace(Regex("\\s+"), " ").trim()
    }
}
