package net.jarvis.os.local

import org.junit.Assert.assertEquals
import org.junit.Test

class LocalSpeechTest {
    private fun cmd(t: String) = LocalCommands.parse(LocalSpeech.fix(t), coreOnline = true)

    @Test fun `trocas vistas no aparelho viram o comando certo`() {
        assertEquals(LocalCommand.StartTimer(600, ""), cmd("time de dez minutos"))
        assertEquals(LocalCommand.StartTimer(600, ""), cmd("de dez minutos"))
        assertEquals(LocalCommand.TellTime, cmd("a que horas são"))
        for (t in listOf("a corda sete horas", "corda sete horas", "acorda e sete horas", "me acorda e sete horas", "me acorda sete horas"))
            assertEquals(t, LocalCommand.SetAlarm(7, 0), cmd(t))
        assertEquals(LocalCommand.Music("play"), cmd("como uma música no celular"))
        assertEquals(LocalCommand.SetMode("gaming"), cmd("modo de jogo"))
    }

    @Test fun `o resto fica como foi dito`() {
        for (t in listOf("qual a capital da frança", "o time de futebol", "de quem é a música", "como está o tempo"))
            assertEquals(t, LocalSpeech.fix(t))
        assertEquals("que horas começa o jogo", LocalSpeech.fix("a que horas começa o jogo"))
    }
}
