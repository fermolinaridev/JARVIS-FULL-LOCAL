package net.jarvis.os

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import org.json.JSONObject

/**
 * Push-to-talk com o reconhecedor de voz do sistema (no A20: Google). Tenta primeiro o
 * modo offline; sem o pacote PT-BR no aparelho o serviço desiste na hora, então o app
 * repete uma vez pelo reconhecimento online (o áudio vai para o Google, como no HUD
 * desktop). O app não grava áudio: só recebe o texto. Usar na thread principal.
 */
class Listener(private val context: Context, private val emit: (JSONObject) -> Unit) {
    private var recognizer: SpeechRecognizer? = null
    var onFinal: ((String) -> Unit)? = null
    @Volatile var active = false
        private set
    /** Sem rede: reconhecimento local (Vosk), se estiver no APK. true = assumiu. */
    var offlineFallback: (() -> Boolean)? = null

    /** O pacote offline faltou nesta execução: as próximas falas já começam online. */
    private var offlineMissing = false

    fun available() = SpeechRecognizer.isRecognitionAvailable(context)

    fun start() {
        if (!available()) {
            emit(JSONObject().put("state", "error").put("message", "reconhecimento de voz indisponível neste aparelho"))
            return
        }
        stop()
        listen(offline = !offlineMissing)
    }

    private fun listen(offline: Boolean) {
        val r = SpeechRecognizer.createSpeechRecognizer(context)
        recognizer = r
        r.setRecognitionListener(object : RecognitionListener {
            private var heard = false
            private val stale get() = recognizer !== r // callback atrasado de uma sessão já encerrada

            override fun onReadyForSpeech(params: Bundle?) {
                if (stale) return
                active = true
                emit(JSONObject().put("state", "listening"))
            }
            override fun onBeginningOfSpeech() { heard = true }
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() { if (!stale) emit(JSONObject().put("state", "processing")) }
            override fun onEvent(eventType: Int, params: Bundle?) {}

            override fun onPartialResults(partial: Bundle?) {
                if (stale) return
                first(partial)?.let { emit(JSONObject().put("state", "partial").put("text", it)) }
            }

            override fun onResults(results: Bundle?) {
                if (stale) return
                active = false
                val text = first(results)
                release()
                if (text.isNullOrEmpty()) emit(JSONObject().put("state", "error").put("message", "não entendi, senhor"))
                else {
                    emit(JSONObject().put("state", "idle"))
                    onFinal?.invoke(text)
                }
            }

            override fun onError(error: Int) {
                if (stale) return
                Log.i(TAG, "reconhecimento: erro $error (offline=$offline, ouviu=$heard)")
                active = false
                release()
                if (retryOnline(error, offline, heard)) {
                    offlineMissing = true
                    emit(JSONObject().put("state", "starting"))
                    listen(offline = false)
                    return
                }
                if (!heard && error in NETWORK && offlineFallback?.invoke() == true) return
                emit(JSONObject().put("state", "error").put("message", message(error)))
            }
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, offline)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        }
        r.startListening(intent)
    }

    /** Termina a fala e espera o resultado. */
    fun finish() {
        recognizer?.stopListening()
    }

    /** Cancela sem resultado. */
    fun stop() {
        recognizer?.let { runCatching { it.cancel() } }
        if (active) emit(JSONObject().put("state", "idle"))
        active = false
        release()
    }

    private fun release() {
        recognizer?.let { runCatching { it.destroy() } }
        recognizer = null
    }

    private fun first(b: Bundle?): String? =
        b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()

    companion object {
        private const val TAG = "JarvisMic"
        private const val LANGUAGE_NOT_SUPPORTED = 12 // constantes só na API 31+
        private const val LANGUAGE_UNAVAILABLE = 13

        private val NETWORK = setOf(SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT, SpeechRecognizer.ERROR_SERVER)

        /** Falha do modo offline antes de ouvir qualquer fala: vale repetir online. */
        fun retryOnline(error: Int, offline: Boolean, heard: Boolean): Boolean =
            offline && !heard && error !in setOf(
                SpeechRecognizer.ERROR_SPEECH_TIMEOUT, // ninguém falou
                SpeechRecognizer.ERROR_NO_MATCH,
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS,
            )

        fun message(error: Int): String = when (error) {
            SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "não entendi, senhor"
            SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "sem permissão de microfone"
            SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT, SpeechRecognizer.ERROR_SERVER ->
                "o reconhecimento de voz precisa de internet neste aparelho"
            SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "reconhecedor ocupado, tente de novo"
            SpeechRecognizer.ERROR_AUDIO -> "não consegui usar o microfone"
            LANGUAGE_NOT_SUPPORTED, LANGUAGE_UNAVAILABLE -> "português indisponível no reconhecedor do aparelho"
            else -> "erro no reconhecimento ($error)"
        }
    }
}
