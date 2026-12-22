package net.jarvis.os

import android.content.Context
import android.os.Build
import android.util.Log
import net.jarvis.os.link.CredentialStore
import net.jarvis.os.link.EventStream
import net.jarvis.os.link.LinkClient
import net.jarvis.os.link.LinkState
import net.jarvis.os.link.NeedsUserConfirmation
import net.jarvis.os.link.Pairing
import net.jarvis.os.link.PairingOffer
import net.jarvis.os.link.PairingUri
import net.jarvis.os.link.PinnedTls
import net.jarvis.os.link.Unreachable
import net.jarvis.os.link.learnLan
import net.jarvis.os.link.newRequestId
import net.jarvis.os.local.LocalClock
import net.jarvis.os.local.LocalCommand
import net.jarvis.os.local.LocalCommands
import net.jarvis.os.local.LocalNotes
import net.jarvis.os.local.LocalStore
import net.jarvis.os.local.LocalPlayer
import net.jarvis.os.local.LocalWeather
import net.jarvis.os.local.LowBatteryWatch
import net.jarvis.os.local.Reminder
import net.jarvis.os.local.WakeOnLan
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

/**
 * Cola entre o Link e a interface. A interface (WebView) só recebe eventos e
 * estado: token, pin completo e endereços nunca saem daqui.
 */
class JarvisController(context: Context, private val emit: (String, JSONObject) -> Unit) {
    private val store = CredentialStore(context)
    private val io = Executors.newSingleThreadExecutor { r -> Thread(r, "jarvis-io").apply { isDaemon = true } }
    private val speaker = Speaker(context.cacheDir, java.io.File(context.filesDir, "voice")) { speaking ->
        emit("speaking", JSONObject().put("on", speaking))
        duck(speaking)
    }

    // A música (Spotify ou player local) abaixa enquanto o JARVIS fala e volta depois.
    private val audioManager = context.getSystemService(AudioManager::class.java)
    private val duckRequest = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
        .setOnAudioFocusChangeListener { }
        .build()

    private fun duck(on: Boolean) {
        runCatching { if (on) audioManager.requestAudioFocus(duckRequest) else audioManager.abandonAudioFocusRequest(duckRequest) }
    }

    /** Abre o app do Spotify neste aparelho. Preenchido pela Activity; false = não instalado. */
    var openSpotify: () -> Boolean = { false }

    @Volatile private var pairing: Pairing? = null
    @Volatile private var client: LinkClient? = null
    @Volatile private var events: EventStream? = null
    @Volatile private var pendingOffer: PairingOffer? = null
    @Volatile private var activeRequest: String? = null
    @Volatile var voiceEnabled = true

    /** Pedido cuja resposta está sendo falada à medida que chega. Null = calado (parar, cancelar). */
    @Volatile private var spokenRequest: String? = null
    private val feeder = SentenceFeeder()

    private val notes = LocalNotes(LocalStore.get(context))
    val player = LocalPlayer(context) { emit("player", it) }
    /** Preenchidos pela Activity: permissão de ler as músicas do aparelho. */
    var hasAudioPermission: () -> Boolean = { true }
    /** Android 13+: sem essa permissão o alarme toca, mas sem aviso na tela bloqueada. */
    var requestNotifications: () -> Unit = {}
    var requestAudioPermission: (() -> Unit) -> Unit = { it() }
    private val clock = LocalClock(
        context,
        onRing = {
            emit("ring", it)
            if (voiceEnabled && !it.optBoolean("resumed")) {
                val label = it.optString("label")
                if (label.isNotEmpty() && coreOnline()) speaker.speak("Lembrete, senhor: $label.")
                else if (it.optString("kind") == "timer") speaker.speak(VoiceLibrary.TIME_UP)
            }
        },
        onStop = { emit("ring_stop", JSONObject()) },
        onChange = { emit("clock", JSONObject().put("items", it)) },
    )

    private fun coreOnline(): Boolean =
        client?.state.let { it == LinkState.USB_CONNECTED || it == LinkState.WIFI_CONNECTED }

    private val deviceName = "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}".take(60)

    // -- aviso: o PC desligou e o celular ficou com pouca carga
    @Volatile private var battery = -1 to true // (percentual, na energia)
    @Volatile private var batteryThread: Thread? = null

    fun onBattery(percent: Int, plugged: Boolean) { battery = percent to plugged }

    private fun watchBattery() {
        val watch = LowBatteryWatch()
        batteryThread = Thread({
            try {
                while (true) {
                    Thread.sleep(5000)
                    val (percent, plugged) = battery
                    if (watch.tick(android.os.SystemClock.elapsedRealtime(), coreOnline(), plugged, percent)) {
                        emit("low_battery", JSONObject().put("percent", percent))
                        if (voiceEnabled) speaker.speak(VoiceLibrary.LOW_BATTERY)
                    }
                }
            } catch (_: InterruptedException) { }
        }, "jarvis-battery").apply { isDaemon = true; start() }
    }

    fun start() {
        watchBattery()
        clock.publish()
        clock.publishRinging()
        val p = store.load()
        if (p == null) {
            emit("needs_pairing", JSONObject())
            refreshHome()
            return
        }
        connect(p)
    }

    fun shutdown() {
        batteryThread?.interrupt()
        player.stop()
        events?.stop()
        speaker.stop()
        clock.shutdown()
        watching = emptySet()
        io.shutdownNow()
    }

