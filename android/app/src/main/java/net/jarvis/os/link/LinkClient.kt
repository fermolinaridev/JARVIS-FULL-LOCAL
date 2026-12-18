package net.jarvis.os.link

import org.json.JSONObject
import java.io.IOException
import java.net.URL
import java.security.SecureRandom
import javax.net.ssl.HttpsURLConnection

/** Um caminho até o Core. Ordem de prioridade: USB → Wi-Fi. */
data class Transport(val name: String, val host: String, val port: Int)

/** Nenhum byte do pedido saiu: pode tentar outro transporte. */
class Unreachable(message: String) : IOException(message)

/** O pedido pode ter chegado ao Core; o resultado é desconhecido. */
class TransportUnknown(message: String) : IOException(message)

/** O Core reiniciou com uma ação em aberto: só o usuário decide repetir. */
class NeedsUserConfirmation(val requestId: String) : Exception("o Core reiniciou; confirme antes de repetir")

class HttpResult(val status: Int, val contentType: String, val body: ByteArray) {
    val json: JSONObject? by lazy {
        if (!contentType.contains("json") || body.isEmpty()) null
        else runCatching { JSONObject(String(body, Charsets.UTF_8)) }.getOrNull()
    }

    val errorCode: String? get() = json?.optJSONObject("error")?.optString("code")
}

/** Estados da conectividade: os mesmos nomes do cliente de referência em Python. */
enum class LinkState {
    DISCONNECTED, USB_CONNECTING, USB_CONNECTED, WIFI_CONNECTING, WIFI_CONNECTED,
    RECONNECTING, AUTH_REQUIRED, CORE_UNAVAILABLE, OFFLINE, ERROR
}

private val random = SecureRandom()

fun newRequestId(): String {
    val b = ByteArray(10).also(random::nextBytes)
    return "rq_" + b.joinToString("") { "%02x".format(it) }
}

/**
 * Porta Kotlin de `tests/link_client.py`. Regras:
 * - o pin é conferido no handshake, antes de enviar o token;
 * - falha ANTES de enviar = tenta o próximo transporte;
 * - falha DEPOIS de enviar um POST com efeito = resultado desconhecido: consulta
 *   o status pelo request_id em vez de reenviar às cegas.
 */
class LinkClient(transports: List<Transport>, val pin: String, @Volatile var token: String?) {
    @Volatile var transports: List<Transport> = transports
    @Volatile var state: LinkState = LinkState.DISCONNECTED
        private set
    @Volatile var transport: String? = null
        private set
    @Volatile var coreEpoch: String? = null

    var onStateChanged: ((LinkState, String?) -> Unit)? = null

    private val factory = PinnedTls.socketFactory(pin)

    private fun setState(s: LinkState, t: String? = transport) {
        val changed = s != state || t != transport
        state = s
        transport = t
        if (changed) onStateChanged?.invoke(s, t)
    }

    /** Abre a conexão (TCP + TLS com pin). Nada do pedido é enviado aqui. */
    internal fun open(
        t: Transport,
        path: String,
        method: String,
        connectMs: Int,
        readMs: Int,
        bodyLength: Int = -1,
        headers: Map<String, String> = emptyMap(),
    ): HttpsURLConnection {
        val conn = URL("https", t.host, t.port, path).openConnection() as HttpsURLConnection
        // Tudo configurado antes do connect(): depois dele o HttpURLConnection não aceita mudanças.
        conn.sslSocketFactory = factory
        conn.hostnameVerifier = PinnedTls.anyHostname
        conn.connectTimeout = connectMs
        conn.readTimeout = readMs
        conn.requestMethod = method
        conn.instanceFollowRedirects = false
        conn.useCaches = false
        conn.setRequestProperty("Accept", "application/json")
        token?.let { conn.setRequestProperty("Authorization", "Bearer $it") }
        headers.forEach { (k, v) -> conn.setRequestProperty(k, v) }
        if (bodyLength >= 0) {
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setFixedLengthStreamingMode(bodyLength)
        }
        try {
            conn.connect()
        } catch (e: IOException) {
            conn.disconnect()
            if (PinnedTls.isPinFailure(e)) throw PinMismatch("${t.host}:${t.port}")
            throw Unreachable(e.message ?: e.javaClass.simpleName)
        }
        return conn
    }

