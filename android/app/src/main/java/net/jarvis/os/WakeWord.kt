package net.jarvis.os

import org.vosk.Model
import org.vosk.Recognizer

/**
 * "Jarvis" não está no vocabulário do modelo PT-BR. Com uma gramática curta, ele ouve o
 * nome como "já aves/avis/vis"; as outras frases são iscas, para que "já vi isso" ou
 * "já avisei" caiam nelas. Medidas em docs/WAKE_WORD.md.
 */
object WakePhrase {
    const val GRAMMAR = """["já vis","já aves","já avis","já vi isso","já vi","já viu esse","já viu","já vou","já vai","já avisei","já aviso","já avisou","já visitei","já havia","já","jardim","chaves","as chaves","chaves do","chaves é um","minhas chaves","as aves","esse serviço","que","eu já","[unk]"]"""

    private val NAME = Regex("^(\\[unk] )*((já )?(aves|avis)|já vis)( |$)")

    /** Voz abafada ou alto-falante: "Jarvis" vira "chaves". Só aceito se for a fala inteira. */
    private val ALONE = Regex("^(\\[unk] )*(já )?chaves$")

    fun matchesWhole(text: String): Boolean = matches(text) || ALONE.matches(text.trim())

    /** Só vale no começo da fala (ou depois de algo como "ei"). */
    fun matches(text: String): Boolean = NAME.containsMatchIn(text.trim())
}

/** Alimentado com blocos de 100 ms (16 kHz mono); true quando o nome foi dito. */
class WakeDetector(model: Model) : AutoCloseable {
    private val rec = Recognizer(model, 16000f, WakePhrase.GRAMMAR)
    private var hits = 0
    /** Última hipótese (só palavras da gramática), para diagnóstico. */
    var last = ""
        private set

    /** O som acabou: decide com o que foi ouvido e recomeça. */
    fun finish(): Boolean {
        last = text(rec.finalResult)
        reset()
        return WakePhrase.matchesWhole(last)
    }

    fun feed(pcm: ShortArray, n: Int): Boolean {
        VoskModel.dither(pcm, n)
        val ended = rec.acceptWaveForm(pcm, n)
        last = text(if (ended) rec.result else rec.partialResult)
        val ok = if (ended) WakePhrase.matchesWhole(last) else WakePhrase.matches(last)
        // Parcial: 3 blocos iguais, para dar tempo de "já vis" virar "já vi isso".
        hits = if (ok) hits + 1 else 0
        if (!ok || !ended && hits < STABLE) return false
        reset()
        return true
    }

    fun reset() { hits = 0; rec.reset() }
    override fun close() = rec.close()

    companion object {
        private const val STABLE = 3
        private val TEXT = Regex("\"(?:text|partial)\" : \"(.*?)\"")
        fun text(json: String): String = TEXT.find(json)?.groupValues?.get(1).orEmpty()
    }
}

/**
 * Deixa passar só quando há som acima do ruído da sala, para não decodificar silêncio o
 * dia inteiro. Piso = percentil 20 dos últimos 10 s: acompanha ventilador, rua etc. e
 * ignora os blocos quase zerados que o microfone entrega ao abrir.
 */
class SoundGate {
    private val levels = DoubleArray(WINDOW)
    private var count = 0
    private var quiet = 0
    var floor = 0.0
        private set
    var rms = 0.0
        private set
    var open = false
        private set

    fun update(pcm: ShortArray, n: Int): Boolean {
        var sum = 0.0
        for (i in 0 until n) sum += pcm[i].toDouble() * pcm[i]
        rms = Math.sqrt(sum / n.coerceAtLeast(1))
        levels[count++ % WINDOW] = rms
        val size = minOf(count, WINDOW)
        floor = levels.copyOf(size).apply { sort() }[size / 5]
        if (count <= WARMUP || rms > maxOf(40.0, floor * 2)) { open = true; quiet = 0 } // sem histórico, deixa passar
        else if (open && ++quiet >= HANG) open = false
        return open
    }

    private companion object {
        const val WINDOW = 100
        const val WARMUP = 10
        const val HANG = 10 // 1 s
    }
}
