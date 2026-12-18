package net.jarvis.os

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger

/** Lado do HUD do VoiceService. Tudo na thread principal. */
class VoiceClient(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private var service: Messenger? = null
    private var bound = false
    private var seq = 0
    private var failures = 0
    private var want: Pair<Int, (Int, String) -> Unit>? = null // comando ativo e quem recebe os eventos
    private var onStopped: (() -> Unit)? = null

    val available by lazy { VoskModel.packaged(context) }
    val activeKind: Int? get() = want?.first

    private val replies = Messenger(Handler(Looper.getMainLooper()) { m ->
        if (m.arg1 != seq) return@Handler true // de um comando antigo
        val text = m.data?.getString("text").orEmpty()
        if (m.what == VoiceService.STOPPED) released()
        else {
            val cb = want?.second
            if (m.what == VoiceService.LISTENING) failures = 0
            if (m.what == VoiceService.HEARD || m.what == VoiceService.ERROR) want = null
            cb?.invoke(m.what, text)
        }
        true
    })

    private val conn = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, b: IBinder) {
            service = Messenger(b)
            want?.let { send(it.first) }
        }

        /** O processo de voz caiu. O Android o recria sozinho; aqui só se avisa quem esperava. */
        override fun onServiceDisconnected(name: ComponentName) {
            service = null
            released()
            val cb = want?.second
            want = null
            cb?.invoke(VoiceService.ERROR, "o reconhecimento local reiniciou")
        }
    }

    fun start(kind: Int, onEvent: (Int, String) -> Unit) {
        released()
        want = kind to onEvent
        if (!bound) {
            bound = context.bindService(Intent(context, VoiceService::class.java), conn, Context.BIND_AUTO_CREATE)
            if (!bound) { want = null; onEvent(VoiceService.ERROR, "serviço de voz indisponível") }
        } else send(kind)
    }

    /** Solta o microfone e só então chama `then` (no máximo 800 ms depois). */
    fun stop(then: () -> Unit = {}) {
        val running = want != null
        want = null
        if (!running || service == null) { then(); return }
        released()
        onStopped = then
        send(VoiceService.STOP)
        val mine = seq
        main.postDelayed({ if (seq == mine) released() }, 800)
    }

    /** Pausa crescente antes de tentar de novo depois de erro (5 s a 5 min). */
    fun backoffMs(): Long = (5000L shl failures.coerceAtMost(6)).coerceAtMost(300_000L).also { failures++ }

    fun close() {
        want = null
        released()
        if (bound) runCatching { context.unbindService(conn) }
        bound = false
        service = null
    }

    private fun released() { onStopped?.let { onStopped = null; it() } }

    private fun send(kind: Int) {
        val s = service ?: return
        runCatching { s.send(Message.obtain(null, kind, ++seq, 0).apply { replyTo = replies }) }
    }
}