    fun request(
        method: String,
        path: String,
        payload: JSONObject? = null,
        retrySafe: Boolean = true,
        timeoutMs: Int = 5000,
        readTimeoutMs: Int = timeoutMs,
    ): HttpResult {
        val body = payload?.toString()?.toByteArray(Charsets.UTF_8)
        for (t in transports) {
            // Já conectado por aqui: um pedido demorado (a 1ª síntese leva ~15 s) não é "conectando".
            val up = transport == t.name && (state == LinkState.USB_CONNECTED || state == LinkState.WIFI_CONNECTED)
            if (!up) setState(if (t.name == "usb") LinkState.USB_CONNECTING else LinkState.WIFI_CONNECTING, t.name)
            val conn = try {
                open(t, path, method, timeoutMs, readTimeoutMs, bodyLength = body?.size ?: -1)
            } catch (_: Unreachable) {
                continue
            } catch (_: PinMismatch) {
                setState(LinkState.ERROR)
                continue // outro processo na porta: nunca manda o token para ele
            }
            val result = try {
                if (body != null) conn.outputStream.use { it.write(body) }
                val status = conn.responseCode
                val stream = if (status >= 400) conn.errorStream else conn.inputStream
                val bytes = stream?.use { it.readBytes() } ?: ByteArray(0)
                HttpResult(status, conn.contentType ?: "", bytes)
            } catch (e: IOException) {
                conn.disconnect()
                if (retrySafe) continue
                setState(LinkState.RECONNECTING)
                throw TransportUnknown(e.message ?: e.javaClass.simpleName)
            }
            setState(
                when {
                    result.status == 401 -> LinkState.AUTH_REQUIRED
                    t.name == "usb" -> LinkState.USB_CONNECTED
                    else -> LinkState.WIFI_CONNECTED
                },
                t.name,
            )
            return result
        }
        setState(LinkState.OFFLINE, null)
        throw Unreachable("nenhum transporte respondeu")
    }

    // -- fluxo

    fun pair(code: String, name: String): JSONObject {
        val r = request(
            "POST", "/api/v1/devices/pair",
            JSONObject().put("code", code).put("name", name), retrySafe = false,
        )
        val data = r.json
        if (r.status != 200 || data == null) throw IOException(describe(r))
        token = data.getString("token")
        coreEpoch = data.optString("core_epoch")
        return data
    }

    fun refreshState(): JSONObject {
        val r = request("GET", "/api/v1/state")
        val data = r.json ?: throw IOException(describe(r))
        if (r.status == 200) coreEpoch = data.optString("core_epoch")
        else if (r.status != 401) throw IOException(describe(r))
        return data
    }

    fun sendMessage(text: String, requestId: String = newRequestId()): HttpResult {
        val payload = JSONObject().put("request_id", requestId).put("text", text)
        return try {
            request("POST", "/api/v1/assistant/message", payload, retrySafe = false)
        } catch (_: TransportUnknown) {
            // O Core deduplica pelo request_id: consultar primeiro, repetir só se não chegou.
            val s = request("GET", "/api/v1/assistant/status?request_id=$requestId")
            if (s.status == 200 && s.json?.has("status") == true) s
            else request("POST", "/api/v1/assistant/message", payload, retrySafe = false)
        }
    }

    fun cancel(requestId: String): HttpResult =
        request("POST", "/api/v1/assistant/cancel", JSONObject().put("request_id", requestId))

