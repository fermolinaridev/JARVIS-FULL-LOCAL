package net.jarvis.os

import android.speech.SpeechRecognizer
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ListenerTest {
    @Test fun `sem pacote offline repete online`() {
        for (e in listOf(12, 13, SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_SERVER, SpeechRecognizer.ERROR_CLIENT))
            assertTrue("erro $e", Listener.retryOnline(e, offline = true, heard = false))
    }

    @Test fun `nao repete quando ja estava online, ja ouviu fala ou ninguem falou`() {
        assertFalse(Listener.retryOnline(13, offline = false, heard = false))
        assertFalse(Listener.retryOnline(SpeechRecognizer.ERROR_NETWORK, offline = true, heard = true))
        assertFalse(Listener.retryOnline(SpeechRecognizer.ERROR_SPEECH_TIMEOUT, offline = true, heard = false))
        assertFalse(Listener.retryOnline(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS, offline = true, heard = false))
    }
}
