package net.jarvis.os

import android.annotation.SuppressLint
import android.app.Service
import android.content.Intent
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.Message
import android.os.Messenger
import android.util.Log
import org.vosk.Recognizer

/**
 * Escuta local (palavra de ativação e ditado sem internet) no processo ":voice": a
 * biblioteca nativa pode abortar, e isso não pode derrubar o HUD. O áudio só existe na
 * memória: nada é gravado nem enviado. Só liga a pedido da tela visível (VoiceClient).
 */
class VoiceService : Service() {
    private val control = HandlerThread("voice-control").apply { start() }
    private var worker: Thread? = null
    @Volatile private var run = 0 // muda a cada comando: o laço antigo termina

    private val messenger by lazy {
        Messenger(Handler(control.looper) { m ->
            val reply = m.replyTo
            val id = m.arg1
            run++
            worker?.let { it.join(1500) }
            worker = null
            when (m.what) {
                WAKE, DICTATE -> {
                    val mine = run
                    val kind = m.what // a Message é reciclada depois daqui
                    worker = Thread({ listen(kind, mine, id, reply) }, "voice-loop").apply { start() }
                }
                else -> send(reply, STOPPED, id)
            }
            true
        })
    }

    override fun onBind(intent: Intent) = messenger.binder

    override fun onUnbind(intent: Intent?): Boolean { run++; return false }

    override fun onDestroy() { run++; control.quitSafely(); super.onDestroy() }

    private fun send(to: Messenger?, what: Int, id: Int, text: String = "") {
        runCatching { to?.send(Message.obtain(null, what, id, 0).apply { data = Bundle().apply { putString("text", text) } }) }
    }

    @SuppressLint("MissingPermission") // conferida pela Activity; sem ela o AudioRecord falha e vira erro
    private fun listen(kind: Int, mine: Int, id: Int, reply: Messenger?) {
        var mic: AudioRecord? = null
        var heard: String? = null
        try {
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_AUDIO)
            val model = VoskModel.get(this)
            if (mine != run) return
            val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            // 2 s de folga: o celular pode atrasar a decodificação sem perder fala
            mic = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(min, RATE * 4))
            check(mic.state == AudioRecord.STATE_INITIALIZED) { "microfone indisponível" }
            mic.startRecording()
            check(mic.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "microfone ocupado" }
            send(reply, LISTENING, id)
            heard = if (kind == WAKE) wake(model, mic, mine, id, reply) else dictate(model, mic, mine, id, reply)
        } catch (e: Throwable) {
            Log.w(TAG, "escuta local falhou", e)
            if (mine == run) send(reply, ERROR, id, e.message ?: "falha na escuta local")
            return
        } finally {
            mic?.let { runCatching { it.stop() }; it.release() } // solto antes do aviso: o próximo a usar já encontra livre
        }
        if (mine == run && heard != null) send(reply, HEARD, id, heard)
    }

    private fun wake(model: org.vosk.Model, mic: AudioRecord, mine: Int, id: Int, reply: Messenger?): String? {
        var blocks = 0
        val debug = Log.isLoggable(TAG, Log.DEBUG) // adb shell setprop log.tag.JarvisVoice DEBUG (níveis e gramática, nunca o pedido)
        val session = WakeSession(model, onName = { send(reply, NAME, id) }, onPartial = { send(reply, PARTIAL, id, it) })
        session.use { w ->
            val buf = ShortArray(CHUNK)
            while (mine == run) {
                val n = mic.read(buf, 0, CHUNK)
                check(n > 0) { "leitura do microfone falhou ($n)" }
                w.feed(buf, n)?.let {
                    if (debug) Log.d(TAG, "decidido: ${it.split(' ').count { p -> p.isNotEmpty() }} palavras; ${w.trace()}")
                    return it
                }
                if (debug && ++blocks % 5 == 0)
                    Log.d(TAG, "portão ${if (w.gate.open) "aberto" else "fechado"}: rms=${w.gate.rms.toInt()} piso=${w.gate.floor.toInt()} gramatica='${w.detector.last}'")
            }
        }
        return null
    }

    /** Fala livre em português. Devolve "" se ninguém falou. */
    private fun dictate(model: org.vosk.Model, mic: AudioRecord, mine: Int, id: Int, reply: Messenger?): String? {
        Recognizer(model, RATE.toFloat()).use { rec ->
            val buf = ShortArray(CHUNK)
            var last = ""
            var blocks = 0
            while (mine == run) {
                val n = mic.read(buf, 0, CHUNK)
                check(n > 0) { "leitura do microfone falhou ($n)" }
                VoskModel.dither(buf, n)
                blocks++
                if (rec.acceptWaveForm(buf, n)) {
                    val t = WakeSession.clean(WakeDetector.text(rec.result))
                    if (t.isNotEmpty()) return t
                } else if (blocks % 3 == 0) {
                    val p = WakeSession.clean(WakeDetector.text(rec.partialResult))
                    if (p.isNotEmpty() && p != last) { last = p; send(reply, PARTIAL, id, p) }
                }
                if (blocks > MAX_BLOCKS || last.isEmpty() && blocks > SILENCE_BLOCKS)
                    return WakeSession.clean(WakeDetector.text(rec.finalResult))
            }
        }
        return null
    }

    companion object {
        const val WAKE = 1
        const val DICTATE = 2
        const val STOP = 3
        const val LISTENING = 10
        const val HEARD = 11
        const val PARTIAL = 12
        const val ERROR = 13
        const val STOPPED = 14
        const val NAME = 15
        private const val TAG = "JarvisVoice"
        private const val RATE = 16000
        private const val CHUNK = 1600 // 100 ms
        private const val SILENCE_BLOCKS = 60 // 6 s sem fala
        private const val MAX_BLOCKS = 150
    }
}
