package net.jarvis.os.link

import org.json.JSONObject
import java.io.BufferedReader
import java.io.IOException
import java.io.InputStreamReader
import java.security.SecureRandom
import javax.net.ssl.HttpsURLConnection

/**
 * Lê `GET /api/v1/events` (SSE) numa thread própria.
 * - Retoma com Last-Event-ID; `sync.required` chega como evento normal e quem
 *   consome busca `/state`.
 * - Reconecta com backoff exponencial (1 s → 15 s) e jitter: o terminal fica
 *   no cabo e cada tentativa é só uma conexão local.
 * - 401 encerra: o token foi revogado (estado AUTH_REQUIRED).
 */
class EventStream(
    private val client: LinkClient,
    private val onEvent: (JSONObject) -> Unit,
    private val onAuthLost: () -> Unit,
    private val onDown: () -> Unit,
    /** Stream aberto: quem consome busca /state (snapshot + estado do transporte). */
    private val onUp: (String) -> Unit = {},
) {
    @Volatile var lastEventId: String? = null
    @Volatile private var running = false
    @Volatile private var conn: HttpsURLConnection? = null
    private var thread: Thread? = null
    private val random = SecureRandom()
    private val wake = Object()

    fun start() {
        if (running) return
        running = true
        thread = Thread(::loop, "jarvis-events").apply { isDaemon = true; start() }
    }

    fun stop() {
        running = false
        conn?.disconnect()
        synchronized(wake) { wake.notifyAll() }
        thread?.interrupt()
        thread = null
    }

    /** Reconecta já (por exemplo, quando a rede voltou ou o app voltou à tela). */
    fun nudge() {
        synchronized(wake) { wake.notifyAll() }
    }

    private fun loop() {
        var backoffMs = 1000L
        while (running) {
            val gotData = try {
                readOnce()
            } catch (_: AuthLost) {
                running = false
                onAuthLost()
                return
            } catch (_: Exception) {
                false
            }
            if (!running) return
            onDown()
            if (gotData) backoffMs = 1000L
            val sleep = backoffMs / 2 + (random.nextDouble() * backoffMs / 2).toLong()
            synchronized(wake) { runCatching { wake.wait(sleep) } }
            backoffMs = (backoffMs * 2).coerceAtMost(MAX_BACKOFF_MS)
        }
    }

    private class AuthLost : IOException()

    private companion object {
        const val MAX_BACKOFF_MS = 15_000L
    }

    /** Uma sessão de stream. Devolve true se chegou a receber dados. */
    private fun readOnce(): Boolean {
        for (t in client.transports) {
            val c = try {
                // ping a cada 15 s: 40 s sem nada = conexão morta
                val headers = buildMap {
                    put("Accept", "text/event-stream")
                    lastEventId?.let { put("Last-Event-ID", it) }
                }
                client.open(t, "/api/v1/events", "GET", connectMs = 5000, readMs = 40_000, headers = headers)
            } catch (_: IOException) {
                continue
            }
            conn = c
            try {
                val status = c.responseCode
                if (status == 401) throw AuthLost()
                if (status != 200) return false
                onUp(t.name)
                var got = false
                val reader = BufferedReader(InputStreamReader(c.inputStream, Charsets.UTF_8))
                val data = StringBuilder()
                while (running) {
                    val line = reader.readLine() ?: break
                    got = true
                    when {
                        line.startsWith("data:") -> {
                            if (data.isNotEmpty()) data.append('\n')
                            data.append(line.removePrefix("data:").trimStart())
                        }
                        line.isEmpty() && data.isNotEmpty() -> {
                            val ev = runCatching { JSONObject(data.toString()) }.getOrNull()
                            data.setLength(0)
                            if (ev != null) {
                                ev.optString("id").takeIf { it.isNotEmpty() }?.let { lastEventId = it }
                                onEvent(ev)
                            }
                        }
                    }
                }
                return got
            } finally {
                c.disconnect()
                conn = null
            }
        }
        return false
    }
}
