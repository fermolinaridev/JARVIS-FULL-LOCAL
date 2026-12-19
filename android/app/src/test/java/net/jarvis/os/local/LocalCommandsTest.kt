package net.jarvis.os.local

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LocalCommandsTest {
    private fun on(s: String) = LocalCommands.parse(s, coreOnline = true)
    private fun off(s: String) = LocalCommands.parse(s, coreOnline = false)

    @Test fun timers() {
        assertEquals(LocalCommand.StartTimer(300, ""), on("Timer de 5 minutos"))
        assertEquals(LocalCommand.StartTimer(300, ""), on("temporizador de cinco minutos"))
        assertEquals(LocalCommand.StartTimer(90, ""), on("timer 90 segundos"))
        assertEquals(LocalCommand.StartTimer(5400, ""), on("timer de uma hora e meia"))
        assertEquals(LocalCommand.StartTimer(1800, ""), on("timer de meia hora"))
        assertEquals(LocalCommand.StartTimer(3900, ""), on("timer de 1 hora e 5 minutos"))
        assertEquals(LocalCommand.StartTimer(600, "macarrao"), on("Timer de 10 minutos para o macarrão"))
        assertEquals(LocalCommand.StartTimer(1200, ""), on("me avise em 20 minutos"))
        assertNull(on("timer"))                 // sem duração: vai para o LLM
        assertNull(on("timer de 30 horas"))     // além de 24 h
    }

    @Test fun alarms() {
        assertEquals(LocalCommand.SetAlarm(7, 0), on("Alarme para as 7"))
        assertEquals(LocalCommand.SetAlarm(6, 30), on("alarme às 6:30"))
        assertEquals(LocalCommand.SetAlarm(6, 30), on("despertador 6h30"))
        assertEquals(LocalCommand.SetAlarm(19, 15), on("alarme às 7 e 15 da noite"))
        assertEquals(LocalCommand.SetAlarm(7, 0), on("me acorde às sete da manhã"))
        assertNull(on("alarme às 25"))
    }

    @Test fun controls() {
        assertEquals(LocalCommand.StopRinging, on("parar alarme"))
        assertEquals(LocalCommand.StopRinging, on("Desligar o timer"))
        assertEquals(LocalCommand.CancelTimers, on("cancelar timers"))
        assertEquals(LocalCommand.CancelAlarms, on("cancelar todos os alarmes"))
        assertEquals(LocalCommand.ListTimers, on("quais timers"))
    }

    @Test fun notesAndTimeOnlyWhenCoreIsOffline() {
        assertNull(on("anota: comprar pão"))
        assertEquals(LocalCommand.AddNote("comprar pão às 8"), off("Anota: comprar pão às 8"))
        assertEquals(LocalCommand.AddNote("Ligar para o João"), off("lembrete Ligar para o João"))
        assertEquals(LocalCommand.ListNotes, off("minhas notas"))
        assertEquals(LocalCommand.TellTime, off("Que horas são?"))
    }

    @Test fun timeIsLocalEvenWithCoreOnline() {
        for (s in listOf("Que horas são?", "Jarvis, que horas são agora", "me diga que horas são"))
            assertEquals(LocalCommand.TellTime, LocalCommands.parse(s, coreOnline = true))
        assertNull(LocalCommands.parse("que horas é a reunião", coreOnline = true))
    }

    @Test fun normalQuestionsGoToTheLlm() {
        listOf("qual a capital da França?", "abra o spotify", "como está o PC?", "conte uma piada sobre timers")
            .forEach { assertNull(it, on(it)) }
    }

    @Test fun modes() {
        assertEquals(LocalCommand.SetMode("gaming"), on("modo jogo"))
        assertEquals(LocalCommand.SetMode("gaming"), on("JARVIS, modo gamer"))
        assertEquals(LocalCommand.SetMode("developer"), on("Jarvis modo desenvolvedor"))
        assertEquals(LocalCommand.SetMode("developer"), on("ativar o modo de programação"))
        assertEquals(LocalCommand.SetMode("normal"), on("entrar no modo normal"))
        assertEquals(LocalCommand.SetMode("standby"), off("modo standby"))
        assertEquals(LocalCommand.SetMode("research"), on("mude para o modo pesquisa"))
        assertNull(on("modo avião"))
        assertNull(on("qual o modo de preparo do bolo"))
    }

    @Test fun music() {
        assertEquals(LocalCommand.Music("play"), on("tocar música"))
        assertEquals(LocalCommand.Music("play"), off("JARVIS, toca uma música no celular"))
        assertEquals(LocalCommand.Music("play", "legiao urbana"), on("tocar músicas da Legião Urbana"))
        assertEquals(LocalCommand.Music("play", "pink floyd"), on("toca pink floyd no celular"))
        assertEquals(LocalCommand.Music("pause"), on("pausar música"))
        assertEquals(LocalCommand.Music("next"), on("próxima música"))
        assertEquals(LocalCommand.Music("prev"), on("música anterior"))
        assertEquals(LocalCommand.Music("stop"), on("parar a música"))
        assertNull(on("tocar AC/DC no spotify"))       // Spotify: nunca por voz (termos de uso)
        assertNull(on("toca Thunderstruck no youtube"))
        assertNull(on("toca pink floyd"))               // sem "no celular": pode ser pedido ao PC
    }

    @Test fun powerAndNight() {
        assertEquals(LocalCommand.WakePc, off("JARVIS, ligue meu computador"))
        assertEquals(LocalCommand.WakePc, off("ligar o PC"))
        assertEquals(LocalCommand.WakePc, on("acorda o computador"))
        assertEquals(LocalCommand.Night(true), off("boa noite"))
        assertEquals(LocalCommand.Night(true), on("modo noturno"))
        assertEquals(LocalCommand.Night(false), on("bom dia"))
        assertNull(on("ligar a luz"))
    }

    @Test fun powerOffPc() {
        for (t in listOf("Jarvis, desliga o computador", "desligar o PC", "pode desligar meu computador", "desliga o computador pra mim."))
            assertEquals(t, LocalCommand.PowerOffPc, on(t))
        for (t in listOf("não desliga o computador", "desliga a música", "desligar o alarme", "como desligar o computador da sala"))
            assertTrue(t, on(t) != LocalCommand.PowerOffPc)
        for (t in listOf("sim", "Jarvis, confirma", "pode desligar", "Sim, pode.")) assertEquals(t, true, LocalCommands.parseYesNo(t))
        for (t in listOf("não", "Jarvis, cancela", "não desliga")) assertEquals(t, false, LocalCommands.parseYesNo(t))
        for (t in listOf("que horas são", "simule uma coisa", "pode tocar música")) assertNull(t, LocalCommands.parseYesNo(t))
    }
}
