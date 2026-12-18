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
class Speaker(
    private val cacheDir: File,
    private val voiceDir: File, // biblioteca offline (VoiceLibrary)
    private val onSpeaking: (Boolean) -> Unit,
) {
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
            val wav = audioFor(sentence) ?: continue
            if (gen != generation) continue
            if (!speaking) {
                speaking = true
                onSpeaking(true)
            }
            play(wav)
        }
    }

    /** Cache da biblioteca primeiro; senão, o Core (e guarda se for frase da biblioteca). */
    private fun audioFor(sentence: String): ByteArray? {
        val cached = VoiceLibrary.fileFor(voiceDir, sentence)
        if (cached.isFile) return runCatching { cached.readBytes() }.getOrNull()
        val wav = runCatching { client?.speech(sentence) }.getOrNull() ?: return null
        if (sentence in VoiceLibrary.CHUNKS) store(cached, wav)
        return wav
    }

    private fun store(f: File, wav: ByteArray) {
        runCatching {
            voiceDir.mkdirs()
            val tmp = File(voiceDir, f.name + ".tmp")
            tmp.writeBytes(wav)
            tmp.renameTo(f)
        }
    }

    @Volatile private var prefetching = false

    /** Baixa do Core as frases da biblioteca que faltam (uma vez, em segundo plano). */
    fun prefetchLibrary() {
        if (prefetching) return
        val missing = VoiceLibrary.CHUNKS.filter { !VoiceLibrary.fileFor(voiceDir, it).isFile }
        if (missing.isEmpty()) return
        prefetching = true
        Thread({
            try {
                for (chunk in missing) {
                    val wav = runCatching { client?.speech(chunk) }.getOrNull() ?: break // Core caiu: tenta outro dia
                    store(VoiceLibrary.fileFor(voiceDir, chunk), wav)
                }
            } finally {
                prefetching = false
            }
        }, "jarvis-voice-prefetch").apply { isDaemon = true; priority = Thread.MIN_PRIORITY; start() }
    }

    fun libraryStatus(): Pair<Int, Int> =
        VoiceLibrary.CHUNKS.count { VoiceLibrary.fileFor(voiceDir, it).isFile } to VoiceLibrary.CHUNKS.size

    /** Apaga a biblioteca (por exemplo, ao parear com outro Core ou trocar a voz). */
    fun clearLibrary() {
        voiceDir.listFiles()?.forEach { it.delete() }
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
