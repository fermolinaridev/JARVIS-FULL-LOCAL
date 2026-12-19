package net.jarvis.os.link

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingUriTest {
    private val fp = "9c799ce0e527a7b62768fe907ed11548026581b208e0e371df51a77a83e4cd8d"

    @Test fun parsesUsbOnlyLink() {
        val o = PairingUri.parse("jarvis-link://pair?v=1&fp=$fp&code=28081226&usb=8775")
        assertNotNull(o)
        assertEquals(fp, o!!.pin)
        assertEquals("28081226", o.code)
        assertEquals(8775, o.usbPort)
        assertNull(o.lanPort)
        assertTrue(o.lanHosts.isEmpty())
    }

    @Test fun parsesLanHostsEncodedLikePythonUrlencode() {
        val o = PairingUri.parse("jarvis-link://pair?v=1&fp=$fp&code=12345678&usb=8775&lan=8776&hosts=192.168.0.10%2C10.0.0.5")
        assertEquals(8776, o!!.lanPort)
        assertEquals(listOf("192.168.0.10", "10.0.0.5"), o.lanHosts)
    }

    @Test fun uppercaseFingerprintIsNormalized() {
        assertEquals(fp, PairingUri.parse("jarvis-link://pair?v=1&fp=${fp.uppercase()}&code=12345678&usb=8775")!!.pin)
    }

    @Test fun rejectsMalformedOrHostileLinks() {
        val bad = listOf(
            "https://pair?v=1&fp=$fp&code=12345678&usb=8775",               // outro esquema
            "jarvis-link://other?v=1&fp=$fp&code=12345678&usb=8775",        // outro host
            "jarvis-link://pair?v=2&fp=$fp&code=12345678&usb=8775",         // outra versão
            "jarvis-link://pair?v=1&fp=abc&code=12345678&usb=8775",         // pin curto
            "jarvis-link://pair?v=1&fp=$fp&code=1234&usb=8775",             // código curto
            "jarvis-link://pair?v=1&fp=$fp&code=12345678&usb=70000",        // porta inválida
            "jarvis-link://pair?v=1&fp=$fp&code=12345678",                  // sem porta USB
            "jarvis-link://pair?v=1&fp=$fp&code=12345678&usb=8775&lan=8776&hosts=8.8.8.8",   // IP público
            "jarvis-link://pair?v=1&fp=$fp&code=12345678&usb=8775&lan=8776&hosts=evil.com",  // nome (DNS)
            "jarvis-link://pair?v=1&fp=$fp&code=12345678&code=87654321&usb=8775",            // parâmetro repetido
            "não é uma uri",
        )
        bad.forEach { assertNull(it, PairingUri.parse(it)) }
    }

    @Test fun hostsIgnoredWithoutLanPort() {
        val o = PairingUri.parse("jarvis-link://pair?v=1&fp=$fp&code=12345678&usb=8775&hosts=192.168.0.10")
        assertTrue(o!!.lanHosts.isEmpty())
    }

    @Test fun privateIpv4Rules() {
        listOf("10.0.0.1", "127.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.2", "100.64.0.1", "100.127.1.1")
            .forEach { assertTrue(it, PairingUri.isPrivateIpv4(it)) }
        listOf("172.32.0.1", "8.8.8.8", "100.128.0.1", "192.169.0.1", "1.2.3", "01.2.3.4", "256.1.1.1", "::1", "")
            .forEach { assertFalse(it, PairingUri.isPrivateIpv4(it)) }
    }

    @Test fun shortFingerprintMatchesDesktopHud() {
        assertEquals("9c:79:9c:e0:e5:27:a7:b6", PinnedTls.shortFingerprint(fp))
    }
}
