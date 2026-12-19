package net.jarvis.os.link

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LearnLanTest {
    private val p = Pairing("d", "t", "a".repeat(64), 8775, null, emptyList(), "c")

    @Test fun learnsOnlyPrivateAddressesAndKeepsUsbFirst() {
        val n = p.learnLan(8776, listOf("192.168.0.10", "8.8.8.8", "127.0.0.1", "meu-pc.local", "192.168.0.10"))!!
        assertEquals(listOf("192.168.0.10"), n.lanHosts)
        assertEquals(listOf(Transport("usb", "127.0.0.1", 8775), Transport("wifi", "192.168.0.10", 8776)), n.transports())
        assertEquals(p.token to p.pin, n.token to n.pin)
        assertNull(n.learnLan(8776, listOf("192.168.0.10"))) // nada novo: não regrava
    }

    @Test fun refusesUselessInput() {
        assertNull(p.learnLan(8776, listOf("8.8.8.8", "999.1.1.1", "")))
        assertNull(p.learnLan(0, listOf("192.168.0.10")))
    }
}
