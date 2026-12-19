package net.jarvis.os.local

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LegacyDataTest {
    @Test fun `le o formato antigo e da id a nota sem id`() {
        val n = LegacyData.notes("""[{"text":"a","ts":5},{"id":"n-1","text":"b","ts":6,"synced":true}]""") { "novo" }
        assertEquals(listOf(Note("novo", "a", 5, false), Note("n-1", "b", 6, true)), n)
        assertEquals(listOf(ClockEntry("x", "alarm", 9, "", 0)), LegacyData.clock("""[{"id":"x","kind":"alarm","at":9},{"kind":"timer"}]"""))
    }

    @Test fun `ilegivel e diferente de vazio`() {
        assertNull(LegacyData.notes("[{quebrado") { "" })
        assertEquals(emptyList<ClockEntry>(), LegacyData.clock("[]"))
    }
}
