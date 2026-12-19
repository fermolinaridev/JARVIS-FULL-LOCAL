package net.jarvis.os.local

import java.text.Normalizer
import java.util.Calendar

/**
 * "me lembra de ligar pro João amanhã às 15h" → texto + momento, sem LLM e sem o PC.
 * O horário pode vir antes ou depois do assunto; sem horário, devolve null (o pedido segue para o LLM).
 */
object Reminder {
    /** dayOffset: dias a partir de hoje; null = a próxima vez que esse horário acontecer. */
    data class At(val hour: Int, val minute: Int, val dayOffset: Int?, val weekday: Int?, val exact: Boolean)

    private val UNITS = listOf("uma", "duas", "tres", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze",
        "treze", "quatorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove")
    private val TENS = mapOf("vinte" to 20, "trinta" to 30, "quarenta" to 40, "cinquenta" to 50)
    private val ONES = listOf("um", "dois", "tres", "quatro", "cinco", "seis", "sete", "oito", "nove")

    /** Palavra → número, 1 a 59, formas do reconhecedor de voz. */
    private val NUMBERS: Map<String, Int> = buildMap {
        UNITS.forEachIndexed { i, w -> put(w, i + 1) }
        put("um", 1); put("dois", 2); put("catorze", 14)
        for ((t, v) in TENS) {
            put(t, v)
            ONES.forEachIndexed { i, o -> put("$t e $o", v + i + 1) }
        }
        put("vinte e uma", 21); put("vinte e duas", 22)
    }
    private val NUM = "(?:\\d{1,2}|" + NUMBERS.keys.sortedByDescending { it.length }.joinToString("|") + ")"
    private val PREFIX = Regex(
        "^(?:jarvis[,.!]?\\s+)?(?:me\\s+(?:lembr[ae]r?|avis[ae]r?)|lembre-me|lembra-me|avise-me|" +
            "(?:cri[ae]r?|coloc[ae]r?|adicion[ae]r?|faz|faca|bota)?\\s*(?:um\\s+)?lembrete)\\b[,:]?\\s*")
    private const val PERIOD = "(?:\\s+(?:da|de)\\s+(manha|tarde|noite|madrugada))?"
    private const val DAY = "(depois de amanha|amanha|hoje|(?:na |no |nesta |neste )?(?:proxim[ao] )?" +
        "(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:[- ]feira)?)"
    private val CLOCK = Regex(
        "\\b(?:(?:para |pra |la pel)?as\\s+($NUM)|a\\s+(uma|1)(?=\\s*(?:h|hora|da |e |:)))" +
            "(?:\\s*(?:horas?|h|:)(?![a-z]))?(?:\\s*(?:e\\s+)?(meia|$NUM)(?:\\s*(?:minutos|min))?(?![a-z]))?" + PERIOD + "(?![a-z0-9])" +
            "|\\b(?:ao |a )?(meio[- ]dia|meia[- ]noite)(\\s+e\\s+meia)?\\b")
    private val DAY_RX = Regex("\\b$DAY\\b")
    private val AFTER = Regex("\\b(?:daqui a|daqui|dentro de|em)\\s+((?:$NUM|meia|\\d{1,4})\\s*(?:segundos?|seg|minutos?|min|horas?|h)\\b" +
        "(?:\\s+e\\s+(?:meia|$NUM\\s*(?:minutos?|min|segundos?)))?)")
    private val WEEK = listOf("domingo", "segunda", "terca", "quarta", "quinta", "sexta", "sabado")
    private val EDGE = Regex("^(?:[\\s,.;:]+|(?:de|que|pra|para|pro|do|da|e|sobre)(?=\\s))+|[\\s,.;:!?]+$")

    /** Sem acento e em minúsculas, com o MESMO comprimento do original: os índices valem nos dois. */
    private fun fold(s: String): String = buildString {
        for (c in s) append(Normalizer.normalize(c.toString(), Normalizer.Form.NFD)[0].lowercaseChar())
    }

    private fun num(s: String): Int? = s.toIntOrNull() ?: NUMBERS[s.replace(Regex("\\s+"), " ")]

