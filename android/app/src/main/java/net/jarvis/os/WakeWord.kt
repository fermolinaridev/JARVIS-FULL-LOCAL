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

    private val NAME = Regex("^((\\[unk]|é) )*((já )?(aves|avis)|já vis)( |$)")

    /** Voz abafada ou alto-falante: "Jarvis" vira "chaves". Só aceito se for a fala inteira. */
    private val ALONE = Regex("^((\\[unk]|é) )*(já )?chaves$")

    /** "chaves que…": nome provável. Só se confirma se o que vier depois parecer um pedido. */
    private val MAYBE = Regex("^((\\[unk]|é) )*(já )?chaves(?!( do| é um)\\b)")
    fun maybe(text: String): Boolean = MAYBE.containsMatchIn(text.trim())

    private val REQUEST = Regex("^(a |o |e )?(que|qual|quais|quem|quando|onde|quanto|quantos|quantas|como (está|vai|faz)|por que|toc(a|ar|que)|paus(a|ar|e)|para|próxima|pula|aument(a|ar|e)|diminu(i|ir|a)|abaix(a|ar|e)|volume|abr(e|i|ir|a)|fech(a|ar|e)|lig(a|ar|ue)|deslig(a|ar|ue)|modo|time|timer|alarme|me (acorda|acorde|avisa|avise|lembra|lembre|diz|diga|fala)|lembr(a|e)|anot(a|e)|vai (chover|fazer)|clima|cri(a|e)|mostr(a|e)|procur(a|e)|pesquis(a|e)|cancel(a|e)|bom dia|boa noite)( |$)")
    fun looksLikeRequest(text: String): Boolean = REQUEST.containsMatchIn(text.trim())

    fun matchesWhole(text: String): Boolean = matches(text) || ALONE.matches(text.trim())

    /** Só vale no começo da fala (ou depois de "ei", que ele ouve como "é"). */
    fun matches(text: String): Boolean = NAME.containsMatchIn(text.trim())
}

/** Alimentado com blocos de 100 ms (16 kHz mono); true quando o nome foi dito. */
class WakeDetector(model: Model) : AutoCloseable {
    private val rec = Recognizer(model, 16000f, WakePhrase.GRAMMAR).apply { setWords(true); setPartialWords(true) }
    private var hits = 0
    private var doubts = 0
    /** O último acerto foi pelo caminho duvidoso ("chaves" e mais fala). */
    var weak = false
        private set
    /** Segundos de áudio (desde a criação) em que o nome terminou, no último acerto. */
    var nameEnd = 0.0
        private set
    /** Última hipótese (só palavras da gramática), para diagnóstico. */
    var last = ""
        private set

    /** O som acabou: decide com o que foi ouvido e recomeça. */
    fun finish(): Boolean {
        val json = rec.finalResult
        last = text(json)
        reset()
        weak = false
        return WakePhrase.matchesWhole(last).also { if (it) nameEnd = endOfName(json) }
    }

    fun feed(pcm: ShortArray, n: Int): Boolean {
        VoskModel.dither(pcm, n)
        val ended = rec.acceptWaveForm(pcm, n)
        val json = if (ended) rec.result else rec.partialResult
        last = text(json)
        val ok = if (ended) WakePhrase.matchesWhole(last) else WakePhrase.matches(last)
        // Parcial: 3 blocos iguais, para dar tempo de "já vis" virar "já vi isso".
        hits = if (ok) hits + 1 else 0
        doubts = if (!ok && WakePhrase.maybe(last)) doubts + 1 else 0
        weak = !ok && (ended && doubts > 0 || doubts >= DOUBT)
        if (!weak && (!ok || !ended && hits < STABLE)) return false
        nameEnd = endOfName(json)
        reset()
        return true
    }

    fun reset() { hits = 0; doubts = 0; rec.reset() }
    override fun close() = rec.close()

