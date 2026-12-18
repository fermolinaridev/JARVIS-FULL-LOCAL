package net.jarvis.os.local

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.security.SecureRandom

/**
 * Notas feitas no aparelho (sobretudo com o PC fora do ar). Cada uma tem um id
 * estável: quando o Core volta, `POST /api/v1/notes/sync` manda as pendentes e o
 * Core deduplica pelo id, então reenviar depois de uma queda não duplica nada.
 */
class LocalNotes(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("jarvis_local", Context.MODE_PRIVATE)
    private val rnd = SecureRandom()

    private fun newId(): String =
        "n-" + (1..16).map { "0123456789abcdef"[rnd.nextInt(16)] }.joinToString("")

    private fun save(arr: JSONArray) = prefs.edit().putString("notes", arr.toString()).apply()

    @Synchronized fun add(text: String) {
        val arr = all()
        arr.put(JSONObject().put("id", newId()).put("text", text).put("ts", System.currentTimeMillis()).put("synced", false))
        while (arr.length() > 200) arr.remove(0)
        save(arr)
    }

    /** Todas as notas; as antigas, sem id, ganham um aqui (migração). */
    @Synchronized fun all(): JSONArray {
        val arr = runCatching { JSONArray(prefs.getString("notes", "[]")) }.getOrElse { JSONArray() }
        var changed = false
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            if (o.optString("id").isEmpty()) { o.put("id", newId()); changed = true }
        }
        if (changed) save(arr)
        return arr
    }

    @Synchronized fun pending(limit: Int = 50): JSONArray {
        val out = JSONArray()
        val arr = all()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            if (!o.optBoolean("synced") && out.length() < limit) {
                out.put(JSONObject().put("id", o.getString("id")).put("text", o.optString("text")).put("ts", o.optLong("ts")))
            }
        }
        return out
    }

    @Synchronized fun markSynced(ids: Collection<String>) {
        if (ids.isEmpty()) return
        val arr = all()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            if (o.optString("id") in ids) o.put("synced", true)
        }
        save(arr)
    }

    @Synchronized fun delete(index: Int) {
        val arr = all()
        if (index in 0 until arr.length()) {
            arr.remove(index)
            save(arr)
        }
    }
}
