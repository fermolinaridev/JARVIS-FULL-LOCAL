package net.jarvis.os.link

import android.net.Uri

/**
 * `jarvis-link://pair?v=1&fp=<sha256>&code=<8 dígitos>&usb=8775[&lan=8776&hosts=ip1,ip2]`
 * (gerado pelo botão LINK do HUD). Tudo é validado: um link pode vir de qualquer
 * lugar, então o app só pareia depois que o usuário confirma o fingerprint.
 */
data class PairingOffer(
    val pin: String,
    val code: String,
    val usbPort: Int,
    val lanPort: Int?,
    val lanHosts: List<String>,
)

object PairingUri {
    fun parse(text: String): PairingOffer? {
        val uri = runCatching { Uri.parse(text.trim()) }.getOrNull() ?: return null
        if (uri.scheme != "jarvis-link" || uri.host != "pair") return null
        if (uri.getQueryParameter("v") != "1") return null
        val pin = uri.getQueryParameter("fp")?.lowercase() ?: return null
        val code = uri.getQueryParameter("code") ?: return null
        if (!PinnedTls.isValidPin(pin) || !isCode(code)) return null
        val usb = port(uri.getQueryParameter("usb")) ?: return null
        val lan = uri.getQueryParameter("lan")?.let { port(it) ?: return null }
        val hosts = (uri.getQueryParameter("hosts") ?: "")
            .split(',').map { it.trim() }.filter { it.isNotEmpty() }
        if (hosts.size > 8 || hosts.any { !isPrivateIpv4(it) }) return null
        return PairingOffer(pin, code, usb, lan, if (lan == null) emptyList() else hosts)
    }

    fun isCode(code: String) = code.length == 8 && code.all { it in '0'..'9' }

    private fun port(s: String?): Int? = s?.toIntOrNull()?.takeIf { it in 1..65535 }

    /** Mesma regra do Core: RFC 1918, loopback e 100.64/10. Só literais IPv4 (sem DNS). */
    fun isPrivateIpv4(host: String): Boolean {
        val p = host.split('.')
        if (p.size != 4) return false
        val o = p.map { it.toIntOrNull()?.takeIf { n -> n in 0..255 && it == n.toString() } ?: return false }
        return o[0] == 10 || o[0] == 127 ||
            (o[0] == 172 && o[1] in 16..31) ||
            (o[0] == 192 && o[1] == 168) ||
            (o[0] == 100 && o[1] in 64..127)
    }
}