    /** Rede mudou ou o app voltou à frente: tenta de novo já. */
    fun nudge() {
        events?.nudge()
        if (client != null) io.execute { refresh() }
    }

    private fun connect(p: Pairing) {
        events?.stop()
        pairing = p
        emit("identity", JSONObject().put("core", PinnedTls.shortFingerprint(p.pin)))
        val c = LinkClient(p.transports(), p.pin, p.token)
        c.onStateChanged = { s, t -> emitLink(s, t) }
        client = c
        speaker.client = c
        val es = EventStream(
            c,
            onEvent = ::onEvent,
            onAuthLost = { emitLink(LinkState.AUTH_REQUIRED, null) },
            onDown = { if (c.state != LinkState.AUTH_REQUIRED) emitLink(LinkState.RECONNECTING, null) },
            onUp = { io.execute { refresh() } },
        )
        events = es
        io.execute {
            refresh()
            es.start()
        }
    }

    private fun emitLink(s: LinkState, transport: String?) {
        emit("link", JSONObject().put("state", s.name).put("transport", transport ?: JSONObject.NULL))
        if (s == LinkState.OFFLINE || s == LinkState.RECONNECTING) refreshHome() // o clima passa a vir do próprio celular
    }

    private fun refresh() {
        val c = client ?: return
        try {
            val st = c.refreshState()
            if (c.state == LinkState.AUTH_REQUIRED) {
                emitLink(LinkState.AUTH_REQUIRED, null)
                return
            }
            emit("mode", JSONObject().put("mode", st.optString("mode", "normal")))
            val llm = st.optJSONObject("llm")
            val tts = st.optJSONObject("tts")
            if (tts != null && tts.isNull("error")) speaker.prefetchLibrary() // voz offline no aparelho
            emit(
                "state",
                JSONObject()
                    .put("device", st.optJSONObject("device")?.optString("name") ?: deviceName)
                    .put("busy", st.optJSONObject("assistant")?.optBoolean("busy") ?: false)
                    .put("llm_ok", llm?.optBoolean("ok") ?: false)
                    .put("model", llm?.optString("model") ?: "")
                    .put("tts_ok", tts != null && tts.isNull("error"))
                    .put("core", PinnedTls.shortFingerprint(c.pin)),
            )
            st.optJSONObject("lan")?.let { learnLan(it.optInt("port"), it.optJSONArray("hosts") ?: JSONArray()) }
            syncNotes(c)
            syncWeatherCity(c)
            loadHome()
        } catch (_: Unreachable) {
            // estado OFFLINE já emitido pelo cliente
        } catch (e: Exception) {
            emit("error", JSONObject().put("message", e.message ?: "falha ao ler o estado"))
        }
    }

    /** O Core autenticado informa os endereços do Wi-Fi; da próxima vez sem cabo, o app já sabe o caminho. */
    private fun learnLan(port: Int, hosts: JSONArray): Boolean {
        val p = pairing?.learnLan(port, (0 until hosts.length()).map { hosts.optString(it) }) ?: return false
        store.save(p)
        pairing = p
        client?.transports = p.transports()
        return true
    }

    /** IP do PC digitado à mão. O certificado continua sendo conferido pelo pin: um IP errado não recebe o token. */
    fun setLanHost(ip: String): Boolean {
        val p = pairing ?: return false
        if (!learnLan(p.lanPort ?: LAN_PORT, JSONArray().put(ip.trim()))) return ip.trim() == p.lanHosts.singleOrNull()
        nudge()
        return true
    }

    fun lanHosts(): String = pairing?.lanHosts?.joinToString(", ").orEmpty()

    private fun onEvent(ev: JSONObject) {
        val type = ev.optString("type")
        val payload = ev.optJSONObject("payload") ?: JSONObject()
        when (type) {
            "sync.required" -> io.execute { refresh() }
            "assistant.response.delta" -> speakPart(ev) { feeder.feed(payload.optString("text")) }
            "assistant.response.completed" -> {
                activeRequest = null
                speakPart(ev) { feeder.finish(payload.optString("text")) }
                endSpeech(ev)
            }
            "assistant.cancelled", "assistant.error" -> { activeRequest = null; endSpeech(ev) }
            "dev.attention" -> if (voiceEnabled) speaker.speak(VoiceLibrary.DEV_ATTENTION)
            "layout.changed" -> io.execute { syncLayout() }
            "weather.changed" -> io.execute { loadHome() }
            "power.off" -> {
                if (payload.optString("state") != "countdown") pcOffUntil = 0
                emit("pc_off", payload)
            }
            "mode.changed" -> emit("mode", JSONObject().put("mode", payload.optString("mode"))
                .put("state", payload.optJSONObject("state") ?: JSONObject()))
        }
        emit("event", JSONObject().put("type", type).put("payload", payload))
    }

    /** Só a resposta do pedido atual é falada: pedaço atrasado de um cancelado não volta a falar. */
    private fun speakPart(ev: JSONObject, sentences: () -> List<String>) = synchronized(feeder) {
        if (voiceEnabled && ev.optString("request_id") == spokenRequest) sentences().forEach(speaker::enqueue)
    }