    fun executeAction(action: String, params: JSONObject = JSONObject(), requestId: String = newRequestId()): JSONObject {
        if (coreEpoch.isNullOrEmpty()) refreshState()
        val payload = JSONObject()
            .put("request_id", requestId).put("action", action)
            .put("params", params).put("core_epoch", coreEpoch)
        val r = try {
            request("POST", "/api/v1/actions/execute", payload, retrySafe = false)
        } catch (_: TransportUnknown) {
            return recoverAction(requestId, payload)
        }
        if (r.status == 409 && r.errorCode == "core_restarted") throw NeedsUserConfirmation(requestId)
        return r.json ?: throw IOException(describe(r))
    }

    private fun recoverAction(requestId: String, payload: JSONObject): JSONObject {
        val s = request("GET", "/api/v1/actions/status?request_id=$requestId")
        val data = s.json ?: JSONObject()
        if (s.status == 200) return data.put("recovered", true)
        if (data.optString("core_epoch") != payload.optString("core_epoch")) {
            coreEpoch = data.optString("core_epoch")
            throw NeedsUserConfirmation(requestId)
        }
        // Mesmo Core e nenhum registro: o pedido não chegou. Repetir com o MESMO id é seguro.
        val again = request("POST", "/api/v1/actions/execute", payload, retrySafe = false)
        return (again.json ?: JSONObject()).put("recovered", true)
    }

    /** WAV com a voz do Core para um trecho curto (até 600 caracteres). */
    fun speech(text: String): ByteArray? {
        val r = request(
            "POST", "/api/v1/assistant/speech",
            JSONObject().put("text", text).put("language", "pt"),
            timeoutMs = 5000, readTimeoutMs = 120_000, // 1ª fala pode carregar o XTTS a frio na CPU
        )
        return if (r.status == 200 && r.contentType.startsWith("audio/")) r.body else null
    }

    /** Troca o modo operacional. Idempotente pelo request_id (repetir não reaplica). */
    fun setMode(mode: String, requestId: String = newRequestId()): JSONObject {
        val payload = JSONObject().put("request_id", requestId).put("mode", mode)
        val r = try {
            request("POST", "/api/v1/modes/set", payload, retrySafe = false, readTimeoutMs = 30_000)
        } catch (_: TransportUnknown) {
            request("POST", "/api/v1/modes/set", payload, retrySafe = false, readTimeoutMs = 30_000) // mesmo id: o Core deduplica
        }
        if (r.status != 200) throw IOException(describe(r))
        return r.json ?: throw IOException(describe(r))
    }

    fun getJson(path: String, timeoutMs: Int = 4000): JSONObject? {
        val r = request("GET", path, timeoutMs = timeoutMs)
        return if (r.status == 200) r.json else null
    }

    /** Cidade padrão do clima. Repetir o mesmo pedido não muda nada, então pode ser reenviado. */
    fun setWeatherCity(city: String): JSONObject {
        val r = request("POST", "/api/v1/weather/city", JSONObject().put("city", city), readTimeoutMs = 20_000)
        if (r.status != 200) throw IOException(describe(r))
        return r.json ?: throw IOException(describe(r))
    }

    /** Manda notas pendentes; devolve os ids que o Core confirmou. */
    fun syncNotes(notes: org.json.JSONArray): List<String> {
        val r = request("POST", "/api/v1/notes/sync", JSONObject().put("notes", notes))
        if (r.status != 200) throw IOException(describe(r))
        val acc = r.json?.optJSONArray("accepted") ?: return emptyList()
        return (0 until acc.length()).map { acc.getString(it) }
    }

    fun unpair() {
        runCatching { request("POST", "/api/v1/devices/revoke", JSONObject(), retrySafe = false) }
        token = null
    }

    companion object {
        fun describe(r: HttpResult): String {
            val err = r.json?.optJSONObject("error")
            return if (err != null) "${err.optString("code")}: ${err.optString("message")}" else "HTTP ${r.status}"
        }
    }
}