    fun parse(raw: String): LocalCommand? {
        var text = Normalizer.normalize(raw.trim(), Normalizer.Form.NFC)
        if (text.length > 200) return null
        val head = PREFIX.find(fold(text)) ?: return null
        text = text.substring(head.range.last + 1)
        var f = fold(text)

        AFTER.find(f)?.let { m ->
            val secs = LocalCommands.parseDuration(m.groupValues[1]) ?: return null
            return LocalCommand.StartTimer(secs, label(text.removeRange(m.range)))
        }

        val c = CLOCK.find(f) ?: return null
        var hour: Int
        var minute = 0
        var exact = true
        if (c.groupValues[5].isNotEmpty()) {
            hour = if (c.groupValues[5].endsWith("dia")) 12 else 0
            if (c.groupValues[6].isNotEmpty()) minute = 30
        } else {
            hour = num(c.groupValues[1].ifEmpty { c.groupValues[2] }) ?: return null
            c.groupValues[3].takeIf { it.isNotEmpty() }?.let { minute = if (it == "meia") 30 else num(it) ?: return null }
            when (c.groupValues[4]) {
                "tarde", "noite" -> if (hour in 1..11) hour += 12 else if (hour == 12 && c.groupValues[4] == "noite") hour = 0
                "" -> exact = hour !in 1..11
            }
        }
        if (hour !in 0..23 || minute !in 0..59) return null
        text = text.removeRange(c.range); f = f.removeRange(c.range)

        // o dia só vale encostado numa ponta do que sobrou ou no próprio horário ("pagar a conta de amanhã" fica no texto)
        var day: Int? = null
        var week: Int? = null
        val d = DAY_RX.findAll(f).firstOrNull { m ->
            val before = f.substring(0, m.range.first)
            before.isBlank() || f.substring(m.range.last + 1).isBlank() || m.range.last + 1 >= c.range.first - 1 && m.range.first <= c.range.first + 1
        }?.takeIf { !f.substring(0, it.range.first).trimEnd().endsWith(" de") }
        if (d != null) {
            val w = d.groupValues[1]
            when (w) {
                "hoje" -> day = 0
                "amanha" -> day = 1
                "depois de amanha" -> day = 2
                else -> week = WEEK.indexOfFirst { w.contains(it) } + 1 // Calendar.SUNDAY = 1
            }
            text = text.removeRange(d.range)
        }
        return LocalCommand.Remind(label(text), At(hour, minute, day, week, exact))
    }

    private fun label(s: String): String {
        val t = s.replace(Regex("\\s+"), " ").trim()
        val f = EDGE.replace(fold(t)) { "\u0000".repeat(it.value.length) } // preserva os índices
        return t.filterIndexed { i, _ -> f[i] != '\u0000' }.trim().take(80)
    }

    /** Momento do lembrete; null = já passou (ex.: "hoje às 8" dito às 10). */
    fun resolve(at: At, now: Long = System.currentTimeMillis()): Long? {
        fun moment(hour: Int, days: Int) = Calendar.getInstance().apply {
            timeInMillis = now
            set(Calendar.HOUR_OF_DAY, hour); set(Calendar.MINUTE, at.minute); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
            add(Calendar.DAY_OF_YEAR, days)
        }.timeInMillis
        // "às 3" sem período: com dia marcado, 1 a 5 é da tarde; sem dia, o próximo 3 do relógio
        val hour = if (!at.exact && at.hour in 1..5) at.hour + 12 else at.hour
        if (at.weekday != null) {
            val today = Calendar.getInstance().apply { timeInMillis = now }.get(Calendar.DAY_OF_WEEK)
            val ahead = (at.weekday - today + 7) % 7
            return moment(hour, ahead).takeIf { it > now } ?: moment(hour, ahead + 7)
        }
        if (at.dayOffset == 0) return listOf(at.hour, if (at.exact) at.hour else at.hour + 12).map { moment(it, 0) }.firstOrNull { it > now }
        if (at.dayOffset != null) return moment(hour, at.dayOffset)
        val hours = if (at.exact) listOf(at.hour) else listOf(at.hour, at.hour + 12)
        return (hours.map { moment(it, 0) } + hours.map { moment(it, 1) }).filter { it > now }.min()
    }
}