    private fun endSpeech(ev: JSONObject) = synchronized(feeder) {
        if (ev.optString("request_id") == spokenRequest) spokenRequest = null
    }

    /** Cala o que está tocando e o resto da resposta que ainda vai chegar. */
    private fun hush(next: String? = null) = synchronized(feeder) {
        spokenRequest = next
        feeder.reset()
        speaker.stop()
    }

    // -- ações vindas da interface

    fun send(text: String) {
        val t = text.trim().take(2000)
        if (t.isEmpty()) return
        if (pcOffOpen()) LocalCommands.parseYesNo(t)?.let { yes -> pcOff(if (yes) "confirm" else "cancel"); return }
        LocalCommands.parse(t, coreOnline())?.let { cmd ->
            // controle de música sem nada tocando no aparelho: não é do player local
            val idleControl = cmd is LocalCommand.Music && cmd.op != "play" && !player.active
            if (!idleControl) { runLocal(cmd); return }
        }
        val c = client
        if (c == null || !coreOnline() && c.state == LinkState.AUTH_REQUIRED) {
            localReply(VoiceLibrary.CORE_OFFLINE)
            return
        }
        val rid = newRequestId()
        hush(next = rid)
        activeRequest = rid
        io.execute {
            try {
                val r = c.sendMessage(t, rid)
                if (r.status == 409 && r.errorCode == "mode_blocks_llm") {
                    activeRequest = null
                    localReply(VoiceLibrary.MODE_BLOCKS_LLM)
                } else if (r.status !in 200..299) {
                    activeRequest = null
                    emit("error", JSONObject().put("message", LinkClient.describe(r)))
                }
            } catch (e: Exception) {
                activeRequest = null
                // O Core caiu sem que o app soubesse: o que dá para fazer localmente, faz.
                val local = LocalCommands.parse(t, coreOnline = false)
                if (local != null) runLocal(local)
                else localReply(VoiceLibrary.CORE_FAILED)
            }
        }
    }

    // -- comandos locais (sem LLM, sem PC)

    private fun localReply(text: String) {
        emit("local", JSONObject().put("text", text))
        if (voiceEnabled) speaker.speak(text) // online: voz do Core; offline: só frases da biblioteca local
    }

    private fun runLocal(cmd: LocalCommand) = try {
        execLocal(cmd)
    } catch (e: RuntimeException) {
        // banco sem espaço ou limite atingido: não confirmar o que não foi guardado
        Log.e("JarvisLocal", "comando local falhou", e)
        localReply("Não consegui guardar isso, senhor. Tente de novo.")
    }

    private fun execLocal(cmd: LocalCommand) {
        val hhmm = SimpleDateFormat("HH:mm", Locale("pt", "BR"))
        when (cmd) {
            is LocalCommand.StartTimer -> {
                requestNotifications()
                clock.startTimer(cmd.seconds, cmd.label)
                localReply("Timer de ${describe(cmd.seconds)}${if (cmd.label.isNotEmpty()) " para ${cmd.label}" else ""} iniciado, senhor.")
            }
            is LocalCommand.Remind -> {
                val at = Reminder.resolve(cmd.at)
                if (at == null) { localReply("Esse horário já passou, senhor."); return }
                requestNotifications()
                clock.remind(at, cmd.label)
                localReply("Vou lembrar o senhor ${whenText(at)}${if (cmd.label.isNotEmpty()) ": ${cmd.label}" else ""}.")
            }
            LocalCommand.CancelReminders -> localReply(countReply(clock.cancel("alarm", reminder = true), "lembrete", "lembretes"))
            is LocalCommand.SetAlarm -> {
                requestNotifications()
                val e = clock.setAlarm(cmd.hour, cmd.minute)
                val today = Calendar.getInstance().get(Calendar.DAY_OF_YEAR) ==
                    Calendar.getInstance().apply { timeInMillis = e.at }.get(Calendar.DAY_OF_YEAR)
                localReply("Alarme para as ${hhmm.format(Date(e.at))}${if (today) "" else " de amanhã"}, senhor.")
            }
            LocalCommand.CancelTimers -> localReply(countReply(clock.cancel("timer"), "timer", "timers"))
            LocalCommand.CancelAlarms -> localReply(countReply(clock.cancel("alarm", reminder = false), "alarme", "alarmes"))
            LocalCommand.StopRinging -> { clock.stopRinging(); emit("ring_stop", JSONObject()) }
            LocalCommand.ListTimers -> {
                val items = clock.list()
                if (items.isEmpty()) localReply(VoiceLibrary.NO_TIMERS)
                else localReply(items.joinToString("\n") {
                    if (it.kind == "alarm") "${it.label.ifEmpty { "Alarme" }} ${whenText(it.at)}"
                    else "Timer${if (it.label.isNotEmpty()) " (${it.label})" else ""}: faltam ${describe(((it.at - System.currentTimeMillis()) / 1000).toInt().coerceAtLeast(0))}"
                })
            }
            is LocalCommand.AddNote -> {
                notes.add(cmd.text)
                localReply(VoiceLibrary.NOTE_SAVED)
            }
            LocalCommand.ListNotes -> {
                val arr = notes.all()
                if (arr.length() == 0) localReply(VoiceLibrary.NO_NOTES)
                else localReply((0 until arr.length()).joinToString("\n") { "• " + arr.getJSONObject(it).optString("text") })
            }
            is LocalCommand.SetMode -> setMode(cmd.mode)
            is LocalCommand.Music -> music(cmd.op, cmd.query, speak = true)
            is LocalCommand.Weather -> io.execute { weather(cmd) }
            LocalCommand.OpenSpotify ->
                if (openSpotify()) localReply(VoiceLibrary.OPENING_SPOTIFY) else localReply(VoiceLibrary.NO_SPOTIFY)
            LocalCommand.WakePc -> wakePc()
            LocalCommand.PowerOffPc -> pcOff("ask")
            is LocalCommand.Night -> emit("night", JSONObject().put("on", cmd.on))
            LocalCommand.TellTime -> {
                val now = Date()
                localReply("São ${SimpleDateFormat("HH'h'mm", Locale("pt", "BR")).format(now)}, senhor.")
            }
        }
    }

