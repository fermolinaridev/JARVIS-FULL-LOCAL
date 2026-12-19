package net.jarvis.os.local

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WakeOnLanTest {
    @Test fun magicPacket() {
        val mac = WakeOnLan.parseMac("00:E0:07:BF:40:67")!!
        val p = WakeOnLan.magicPacket(mac)
        assertEquals(102, p.size)
        for (i in 0 until 6) assertEquals(0xFF.toByte(), p[i])
        for (rep in 0 until 16) assertArrayEquals(mac, p.copyOfRange(6 + rep * 6, 12 + rep * 6))
    }

    @Test fun macParsing() {
        assertArrayEquals(byteArrayOf(0, 0xE0.toByte(), 7, 0xBF.toByte(), 0x40, 0x67), WakeOnLan.parseMac("00-e0-07-bf-40-67"))
        assertNull(WakeOnLan.parseMac("00:00:00:00:00:00"))
        assertNull(WakeOnLan.parseMac("FF:FF:FF:FF:FF:FF"))
        assertNull(WakeOnLan.parseMac("00:E0:07:BF:40"))
        assertNull(WakeOnLan.parseMac("zz:E0:07:BF:40:67"))
    }

    @Test fun broadcast() {
        assertEquals("192.168.15.255", WakeOnLan.broadcastOf("192.168.15.57", 24))
        assertEquals("10.0.255.255", WakeOnLan.broadcastOf("10.0.3.4", 16))
        assertEquals("192.168.1.127", WakeOnLan.broadcastOf("192.168.1.10", 25))
        assertNull(WakeOnLan.broadcastOf("x", 24))
    }
}
