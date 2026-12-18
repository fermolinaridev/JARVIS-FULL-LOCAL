package net.jarvis.os.local

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Notas feitas com o Core fora do ar. Ficam no aparelho, marcadas como não
 * sincronizadas; a sincronização autenticada com o Core é a fase 7 (`/sync`).
 */
class LocalNotes(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("jarvis_local", Context.MODE_PRIVATE)

    @Synchronized fun add(text: String) {
        val arr = all()
        arr.put(JSONObject().put("text", text).put("ts", System.currentTimeMillis()).put("synced", false))
        while (arr.length() > 200) arr.remove(0)
        prefs.edit().putString("notes", arr.toString()).apply()
    }

    @Synchronized fun all(): JSONArray =
        runCatching { JSONArray(prefs.getString("notes", "[]")) }.getOrElse { JSONArray() }

    @Synchronized fun delete(index: Int) {
        val arr = all()
        if (index in 0 until arr.length()) {
            arr.remove(index)
            prefs.edit().putString("notes", arr.toString()).apply()
        }
    }
}