    /** "hoje às 15:00", "amanhã às 08:00", "na segunda, 21/12, às 09:00" */
    private fun whenText(at: Long): String {
        val pt = Locale("pt", "BR")
        val d = Date(at)
        val days = daysFromToday(at)
        val day = when (days) { 0 -> "hoje"; 1 -> "amanhã"; else -> "em ${SimpleDateFormat("dd/MM", pt).format(d)}" }
        return "$day às ${SimpleDateFormat("HH:mm", pt).format(d)}"
    }

    private fun daysFromToday(at: Long): Int {
        fun midnight(t: Long) = Calendar.getInstance().apply {
            timeInMillis = t; set(Calendar.HOUR_OF_DAY, 12); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
        }.timeInMillis
        return Math.round((midnight(at) - midnight(System.currentTimeMillis())) / 86_400_000.0).toInt()
    }

    private fun countReply(n: Int, one: String, many: String) =
        if (n == 0) "Não havia $many ativos, senhor." else "${if (n == 1) "1 $one cancelado" else "$n $many cancelados"}, senhor."

    // -- telemetria do PC (só enquanto o painel está aberto)

    /** Tipos assinados agora (páginas visíveis). Vazio = nada é consultado. */
    @Volatile private var watching: Set<String> = emptySet()
    private var telemetryThread: Thread? = null

    fun watchTelemetry(on: Boolean) = watch(if (on) "monitor" else "")

    /** "monitor", "game,dev" etc.: cada tipo é consultado no seu intervalo enquanto estiver na lista. */
    fun watch(kinds: String) {
        watching = kinds.split(',').map { it.trim() }.filter { it in WATCH }.toSet()
        if (watching.isEmpty() || telemetryThread?.isAlive == true) return
        telemetryThread = Thread({
            val next = HashMap<String, Long>()
            while (watching.isNotEmpty()) {
                val now = System.currentTimeMillis()
                for (kind in watching) {
                    val w = WATCH[kind] ?: continue
                    if ((next[kind] ?: 0L) > now) continue
                    next[kind] = now + w.intervalMs
                    poll(w)
                }
                next.keys.retainAll(watching)
                try { Thread.sleep(250) } catch (_: InterruptedException) { break }
            }
        }, "jarvis-telemetry").apply { isDaemon = true; start() }
    }

    private fun poll(w: Watch) {
        val c = client ?: return
        try {
            val t0 = System.nanoTime()
            val r = c.request("GET", w.path, timeoutMs = 3000, readTimeoutMs = 8000)
            val ms = (System.nanoTime() - t0) / 1_000_000
            if (r.status == 200) r.json?.let {
                // latência medida de verdade: ida e volta da requisição pelo transporte ativo
                emit(w.event, it.put("link", JSONObject().put("rtt_ms", ms).put("transport", c.transport ?: JSONObject.NULL)))
                if (w.event == "media") pcCover(c, it.optJSONObject("session"))
            }
            else emit(w.event, JSONObject().put("ok", false).put("message", LinkClient.describe(r)))
        } catch (_: Exception) {
            emit(w.event, JSONObject().put("ok", false).put("message", "PC fora do ar"))
        }
    }

    private var coverId = ""
    private var coverTries = 0

    /** Busca a capa uma vez por faixa; se o Windows ainda não a tiver, tenta mais algumas vezes. */
    private fun pcCover(c: LinkClient, session: JSONObject?) {
        val id = session?.takeIf { !it.isNull("cover") }?.optString("cover").orEmpty()
        if (id.isEmpty()) return
        if (id != coverId) { coverId = id; coverTries = 0 }
        if (coverTries >= 5) return
        coverTries++
        val out = runCatching { c.getJson("/api/v1/media/cover") }.getOrNull() ?: return
        if (out.optString("id") != id || out.isNull("data")) return
        coverTries = Int.MAX_VALUE
        emit("cover", JSONObject().put("src", "pc").put("id", id).put("data", out.getString("data")))
    }

    // -- layout das páginas personalizadas (feito no editor do PC; cópia local para uso offline)

    private val uiPrefs = context.getSharedPreferences("jarvis_ui", Context.MODE_PRIVATE)

    fun layoutJson(): String = localPrefs.getString("layout", "") ?: ""

