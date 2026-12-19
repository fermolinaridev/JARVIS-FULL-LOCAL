package net.jarvis.os.link

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpsConfigurator
import com.sun.net.httpserver.HttpsServer
import org.json.JSONObject
import org.junit.AfterClass
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.BeforeClass
import org.junit.Test
import java.io.File
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.nio.file.Files
import java.security.KeyStore
import java.util.Collections
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext

/**
 * O cliente contra um servidor HTTPS de verdade (certificado gerado pelo keytool
 * do JDK). Verifica as regras que o cliente Python de referência também cumpre.
 */
class LinkClientTest {
    companion object {
        private lateinit var server: HttpsServer
        private lateinit var pin: String
        private var port = 0
        private lateinit var dir: File

        val seen: MutableList<String> = Collections.synchronizedList(ArrayList())
        val auth: MutableList<String?> = Collections.synchronizedList(ArrayList())
        val executeCalls = AtomicInteger()
        @Volatile var executeMode = "ok"

        @JvmStatic @BeforeClass fun startServer() {
            dir = Files.createTempDirectory("jarvis-link-test").toFile()
            val ks = File(dir, "core.p12")
            val keytool = File(System.getProperty("java.home"), "bin/keytool" + if (File.separatorChar == '\\') ".exe" else "")
            val p = ProcessBuilder(
                keytool.path, "-genkeypair", "-alias", "core", "-keyalg", "EC", "-groupname", "secp256r1",
                "-dname", "CN=jarvis-test", "-validity", "2", "-storetype", "PKCS12",
                "-keystore", ks.path, "-storepass", "secret1", "-keypass", "secret1",
            ).redirectErrorStream(true).start()
            p.inputStream.readBytes()
            check(p.waitFor() == 0) { "keytool falhou" }

            val store = KeyStore.getInstance("PKCS12").apply { ks.inputStream().use { load(it, "secret1".toCharArray()) } }
            pin = PinnedTls.sha256Hex(store.getCertificate("core").encoded)
            val kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply { init(store, "secret1".toCharArray()) }
            val ctx = SSLContext.getInstance("TLS").apply { init(kmf.keyManagers, null, null) }

            server = HttpsServer.create(InetSocketAddress("127.0.0.1", 0), 0)
            server.httpsConfigurator = HttpsConfigurator(ctx)
            server.createContext("/") { ex -> handle(ex) }
            server.start()
            port = server.address.port
        }

        @JvmStatic @AfterClass fun stopServer() {
            server.stop(0)
            dir.deleteRecursively()
        }

        private fun reply(ex: HttpExchange, status: Int, body: JSONObject) {
            val bytes = body.toString().toByteArray()
            ex.responseHeaders.add("Content-Type", "application/json")
            ex.sendResponseHeaders(status, bytes.size.toLong())
            ex.responseBody.use { it.write(bytes) }
        }

        private fun handle(ex: HttpExchange) {
            val path = ex.requestURI.toString()
            seen += "${ex.requestMethod} $path"
            auth += ex.requestHeaders.getFirst("Authorization")
            val body = ex.requestBody.readBytes()
            when {
                path == "/api/v1/state" && ex.requestHeaders.getFirst("Authorization") == "Bearer revogado" ->
                    reply(ex, 401, JSONObject().put("ok", false).put("error", JSONObject().put("code", "unauthorized")))
                path == "/api/v1/state" -> reply(ex, 200, JSONObject().put("ok", true).put("core_epoch", "ep1"))
                path == "/api/v1/actions/execute" -> {
                    executeCalls.incrementAndGet()
                    val req = JSONObject(String(body))
                    when (executeMode) {
                        // o Core executa e a conexão cai antes da resposta
                        "drop" -> { ex.close(); throw RuntimeException("conexão derrubada no teste") }
                        "restarted" -> reply(ex, 409, JSONObject().put("ok", false)
                            .put("error", JSONObject().put("code", "core_restarted")))
                        else -> reply(ex, 200, JSONObject().put("ok", true).put("request_id", req.getString("request_id")))
                    }
                }
                path.startsWith("/api/v1/actions/status") ->
                    reply(ex, 200, JSONObject().put("ok", true).put("status", "completed").put("core_epoch", "ep1"))
                else -> reply(ex, 404, JSONObject().put("ok", false))
            }
        }

        fun closedPort(): Int = ServerSocket(0).use { it.localPort } // fechada logo depois: ninguém escuta
    }

    @Before fun reset() {
        seen.clear(); auth.clear(); executeCalls.set(0); executeMode = "ok"
    }

    private fun client(pinToUse: String = pin, token: String? = "tok", vararg ts: Transport) =
        LinkClient(if (ts.isEmpty()) listOf(Transport("usb", "127.0.0.1", port)) else ts.toList(), pinToUse, token)

    @Test fun wrongPinNeverSendsTheRequestOrToken() {
        val c = client(pinToUse = "0".repeat(64))
        try {
            c.request("GET", "/api/v1/state"); fail("devia falhar")
        } catch (_: Unreachable) {
        }
        assertTrue("o servidor não pode ter recebido nada: $seen", seen.isEmpty())
        assertEquals(LinkState.OFFLINE, c.state)
    }

    @Test fun sendsBearerTokenAfterPinMatches() {
        val r = client().request("GET", "/api/v1/state")
        assertEquals(200, r.status)
        assertEquals("ep1", r.json!!.getString("core_epoch"))
        assertEquals(listOf("Bearer tok"), auth.toList())
    }

    @Test fun failsOverFromDeadUsbToWifi() {
        val c = client(
            "tok".let { pin }, "tok",
            Transport("usb", "127.0.0.1", closedPort()),
            Transport("wifi", "127.0.0.1", port),
        )
        assertEquals(200, c.request("GET", "/api/v1/state").status)
        assertEquals("wifi", c.transport)
        assertEquals(LinkState.WIFI_CONNECTED, c.state)
    }

    @Test fun revokedTokenMeansAuthRequired() {
        val c = client(token = "revogado")
        assertEquals(401, c.request("GET", "/api/v1/state").status)
        assertEquals(LinkState.AUTH_REQUIRED, c.state)
    }

    @Test fun droppedActionIsRecoveredByStatusNotRepeated() {
        executeMode = "drop"
        val c = client()
        val r = c.executeAction("media.play_pause")
        assertTrue(r.optBoolean("recovered"))
        assertEquals("completed", r.optString("status"))
        assertEquals("a ação não pode ser repetida às cegas", 1, executeCalls.get())
        assertTrue(seen.any { it.startsWith("GET /api/v1/actions/status?request_id=rq_") })
    }

    @Test fun coreRestartAsksTheUser() {
        executeMode = "restarted"
        try {
            client().executeAction("volume.mute"); fail("devia pedir confirmação")
        } catch (_: NeedsUserConfirmation) {
        }
        assertEquals(1, executeCalls.get())
    }

    @Test fun requestIdsAreUniqueAndValid() {
        val ids = List(200) { newRequestId() }
        assertEquals(200, ids.toSet().size)
        ids.forEach { assertTrue(it, Regex("[A-Za-z0-9_-]{8,64}").matches(it)) }
        assertFalse(ids.any { it.length > 64 })
    }
}
