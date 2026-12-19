package net.jarvis.os

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WakeWordTest {
    @Test fun `nome no comeco da fala`() {
        for (t in listOf("já vis", "já aves", "já avis que", "aves", "[unk] já aves", "é já aves", "já aves [unk]"))
            assertTrue(t, WakePhrase.matches(t))
    }

    @Test fun `iscas e meio de frase nao ativam`() {
        for (t in listOf("", "já", "já vi isso", "já visitei", "já avisei que vou", "as aves vou", "jardim", "chaves", "vis", "que já vis", "eu já aves"))
            assertFalse(t, WakePhrase.matches(t))
    }

    @Test fun `chaves so vale como fala inteira`() {
        assertFalse(WakePhrase.matches("chaves"))
        assertTrue(WakePhrase.matchesWhole("chaves"))
        for (t in listOf("as chaves", "chaves do", "chaves [unk]", "minhas chaves")) assertFalse(t, WakePhrase.matchesWhole(t))
    }

    @Test fun `chaves com mais fala so vale se parecer pedido`() {
        assertTrue(WakePhrase.maybe("já chaves que [unk]"))
        for (t in listOf("chaves do", "as chaves", "chaves é um")) assertFalse(t, WakePhrase.maybe(t))
        for (t in listOf("que horas são", "qual o clima amanhã", "abri a calculadora", "timer de dez minutos", "me acorda às sete"))
            assertTrue(t, WakePhrase.looksLikeRequest(t))
        for (t in listOf("", "programa mexicano", "é um programa", "parafuso", "ficaram na mesa")) assertFalse(t, WakePhrase.looksLikeRequest(t))
    }

    private fun block(amp: Int) = ShortArray(1600) { (if (it % 2 == 0) amp else -amp).toShort() }

    @Test fun `portao abre com som e fecha no silencio`() {
        val g = SoundGate()
        repeat(30) { g.update(block(30), 1600) }
        assertFalse(g.open)
        assertTrue(g.update(block(900), 1600))
        repeat(9) { assertTrue(g.update(block(30), 1600)) }
        assertFalse(g.update(block(30), 1600))
    }

    @Test fun `portao se acostuma com ruido constante`() {
        val g = SoundGate()
        repeat(20) { g.update(block(if (it < 3) 0 else 30), 1600) }
        repeat(150) { g.update(block(300), 1600) } // ventilador ligado por 15 s
        assertFalse(g.open)
        assertTrue(g.update(block(1500), 1600))
    }
}

class WakeTimesTest {
    @Test fun `fim do nome vem dos tempos das palavras`() {
        val json = """{ "partial_result" : [{ "conf" : 1.0, "end" : 7.20, "start" : 7.0, "word" : "já" }, { "conf" : 1.0, "end" : 7.65, "start" : 7.2, "word" : "aves" }, { "conf" : 1.0, "end" : 8.0, "start" : 7.7, "word" : "que" }], "partial" : "já aves que" }"""
        org.junit.Assert.assertEquals(7.65, WakeDetector.endOfName(json), 1e-6)
        org.junit.Assert.assertEquals("já aves que", WakeDetector.text(json))
        org.junit.Assert.assertEquals(0.0, WakeDetector.endOfName("""{ "partial" : "já aves" }"""), 1e-6)
    }
}
