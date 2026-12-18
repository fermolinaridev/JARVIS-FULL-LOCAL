package net.jarvis.os

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import org.json.JSONObject

/**
 * Push-to-talk com o reconhecedor de voz do sistema (no A20: Google). Pede o modo
 * offline; se o pacote PT-BR offline não estiver instalado, o serviço pode usar a
 * rede — mesma limitação do Web Speech do HUD desktop. O app não grava áudio:
 * só recebe o texto. Deve ser usado na thread principal.
 */
class Listener(private val context: Context, private val emit: (JSONObject) -> Unit) {
    private var recognizer: SpeechRecognizer? = null
    var onFinal: ((String) -> Unit)? = null
    @Volatile var active = false
        private set

    fun available() = SpeechRecognizer.isRecognitionAvailable(context)

    fun start() {
        if (!available()) {
            emit(JSONObject().put("state", "error").put("message", "reconhecimento de voz indisponível neste aparelho"))
            return
        }
        stop()
        val r = SpeechRecognizer.createSpeechRecognizer(context)
        recognizer = r
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) { active = true; emit(JSONObject().put("state", "listening")) }
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() { emit(JSONObject().put("state", "processing")) }
            override fun onEvent(eventType: Int, params: Bundle?) {}

            override fun onPartialResults(partial: Bundle?) {
                first(partial)?.let { emit(JSONObject().put("state", "partial").put("text", it)) }
            }

            override fun onResults(results: Bundle?) {
                active = false
                val text = first(results)
                emit(JSONObject().put("state", "idle"))
                release()
                if (!text.isNullOrBlank()) onFinal?.invoke(text)
            }

            override fun onError(error: Int) {
                active = false
                val msg = when (error) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "não entendi, senhor"
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "sem permissão de microfone"
                    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "reconhecimento precisa de internet (pacote offline PT-BR não instalado?)"
                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "reconhecedor ocupado"
                    else -> "erro no reconhecimento ($error)"
                }
                emit(JSONObject().put("state", "error").put("message", msg))
                release()
            }
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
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
}
