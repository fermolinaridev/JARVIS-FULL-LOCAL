package net.jarvis.os

/**
 * Recebe a resposta aos pedaços, como o LLM a escreve, e devolve cada frase assim que ela fecha.
 * Mesmas regras do HUD do PC (frontend/app.js, ttsFeed): a 1ª fala sai cedo, as demais são agrupadas.
 */
class SentenceFeeder {
    private val buf = StringBuilder()
    private var sent = false

    /** Algum texto já entrou nesta resposta? */
    var active = false
        private set

    fun feed(text: String): List<String> {
        if (text.isEmpty()) return emptyList()
        active = true
        buf.append(text)
        val out = mutableListOf<String>()
        var cut = 0
        for (m in END.findAll(buf.toString())) {
            val end = m.range.last + 1
            if (end - cut >= (if (sent) 40 else 12)) {
                add(out, buf.substring(cut, end))
                cut = end
            }
        }
        buf.delete(0, cut)
        // Frase comprida sem ponto: corta na última vírgula para a voz não esperar o fim dela.
        if (buf.length > (if (sent) 160 else 70)) {
            val i = maxOf(buf.lastIndexOf(", "), buf.lastIndexOf("; "), buf.lastIndexOf(": "))
            if (i >= 25) {
                add(out, buf.substring(0, i + 1))
                buf.delete(0, i + 2)
            }
        }
        return out
    }

    /** Fim da resposta: o que sobrou. Se nenhum pedaço chegou, fala [fullText] inteiro. */
    fun finish(fullText: String): List<String> {
        val rest = if (active) buf.toString() else fullText
        reset()
        return Speaker.split(rest)
    }

    fun reset() {
        buf.setLength(0)
        sent = false
        active = false
    }

    private fun add(out: MutableList<String>, s: String) {
        val t = s.trim()
        if (t.isEmpty()) return
        out += t
        sent = true
    }

    private companion object {
        val END = Regex("[.!?…]+[\"')\\]]*\\s+|\\n+")
    }
}
