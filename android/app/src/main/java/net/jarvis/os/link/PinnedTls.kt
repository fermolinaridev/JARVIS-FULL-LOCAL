package net.jarvis.os.link

import java.io.IOException
import java.net.InetSocketAddress
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.X509TrustManager

/** O servidor apresentou outro certificado. Nada (nem o token) foi enviado. */
class PinMismatch(message: String) : IOException(message)

private class PinCertificateException : CertificateException("certificado não confere com o pin")

/**
 * Confiança do Link: o SHA-256 do certificado (DER) tem que ser o pin recebido no
 * pareamento. Não há CA nem nome: o pin é a identidade do Core. A checagem roda
 * dentro do handshake TLS, antes de qualquer byte do pedido sair.
 */
object PinnedTls {
    /** Válido só para conexões que já usam a fábrica com pin. */
    val anyHostname = HostnameVerifier { _, _ -> true }

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun isValidPin(pin: String) = pin.length == 64 && pin.all { it in '0'..'9' || it in 'a'..'f' }

    fun socketFactory(pin: String): SSLSocketFactory {
        require(isValidPin(pin)) { "pin inválido" }
        val tm = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
                throw CertificateException("sem certificado de cliente")

            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                if (chain.isEmpty() || sha256Hex(chain[0].encoded) != pin) throw PinCertificateException()
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        return SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), SecureRandom()) }.socketFactory
    }

    /** true se a falha veio do pin (e não de rede). */
    fun isPinFailure(e: Throwable): Boolean {
        var cur: Throwable? = e
        while (cur != null) {
            if (cur is PinCertificateException || cur is PinMismatch) return true
            cur = cur.cause
        }
        return false
    }

    /**
     * Lê o fingerprint do certificado sem enviar nada: o handshake é abortado no
     * próprio TrustManager. Usado no pareamento manual pelo USB, para o usuário
     * comparar com o que o HUD mostra.
     */
    fun probeFingerprint(host: String, port: Int, timeoutMs: Int = 4000): String {
        var seen: String? = null
        val tm = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
                throw CertificateException()

            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                if (chain.isNotEmpty()) seen = sha256Hex(chain[0].encoded)
                throw CertificateException("sonda: só leitura do certificado")
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        val factory = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), SecureRandom()) }.socketFactory
        val raw = java.net.Socket()
        try {
            raw.connect(InetSocketAddress(host, port), timeoutMs)
            raw.soTimeout = timeoutMs
            val ssl = factory.createSocket(raw, host, port, true) as SSLSocket
            try {
                ssl.startHandshake()
            } catch (_: IOException) {
                // esperado: abortamos o handshake depois de ler o certificado
            } finally {
                runCatching { ssl.close() }
            }
        } finally {
            runCatching { raw.close() }
        }
        return seen ?: throw IOException("o Core não apresentou certificado")
    }

    /** "ab:cd:…" com os 8 primeiros bytes — o mesmo formato do HUD do PC. */
    fun shortFingerprint(pin: String): String = pin.take(16).chunked(2).joinToString(":")
}
