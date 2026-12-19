package net.jarvis.os.local

import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.DayOfWeek
import java.time.LocalDate
import kotlin.math.roundToInt

/**
 * Clima direto do celular pelo Open-Meteo, para quando o PC está desligado. Mesmo serviço, mesmas
 * regras de cidade e mesmo formato de dados do Core (link/weather.py). Só saem daqui o nome da
 * cidade procurada e as coordenadas dela.
 */
class LocalWeather(private val fetch: (String) -> JSONObject = ::httpGet) {
    data class City(val lat: Double, val lon: Double, val name: String, val region: String)

    /** Melhor cidade para "Jundiaí", "Jundiaí SP" ou "Jundiaí, São Paulo"; null se não existir. */
    fun find(text: String): City? {
        var (city, region) = splitCity(text.trim().take(80))
        city = ALIASES[fold(city)] ?: city
        if (city.length < 2) return null
        val rows = fetch("$GEO?name=${enc(city)}&count=20&language=pt&format=json").optJSONArray("results") ?: return null
        val want = fold(region)
        return (0 until rows.length()).map { rows.getJSONObject(it) }
            .filter { it.has("latitude") && it.has("longitude") }
            .filter { r -> want.isEmpty() || listOf("admin1", "country", "country_code").any { fold(r.optString(it)) == want } }
            .maxByOrNull { r ->
                r.optInt("population") + (if (fold(r.optString("name")) == fold(city)) 300_000 else 0) +
                    (if (r.optString("country_code") == "BR") 200_000 else 0) +
                    (if (r.optString("feature_code").startsWith("PPL")) 100_000 else 0)
            }?.let {
                City(it.getDouble("latitude"), it.getDouble("longitude"), it.optString("name", city),
                    if (it.optString("country_code") == "BR") it.optString("admin1") else it.optString("country"))
            }
    }

