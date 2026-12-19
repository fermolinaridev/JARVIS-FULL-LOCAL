package net.jarvis.os

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SpeakerSplitTest {
    @Test fun shortTextStaysWhole() {
        assertEquals(listOf("São 22h01. Às suas ordens, senhor."), Speaker.split("São 22h01. Às suas ordens, senhor."))
    }

    @Test fun longTextSplitsAtSentencesUnderLimit() {
        val sentence = "Esta é uma frase de teste com algumas palavras para encher o texto."
        val parts = Speaker.split(List(20) { sentence }.joinToString(" "))
        assertTrue(parts.size > 1)
        parts.forEach { assertTrue(it.length <= 190) }
        assertEquals(List(20) { sentence }.joinToString(" "), parts.joinToString(" "))
    }

    @Test fun hugeSentenceIsCutAtCoreLimit() {
        val parts = Speaker.split("a".repeat(1500))
        parts.forEach { assertTrue(it.length <= 600) }
        assertEquals(1500, parts.sumOf { it.length })
    }

    @Test fun blankTextHasNothingToSay() {
        assertTrue(Speaker.split("   \n ").isEmpty())
    }
}
