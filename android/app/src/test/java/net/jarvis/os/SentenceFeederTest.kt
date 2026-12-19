package net.jarvis.os

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SentenceFeederTest {
    private val text = "Claro, senhor. A memória está com espaço de sobra e o processador está frio. Deseja algo mais?"

    @Test fun firstSentenceLeavesBeforeTheAnswerEnds() {
        val f = SentenceFeeder()
        assertEquals(emptyList<String>(), f.feed("Claro, sen"))
        assertEquals(listOf("Claro, senhor."), f.feed("hor. A memó"))
    }

    @Test fun nothingIsLostOrRepeatedInAnyChunking() {
        for (size in 1..text.length) {
            val f = SentenceFeeder()
            val out = text.chunked(size).flatMap { f.feed(it) } + f.finish(text)
            assertEquals("pedaços de $size", text, out.joinToString(" "))
            assertFalse(f.active)
        }
    }

    @Test fun withoutDeltasTheFullTextIsSpoken() {
        assertEquals(listOf("São 10 horas."), SentenceFeeder().finish("São 10 horas."))
    }

    @Test fun longSentenceIsCutAtAComma() {
        val f = SentenceFeeder()
        val out = f.feed("Estão abertos o navegador, o editor de código, o tocador de música, o terminal e mais algumas janelas")
        assertEquals(1, out.size)
        assertTrue(out[0].endsWith(","))
    }

    @Test fun decimalsDoNotEndASentence() {
        assertEquals(emptyList<String>(), SentenceFeeder().feed("A temperatura é 3.5 graus"))
    }
}
