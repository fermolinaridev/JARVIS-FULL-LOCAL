package net.jarvis.os

import net.jarvis.os.local.LocalWeather
import java.io.File
import java.security.MessageDigest

/**
 * Frases fixas que o celular fala mesmo com o PC desligado. O áudio vem do Core
 * (XTTS, a voz atual do JARVIS) uma única vez, quando ele está online, e fica em
 * `files/voice/` no aparelho. Nada é inventado aqui: sem cache, offline, o app
 * só mostra o texto.
 */
object VoiceLibrary {
    /** Mude quando a voz do Core mudar: o aparelho regrava as frases na próxima conexão. 4 = melhor de 4 versões, pela semelhança com a amostra. */
    const val REVISION = "4"

    const val AT_YOUR_SERVICE = "Às suas ordens, senhor."
    const val NOTE_SAVED = "Anotado no aparelho, senhor. Sincronizo com o PC quando ele voltar."
    const val NO_NOTES = "Nenhuma nota no aparelho, senhor."
    const val NO_TIMERS = "Nenhum timer ou alarme ativo, senhor."
    const val NO_TIMERS_TO_CANCEL = "Não havia timers ativos, senhor."
    const val NO_ALARMS_TO_CANCEL = "Não havia alarmes ativos, senhor."
    const val TIMER_CANCELLED = "1 timer cancelado, senhor."
    const val ALARM_CANCELLED = "1 alarme cancelado, senhor."
    const val TIME_UP = "Tempo esgotado, senhor."
    const val CORE_OFFLINE = "Sem conexão com o Core, senhor. Offline eu cuido de timers, alarmes, notas e da hora."
    const val CORE_FAILED = "Não consegui falar com o Core, senhor. Offline eu cuido de timers, alarmes, notas e da hora."

    const val MODE_FAILED = "Não consegui trocar o modo, senhor."
    const val MODE_BLOCKS_LLM = "Modo jogo ativo, senhor. Para perguntas, saia do modo jogo."
    val MODE_DONE = mapOf(
        "developer" to "Modo desenvolvedor ativado.",
        "gaming" to "Modo jogo ativado. Bom jogo, senhor.",
        "normal" to "Modo normal ativado.",
        "standby" to "Modo standby ativado.",
        "research" to "Modo pesquisa ativado.",
    )
    const val DEV_ATTENTION = "Um agente precisa da sua atenção no computador, senhor."
    const val WOL_NO_MAC = "Ainda não sei o endereço do computador, senhor. Conecte-o uma vez com o JARVIS ligado."
    const val WOL_NO_NET = "Não consegui enviar o sinal, senhor. O aparelho está no Wi-Fi de casa?"
    const val WOL_TIMEOUT = "O computador não respondeu em 3 minutos, senhor. Veja se o Wake-on-LAN está habilitado."
    const val BOOTING = "Iniciando o computador."
    const val PC_ONLINE = "Computador operacional."
    const val PC_OFF_ASK = "Quer mesmo desligar o computador, senhor?"
    const val PC_OFF_GO = "Desligando o computador, senhor."
    const val PC_OFF_CANCELLED = "Certo, o computador continua ligado."
    const val PC_ALREADY_OFF = "O computador já está fora do ar, senhor."

    const val LOW_BATTERY = "Senhor, o computador desligou e o celular está com pouca bateria. Coloque para carregar."

    const val OPENING_SPOTIFY = "Abrindo o Spotify, senhor."
    const val NO_MUSIC_SPOTIFY = "Não há músicas no aparelho, senhor. Abrindo o Spotify."
    const val NO_SPOTIFY = "O Spotify não está instalado no celular, senhor."

    val PHRASES: List<String> = LocalWeather.PHRASES + listOf(
        OPENING_SPOTIFY, NO_MUSIC_SPOTIFY, NO_SPOTIFY,
        AT_YOUR_SERVICE, NOTE_SAVED, NO_NOTES, NO_TIMERS, NO_TIMERS_TO_CANCEL, NO_ALARMS_TO_CANCEL,
        TIMER_CANCELLED, ALARM_CANCELLED, TIME_UP, CORE_OFFLINE, CORE_FAILED,
        MODE_FAILED, MODE_BLOCKS_LLM, BOOTING, PC_ONLINE, DEV_ATTENTION, WOL_NO_MAC, WOL_NO_NET, WOL_TIMEOUT,
        PC_OFF_ASK, PC_OFF_GO, PC_OFF_CANCELLED, PC_ALREADY_OFF, LOW_BATTERY,
    ) + MODE_DONE.values

    /** Os trechos exatamente como o Speaker os pede (mesma divisão em frases). */
    val CHUNKS: Set<String> by lazy { PHRASES.flatMap { Speaker.split(it) }.toSet() }

    fun fileFor(dir: File, chunk: String): File {
        val h = MessageDigest.getInstance("SHA-1").digest(chunk.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        return File(dir, "$h.wav")
    }
}