    private fun syncLayout() {
        val c = client ?: return
        val lay = runCatching { c.getJson("/api/v1/layout") }.getOrNull() ?: return
        if (lay.optJSONArray("pages") == null) return
        val old = runCatching { JSONObject(layoutJson()).optInt("revision", -1) }.getOrDefault(-1)
        if (old == lay.optInt("revision") && layoutJson().isNotEmpty()) return
        localPrefs.edit().putString("layout", lay.toString()).apply()
        // preferências de Night Mode e Game Mode vêm junto com o layout
        val ed = uiPrefs.edit()
        lay.optJSONObject("night")?.let {
            ed.putString("night_auto", if (it.optBoolean("auto", true)) "1" else "0")
                .putString("night_start", it.optString("start", "22:00"))
                .putString("night_end", it.optString("end", "07:00"))
                .putString("night_off_min", it.optInt("off_min", 10).toString())
        }
        lay.optJSONObject("game")?.let { g ->
            val hidden = g.optJSONArray("hidden")
            ed.putString("game_hidden", (0 until (hidden?.length() ?: 0)).joinToString(",") { hidden!!.optString(it) })
                .putString("game_auto_open", if (g.optBoolean("auto_open", true)) "1" else "0")
        }
        ed.apply()
        emit("layout", lay)
    }

    // -- player local (Media Center)

    fun music(op: String, query: String = "", speak: Boolean = false) {
        if ((op == "play" || op == "folder") && !hasAudioPermission()) {
            requestAudioPermission { music(op, query, speak) }
            return
        }
        io.execute {
            when (op) {
                "play" -> {
                    val n = player.playQuery(query, shuffle = query.isEmpty())
                    if (speak && n == 0 && query.isEmpty() && openSpotify()) localReply(VoiceLibrary.NO_MUSIC_SPOTIFY)
                    else if (speak) localReply(
                        if (n == 0) (if (query.isEmpty()) "Não encontrei músicas no aparelho, senhor." else "Não encontrei $query no aparelho, senhor.")
                        else if (query.isEmpty()) "Tocando suas músicas, senhor." else "Tocando $query, senhor.",
                    )
                }
                "folder" -> {
                    val name = player.playFolder(query)
                    if (speak || name == null) localReply(
                        if (name == null) "Não encontrei a playlist $query no aparelho, senhor." else "Tocando a playlist $name, senhor.")
                }
                "pause" -> player.pause()
                "resume" -> player.resume()
                "toggle" -> player.toggle()
                "next" -> player.next()
                "prev" -> player.previous()
                "stop" -> player.stop()
            }
        }
    }

    fun playTrack(id: Long) {
        if (!hasAudioPermission()) { requestAudioPermission { playTrack(id) }; return }
        io.execute { player.playId(id) }
    }

    fun playerLibrary(query: String): JSONObject =
        if (hasAudioPermission()) player.libraryJson(query.take(80)) else JSONObject().put("permission", false)

    /** Controles da sessão de mídia do PC (GSMTC). */
    fun pcMedia(cmd: String) {
        val c = client ?: return
        if (cmd !in setOf("toggle", "play", "pause", "next", "prev")) return
        io.execute {
            runCatching { c.request("POST", "/api/v1/media/control", JSONObject().put("cmd", cmd)) }
        }
    }

    // -- Command Center: modos, clima, agenda, sincronização

    fun setMode(mode: String) {
        val c = client
        if (c == null || !coreOnline()) {
            localReply(VoiceLibrary.CORE_OFFLINE)
            return
        }
        io.execute {
            try {
                val out = c.setMode(mode)
                emit("mode", JSONObject().put("mode", out.optString("mode")).put("state", out.optJSONObject("state") ?: JSONObject()))
                localReply(VoiceLibrary.MODE_DONE[out.optString("mode")] ?: VoiceLibrary.AT_YOUR_SERVICE)
            } catch (e: Exception) {
                emit("error", JSONObject().put("message", e.message ?: "falha ao trocar o modo"))
                localReply(VoiceLibrary.MODE_FAILED)
            }
        }
    }

    /** Dados do Command Center que vêm do Core. Cada parte falha sozinha. */
    fun loadHome() {
        val c = client
        if (c == null || !coreOnline()) {
            // sem internet, cada tentativa segura a fila por segundos: uma por minuto basta
            if (System.currentTimeMillis() - weatherFailedAt < 60_000) return
            try {
                phoneWeather()?.let { emit("home", JSONObject().put("weather", it)) }
            } catch (_: Exception) {
                weatherFailedAt = System.currentTimeMillis()
            }
            return
        }
        val out = JSONObject()
        val now = System.currentTimeMillis()
        runCatching { c.getJson("/api/v1/modes") }.getOrNull()?.let { out.put("modes", it) }
        runCatching { c.getJson("/api/v1/weather", timeoutMs = 9000) }.getOrNull()?.let { out.put("weather", it.put("read_at", now)) }
        runCatching { c.getJson("/api/v1/agenda") }.getOrNull()?.let {
            out.put("agenda", it.put("read_at", now))
            localPrefs.edit().putString("agenda", it.toString()).apply()
        }
        syncLayout()
        // dados do Wake-on-LAN e último clima ficam no aparelho para quando o PC estiver desligado
        runCatching { c.getJson("/api/v1/power/info", timeoutMs = 15000) }.getOrNull()?.let {
            localPrefs.edit().putString("power", it.toString()).apply()
            out.put("power", it)
        }
        val w = out.optJSONObject("weather")
        if (w != null && w.optBoolean("ok") && w.optBoolean("configured")) saveWeather(w)
        else if (w == null || !w.optBoolean("ok")) runCatching { phoneWeather() }.getOrNull()?.let { out.put("weather", it) }
        emit("home", out)
    }

