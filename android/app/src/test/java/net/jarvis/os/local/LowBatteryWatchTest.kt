package net.jarvis.os.local

import org.junit.Assert.assertEquals
import org.junit.Test

class LowBatteryWatchTest {
    /** Um passo a cada 5 s; devolve quantos avisos saíram. */
    private fun run(w: LowBatteryWatch, from: Int, steps: Int, online: Boolean, plugged: Boolean, percent: Int) =
        (from until from + steps).count { w.tick(1_000L + it * 5_000L, online, plugged, percent) }

    @Test fun warnsOnceWhenThePcGoesOffBelowThirty() {
        val w = LowBatteryWatch()
        assertEquals(0, run(w, 0, 3, true, true, 29))
        assertEquals(1, run(w, 3, 100, false, false, 29))
        // ligou e desligou de novo: vale outro aviso
        run(w, 103, 1, true, true, 25)
        assertEquals(1, run(w, 104, 20, false, false, 25))
    }

    @Test fun staysQuietFromThirtyUp() {
        val w = LowBatteryWatch()
        run(w, 0, 1, true, true, 30)
        assertEquals(0, run(w, 1, 50, false, false, 30))
        assertEquals(0, run(w, 51, 50, false, false, 12)) // decidido no desligamento, não acorda ninguém de madrugada
    }

    @Test fun restartingTheCoreOrSwappingCablesIsNotAShutdown() {
        val w = LowBatteryWatch()
        run(w, 0, 1, true, true, 10)
        assertEquals(0, run(w, 1, 50, false, true, 10)) // Core reiniciando, cabo carregando
        assertEquals(0, run(w, 51, 3, false, false, 10)) // 10 s trocando de cabo
        assertEquals(0, run(w, 54, 50, false, true, 10))
    }

    @Test fun needsToHaveSeenThePcAndToKnowTheCharge() {
        assertEquals(0, run(LowBatteryWatch(), 0, 50, false, false, 5))
        val w = LowBatteryWatch()
        run(w, 0, 1, true, true, 5)
        assertEquals(0, run(w, 1, 50, false, false, -1))
    }
}
