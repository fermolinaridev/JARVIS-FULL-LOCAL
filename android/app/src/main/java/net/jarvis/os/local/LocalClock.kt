package net.jarvis.os.local

import android.content.Context
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.UUID

/**
 * Timers e alarmes do terminal. Rodam no próprio celular (funcionam com o PC
 * desligado) e sobrevivem a reinício do app. Limite: precisam do app em execução
 * — no JARVIS OS ele é o terminal dedicado; no launcher (fase 11) isso fica garantido.
 */
class LocalClock(
    context: Context,
    private val onRing: (JSONObject) -> Unit,
    private val onChange: (JSONArray) -> Unit,
) {
    data class Entry(val id: String, val kind: String, val at: Long, val label: String, val seconds: Int)

    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("jarvis_local", Context.MODE_PRIVATE)
    private val main = Handler(Looper.getMainLooper())
    private val entries = ArrayList<Entry>()
    private var ringtone: Ringtone? = null
    private val stopRingRunnable = Runnable { stopRinging() }

    private val ticker = object : Runnable {
        override fun run() {
            val now = System.currentTimeMillis()
            val due = synchronized(entries) { entries.filter { it.at <= now }.also { entries.removeAll(it.toSet()) } }
            if (due.isNotEmpty()) {
                save()
                due.forEach { ring(it) }
                publish()
            }
            main.postDelayed(this, 1000)
        }
    }

    init {
        load()
        main.post(ticker)
    }

    fun startTimer(seconds: Int, label: String): Entry =
        add(Entry(newId(), "timer", System.currentTimeMillis() + seconds * 1000L, label, seconds))

    fun setAlarm(hour: Int, minute: Int): Entry {
        val cal = Calendar.getInstance().apply {
            set(Calendar.HOUR_OF_DAY, hour); set(Calendar.MINUTE, minute)
            set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
            if (timeInMillis <= System.currentTimeMillis()) add(Calendar.DAY_OF_YEAR, 1)
        }
        return add(Entry(newId(), "alarm", cal.timeInMillis, "", 0))
    }

    fun cancel(kind: String? = null, id: String? = null): Int {
        val n = synchronized(entries) {
            val gone = entries.filter { (kind == null || it.kind == kind) && (id == null || it.id == id) }
            entries.removeAll(gone.toSet()); gone.size
        }
        if (n > 0) { save(); publish() }
        return n
    }

    fun list(): List<Entry> = synchronized(entries) { entries.sortedBy { it.at } }

    fun isRinging() = ringtone?.isPlaying == true

    fun stopRinging() {
        main.removeCallbacks(stopRingRunnable)
        ringtone?.let { runCatching { it.stop() } }
        ringtone = null
    }

    fun shutdown() {
        main.removeCallbacks(ticker)
        stopRinging()
    }

    fun publish() {
        val arr = JSONArray()
        list().forEach {
            arr.put(JSONObject().put("id", it.id).put("kind", it.kind).put("at", it.at).put("label", it.label))
        }
        onChange(arr)
    }

    private fun add(e: Entry): Entry {
        synchronized(entries) {
            if (entries.size >= 20) entries.removeAt(0)
            entries += e
        }
        save(); publish()
        return e
    }

    private fun ring(e: Entry) {
        stopRinging()
        val uri = RingtoneManager.getActualDefaultRingtoneUri(app, RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
        ringtone = runCatching { RingtoneManager.getRingtone(app, uri) }.getOrNull()?.apply {
            audioAttributes = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build()
            if (Build.VERSION.SDK_INT >= 28) isLooping = true
            runCatching { play() }
        }
        main.postDelayed(stopRingRunnable, 60_000) // não toca para sempre
        onRing(JSONObject().put("kind", e.kind).put("label", e.label).put("seconds", e.seconds))
    }

    private fun newId() = UUID.randomUUID().toString().take(8)

    private fun save() {
        val arr = JSONArray()
        list().forEach {
            arr.put(JSONObject().put("id", it.id).put("kind", it.kind).put("at", it.at)
                .put("label", it.label).put("seconds", it.seconds))
        }
        prefs.edit().putString("clock", arr.toString()).apply()
    }

    private fun load() {
        val raw = prefs.getString("clock", null) ?: return
        val arr = runCatching { JSONArray(raw) }.getOrNull() ?: return
        synchronized(entries) {
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                entries += Entry(o.optString("id"), o.optString("kind"), o.optLong("at"), o.optString("label"), o.optInt("seconds"))
            }
        }
        // o que venceu com o app fechado toca assim que ele abre (o ticker cuida disso)
    }
}