    companion object {
        private const val STABLE = 3
        private const val DOUBT = 10 // 1 s: se for só "chaves" e silêncio, a fala termina antes
        private val TEXT = Regex("\"(?:text|partial)\" : \"(.*?)\"")
        private val WORD = Regex("\\{[^{}]*\\}")
        private val END = Regex("\"end\" : ([0-9.]+)")
        private val NAME = Regex("\"word\" : \"(vis|aves|avis|chaves)\"")

        /** Fim da primeira palavra que representa o nome; 0 se a biblioteca não trouxe os tempos. */
        fun endOfName(json: String): Double =
            WORD.findAll(json).map { it.value }.firstOrNull { NAME.containsMatchIn(it) }
                ?.let { END.find(it)?.groupValues?.get(1)?.toDoubleOrNull() } ?: 0.0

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

/**
 * Espera o nome e, se a fala continuar ("Jarvis, que horas são?"), transcreve o resto com o
 * vocabulário livre a partir do instante em que o nome terminou. Blocos de 100 ms.
 */
class WakeSession(private val model: Model, private val onName: () -> Unit = {}, private val onPartial: (String) -> Unit = {}) : AutoCloseable {
    val gate = SoundGate()
    val detector = WakeDetector(model)
    private val preroll = ArrayDeque<ShortArray>() // começo da palavra, antes de o portão abrir
    private val heard = ArrayDeque<ShortArray>()   // últimos blocos vistos pelo detector
    private var fed = 0L                           // total de amostras entregues ao detector
    private var wasOpen = false

    private var free: Recognizer? = null
    private var blocks = 0
    private var spoke = false
    private var unsure = false
    private var silent = 0
    private var loud = 0.0
    private var partial = ""

    /** Estado sem o texto do pedido, para o log de diagnóstico. */
    fun trace() = "nome='${detector.last}' fim=${"%.2f".format(detector.nameEnd)} entregue=${"%.2f".format(fed / RATE.toDouble())} blocos=$blocks falou=$spoke silencio=$silent limiar=${loud.toInt()}"

    /** null = continue; "" = só o nome foi dito; texto = o pedido que veio junto. */
    fun feed(buf: ShortArray, n: Int): String? {
        free?.let { return confirm(follow(it, buf, n)) }
        val open = gate.update(buf, n)
        var hit = false
        if (open) {
            if (!wasOpen) while (preroll.isNotEmpty()) detect(preroll.removeFirst())
            hit = detect(buf.copyOf(n))
        } else {
            if (wasOpen) hit = detector.finish()
            preroll.addLast(buf.copyOf(n))
            if (preroll.size > PREROLL) preroll.removeFirst()
        }
        wasOpen = open
        if (!hit) return null
        unsure = detector.weak
        if (!unsure) onName()
        loud = maxOf(40.0, gate.floor * 2) // mesmo critério do portão: voz baixa também conta
        return confirm(startFollowing())
    }

    /** Nome duvidoso: só vale se veio um pedido; senão volta a esperar, sem mostrar nada. */
    private fun confirm(r: String?): String? {
        if (r == null || !unsure) return r
        unsure = false
        if (WakePhrase.looksLikeRequest(net.jarvis.os.local.LocalSpeech.fix(r))) { onName(); return r }
        free?.close()
        free = null
        blocks = 0; silent = 0; spoke = false; partial = ""
        return null
    }

    private fun detect(b: ShortArray): Boolean {
        val hit = detector.feed(b, b.size)
        fed += b.size
        heard.addLast(b)
        if (heard.size > HISTORY) heard.removeFirst()
        return hit
    }

    private fun startFollowing(): String? {
        val all = ShortArray(heard.sumOf { it.size })
        var at = 0
        for (b in heard) { b.copyInto(all, at); at += b.size }
        val from = ((detector.nameEnd - LEAD) * RATE).toLong() - (fed - all.size)
        if (from !in 0..all.size.toLong()) return "" // sem o tempo da palavra: pede a fala de novo
        val rest = all.copyOfRange(from.toInt(), all.size)
        val rec = Recognizer(model, RATE.toFloat())
        free = rec
        var i = 0
        while (i < rest.size) {
            val n = minOf(CHUNK, rest.size - i)
            follow(rec, rest.copyOfRange(i, i + n), n)?.let { return it }
            i += n
        }
        return null
    }

    private fun follow(rec: Recognizer, buf: ShortArray, n: Int): String? {
        blocks++
        var sum = 0.0
        for (i in 0 until n) sum += buf[i].toDouble() * buf[i]
        // o primeiro bloco ainda pode ter o fim do "s" de Jarvis
        if (blocks > 1 && Math.sqrt(sum / n) > loud) { spoke = true; silent = 0 } else silent++
        VoskModel.dither(buf, n)
        if (rec.acceptWaveForm(buf, n)) {
            val t = clean(WakeDetector.text(rec.result))
            if (t.isNotEmpty() || !spoke) return t
        }
        val p = if (blocks % 3 == 0 || !spoke && blocks >= PAUSE) clean(WakeDetector.text(rec.partialResult)) else null
        if (p != null && p.length >= 4) spoke = true // abaixo do limiar, mas são palavras
        if (!spoke && blocks >= PAUSE) return ""
        if (p != null && spoke) {
            if (p.isNotEmpty() && p != partial) { partial = p; if (!unsure) onPartial(p) }
            if (p.isEmpty() && blocks >= NOISE) return "" // houve som, mas não fala
        }
        // o Vosk sozinho espera mais de 1 s para dar a fala por encerrada
        return if (blocks >= MAX || spoke && silent >= PAUSE) clean(WakeDetector.text(rec.finalResult)) else null
    }

    override fun close() { detector.close(); free?.close() }

    companion object {
        const val RATE = 16000
        const val CHUNK = 1600
        private const val PREROLL = 5
        private const val LEAD = 0.08 // recuo do corte: o fim do nome vem um pouco atrasado
        private const val HISTORY = 40
        private const val PAUSE = 8   // 0,8 s de silêncio depois do nome: o pedido virá depois
        private const val NOISE = 25
        private const val MAX = 120
        fun clean(t: String) = t.replace("[unk]", " ").replace(Regex("\\s+"), " ").trim()
    }
}