    fun refreshHome() { runCatching { io.execute { loadHome() } } } // depois do shutdown não há o que fazer

    // -- clima direto do celular (o PC desligado não faz falta)

    private val directWeather = LocalWeather()
    @Volatile private var weatherFailedAt = 0L

    private fun saveWeather(w: JSONObject) = localPrefs.edit().putString("weather", w.toString()).apply()

    /** Clima da cidade padrão pela internet do celular, no máximo a cada 20 min. Null = cidade desconhecida. */
    private fun phoneWeather(): JSONObject? {
        val last = offlineCache().optJSONObject("weather") ?: return null
        if (last.optBoolean("ok") && System.currentTimeMillis() - last.optLong("read_at") in 0..20 * 60_000L) return last
        val city = if (last.has("lat") && last.has("lon"))
            LocalWeather.City(last.getDouble("lat"), last.getDouble("lon"), last.optString("place"), last.optString("region"))
        else directWeather.find(last.optString("place")) ?: return null
        return directWeather.forecast(city).also(::saveWeather)
    }

    /** Cidade nova escolhida sem o PC: vale já no celular e vai para o Core quando ele voltar. */
    private fun setPhoneCity(name: String): JSONObject? {
        val city = directWeather.find(name) ?: return null
        val w = directWeather.forecast(city)
        saveWeather(w)
        localPrefs.edit().putString("weather_city_pending", listOf(city.name, city.region).filter { it.isNotEmpty() }.joinToString(", ")).apply()
        return w
    }

    private fun syncWeatherCity(c: LinkClient) {
        val name = localPrefs.getString("weather_city_pending", null) ?: return
        if (runCatching { c.setWeatherCity(name) }.isSuccess) localPrefs.edit().remove("weather_city_pending").apply()
    }

    private fun weather(cmd: LocalCommand.Weather) {
        var place = ""
        val parts = try {
            if (cmd.set) {
                val w = setPhoneCity(cmd.city)
                if (w == null) listOf(LocalWeather.NO_CITY)
                else { emit("home", JSONObject().put("weather", w)); listOf(LocalWeather.CITY_SET) }
            } else {
                val w = if (cmd.city.isEmpty()) phoneWeather()
                else directWeather.find(cmd.city)?.let { directWeather.forecast(it) }
                if (w == null) listOf(LocalWeather.NO_CITY)
                else {
                    place = "Em " + listOf(w.optString("place"), w.optString("region")).filter { it.isNotEmpty() }.distinct().joinToString(", ") + ": "
                    LocalWeather.describe(w, cmd.day)
                }
            }
        } catch (e: Exception) { // sem internet ou serviço fora: nunca repete leitura velha como se fosse atual
            Log.w("JarvisLocal", "clima direto falhou: ${e.javaClass.simpleName}")
            listOf(LocalWeather.NO_INTERNET)
        }
        val text = place + parts.joinToString(" ")
        emit("local", JSONObject().put("text", text))
        if (voiceEnabled) speaker.speakStored(parts)
    }

    /** Troca a cidade padrão do clima no Core ou, sem ele, no celular. O HUD recebe "weather_city" com o resultado. */
    fun setWeatherCity(city: String) {
        val name = city.trim().take(80)
        if (name.length < 2) return
        val c = client
        if (c == null || !coreOnline()) {
            io.execute {
                val out = try {
                    setPhoneCity(name)?.let { JSONObject().put("ok", true).put("weather", it) }
                        ?: JSONObject().put("ok", false).put("message", "Não encontrei essa cidade.")
                } catch (_: Exception) {
                    JSONObject().put("ok", false).put("message", "O celular está sem internet.")
                }
                emit("weather_city", out)
            }
            return
        }
        io.execute {
            val out = runCatching { c.setWeatherCity(name) }.getOrElse { JSONObject().put("ok", false).put("message", it.message ?: "falhou") }
            emit("weather_city", out)
        }
    }

    private val localPrefs = context.getSharedPreferences("jarvis_local", Context.MODE_PRIVATE)

    /** Dados guardados para uso offline (Night Mode, Wake-on-LAN). */
    fun offlineCache(): JSONObject = JSONObject()
        .put("power", localPrefs.getString("power", null)?.let { runCatching { JSONObject(it) }.getOrNull() } ?: JSONObject.NULL)
        .put("agenda", localPrefs.getString("agenda", null)?.let { runCatching { JSONObject(it) }.getOrNull() } ?: JSONObject.NULL)
        .put("weather", localPrefs.getString("weather", null)?.let { runCatching { JSONObject(it) }.getOrNull() } ?: JSONObject.NULL)

    @Volatile private var waking = false
    var broadcastsProvider: () -> List<String> = { emptyList() }

