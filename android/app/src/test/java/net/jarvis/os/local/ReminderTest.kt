package net.jarvis.os.local

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Calendar

class ReminderTest {
    private fun at(s: String): Pair<String, Reminder.At> {
        val r = LocalCommands.parse(s, coreOnline = true) as? LocalCommand.Remind ?: error("não é lembrete: $s")
        return r.label to r.at
    }
    private fun a(h: Int, m: Int = 0, day: Int? = null, week: Int? = null, exact: Boolean = true) = Reminder.At(h, m, day, week, exact)

    @Test fun textAndTimeInAnyOrder() {
        assertEquals("ligar pro João" to a(15), at("Me lembra de ligar pro João às 15h"))
        assertEquals("ligar pro João" to a(15), at("Jarvis, me lembra às 15:00 de ligar pro João"))
        assertEquals("ligar para o João" to a(15, 30), at("me lembre de ligar para o João às quinze e trinta"))
        assertEquals("tomar o remédio" to a(20, 30), at("me lembra de tomar o remédio às oito e meia da noite"))
        assertEquals("almoçar" to a(12), at("me lembra de almoçar ao meio-dia"))
        assertEquals("buscar o pão" to a(8, exact = false), at("lembrete: buscar o pão às 8"))
        assertEquals("reunião" to a(13), at("me avisa da reunião à uma da tarde"))
        assertEquals("pagar 2 contas" to a(21, 45), at("me lembra de pagar 2 contas às 21h45"))
        assertEquals("ver o jogo" to a(21), at("me lembra de ver o jogo as vinte e uma horas"))
    }

    @Test fun days() {
        assertEquals("pagar a luz" to a(9, day = 1, exact = false), at("me lembra de pagar a luz amanhã às 9"))
        assertEquals("pagar a luz" to a(9, day = 1), at("amanhã".let { "me lembra $it às 9 da manhã de pagar a luz" }))
        assertEquals("dentista" to a(10, day = 2, exact = false), at("me lembra depois de amanhã às 10 do dentista"))
        assertEquals("ir à academia" to a(18, week = Calendar.FRIDAY), at("me lembra de ir à academia na sexta às 18h"))
        assertEquals("levar o lixo" to a(7, day = 1, exact = false), at("me lembra de levar o lixo às 7 amanhã"))
    }

    @Test fun durationBecomesTimerWithLabel() {
        assertEquals(LocalCommand.StartTimer(600, "tirar o bolo"), LocalCommands.parse("me lembra daqui a 10 minutos de tirar o bolo", true))
        assertEquals(LocalCommand.StartTimer(5400, "ligar pra mãe"), LocalCommands.parse("me lembra de ligar pra mãe daqui a uma hora e meia", true))
        assertEquals(LocalCommand.StartTimer(1800, "sair"), LocalCommands.parse("me lembra de sair em meia hora", true))
        assertEquals(LocalCommand.StartTimer(1200, ""), LocalCommands.parse("me avise em 20 minutos", true))
    }

    @Test fun withoutTimeGoesToTheLlm() {
        for (s in listOf("me lembra de ligar pro João", "você me lembra alguém", "lembra que minha cor é azul",
            "me lembra de comprar pão às 25h", "quais são meus lembretes"))
            assertNull(s, LocalCommands.parse(s, coreOnline = true))
    }

    @Test fun nextOccurrence() {
        // sexta-feira, 18/12/2026, 14:00
        val now = Calendar.getInstance().apply { clear(); set(2026, Calendar.DECEMBER, 18, 14, 0) }.timeInMillis
        fun r(x: Reminder.At): String? = Reminder.resolve(x, now)?.let {
            Calendar.getInstance().run { timeInMillis = it; "${get(Calendar.DAY_OF_MONTH)} ${get(Calendar.HOUR_OF_DAY)}:${get(Calendar.MINUTE)}" }
        }
        assertEquals("18 15:0", r(a(3, exact = false)))        // "às 3" dito às 14h = 15h de hoje
        assertEquals("19 2:0", r(a(2, exact = false)))
        assertEquals("18 20:0", r(a(8, exact = false)))
        assertEquals("19 8:0", r(a(8)))                        // "8 da manhã"
        assertEquals("19 15:0", r(a(3, day = 1, exact = false)))
        assertEquals("19 9:0", r(a(9, day = 1, exact = false)))
        assertEquals("25 10:0", r(a(10, week = Calendar.FRIDAY)))
        assertEquals("18 18:0", r(a(18, week = Calendar.FRIDAY)))
        assertEquals("21 8:0", r(a(8, week = Calendar.MONDAY)))
        assertNull(r(a(8, day = 0)))                           // "hoje às 8 da manhã" já passou
    }

    @Test fun cancelAndFolders() {
        assertEquals(LocalCommand.CancelReminders, LocalCommands.parse("cancela os lembretes", true))
        assertEquals(LocalCommand.Music("folder", "churrasco"), LocalCommands.parseMusic("toca a playlist churrasco"))
        assertEquals(LocalCommand.Music("folder", "treino pesado"), LocalCommands.parseMusic("tocar a pasta treino pesado no celular"))
        assertNull(LocalCommands.parseMusic("toca a playlist churrasco no spotify"))
        assertEquals(LocalCommand.Music("play"), LocalCommands.parseMusic("toca a playlist"))
    }
}
