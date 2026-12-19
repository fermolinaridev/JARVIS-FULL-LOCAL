package net.jarvis.os.local

import net.jarvis.os.VoiceLibrary
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class LocalWeatherTest {
    private fun off(s: String) = LocalCommands.parse(s, coreOnline = false)
    private val today = LocalDate.of(2026, 12, 19) // sábado

    private val urls = mutableListOf<String>()
    private val api = LocalWeather { url ->
        urls += url
        JSONObject(
            if ("geocoding" in url) """{"results":[
                {"name":"Santos","latitude":-23.96,"longitude":-46.33,"country_code":"BR","country":"Brasil","admin1":"São Paulo","population":430000,"feature_code":"PPL"},
                {"name":"Santos","latitude":-31.6,"longitude":121.0,"country_code":"AU","country":"Austrália","admin1":"X","population":10}]}"""
            else """{"current":{"temperature_2m":24.4,"apparent_temperature":25.0,"relative_humidity_2m":70,"weather_code":3,"wind_speed_10m":9.5},
                "daily":{"time":["2026-12-19","2026-12-20","2026-12-21"],"temperature_2m_max":[28.6,30,31],"temperature_2m_min":[20.5,19,null],
                "precipitation_probability_max":[87,3,100],"weather_code":[61,0,95]}}""",
        )
    }

    @Test fun questionsWithoutThePc() {
        assertEquals(LocalCommand.Weather("", ""), off("Como está o clima?"))
        assertEquals(LocalCommand.Weather("", "hoje"), off("Jarvis, qual a previsão do tempo para hoje?"))
        assertEquals(LocalCommand.Weather("", "amanha"), off("vai chover amanhã?"))
        assertEquals(LocalCommand.Weather("londres", "amanha"), off("qual o clima em Londres amanhã"))
        assertEquals(LocalCommand.Weather("rio de janeiro", ""), off("como está o tempo no Rio de Janeiro"))
        assertEquals(LocalCommand.Weather("santos", "", set = true), off("muda o clima para Santos"))
        assertNull(off("qual a temperatura da placa de vídeo"))
        assertNull(off("quanto tempo falta"))
        assertNull(LocalCommands.parse("como está o clima", coreOnline = true)) // com o PC, o Core responde
    }

    @Test fun otherLocalCommandsStillWin() {
        assertTrue(off("timer de 5 minutos") is LocalCommand.StartTimer)
        assertEquals(LocalCommand.TellTime, off("que horas são"))
    }

    @Test fun spotifyOnlyOpens() {
        assertEquals(LocalCommand.OpenSpotify, off("abre o Spotify"))
        assertEquals(LocalCommand.OpenSpotify, LocalCommands.parse("abre o spotify no celular", coreOnline = true))
        assertNull(LocalCommands.parse("abre o spotify", coreOnline = true)) // no PC
        assertNull(off("toca Legião Urbana no Spotify"))
    }

    @Test fun cityAndForecast() {
        val c = api.find("Santos, SP")!!
        assertEquals("São Paulo", c.region)
        assertNull(api.find("Santos, Bahia"))
        val w = api.forecast(c, nowMs = 5)
        assertEquals(24.4, w.getDouble("temperature_c"), 0.0)
        assertEquals("phone", w.getString("source"))
        assertTrue(urls.all { it.startsWith("https://") })
        assertEquals(listOf("Agora faz 24 graus.", "Nublado.", "Mínima de 21 graus.", "Máxima de 29 graus.", "Cerca de 90 por cento de chance de chuva."),
            LocalWeather.describe(w, "", today))
        assertEquals(listOf("Previsão para amanhã.", "Céu limpo.", "Mínima de 19 graus.", "Máxima de 30 graus.", "Quase nenhuma chance de chuva."),
            LocalWeather.describe(w, "amanha", today))
        assertEquals(listOf("Previsão para depois de amanhã.", "Trovoadas.", "Máxima de 31 graus.", "Cerca de 100 por cento de chance de chuva."),
            LocalWeather.describe(w, "segunda", today))
        assertEquals(listOf(LocalWeather.NO_DAY), LocalWeather.describe(w, "sexta", today))
    }

    @Test fun everythingSaidHasAStoredClip() {
        val w = api.forecast(api.find("Santos")!!)
        for (d in listOf("", "amanha", "segunda", "sexta")) LocalWeather.describe(w, d, today).forEach { assertTrue(it, it in VoiceLibrary.CHUNKS) }
        assertFalse("Em Santos." in VoiceLibrary.CHUNKS)
        println("CLIPS " + VoiceLibrary.CHUNKS.size)
    }
}
