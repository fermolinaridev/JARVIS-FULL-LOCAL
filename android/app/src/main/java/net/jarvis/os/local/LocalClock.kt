package net.jarvis.os.local

import android.content.Context
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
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
    private val app = context.applicationContext
    private val store = LocalStore.get(app)
    private val main = Handler(Looper.getMainLooper())
    private val entries = ArrayList<ClockEntry>()
    private var ringtone: Ringtone? = null
    private val stopRingRunnable = Runnable { stopRinging() }

    private val ticker = object : Runnable {
        override fun run() {
            val now = System.currentTimeMillis()
            val due = synchronized(entries) { entries.filter { it.at <= now }.also { entries.removeAll(it.toSet()) } }
            if (due.isNotEmpty()) {
                due.forEach { ring(it) }
                // só sai do disco depois de tocar: se o app cair aqui, toca de novo ao abrir
                forget(due)
                publish()
            }
            main.postDelayed(this, 1000)
        }
    }

    init {
        load()
        main.post(ticker)
    }

    fun startTimer(seconds: Int, label: String): ClockEntry =
        add(ClockEntry(newId(), "timer", System.currentTimeMillis() + seconds * 1000L, label, seconds))

    fun setAlarm(hour: Int, minute: Int): ClockEntry {
        val cal = Calendar.getInstance().apply {
            set(Calendar.HOUR_OF_DAY, hour); set(Calendar.MINUTE, minute)
            set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
            if (timeInMillis <= System.currentTimeMillis()) add(Calendar.DAY_OF_YEAR, 1)
        }
        return add(ClockEntry(newId(), "alarm", cal.timeInMillis, "", 0))
    }

    fun cancel(kind: String? = null, id: String? = null): Int {
        val gone = synchronized(entries) {
            entries.filter { (kind == null || it.kind == kind) && (id == null || it.id == id) }.also { entries.removeAll(it.toSet()) }
        }
        if (gone.isNotEmpty()) { forget(gone); publish() }
        return gone.size
    }

    fun list(): List<ClockEntry> = synchronized(entries) { entries.sortedBy { it.at } }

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

    /** Lança se não der para gravar (ex.: sem espaço): quem chamou avisa, em vez de prometer o alarme. */
    private fun add(e: ClockEntry): ClockEntry {
        synchronized(entries) { check(entries.size < MAX) { "limite de $MAX timers e alarmes" } }
        store.putClock(e)
        synchronized(entries) { entries += e }
        publish()
        return e
    }

    private fun forget(gone: List<ClockEntry>) {
        runCatching { store.removeClock(gone.map { it.id }) }.onFailure { Log.e("JarvisClock", "timer não apagado", it) }
    }

    private fun ring(e: ClockEntry) {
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

    private companion object { const val MAX = 50 }

    private fun load() {
        val saved = runCatching { store.clock() }.onFailure { Log.e("JarvisClock", "timers não lidos", it) }.getOrDefault(emptyList())
        synchronized(entries) { entries += saved }
        // o que venceu com o app fechado toca assim que ele abre (o ticker cuida disso)
    }
}
