package net.jarvis.os.local

import java.text.Normalizer

/** Comandos que o celular resolve sozinho, sem LLM e sem o PC. */
sealed class LocalCommand {
    data class StartTimer(val seconds: Int, val label: String) : LocalCommand()
    data class SetAlarm(val hour: Int, val minute: Int) : LocalCommand()
    /** Lembrete com horário: toca como alarme e mostra o texto. */
    data class Remind(val label: String, val at: Reminder.At) : LocalCommand()
    object CancelReminders : LocalCommand()
    object CancelTimers : LocalCommand()
    object CancelAlarms : LocalCommand()
    object StopRinging : LocalCommand()
    object ListTimers : LocalCommand()
    data class AddNote(val text: String) : LocalCommand()
    object ListNotes : LocalCommand()
    object TellTime : LocalCommand()
    /** Modo operacional do Core (normal, standby, developer, gaming, research). */
    data class SetMode(val mode: String) : LocalCommand()
    /** Player local do aparelho: op = play (query opcional), folder (playlist = pasta), pause, resume, next, prev, stop. */
    data class Music(val op: String, val query: String = "") : LocalCommand()
    /** Clima direto do celular (só com o PC fora). Cidade vazia = a padrão; [set] troca a padrão. */
    data class Weather(val city: String, val day: String, val set: Boolean = false) : LocalCommand()
    /** Só abre o app oficial do Spotify neste aparelho; não escolhe nem controla músicas. */
    object OpenSpotify : LocalCommand()
    /** Wake-on-LAN: ligar o computador pelo Wi-Fi (funciona com o PC desligado). */
    object WakePc : LocalCommand()
    /** Desligar o computador: só pergunta; quem desliga é a confirmação. */
    object PowerOffPc : LocalCommand()
    /** Abrir (true) ou sair (false) do Night Mode. */
    data class Night(val on: Boolean) : LocalCommand()
}

/**
 * Reconhecimento determinístico em PT-BR. Timers e alarmes são sempre locais;
 * a hora também; notas só quando o Core está fora (com ele online, o pedido vai para o
 * LLM, que tem as ferramentas de notas do PC).
 */
object LocalCommands {
    private val NUMBERS = mapOf(
        "um" to 1, "uma" to 1, "dois" to 2, "duas" to 2, "tres" to 3, "quatro" to 4, "cinco" to 5,
        "seis" to 6, "sete" to 7, "oito" to 8, "nove" to 9, "dez" to 10, "onze" to 11, "doze" to 12,
        "quinze" to 15, "vinte" to 20, "trinta" to 30, "quarenta" to 40, "quarenta e cinco" to 45,
        "meia" to 30, "meio" to 30,
    )

    fun normalize(s: String): String =
        Normalizer.normalize(s.lowercase().trim(), Normalizer.Form.NFD)
            .replace(Regex("\\p{Mn}+"), "")
            .replace(Regex("\\s+"), " ")
            .trimEnd('.', '!', '?', ' ')

    private fun words2digits(s: String): String {
        var out = " $s "
        // maiores primeiro ("quarenta e cinco" antes de "cinco")
        for ((w, n) in NUMBERS.entries.sortedByDescending { it.key.length }) {
            out = out.replace(Regex("(?<=\\s)${Regex.escape(w)}(?=\\s)"), n.toString())
        }
        return out.trim()
    }

