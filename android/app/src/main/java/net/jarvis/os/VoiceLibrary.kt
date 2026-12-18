package net.jarvis.os

import java.io.File
import java.security.MessageDigest

/**
 * Frases fixas que o celular fala mesmo com o PC desligado. O áudio vem do Core
 * (XTTS, a voz atual do JARVIS) uma única vez, quando ele está online, e fica em
 * `files/voice/` no aparelho. Nada é inventado aqui: sem cache, offline, o app
 * só mostra o texto.
 */
object VoiceLibrary {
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

    /** Também do CLAUDE.md, para os modos e a energia (fases 5/9). */
    private val FUTURE = listOf(
        "Modo desenvolvedor ativado.", "Iniciando o computador.", "Computador operacional.",
    )

    val PHRASES: List<String> = listOf(
        AT_YOUR_SERVICE, NOTE_SAVED, NO_NOTES, NO_TIMERS, NO_TIMERS_TO_CANCEL, NO_ALARMS_TO_CANCEL,
        TIMER_CANCELLED, ALARM_CANCELLED, TIME_UP, CORE_OFFLINE, CORE_FAILED,
    ) + FUTURE

    /** Os trechos exatamente como o Speaker os pede (mesma divisão em frases). */
    val CHUNKS: Set<String> by lazy { PHRASES.flatMap { Speaker.split(it) }.toSet() }

    fun fileFor(dir: File, chunk: String): File {
        val h = MessageDigest.getInstance("SHA-1").digest(chunk.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        return File(dir, "$h.wav")
    }
}