    /**
     * Wake-on-LAN: confirma pela voz guardada, manda o Magic Packet pelo Wi-Fi e só
     * diz "operacional" quando o Core responder de verdade (no máximo 3 min).
     */
    fun wakePc() {
        if (coreOnline()) { localReply("O computador já está ligado, senhor."); return }
        val power = offlineCache().optJSONObject("power")
        val lan = power?.optJSONObject("lan")
        val mac = lan?.optString("mac").orEmpty()
        if (WakeOnLan.parseMac(mac) == null) {
            localReply(VoiceLibrary.WOL_NO_MAC)
            return
        }
        if (waking) return
        waking = true
        if (voiceEnabled) speaker.speak(VoiceLibrary.BOOTING)
        emit("wol", JSONObject().put("state", "sending"))
        Thread({
            try {
                val dests = (broadcastsProvider() + listOfNotNull(lan?.optString("broadcast").takeIf { !it.isNullOrEmpty() })).toSet()
                val sent = runCatching { WakeOnLan.send(mac, dests) }.getOrDefault(0)
                if (sent == 0) {
                    emit("wol", JSONObject().put("state", "failed").put("message", "sem rede para enviar o pacote"))
                    localReply(VoiceLibrary.WOL_NO_NET)
                    return@Thread
                }
                emit("wol", JSONObject().put("state", "waiting").put("sent", sent))
                val deadline = System.currentTimeMillis() + 180_000
                while (System.currentTimeMillis() < deadline) {
                    Thread.sleep(5000)
                    nudge()
                    if (coreOnline()) {
                        emit("wol", JSONObject().put("state", "online"))
                        if (voiceEnabled) speaker.speak(VoiceLibrary.PC_ONLINE)
                        emit("local", JSONObject().put("text", VoiceLibrary.PC_ONLINE))
                        return@Thread
                    }
                }
                emit("wol", JSONObject().put("state", "timeout"))
                localReply(VoiceLibrary.WOL_TIMEOUT)
            } finally {
                waking = false
            }
        }, "jarvis-wol").apply { isDaemon = true; start() }
    }

    @Volatile private var pcOffCode: String? = null
    @Volatile private var pcOffUntil = 0L
    private fun pcOffOpen() = System.currentTimeMillis() < pcOffUntil

    /**
     * Desligar o PC: "ask" pergunta na tela (e por voz), "confirm" inicia a contagem no Core,
     * "cancel" desiste, inclusive durante a contagem. O Core só aceita o código que ele mesmo deu.
     */
    fun pcOff(op: String) {
        val c = client
        if (c == null || !coreOnline()) {
            pcOffUntil = 0
            emit("pc_off", JSONObject().put("state", "closed"))
            if (op == "ask") localReply(VoiceLibrary.PC_ALREADY_OFF)
            return
        }
        io.execute {
            try {
                val body = JSONObject().put("op", op)
                if (op == "confirm") body.put("confirm", pcOffCode ?: "")
                val r = c.request("POST", "/api/v1/power/off", body)
                val j = r.json
                if (r.status != 200 || j == null) {
                    pcOffUntil = 0
                    emit("pc_off", JSONObject().put("state", "failed").put("message", LinkClient.describe(r)))
                    return@execute
                }
                val seconds = j.optInt("expires_in", j.optInt("seconds"))
                pcOffCode = j.optString("confirm").ifEmpty { null }
                pcOffUntil = if (op == "cancel") 0 else System.currentTimeMillis() + seconds * 1000L
                // o código fica aqui: a tela só precisa do estado
                emit("pc_off", JSONObject().put("state", j.optString("state")).put("seconds", seconds))
                localReply(when (op) {
                    "ask" -> VoiceLibrary.PC_OFF_ASK
                    "confirm" -> VoiceLibrary.PC_OFF_GO
                    else -> VoiceLibrary.PC_OFF_CANCELLED
                })
            } catch (_: Exception) {
                pcOffUntil = 0
                emit("pc_off", JSONObject().put("state", "failed").put("message", "sem conexão com o Core"))
            }
        }
    }

    private fun syncNotes(c: LinkClient) {
        try {
            var total = 0
            while (true) {
                val pending = notes.pending()
                if (pending.length() == 0) break
                val ok = c.syncNotes(pending).toSet()
                if (ok.isEmpty()) break
                notes.markSynced(ok)
                total += ok.size
            }
            if (total > 0) emit("notes_synced", JSONObject().put("count", total))
        } catch (_: Exception) {
            // fica pendente; tenta de novo na próxima conexão
        }
    }

    /** Controle do Game Mode no Core: start, stop, detect (só ops conhecidas). */
    fun gameControl(op: String, arg: String) {
        val c = client ?: return
        if (op !in setOf("start", "stop", "detect")) return
        io.execute {
            try {
                val body = JSONObject().put("op", op)
                if (op == "detect") body.put("enabled", arg == "1")
                val r = c.request("POST", "/api/v1/game/control", body)
                if (r.status == 200) r.json?.let { emit("game_status", it) }
                else emit("error", JSONObject().put("message", LinkClient.describe(r)))
            } catch (_: Exception) {
                emit("error", JSONObject().put("message", "sem conexão com o Core"))
            }
        }
    }

    fun gameStatus() {
        val c = client ?: return
        io.execute { runCatching { c.getJson("/api/v1/game/status") }.getOrNull()?.let { emit("game_status", it) } }
    }

    fun stopRinging() {
        clock.stopRinging()
        emit("ring_stop", JSONObject())
    }

    fun cancelClock(id: String) {
        clock.cancel(id = id.take(16))
    }

    fun localNotes(): JSONArray = runCatching { notes.all() }.getOrElse { JSONArray() }

