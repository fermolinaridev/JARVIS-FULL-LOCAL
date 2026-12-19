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
 * ordem. A síntese roda no PC; aqui só se baixa e toca o WAV. Uma thread busca o
 * áudio e outra toca, então a próxima frase fica pronta enquanto a atual soa.
 * Filas limitadas e canceláveis: uma resposta nova ou "parar" descarta o pendente.
 */
class Speaker(
    private val cacheDir: File,
    private val voiceDir: File, // biblioteca offline (VoiceLibrary)
    private val onSpeaking: (Boolean) -> Unit,
) {
    @Volatile var client: LinkClient? = null
    @Volatile private var generation = 0
    private val texts = LinkedBlockingQueue<Pair<Int, String>>(64)
    private val audios = LinkedBlockingQueue<Pair<Int, ByteArray>>(2) // só 2 à frente: cancelar não desperdiça a placa
    @Volatile private var fetching = -1 // geração cujo áudio está sendo pedido ao Core (-1 = nenhuma)
    @Volatile private var speaking = false
    @Volatile private var player: MediaPlayer? = null
    @Volatile private var playing: CountDownLatch? = null

    init {
        Thread(::fetchLoop, "jarvis-speech-fetch").apply { isDaemon = true; start() }
        Thread(::loop, "jarvis-speaker").apply { isDaemon = true; start() }
    }

    /** Fala [text], descartando o que estava tocando. */
    fun speak(text: String) {
        stop()
        val parts = if (text in VoiceLibrary.PHRASES) split(text)
        else SentenceFeeder().let { it.feed(text) + it.finish(text) }
        parts.forEach(::enqueue)
    }

    /** Com o PC fora: fala, em ordem, só as frases que o aparelho já tem guardadas. */
    fun speakStored(parts: List<String>) {
        stop()
        parts.filter { VoiceLibrary.fileFor(voiceDir, it).isFile }.forEach(::enqueue)
    }

    /** Acrescenta uma frase à fala atual (resposta chegando aos poucos). */
    fun enqueue(sentence: String) {
        texts.offer(generation to sentence)
    }

    fun stop() {
        generation++
        texts.clear()
        audios.clear()
        stopPlayer()
        audios.offer(generation to NOTHING) // acorda o tocador para ele avisar que calou
    }

    /** "Falando" vale desde o pedido do áudio: é quando o botão PARAR precisa aparecer. */
    private fun setSpeaking(on: Boolean) {
        if (speaking == on) return
        speaking = on
        onSpeaking(on)
    }

    private fun fetchLoop() {
        while (true) {
            fetching = -1
            val (gen, sentence) = texts.take()
            fetching = gen
            if (gen != generation) continue
            setSpeaking(true)
            // sempre entrega algo: é o tocador que encerra o estado "falando"
            audios.put(gen to (audioFor(sentence) ?: NOTHING))
        }
    }

    private fun stopPlayer() {
        player?.let { runCatching { it.stop() } }
        playing?.countDown() // stop() não dispara onCompletion
    }

    private fun loop() {
        while (true) {
            val item = if (speaking) audios.poll(300, TimeUnit.MILLISECONDS) else audios.take()
            if (item == null) {
                if (fetching == generation || texts.isNotEmpty()) continue // a próxima frase ainda está sendo gerada
                setSpeaking(false)
                continue
            }
            val (gen, wav) = item
            if (gen == generation && wav.isNotEmpty()) play(wav)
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

    /**
     * Baixa do Core as frases da biblioteca que faltam (uma vez, em segundo plano). Se a voz mudou
     * ([VoiceLibrary.REVISION]), regrava todas uma a uma: as antigas valem até a nova chegar.
     */
    fun prefetchLibrary() {
        if (prefetching) return
        val mark = File(voiceDir, "revision")
        val stale = runCatching { mark.readText() }.getOrNull() != VoiceLibrary.REVISION
        val missing = VoiceLibrary.CHUNKS.filter { stale || !VoiceLibrary.fileFor(voiceDir, it).isFile }
        if (missing.isEmpty()) return
        prefetching = true
        Thread({
            try {
                for (chunk in missing) {
                    val wav = runCatching { client?.speech(chunk) }.getOrNull() ?: break // Core caiu: tenta outro dia
                    store(VoiceLibrary.fileFor(voiceDir, chunk), wav)
                    if (chunk == missing.last()) store(mark, VoiceLibrary.REVISION.toByteArray())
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
        private val NOTHING = ByteArray(0)

        /** Um bloco do XTTS em português (limite de 203): maior que isso, o Core dividiria de novo. */
        private const val MAX_CHARS = 190

        /** Frases agrupadas em blocos de até [MAX_CHARS] (frase única maior passa inteira, até 600). */
        fun split(text: String): List<String> {
            val out = mutableListOf<String>()
            val cur = StringBuilder()
            for (s in text.split(Regex("(?<=[.!?…:;])\\s+"))) {
                val piece = s.trim()
                if (piece.isEmpty()) continue
                if (cur.isNotEmpty() && cur.length + piece.length + 1 > MAX_CHARS) {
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