    /** Previsão no formato do Core, com a origem marcada. Lança exceção sem internet. */
    fun forecast(c: City, nowMs: Long = System.currentTimeMillis()): JSONObject {
        val raw = fetch(
            "$API?latitude=${c.lat}&longitude=${c.lon}&timezone=auto&forecast_days=7" +
                "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m" +
                "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        )
        val cur = raw.getJSONObject("current")
        val daily = raw.optJSONObject("daily") ?: JSONObject()
        fun at(key: String, i: Int): Any = daily.optJSONArray(key)?.opt(i) ?: JSONObject.NULL
        val days = JSONArray()
        val dates = daily.optJSONArray("time") ?: JSONArray()
        for (i in 0 until dates.length()) days.put(
            JSONObject().put("date", dates.getString(i)).put("max_c", at("temperature_2m_max", i))
                .put("min_c", at("temperature_2m_min", i)).put("rain_percent", at("precipitation_probability_max", i))
                .put("description", WMO[(at("weather_code", i) as? Number)?.toInt()] ?: JSONObject.NULL),
        )
        fun now(key: String): Any = cur.opt(key) ?: JSONObject.NULL
        return JSONObject().put("ok", true).put("configured", true).put("provider", "open-meteo").put("source", "phone")
            .put("place", c.name).put("region", c.region).put("lat", c.lat).put("lon", c.lon)
            .put("temperature_c", now("temperature_2m")).put("feels_like_c", now("apparent_temperature"))
            .put("humidity_percent", now("relative_humidity_2m")).put("wind_kmh", now("wind_speed_10m"))
            .put("description", WMO[(now("weather_code") as? Number)?.toInt()] ?: JSONObject.NULL)
            .put("days", days).put("read_at", nowMs)
    }

    companion object {
        private const val API = "https://api.open-meteo.com/v1/forecast"
        private const val GEO = "https://geocoding-api.open-meteo.com/v1/search"

        private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

        private fun httpGet(url: String): JSONObject {
            val c = URL(url).openConnection() as HttpURLConnection
            try {
                c.connectTimeout = 6000
                c.readTimeout = 8000
                if (c.responseCode != 200) throw java.io.IOException("HTTP ${c.responseCode}")
                return JSONObject(c.inputStream.bufferedReader().use { it.readText() })
            } finally {
                c.disconnect()
            }
        }

        fun fold(s: String): String = LocalCommands.normalize(s)

        private val WMO: Map<Int, String> = mapOf(
            0 to "céu limpo", 1 to "predomínio de sol", 2 to "parcialmente nublado", 3 to "nublado", 45 to "neblina",
            48 to "neblina com geada", 51 to "garoa fraca", 53 to "garoa", 55 to "garoa forte", 56 to "garoa congelante",
            57 to "garoa congelante forte", 61 to "chuva fraca", 63 to "chuva", 65 to "chuva forte", 66 to "chuva congelante",
            67 to "chuva congelante forte", 71 to "neve fraca", 73 to "neve", 75 to "neve forte", 77 to "grãos de neve",
            80 to "pancadas fracas", 81 to "pancadas de chuva", 82 to "pancadas fortes", 85 to "pancadas de neve",
            86 to "pancadas de neve fortes", 95 to "trovoadas", 96 to "trovoadas com granizo", 99 to "trovoadas com granizo forte",
        )
        private val UFS = mapOf(
            "ac" to "Acre", "al" to "Alagoas", "ap" to "Amapá", "am" to "Amazonas", "ba" to "Bahia", "ce" to "Ceará",
            "df" to "Distrito Federal", "es" to "Espírito Santo", "go" to "Goiás", "ma" to "Maranhão", "mt" to "Mato Grosso",
            "ms" to "Mato Grosso do Sul", "mg" to "Minas Gerais", "pa" to "Pará", "pb" to "Paraíba", "pr" to "Paraná",
            "pe" to "Pernambuco", "pi" to "Piauí", "rj" to "Rio de Janeiro", "rn" to "Rio Grande do Norte",
            "rs" to "Rio Grande do Sul", "ro" to "Rondônia", "rr" to "Roraima", "sc" to "Santa Catarina", "sp" to "São Paulo",
            "se" to "Sergipe", "to" to "Tocantins",
        )
        private val ALIASES = mapOf(
            "nova york" to "New York", "nova iorque" to "New York", "rio" to "Rio de Janeiro", "sampa" to "São Paulo",
            "bh" to "Belo Horizonte", "floripa" to "Florianópolis", "poa" to "Porto Alegre", "campina" to "Campinas",
        )

        fun splitCity(text: String): Pair<String, String> {
            val parts = text.split(Regex("\\s*[,/]\\s*|\\s+-\\s+")).map { it.trim() }.filter { it.isNotEmpty() }
            if (parts.isEmpty()) return "" to ""
            var city = parts[0]
            var region = parts.drop(1).joinToString(", ")
            val words = city.split(" ")
            if (region.isEmpty() && words.size > 1 && fold(words.last()) in UFS) {
                city = words.dropLast(1).joinToString(" "); region = words.last()
            }
            return city to (UFS[fold(region)] ?: region)
        }

        // -- pedido falado ou digitado (só usado com o PC fora; com ele online, o Core responde)

        private val TOPIC = Regex("\\b(previsao do tempo|previsao|clima|temperatura|chover|chovendo|chuva|quantos graus|faz(endo|er)? (muito )?(frio|calor|sol))\\b")
        private val TIME_TOPIC = Regex("^(como|qual)\\b.*\\btempo\\b|^(o )?tempo (em|no|na|hoje|amanha|agora)\\b")
        private val NOT_WEATHER = Regex("\\b(cpu|gpu|processador|placa|computador|pc|notebook|celular|aparelho|disco|timer|alarme|quanto tempo|tempo (falta|real|de)|muito tempo)\\b")
        private val ASK = Regex("^(qual|quais|como|que|quanto|quantos|vai|ta|esta|sera|me (diz|diga|fala|fale)|diz|diga|fala|fale|mostra|ver|clima|previsao|temperatura|tempo|e o|e a|o clima|a previsao|a temperatura|em|no|na|amanha|hoje|preciso)\\b")
        private val SET = Regex("^(mud\\w+|troc\\w+|alter\\w+|defin\\w+|coloc\\w+|configur\\w+|bot\\w+|poe|ponha|deix\\w+)\\b.*?\\b(clima|previsao)\\b.*?\\b(para|pra|pro|em)\\s+(a cidade de )?(.+)$")
        private val DAY = Regex("\\b(depois de amanha|amanha|hoje|agora|(n?es[st]e |no |do )?fim de semana|(na |no |da |do |n?ess[ea] |nest[ea] )?(proxim[oa] )?(segunda|terca|quarta|quinta|sexta|sabado|domingo)([- ]feira)?)\\b")
        private val PLACE = Regex("\\b(em|no|na|de|do|da|para|pra)\\s+(a cidade de )?(.+)$")
        private val FILL = Regex("\\b(por favor|senhor|la fora|neste momento|aqui|de manha|de tarde|de noite|a noite|a tarde)\\b")
        private val HOME = setOf("", "mim", "casa", "minha cidade", "minha casa", "minha regiao", "rua", "tempo")

        /** [LocalCommand.Weather] se o texto já normalizado for sobre o clima. */
        fun parse(t: String): LocalCommand.Weather? {
            SET.find(t)?.let { m ->
                val city = m.groupValues[5].replace(DAY, " ").replace(FILL, " ").trim()
                if (city !in HOME) return LocalCommand.Weather(city, "", set = true)
            }
            if (NOT_WEATHER.containsMatchIn(t) || !ASK.containsMatchIn(t)) return null
            val topic = TOPIC.find(t) ?: TIME_TOPIC.find(t)?.let { Regex("\\btempo\\b").find(t) } ?: return null
            val day = DAY.find(t)?.value.orEmpty()
            val tail = t.substring(topic.range.last + 1).replace(DAY, " ").replace(FILL, " ").replace(Regex("\\s+"), " ").trim()
            val city = PLACE.find(tail)?.groupValues?.get(3)?.trim().orEmpty()
            return LocalCommand.Weather(if (city in HOME) "" else city, day)
        }

        // -- resposta em frases fixas: o aparelho guarda todas na voz do JARVIS (VoiceLibrary)

        private val WEEK = mapOf(
            DayOfWeek.MONDAY to "segunda-feira", DayOfWeek.TUESDAY to "terça-feira", DayOfWeek.WEDNESDAY to "quarta-feira",
            DayOfWeek.THURSDAY to "quinta-feira", DayOfWeek.FRIDAY to "sexta-feira", DayOfWeek.SATURDAY to "sábado",
            DayOfWeek.SUNDAY to "domingo",
        )
        const val NO_INTERNET = "Não consegui consultar o clima agora, senhor."
        const val NO_CITY = "Não encontrei essa cidade, senhor."
        const val NO_DAY = "Só tenho a previsão para os próximos sete dias, senhor."
        const val CITY_SET = "Cidade do clima atualizada, senhor."

        private fun degrees(v: Int) = if (v == 1 || v == -1) "$v grau" else "$v graus"
        private fun now(v: Int) = "Agora faz ${degrees(v)}."
        private fun min(v: Int) = "Mínima de ${degrees(v)}."
        private fun max(v: Int) = "Máxima de ${degrees(v)}."
        private fun sky(d: String) = d.replaceFirstChar { it.uppercase() } + "."
        private fun day(d: String) = "Previsão para $d."
        private fun rain(p: Int): String = when (val r = (p / 10.0).roundToInt() * 10) {
            0 -> "Quase nenhuma chance de chuva."
            else -> "Cerca de $r por cento de chance de chuva."
        }

        /** Tudo o que pode ser dito sobre o clima do Brasil: é isto que o Core grava uma vez. */
        val PHRASES: List<String> = listOf(NO_INTERNET, NO_CITY, NO_DAY, CITY_SET) +
            (0..42).map(::now) + (0..30).map(::min) + (8..42).map(::max) +
            WMO.filterKeys { it !in setOf(48, 56, 57, 66, 67, 71, 73, 75, 77, 85, 86) }.values.map(::sky) +
            (0..100 step 10).map(::rain) + (listOf("amanhã", "depois de amanhã") + WEEK.values).map(::day)

        /** Posição do dia pedido em [days]; null se estiver fora da previsão. */
        fun dayIndex(days: JSONArray, day: String, today: LocalDate): Int? {
            val d = fold(day)
            val want = when {
                d.isEmpty() || d == "hoje" || d == "agora" -> today
                "depois de amanha" in d -> today.plusDays(2)
                "amanha" in d -> today.plusDays(1)
                else -> {
                    val w = WEEK.entries.firstOrNull { (_, n) -> fold(n).substringBefore('-') in d }?.key
                        ?: if ("fim de semana" in d) DayOfWeek.SATURDAY else return null
                    generateSequence(today) { it.plusDays(1) }.first { it.dayOfWeek == w }
                }
            }
            return (0 until days.length()).firstOrNull { days.getJSONObject(it).optString("date") == want.toString() }
        }

        /** Resposta falada, uma frase por item. */
        fun describe(w: JSONObject, day: String = "", today: LocalDate = LocalDate.now()): List<String> {
            val days = w.optJSONArray("days") ?: JSONArray()
            val i = dayIndex(days, day, today) ?: return listOf(NO_DAY)
            val d = days.getJSONObject(i)
            val date = LocalDate.parse(d.getString("date"))
            val out = mutableListOf<String>()
            fun num(o: JSONObject, k: String) = (o.opt(k) as? Number)?.toDouble()?.roundToInt()
            if (date == today) {
                num(w, "temperature_c")?.let { out += now(it) }
                w.optString("description").takeIf { !w.isNull("description") && it.isNotEmpty() }?.let { out += sky(it) }
            } else {
                out += day(when (date) {
                    today.plusDays(1) -> "amanhã"
                    today.plusDays(2) -> "depois de amanhã"
                    else -> WEEK.getValue(date.dayOfWeek)
                })
                d.optString("description").takeIf { !d.isNull("description") && it.isNotEmpty() }?.let { out += sky(it) }
            }
            num(d, "min_c")?.let { out += min(it) }
            num(d, "max_c")?.let { out += max(it) }
            num(d, "rain_percent")?.let { out += rain(it) }
            return out
        }
    }
}