    fun voiceLibrary(): JSONObject = speaker.libraryStatus().let { (have, total) ->
        JSONObject().put("have", have).put("total", total)
    }

    fun deleteNote(id: String) { runCatching { notes.delete(id.take(40)) } }

    private class Watch(val path: String, val event: String, val intervalMs: Long)

    companion object {
        private const val LAN_PORT = 8776

        /** O que cada página assina e com que frequência (só enquanto visível). */
        private val WATCH = mapOf(
            "monitor" to Watch("/api/v1/telemetry/system?detail=1&processes=1", "telemetry", 2000),
            "game" to Watch("/api/v1/telemetry/game", "game_telemetry", 1000),
            "dev" to Watch("/api/v1/dev", "dev", 5000),
            "media" to Watch("/api/v1/media", "media", 2000),
            "nowplaying" to Watch("/api/v1/media", "media", 5000), // tela inicial e relógio: só para saber se há música
        )

        fun describe(seconds: Int): String {
            val h = seconds / 3600
            val m = (seconds % 3600) / 60
            val s = seconds % 60
            val parts = buildList {
                if (h > 0) add(if (h == 1) "1 hora" else "$h horas")
                if (m > 0) add(if (m == 1) "1 minuto" else "$m minutos")
                if (s > 0 && h == 0) add(if (s == 1) "1 segundo" else "$s segundos")
            }
            return parts.joinToString(" e ").ifEmpty { "0 segundos" }
        }
    }

    fun cancel() {
        hush()
        val rid = activeRequest ?: return
        io.execute { runCatching { client?.cancel(rid) } }
    }

    fun stopSpeaking() = hush()

    fun action(id: String, paramsJson: String) {
        val c = client ?: return
        val params = runCatching { JSONObject(paramsJson) }.getOrElse { JSONObject() }
        io.execute {
            try {
                val r = c.executeAction(id, params)
                emit("action", JSONObject().put("action", id).put("ok", r.optBoolean("ok", false)))
            } catch (e: NeedsUserConfirmation) {
                emit("action", JSONObject().put("action", id).put("ok", false).put("message", e.message))
            } catch (e: Exception) {
                emit("action", JSONObject().put("action", id).put("ok", false).put("message", "sem conexão com o Core"))
            }
        }
    }

    // -- pareamento

    /** Link `jarvis-link://pair?...` (QR ou adb). Só pareia depois da confirmação do usuário. */
    fun offerFromUri(text: String) {
        val offer = PairingUri.parse(text)
        if (offer == null) {
            emit("pair_error", JSONObject().put("message", "link de pareamento inválido"))
            return
        }
        pendingOffer = offer
        emitConfirm(offer, "link")
    }

    /** Código digitado: lê o certificado pelo USB para o usuário comparar com o HUD. */
    fun offerFromCode(code: String) {
        val c = code.filter { it.isDigit() }
        if (!PairingUri.isCode(c)) {
            emit("pair_error", JSONObject().put("message", "o código tem 8 dígitos"))
            return
        }
        io.execute {
            try {
                val port = pairing?.usbPort ?: 8775
                val pin = PinnedTls.probeFingerprint("127.0.0.1", port)
                val offer = PairingOffer(pin, c, port, null, emptyList())
                pendingOffer = offer
                emitConfirm(offer, "usb")
            } catch (e: Exception) {
                emit("pair_error", JSONObject().put("message", "Core não encontrado pelo USB (cabo, depuração USB e JARVIS_LINK=usb)"))
            }
        }
    }

    private fun emitConfirm(o: PairingOffer, source: String) {
        emit(
            "pair_confirm",
            JSONObject()
                .put("fingerprint", PinnedTls.shortFingerprint(o.pin))
                .put("source", source)
                .put("wifi", o.lanPort != null && o.lanHosts.isNotEmpty())
                .put("replacing", pairing != null),
        )
    }

    fun confirmPairing(accept: Boolean) {
        val o = pendingOffer
        pendingOffer = null
        if (!accept || o == null) {
            emit("pair_cancelled", JSONObject())
            return
        }
        io.execute {
            try {
                val transports = Pairing("", "", o.pin, o.usbPort, o.lanPort, o.lanHosts, "").transports()
                val c = LinkClient(transports, o.pin, null)
                val data = c.pair(o.code, deviceName)
                val p = Pairing(
                    deviceId = data.optString("device_id"),
                    token = data.getString("token"),
                    pin = o.pin,
                    usbPort = o.usbPort,
                    lanPort = o.lanPort,
                    lanHosts = o.lanHosts,
                    coreId = data.optString("core_id"),
                )
                store.save(p)
                emit("paired", JSONObject().put("device", deviceName))
                connect(p)
                if (voiceEnabled) speaker.speak(VoiceLibrary.AT_YOUR_SERVICE)
            } catch (e: Exception) {
                emit("pair_error", JSONObject().put("message", e.message ?: "falha no pareamento"))
            }
        }
    }

    fun unpair() {
        val c = client
        events?.stop()
        events = null
        client = null
        pairing = null
        speaker.client = null
        io.execute {
            runCatching { c?.unpair() }
            store.clear()
            localPrefs.edit().remove("agenda").apply()
            speaker.clearLibrary() // a voz vem do Core pareado
            emit("needs_pairing", JSONObject())
        }
    }
}
