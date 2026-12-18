package net.jarvis.os.local

import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress

/**
 * Wake-on-LAN pelo Wi-Fi do aparelho: Magic Packet (6×0xFF + 16× o MAC) em UDP
 * broadcast, portas 9 e 7. Só na rede local; nada vai para a internet.
 */
object WakeOnLan {
    private val MAC = Regex("^([0-9A-Fa-f]{2})([:-][0-9A-Fa-f]{2}){5}$")

    fun parseMac(mac: String): ByteArray? {
        if (!MAC.matches(mac)) return null
        val b = mac.split(':', '-').map { it.toInt(16).toByte() }.toByteArray()
        if (b.all { it == 0.toByte() } || b.all { it == 0xFF.toByte() }) return null
        return b
    }

    fun magicPacket(mac: ByteArray): ByteArray {
        require(mac.size == 6)
        val out = ByteArray(6 + 16 * 6) { 0xFF.toByte() }
        for (i in 0 until 16) System.arraycopy(mac, 0, out, 6 + i * 6, 6)
        return out
    }

    /** Endereço de broadcast IPv4 de uma rede (ex.: 192.168.15.57/24 → 192.168.15.255). */
    fun broadcastOf(ip: String, prefix: Int): String? {
        val parts = ip.split('.').mapNotNull { it.toIntOrNull() }
        if (parts.size != 4 || prefix !in 8..30) return null
        val addr = parts.fold(0L) { acc, p -> (acc shl 8) or (p.toLong() and 0xFF) }
        val mask = (0xFFFFFFFFL shl (32 - prefix)) and 0xFFFFFFFFL
        val b = (addr and mask) or (mask.inv() and 0xFFFFFFFFL)
        return listOf(24, 16, 8, 0).joinToString(".") { ((b shr it) and 0xFF).toString() }
    }

    /** Manda o pacote 3 vezes para cada destino. Devolve quantos envios deram certo. */
    fun send(mac: String, broadcasts: Collection<String>): Int {
        val bytes = parseMac(mac) ?: return 0
        val pkt = magicPacket(bytes)
        var ok = 0
        DatagramSocket().use { s ->
            s.broadcast = true
            repeat(3) {
                for (dest in (broadcasts + "255.255.255.255").toSet()) {
                    for (port in intArrayOf(9, 7)) {
                        runCatching {
                            s.send(DatagramPacket(pkt, pkt.size, InetAddress.getByName(dest), port))
                            ok++
                        }
                    }
                }
                Thread.sleep(150)
            }
        }
        return ok
    }
}
