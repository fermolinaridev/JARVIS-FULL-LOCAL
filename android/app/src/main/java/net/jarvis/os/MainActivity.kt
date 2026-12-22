package net.jarvis.os

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.BroadcastReceiver
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioManager
import android.view.KeyEvent
import android.os.BatteryManager
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import net.jarvis.os.local.LocalSpeech
import org.json.JSONObject
import java.io.ByteArrayInputStream

/**
 * HUD Lite numa WebView que só carrega `file:///android_asset/hud/`. Nada de rede
 * na WebView: toda conversa com o Core passa pelo código nativo (JarvisController),
 * e a ponte expõe só comandos de alto nível — nunca o token.
 */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var controller: JarvisController
    @Volatile private var pageReady = false
    private val pending = ArrayList<String>()
    private var netCallback: ConnectivityManager.NetworkCallback? = null
    private lateinit var listener: Listener
    private lateinit var kiosk: Kiosk
    /** Janela de 2 min liberada pelo PIN para mexer nas configurações com o quiosque ligado. */
    @Volatile private var adminUntil = 0L
    private fun adminOk() = !kiosk.wanted || System.currentTimeMillis() < adminUntil

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        web.setBackgroundColor(Color.parseColor("#06080f"))
        setContentView(web)
        kiosk = Kiosk(this)
        // Terminal dedicado: a tela não apaga enquanto o JARVIS está aberto.
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        immersive()

        with(web.settings) {
            javaScriptEnabled = true
            allowFileAccess = false // não afeta file:///android_asset
            allowContentAccess = false
            domStorageEnabled = false
            setGeolocationEnabled(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_NO_CACHE
            mediaPlaybackRequiresUserGesture = true
            setSupportMultipleWindows(false)
            javaScriptCanOpenWindowsAutomatically = false
        }
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                val url = request.url.toString()
                if (url.startsWith(ASSET_ROOT)) return null
                return WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(), ByteArrayInputStream(ByteArray(0)))
            }

            override fun onPageFinished(view: WebView, url: String) {
                pageReady = true
                synchronized(pending) {
                    pending.forEach { web.evaluateJavascript(it, null) }
                    pending.clear()
                }
            }
        }

        applyOrientation()
        web.webChromeClient = JarvisDialogs() // diálogos do HUD com título do JARVIS (PIN oculto)

        controller = JarvisController(applicationContext) { type, data ->
            deliver(type, data)
            if (type == "speaking") runOnUiThread { speaking = data.optBoolean("on"); syncWake() }
        }
        controller.openSpotify = ::launchSpotify
        phoneMedia = net.jarvis.os.local.PhoneMedia(applicationContext, ::deliver)
        controller.hasAudioPermission = { audioGranted() }
        controller.requestNotifications = {
            if (android.os.Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED)
                runOnUiThread { requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), REQ_NOTIFY) }
        }
        controller.broadcastsProvider = { localBroadcasts() }
        controller.requestAudioPermission = { after -> runOnUiThread { pendingAudio = after; requestPermissions(arrayOf(audioPermission()), REQ_AUDIO) } }
        voice = VoiceClient(applicationContext)
        listener = Listener(this) { onMic(it) }
        listener.onFinal = { text -> deliver("mic", JSONObject().put("state", "final").put("text", text)) }
        listener.offlineFallback = { voice.available.also { if (it) dictateLocal() } }
        web.addJavascriptInterface(Bridge(), "JarvisBridge")
        web.loadUrl(ASSET_ROOT + "index.html")
        controller.start()
        handleIntent(intent)
        watchNetwork()
        registerReceiver(battery, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
    }

    private lateinit var phoneMedia: net.jarvis.os.local.PhoneMedia

    private fun launchSpotify(): Boolean {
        val i = packageManager.getLaunchIntentForPackage("com.spotify.music") ?: return false
        runOnUiThread { runCatching { startActivity(i) } }
        return true
    }

    private fun audioManager() = getSystemService(AudioManager::class.java)

    /**
     * Manda a tecla de mídia do Android, igual a um fone: quem recebe é o app que tocou por último.
     * Se "tocar" não acordar ninguém, abre o Spotify.
     */
    private fun mediaKey(cmd: String) {
        if (phoneMedia.control(cmd)) return
        val am = audioManager()
        val key = when (cmd) {
            "toggle" -> if (am.isMusicActive) KeyEvent.KEYCODE_MEDIA_PAUSE else KeyEvent.KEYCODE_MEDIA_PLAY
            "next" -> KeyEvent.KEYCODE_MEDIA_NEXT
            "prev" -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
            "volup", "voldown" -> {
                am.adjustStreamVolume(AudioManager.STREAM_MUSIC,
                    if (cmd == "volup") AudioManager.ADJUST_RAISE else AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI)
                return
            }
            else -> return
        }
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, key))
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, key))
        if (key == KeyEvent.KEYCODE_MEDIA_PLAY) web.postDelayed({ if (resumed && !am.isMusicActive) launchSpotify() }, 4000)
    }

    /** Bateria por evento nativo do Android (sem polling). */
    private val battery = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
            val scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100).coerceAtLeast(1)
            val status = i.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
            val temp = i.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE)
            val plugged = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
            controller.onBattery(if (level >= 0) level * 100 / scale else -1, plugged)
            deliver("battery", JSONObject()
                .put("percent", if (level >= 0) level * 100 / scale else JSONObject.NULL)
                .put("charging", status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL)
                .put("plugged", plugged)
                .put("temp_c", if (temp != Int.MIN_VALUE) temp / 10.0 else JSONObject.NULL))
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        net.jarvis.os.local.AlarmBell.hudVisible = true
        immersive()
        // Device Owner: o quiosque volta sozinho (fora da janela de administração por PIN).
        // Sem Device Owner, a fixação de tela pede confirmação do Android: só ao ligar pelo menu.
        if (kiosk.wanted && kiosk.isDeviceOwner && !kiosk.locked && System.currentTimeMillis() >= adminUntil) kiosk.enter()
        controller.nudge()
        phoneMedia.start() // também percebe a permissão dada nas Configurações
        resumed = true
        syncWake()
    }

    override fun onPause() {
        net.jarvis.os.local.AlarmBell.hudVisible = false
        resumed = false
        phoneMedia.stop()
        listener.stop() // microfone nunca fica aberto com o app fora da tela
        micBusy = false
        voice.stop()
        syncWake()
        super.onPause()
    }

    /** Botão do topo (e modo jogo): com ele desligado nada abre o microfone, nem "JARVIS" nem o ditado. */
    private fun micEnabled() = uiPrefs.getString("mic_on", "1") != "0"

    private fun setMicEnabled(on: Boolean) {
        uiPrefs.edit().putString("mic_on", if (on) "1" else "0").apply()
        if (!on) {
            listener.stop()
            voice.stop()
            deliver("wake", JSONObject().put("state", "off"))
            onMic(JSONObject().put("state", "idle"))
            voice.close() // libera a memória do modelo
        } else syncWake()
    }

    private fun startMic() {
        if (!micEnabled()) {
            onMic(JSONObject().put("state", "error").put("message", "microfone desligado: ligue no botão ao lado do USB"))
            return
        }
        if (Build.VERSION.SDK_INT >= 23 &&
            checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO), REQ_MIC)
            return
        }
        controller.stopSpeaking() // não ouvir a própria voz
        micBusy = true
        voice.stop { // solta o microfone da palavra de ativação antes
            if (!micBusy) return@stop
            if (localVoice() || !listener.available()) dictateLocal() else listener.start()
        }
        deliver("wake", JSONObject().put("state", "off"))
    }

    // -- escuta local (Vosk, processo ":voice"): palavra de ativação e ditado sem internet

    private lateinit var voice: VoiceClient
    private var resumed = false
    private var speaking = false
    /** Uma fala está sendo reconhecida: a palavra de ativação espera. */
    private var micBusy = false
    private var retryWake = false

    private fun micGranted() = Build.VERSION.SDK_INT < 23 ||
        checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    private fun wakeOn() = uiPrefs.getString("wake", "0") == "1" && voice.available && micEnabled()
    private fun localVoice() = uiPrefs.getString("stt", "auto") == "local" && voice.available

    private fun onMic(d: JSONObject) {
        deliver("mic", d)
        if (d.optString("state") in setOf("idle", "error")) { micBusy = false; syncWake() }
    }

    private fun dictateLocal() {
        if (!voice.available) { onMic(JSONObject().put("state", "error").put("message", "reconhecimento de voz indisponível neste aparelho")); return }
        voice.start(VoiceService.DICTATE) { what, text ->
            when (what) {
                VoiceService.LISTENING -> deliver("mic", JSONObject().put("state", "listening"))
                VoiceService.PARTIAL -> deliver("mic", JSONObject().put("state", "partial").put("text", text))
                VoiceService.ERROR -> onMic(JSONObject().put("state", "error").put("message", text))
                VoiceService.HEARD ->
                    if (text.isEmpty()) onMic(JSONObject().put("state", "error").put("message", "não entendi, senhor"))
                    else { onMic(JSONObject().put("state", "idle")); deliver("mic", JSONObject().put("state", "final").put("text", LocalSpeech.fix(text))) }
            }
        }
    }

    /** Liga ou desliga a palavra de ativação conforme o estado: só com o app visível, sem fala em curso. */
    private fun syncWake() {
        val should = wakeOn() && resumed && !micBusy && !speaking && micGranted() && !retryWake
        val on = voice.activeKind == VoiceService.WAKE
        if (should == on) return
        if (!should) {
            voice.stop()
            deliver("wake", JSONObject().put("state", "off"))
            return
        }
        if (voice.activeKind != null) return
        voice.start(VoiceService.WAKE) { what, text ->
            when (what) {
                VoiceService.LISTENING -> deliver("wake", JSONObject().put("state", "on"))
                VoiceService.NAME -> { // o microfone segue aberto: o pedido pode vir na mesma frase
                    micBusy = true
                    deliver("wake", JSONObject().put("state", "heard"))
                    deliver("mic", JSONObject().put("state", "listening"))
                }
                VoiceService.PARTIAL -> deliver("mic", JSONObject().put("state", "partial").put("text", text))
                VoiceService.HEARD ->
                    if (text.isEmpty()) startMic() // só o nome: agora ouve o pedido
                    else { onMic(JSONObject().put("state", "idle")); deliver("mic", JSONObject().put("state", "final").put("text", LocalSpeech.fix(text))) }
                VoiceService.ERROR -> {
                    if (micBusy) onMic(JSONObject().put("state", "error").put("message", text))
                    deliver("wake", JSONObject().put("state", "error").put("message", text))
                    retryWake = true // microfone ocupado ou processo reiniciado: tenta de novo mais tarde
                    web.postDelayed({ retryWake = false; syncWake() }, voice.backoffMs())
                }
            }
        }
    }

    private var pendingAudio: (() -> Unit)? = null
    private fun audioPermission() =
        if (Build.VERSION.SDK_INT >= 33) android.Manifest.permission.READ_MEDIA_AUDIO else android.Manifest.permission.READ_EXTERNAL_STORAGE
    private fun audioGranted() = Build.VERSION.SDK_INT < 23 || checkSelfPermission(audioPermission()) == PackageManager.PERMISSION_GRANTED

    @Deprecated("API de permissões da Activity")
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_AUDIO) {
            val after = pendingAudio
            pendingAudio = null
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) after?.invoke()
            else deliver("error", JSONObject().put("message", "sem permissão para ler as músicas do aparelho"))
            return
        }
        if (requestCode == REQ_WAKE) { syncWake(); return }
        if (requestCode != REQ_MIC) return
        if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) startMic()
        else deliver("mic", JSONObject().put("state", "error").put("message", "sem permissão de microfone"))
    }

    /** Posição da tela: "portrait", "landscape" ou automática (segue o sensor, mesmo com a rotação do Android travada). */
    private fun applyOrientation() {
        requestedOrientation = when (uiPrefs.getString("orientation", "")) {
            "portrait" -> android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
            "landscape" -> android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            else -> android.content.pm.ActivityInfo.SCREEN_ORIENTATION_FULL_SENSOR
        }
    }

    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        immersive()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) immersive()
    }

    override fun onDestroy() {
        netCallback?.let { runCatching { (getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager).unregisterNetworkCallback(it) } }
        runCatching { unregisterReceiver(battery) }
        listener.stop()
        voice.close()
        controller.shutdown()
        web.destroy()
        super.onDestroy()
    }

    @Deprecated("Activity raiz: voltar não fecha o terminal")
    override fun onBackPressed() {
        web.evaluateJavascript("window.jarvisNative&&jarvisNative.back&&jarvisNative.back()", null)
    }

    private fun handleIntent(intent: Intent?) {
        val data = intent?.data ?: return
        if (data.scheme == "jarvis-link") controller.offerFromUri(data.toString())
        intent.data = null
    }

    /** Broadcast IPv4 das redes ativas do aparelho (Wi-Fi), para o Wake-on-LAN. */
    private fun localBroadcasts(): List<String> {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val out = ArrayList<String>()
        runCatching {
            for (n in cm.allNetworks) {
                val lp = cm.getLinkProperties(n) ?: continue
                for (la in lp.linkAddresses) {
                    val host = la.address.hostAddress ?: continue
                    if (la.address is java.net.Inet4Address && !la.address.isLoopbackAddress)
                        net.jarvis.os.local.WakeOnLan.broadcastOf(host, la.prefixLength)?.let { out.add(it) }
                }
            }
        }
        return out
    }

    private fun watchNetwork() {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = controller.nudge()
        }
        runCatching { cm.registerDefaultNetworkCallback(cb) }.onSuccess { netCallback = cb }
    }

    private fun deliver(type: String, data: JSONObject) {
        val js = "window.jarvisNative&&jarvisNative.on(${JSONObject.quote(type)},$data)"
        web.post {
            if (pageReady) web.evaluateJavascript(js, null)
            else synchronized(pending) { pending.add(js) }
        }
    }

    /** alert/confirm/prompt do HUD como diálogos nativos: título JARVIS e PIN numérico oculto. */
    private inner class JarvisDialogs : WebChromeClient() {
        private fun builder() = android.app.AlertDialog.Builder(this@MainActivity, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("J.A.R.V.I.S.").setCancelable(false)

        override fun onJsAlert(view: WebView?, url: String?, message: String?, result: android.webkit.JsResult): Boolean {
            builder().setMessage(message).setPositiveButton("OK") { _, _ -> result.confirm() }.show()
            return true
        }

        override fun onJsConfirm(view: WebView?, url: String?, message: String?, result: android.webkit.JsResult): Boolean {
            builder().setMessage(message)
                .setPositiveButton("OK") { _, _ -> result.confirm() }
                .setNegativeButton("CANCELAR") { _, _ -> result.cancel() }.show()
            return true
        }

        override fun onJsPrompt(view: WebView?, url: String?, message: String?, defaultValue: String?,
                                result: android.webkit.JsPromptResult): Boolean {
            val input = android.widget.EditText(this@MainActivity)
            input.setSingleLine()  // antes do inputType: depois, ele troca a máscara e o PIN aparece
            val isPin = message?.contains("PIN") == true
            if (isPin) input.inputType = android.text.InputType.TYPE_CLASS_NUMBER or android.text.InputType.TYPE_NUMBER_VARIATION_PASSWORD
            else input.setText(defaultValue ?: "")
            val box = android.widget.FrameLayout(this@MainActivity).apply { setPadding(56, 8, 56, 0); addView(input) }
            val dlg = builder().setMessage(message).setView(box)
                .setPositiveButton("OK") { _, _ -> result.confirm(input.text.toString()) }
                .setNegativeButton("CANCELAR") { _, _ -> result.cancel() }.create()
            input.setOnEditorActionListener { _, _, _ -> result.confirm(input.text.toString()); dlg.dismiss(); true }
            dlg.show()
            return true
        }
    }

    private fun runOnUiThreadBlocking(block: () -> Unit) {
        val latch = java.util.concurrent.CountDownLatch(1)
        runOnUiThread { try { block() } finally { latch.countDown() } }
        latch.await(3, java.util.concurrent.TimeUnit.SECONDS)
    }

    @Suppress("DEPRECATION")
    private fun immersive() {
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let {
                it.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                or View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                or View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION)
        }
    }

    /** O que o HUD pode pedir. Argumentos são texto puro, validados no nativo. */
    private inner class Bridge {
        @JavascriptInterface fun send(text: String) = controller.send(text)
        @JavascriptInterface fun cancel() = controller.cancel()
        @JavascriptInterface fun stopSpeaking() = controller.stopSpeaking()
        @JavascriptInterface fun action(id: String, paramsJson: String) = controller.action(id, paramsJson)
        @JavascriptInterface fun setVoice(on: Boolean) { controller.voiceEnabled = on; if (!on) controller.stopSpeaking() }
        @JavascriptInterface fun pairCode(code: String) = controller.offerFromCode(code)
        @JavascriptInterface fun pairLink(link: String) = controller.offerFromUri(link)
        @JavascriptInterface fun confirmPairing(accept: Boolean) = controller.confirmPairing(accept)
        @JavascriptInterface fun unpair() = controller.unpair()
        @JavascriptInterface fun retry() = controller.nudge()

        // -- modo quiosque e administração (saída sempre por PIN)
        @JavascriptInterface fun kioskState(): String = kiosk.state().toString()
        @JavascriptInterface fun kioskSetPin(oldPin: String, newPin: String): Boolean =
            (!kiosk.hasPin() || kiosk.checkPin(oldPin)) && kiosk.setPin(newPin)
        @JavascriptInterface fun kioskEnter(): Boolean {
            var ok = false
            runOnUiThreadBlocking { ok = kiosk.enter() }
            return ok
        }
        @JavascriptInterface fun kioskExit(pin: String): Boolean {
            if (!kiosk.checkPin(pin)) return false
            runOnUiThread { kiosk.exit() }
            return true
        }
        @JavascriptInterface fun adminUnlock(pin: String): Boolean {
            if (!kiosk.wanted) return true
            if (!kiosk.checkPin(pin)) return false
            adminUntil = System.currentTimeMillis() + 120_000
            runOnUiThread { if (kiosk.locked) runCatching { stopLockTask() } }   // volta sozinho no próximo onResume
            return true
        }
        @JavascriptInterface fun kioskRelease(pin: String): Boolean {
            if (kiosk.hasPin() && !kiosk.checkPin(pin)) return false
            var ok = false
            runOnUiThreadBlocking { ok = kiosk.releaseOwner() }
            return ok
        }
        @JavascriptInterface fun setAutostart(on: Boolean) = kiosk.setAutostart(on)

        /** Saída administrativa: Configurações do Android (trocar a tela inicial, Wi-Fi, etc.). */
        @JavascriptInterface fun openAndroidSettings() = runOnUiThread {
            if (!adminOk()) return@runOnUiThread
            runCatching { startActivity(Intent(android.provider.Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        }

        /** Tela de escolha da tela inicial padrão (o usuário decide). */
        @JavascriptInterface fun openHomeSettings() = runOnUiThread {
            if (!adminOk()) return@runOnUiThread
            runCatching { startActivity(Intent(android.provider.Settings.ACTION_HOME_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                .onFailure { openAndroidSettings() }
        }

        @JavascriptInterface fun isDefaultHome(): Boolean {
            val i = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
            return packageManager.resolveActivity(i, PackageManager.MATCH_DEFAULT_ONLY)?.activityInfo?.packageName == packageName
        }
        @JavascriptInterface fun stopRinging() = controller.stopRinging()
        @JavascriptInterface fun micStart() = runOnUiThread { startMic() }
        @JavascriptInterface fun micFinish() = runOnUiThread { listener.finish() }
        @JavascriptInterface fun micCancel() = runOnUiThread {
            micBusy = false
            listener.stop()
            if (voice.activeKind != null) voice.stop { syncWake() } else syncWake()
        }
        @JavascriptInterface fun micAvailable(): Boolean = listener.available() || voice.available
        @JavascriptInterface fun localVoiceAvailable(): Boolean = voice.available
        @JavascriptInterface fun setWake(on: Boolean) = runOnUiThread {
            uiPrefs.edit().putString("wake", if (on) "1" else "0").apply()
            if (on && !micGranted()) requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO), REQ_WAKE)
            syncWake()
            if (!on && !micBusy) voice.close() // libera a memória do modelo
        }
        @JavascriptInterface fun setStt(mode: String) {
            if (mode in setOf("auto", "local")) uiPrefs.edit().putString("stt", mode).apply()
        }
        @JavascriptInterface fun watchTelemetry(on: Boolean) = controller.watchTelemetry(on)
        @JavascriptInterface fun cancelClock(id: String) = controller.cancelClock(id)
        @JavascriptInterface fun localNotes(): String = controller.localNotes().toString()
        @JavascriptInterface fun voiceLibrary(): String = controller.voiceLibrary().toString()
        @JavascriptInterface fun deleteNote(id: String) = controller.deleteNote(id)
        @JavascriptInterface fun setMode(mode: String) {
            if (mode in setOf("normal", "standby", "developer", "gaming", "research")) controller.setMode(mode)
        }
        @JavascriptInterface fun refreshHome() = controller.refreshHome()
        @JavascriptInterface fun setWeatherCity(city: String) = controller.setWeatherCity(city)
        @JavascriptInterface fun setOrientation(mode: String) {
            if (mode !in setOf("auto", "portrait", "landscape")) return
            uiPrefs.edit().putString("orientation", mode).apply()
            runOnUiThread { applyOrientation() }
        }
        @JavascriptInterface fun setMicEnabled(on: Boolean) = runOnUiThread { this@MainActivity.setMicEnabled(on) }
        @JavascriptInterface fun pcOff(op: String) { if (op in setOf("ask", "confirm", "cancel")) controller.pcOff(op) }
        @JavascriptInterface fun wakePc() = controller.wakePc()
        @JavascriptInterface fun offlineCache(): String = controller.offlineCache().toString()
        @JavascriptInterface fun layoutGet(): String = controller.layoutJson()
        @JavascriptInterface fun watch(kind: String) = controller.watch(kind)
        @JavascriptInterface fun music(op: String) {
            if (op in setOf("play", "pause", "resume", "toggle", "next", "prev", "stop")) controller.music(op)
        }
        @JavascriptInterface fun playFolder(name: String) = controller.music("folder", name.take(80))
        @JavascriptInterface fun setLanHost(ip: String): Boolean = controller.setLanHost(ip)
        @JavascriptInterface fun lanHosts(): String = controller.lanHosts()
        @JavascriptInterface fun playTrack(id: String) { id.toLongOrNull()?.let { controller.playTrack(it) } }
        @JavascriptInterface fun playerLibrary(query: String): String = controller.playerLibrary(query).toString()
        @JavascriptInterface fun playerState(): String = controller.player.state().toString()
        @JavascriptInterface fun pcMedia(cmd: String) = controller.pcMedia(cmd)
        @JavascriptInterface fun hasSpotify(): Boolean = packageManager.getLaunchIntentForPackage("com.spotify.music") != null
        /** Só abre o app oficial do Spotify no aparelho; nenhum controle por voz dele. */
        @JavascriptInterface fun openSpotify() { launchSpotify() }
        @JavascriptInterface fun phoneMediaActive(): Boolean = audioManager().isMusicActive
        @JavascriptInterface fun askMediaAccess() = runOnUiThread {
            runCatching { startActivity(Intent(android.provider.Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }
        }
        /** Botões de mídia do aparelho, só pelo toque. */
        @JavascriptInterface fun phoneMedia(cmd: String) = runOnUiThread { mediaKey(cmd) }
        @JavascriptInterface fun gameControl(op: String, arg: String) = controller.gameControl(op, arg)
        @JavascriptInterface fun gameStatus() = controller.gameStatus()

        /** Preferências da interface (métricas visíveis, alternância automática...). Sem segredos. */
        @JavascriptInterface fun prefGet(key: String): String =
            if (PREF_KEY.matches(key)) uiPrefs.getString(key, "") ?: "" else ""
        @JavascriptInterface fun prefSet(key: String, value: String) {
            if (PREF_KEY.matches(key) && value.length <= 4000) uiPrefs.edit().putString(key, value).apply()
        }

        /** Modo ambiente: brilho baixo (noite: mínimo). Fora dele, volta ao brilho do sistema. */
        @JavascriptInterface fun setAmbient(on: Boolean, night: Boolean) = runOnUiThread {
            val lp = window.attributes
            lp.screenBrightness = when {
                !on -> WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE
                night -> 0.01f
                else -> 0.15f
            }
            window.attributes = lp
        }
    }

    private val uiPrefs by lazy { getSharedPreferences("jarvis_ui", Context.MODE_PRIVATE) }

    private companion object {
        val PREF_KEY = Regex("[a-z_]{1,32}")
        const val ASSET_ROOT = "file:///android_asset/hud/"
        const val REQ_MIC = 7
        const val REQ_AUDIO = 8
        const val REQ_WAKE = 9
        const val REQ_NOTIFY = 10
    }
}