    private val NOTE = Regex(
        "^(anota|anote|anotar|nota|lembrete|salva|salve)( a[ií]| a nota| que)?[:,]?\\s+(.+)$",
        setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL),
    )

    private val MODE = Regex("^((ativar?|ative|ativa|entrar?|entre|entra|ligar?|ligue|liga|mudar?|mude|muda|trocar?|troque|troca|colocar?|coloque|coloca|ir|va|vai)( (no|o|para o|pro|em|pra))? )?modo( de)? ([a-z ]+?)( ativado)?$")
    private val MODE_WORDS = linkedMapOf(
        "jogo|gamer|gaming|game|jogar" to "gaming",
        "desenvolvedor|desenvolvimento|dev|developer|programacao|programador" to "developer",
        "normal|padrao" to "normal",
        "standby|stand by|espera|descanso|economia|repouso" to "standby",
        "pesquisa|research|laboratorio" to "research",
    )

    private const val PLAY = "(tocar?|toca|toque|reproduzir?|reproduza|botar?|bota|bote|colocar?|coloca|coloque|por|poe|ponha)"
    private const val HERE = "(no celular|do celular|aqui no celular|aqui|local|do aparelho|no aparelho)"

    /** Player local. Pedidos com "spotify", "youtube" ou "no PC" não são do player do aparelho. */
    fun parseMusic(t: String): LocalCommand.Music? {
        if (Regex("\\b(spotify|youtube|deezer|pc|computador)\\b").containsMatchIn(t)) return null
        if (Regex("^$PLAY( uma| umas| as| a| o| um| 1)? (musicas?|som|playlist)( $HERE)?$").matches(t))
            return LocalCommand.Music("play")
        Regex("^$PLAY( a| minha| a minha)? (playlist|pasta)( de| do| da)? (.+?)( $HERE)?$").find(t)?.let {
            return LocalCommand.Music("folder", it.groupValues[5].trim())
        }
        Regex("^$PLAY (as )?musicas? (de|do|da|dos|das) (.+?)( $HERE)?$").find(t)?.let {
            return LocalCommand.Music("play", it.groupValues[4].trim())
        }
        Regex("^$PLAY (.+?) $HERE$").find(t)?.let { return LocalCommand.Music("play", it.groupValues[2].trim()) }
        return when {
            Regex("^(pausar?|pausa|pause)( a)? musica$").matches(t) -> LocalCommand.Music("pause")
            Regex("^(continuar?|continua|continue|retomar?|retoma|voltar? a tocar)( a)?( musica)?$").matches(t) -> LocalCommand.Music("resume")
            Regex("^(proxima|pula|pular|passa|passar)( a)? (musica|faixa)$|^proxima$").matches(t) -> LocalCommand.Music("next")
            Regex("^(musica|faixa) anterior$|^(voltar?|volta) (a )?(musica|faixa)$").matches(t) -> LocalCommand.Music("prev")
            Regex("^(parar?|para|desligar?|desliga)( a)? musica$").matches(t) -> LocalCommand.Music("stop")
            else -> null
        }
    }

    private val UNIT = "(segundos?|seg|s|minutos?|min|m|horas?|h)"
    private val DURATION = Regex("(\\d{1,4})\\s*$UNIT\\b")

    private fun seconds(n: Int, unit: String): Int = when {
        unit.startsWith("h") -> n * 3600
        unit.startsWith("m") -> n * 60
        else -> n
    }

    /** Soma "1 hora e 30 minutos", "meia hora", "90 segundos". */
    fun parseDuration(text: String): Int? {
        var n = normalize(text)
        var total = 0
        if (Regex("horas? e meia").containsMatchIn(n)) { // "uma hora e meia"
            total += 1800
            n = n.replace(Regex("(horas?) e meia"), "$1")
        }
        val t = words2digits(n).replace(Regex("\\b30 hora\\b"), "30 minuto") // "meia hora"
        var found = false
        for (m in DURATION.findAll(t)) {
            total += seconds(m.groupValues[1].toInt(), m.groupValues[2]); found = true
        }
        return if (found && total in 1..(24 * 3600)) total else null
    }

    /** Resposta a "quer mesmo desligar?": true = sim, false = não, null = outro assunto. */
    fun parseYesNo(raw: String): Boolean? {
        val t = normalize(raw).replace(Regex("^jarvis[,!.:]?\\s+"), "").trim()
        return when {
            Regex("^(sim|confirmo|confirma|confirmar|confirmado|quero|isso|com certeza|pode|pode sim|pode desligar|sim,? (pode|pode desligar|desliga|quero|senhor|por favor))$").matches(t) -> true
            Regex("^(nao|cancela|cancelar|cancele|para|deixa|deixa ligado|nao,? .*|nao desliga)$").matches(t) -> false
            else -> null
        }
    }

    fun parse(raw: String, coreOnline: Boolean): LocalCommand? {
        val t = words2digits(normalize(raw)).replace(Regex("^jarvis[,!.:]?\\s+"), "").trim()
        if (t.isEmpty() || t.length > 200) return null

        // com o PC ligado, "abre o Spotify" continua sendo no PC, a menos que diga "no celular"
        Regex("^(abrir?|abra|abre) (o |a )?spotify( $HERE)?$").find(t)?.let {
            return if (!coreOnline || it.groupValues[3].isNotEmpty()) LocalCommand.OpenSpotify else null
        }
        parseMusic(t)?.let { return it }
        Reminder.parse(raw)?.let { return it }

        if (Regex("^(ligar?|liga|ligue|acordar?|acorda|acorde|iniciar?|inicia|inicie|despertar?)( o| meu| o meu)? (computador|pc|desktop)$").matches(t))
            return LocalCommand.WakePc
        if (Regex("^(por favor,? )?(pode )?(desligar?|desligue|desliga ai)( o| meu| o meu)? (computador|pc|desktop)( (por favor|agora|pra mim|para mim))*$").matches(t))
            return LocalCommand.PowerOffPc
        if (Regex("^(boa noite|modo noturno|modo noite|ativar? (o )?modo noturno)$").matches(t)) return LocalCommand.Night(true)
        if (Regex("^(bom dia|sair do modo noturno|desativar? (o )?modo noturno)$").matches(t)) return LocalCommand.Night(false)

        // modos operacionais: sempre determinísticos (nunca passam pelo LLM)
        MODE.find(t)?.let { m ->
            val word = m.groupValues[6]
            val mode = MODE_WORDS.entries.firstOrNull { (k, _) -> Regex("^($k)$").matches(word) }?.value
            if (mode != null) return LocalCommand.SetMode(mode)
        }

        if (Regex("^(parar?|para|desligar?|silenciar?)( o)? (alarme|despertador|timer|temporizador)$").matches(t) ||
            t == "chega" || t == "ok parar"
        ) return LocalCommand.StopRinging

        if (Regex("^(cancelar?|apagar?|remover?)( (o|os|todos os|meu|meus))? (timers?|temporizadores?)$").matches(t))
            return LocalCommand.CancelTimers
        if (Regex("^(cancelar?|apagar?|remover?|desligar?)( (o|os|todos os|meu|meus))? (alarmes?|despertador(es)?)$").matches(t))
            return LocalCommand.CancelAlarms
        if (Regex("^(cancela|cancelar|cancele|apaga|apagar|apague|remove|remover)( (o|os|todos os|meu|meus))? lembretes?$").matches(t))
            return LocalCommand.CancelReminders
        if (Regex("^(quais|listar?|mostrar?|ver)( (os|meus))? (timers?|alarmes?|temporizadores?)( ativos)?$").matches(t))
            return LocalCommand.ListTimers

        // timer / temporizador
        val timerWord = Regex("\\b(timer|temporizador|cronometro|contagem)\\b")
        if (timerWord.containsMatchIn(t) || Regex("^(me )?(avise|avisa|lembre|lembra)( me)? (em|daqui a) ").containsMatchIn(t)) {
            val secs = parseDuration(raw) ?: return null
            val label = Regex("\\b(para|pro|pra) (o |a |os |as )?([a-z ]+)$").find(t)
                ?.groupValues?.get(3)?.trim()?.takeIf { !DURATION.containsMatchIn(it) } ?: ""
            return LocalCommand.StartTimer(secs, label.take(40))
        }

        // alarme
        val alarm = Regex("\\b(alarme|despertador|desperte|me acorde|me acorda|acorde me|acorda me)\\b.*?\\b(\\d{1,2})(?:(?:h|:| horas?(?: e)?| e)\\s*(\\d{1,2})?)?(?:\\s*(da manha|da tarde|da noite))?\\s*$")
            .find(t)
        if (alarm != null) {
            var h = alarm.groupValues[2].toInt()
            val m = alarm.groupValues[3].takeIf { it.isNotEmpty() }?.toInt() ?: 0
            val period = alarm.groupValues[4]
            if ((period == "da tarde" || period == "da noite") && h in 1..11) h += 12
            if (h !in 0..23 || m !in 0..59) return null
            return LocalCommand.SetAlarm(h, m)
        }

        if (Regex("^((me )?(diga|diz|fala|fale) )?(que horas (sao|tem)|que hora e|hora|horas)( agora)?( por favor)?$").matches(t))
            return LocalCommand.TellTime

        if (!coreOnline) {
            LocalWeather.parse(normalize(raw).replace(Regex("^jarvis[,!.:]?\\s+"), ""))?.let { return it }
            // casa no texto original para guardar a nota com acentos e maiúsculas
            NOTE.find(raw.trim())?.let { return LocalCommand.AddNote(it.groupValues[3].trim().take(500)) }
            if (Regex("^(minhas notas|ler notas|listar notas|mostrar notas|quais (sao )?(as )?(minhas )?notas)$").matches(t))
                return LocalCommand.ListNotes
        }
        return null
    }
}
