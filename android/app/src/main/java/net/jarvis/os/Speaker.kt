package net.jarvis.os

import android.media.AudioAttributes
import android.media.MediaPlayer
import net.jarvis.os.link.LinkClient
import java.io.File
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Fala as respostas com a voz do Core (`/assistant/speech`), frase a frase e em
 * ordem. A síntese roda no PC; aqui só se baixa e toca o WAV. Fila limitada e
 * cancelável: uma resposta nova ou "parar" descarta o que estava pendente.
 */
class Speaker(private val cacheDir: File, private val onSpeaking: (Boolean) -> Unit) {
    @Volatile var client: LinkClient? = null
    @Volatile private var generation = 0
    private val queue = LinkedBlockingQueue<Pair<Int, String>>(32)
    @Volatile private var player: MediaPlayer? = null
    @Volatile private var playing: CountDownLatch? = null

    init {
        Thread(::loop, "jarvis-speaker").apply { isDaemon = true; start() }
    }

    fun speak(text: String) {
        val gen = ++generation
        queue.clear()
        stopPlayer()
        split(text).forEach { queue.offer(gen to it) }
    }

    fun stop() {
        generation++
        queue.clear()
        stopPlayer()
    }

    private fun stopPlayer() {
        player?.let { runCatching { it.stop() } }
        playing?.countDown() // stop() não dispara onCompletion
    }

    private fun loop() {
        var speaking = false
        while (true) {
            val item = if (speaking) queue.poll(300, TimeUnit.MILLISECONDS) else queue.take()
            if (item == null) {
                speaking = false
                onSpeaking(false)
                continue
            }
            val (gen, sentence) = item
            if (gen != generation) continue
            val wav = runCatching { client?.speech(sentence) }.getOrNull() ?: continue
            if (gen != generation) continue
            if (!speaking) {
                speaking = true
                onSpeaking(true)
            }
            play(wav)
        }
    }

    private fun play(wav: ByteArray) {
        val f = File(cacheDir, "fala.wav")
        f.writeBytes(wav)
        val done = CountDownLatch(1)
        playing = done
        val mp = MediaPlayer()
        try {
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(
                        if (android.os.Build.VERSION.SDK_INT >= 26) AudioAttributes.USAGE_ASSISTANT
                        else AudioAttributes.USAGE_MEDIA,
                    )
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            mp.setDataSource(f.absolutePath)
            mp.setOnCompletionListener { done.countDown() }
            mp.setOnErrorListener { _, _, _ -> done.countDown(); true }
            mp.prepare()
            player = mp
            mp.start()
            // rede de segurança: a fila anda mesmo se o player travar
            val ms = mp.duration.coerceAtLeast(0).toLong() + 1500
            done.await(ms, TimeUnit.MILLISECONDS)
        } catch (_: Exception) {
        } finally {
            player = null
            playing = null
            runCatching { mp.release() }
            f.delete() // o áudio não fica guardado
        }
    }

    companion object {
        /** Frases de até ~300 caracteres (o Core aceita 600). */
        fun split(text: String): List<String> {
            val out = mutableListOf<String>()
            val cur = StringBuilder()
            for (s in text.split(Regex("(?<=[.!?…:;])\\s+"))) {
                val piece = s.trim()
                if (piece.isEmpty()) continue
                if (cur.isNotEmpty() && cur.length + piece.length + 1 > 300) {
                    out += cur.toString(); cur.setLength(0)
                }
                if (cur.isNotEmpty()) cur.append(' ')
                cur.append(piece)
                while (cur.length > 600) {
                    out += cur.substring(0, 600); cur.delete(0, 600)
                }
            }
            if (cur.isNotEmpty()) out += cur.toString()
            return out
        }
    }
}
