package net.jarvis.os.local

/**
 * Trocas previsíveis do reconhecimento local (Vosk), vistas nos testes do A20: "timer" não
 * está no vocabulário dele e a primeira palavra depois do nome às vezes perde o começo.
 * Só se aplica ao texto do Vosk, nunca ao do Google nem ao digitado.
 */
object LocalSpeech {
    private val UNIT = "(segundos?|minutos?|horas?)"
    private val RULES = listOf(
        Regex("^(?:(?:um|o|e) )?(?:time|taime|temer|tímer|timing|times) (?:de|para) (?=(?:\\S+ ){1,4}$UNIT)") to "timer de ",
        Regex("^de ((?:\\S+ ){1,4}$UNIT)$") to "timer de $1",
        Regex("^(?:a|e|o|é) que horas") to "que horas",
        Regex("^(?:a corda|corda|acorda|acordar)( às| as| e| a)? (?=\\S+( e \\S+)? horas?)") to "me acorda às ",
        Regex("^(?:como |com |toca )?(uma?|a) música") to "toca $1 música",
        Regex("^chover ") to "vai chover ",
    )

    fun fix(text: String): String {
        var t = text.trim()
        for ((from, to) in RULES) t = from.replace(t, to)
        return t
    }
}
