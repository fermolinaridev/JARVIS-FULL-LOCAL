package net.jarvis.os.local

import android.content.Context
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.UUID

/**
 * Timers e alarmes do terminal. Funcionam com o PC desligado e com o app fechado: a lista fica
 * no [LocalStore] e quem acorda o aparelho e toca é o [AlarmBell].
 */
class LocalClock(
    context: Context,
    private val onRing: (JSONObject) -> Unit,
    private val onStop: () -> Unit,
    private val onChange: (JSONArray) -> Unit,
) {
    private val app = context.applicationContext
    private val store = LocalStore.get(app)
    private val bell: (List<ClockEntry>) -> Unit = { rang ->
        if (rang.isEmpty()) onStop() else { rang.forEach { onRing(json(it)) }; publish() }
    }

    init {
        AlarmBell.listener = bell
        // Reabre o agendamento (ex.: depois de "forçar parada", que apaga os alarmes do sistema).
        runCatching { AlarmBell.schedule(app) }.onFailure { Log.e(TAG, "não agendado", it) }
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

    /** Lembrete = alarme com texto. */
    fun remind(at: Long, label: String): ClockEntry = add(ClockEntry(newId(), "alarm", at, label.ifEmpty { "lembrete" }, 0))

    fun cancel(kind: String? = null, id: String? = null, reminder: Boolean? = null): Int {
        val gone = list().filter {
            (kind == null || it.kind == kind) && (id == null || it.id == id) && (reminder == null || it.label.isNotEmpty() == reminder)
        }
        if (gone.isNotEmpty()) {
            store.removeClock(gone.map { it.id })
            AlarmBell.schedule(app)
            publish()
        }
        return gone.size
    }

    fun list(): List<ClockEntry> =
        runCatching { store.clock() }.onFailure { Log.e(TAG, "timers não lidos", it) }.getOrDefault(emptyList())

    fun stopRinging() = AlarmBell.stop(app)

    /** O toque e os agendamentos continuam sem o HUD. */
    fun shutdown() { if (AlarmBell.listener === bell) AlarmBell.listener = null }

    fun publish() {
        onChange(JSONArray().apply { list().forEach { put(json(it)) } })
    }

    /** HUD aberto no meio do toque: mostra o aviso. */
    fun publishRinging() = AlarmBell.ringing.forEach { onRing(json(it).put("resumed", true)) }

    private fun json(e: ClockEntry) = JSONObject().put("id", e.id).put("kind", e.kind).put("at", e.at)
        .put("label", e.label).put("seconds", e.seconds)

    /** Lança se não der para gravar ou agendar: quem chamou avisa, em vez de prometer o alarme. */
    private fun add(e: ClockEntry): ClockEntry {
        check(store.clock().size < MAX) { "limite de $MAX timers e alarmes" }
        store.putClock(e)
        try { AlarmBell.schedule(app) } catch (x: RuntimeException) { store.removeClock(listOf(e.id)); throw x }
        publish()
        return e
    }

    private fun newId() = UUID.randomUUID().toString().take(8)

    private companion object {
        const val TAG = "JarvisClock"
        const val MAX = 50
    }
}
