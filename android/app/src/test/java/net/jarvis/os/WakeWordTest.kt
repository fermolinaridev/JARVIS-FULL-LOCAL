package net.jarvis.os

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WakeWordTest {
    @Test fun `nome no comeco da fala`() {
        for (t in listOf("já vis", "já aves", "já avis que", "aves", "[unk] já aves", "já aves [unk]"))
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
