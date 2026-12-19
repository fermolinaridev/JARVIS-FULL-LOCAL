package net.jarvis.os.local

import org.json.JSONArray
import org.json.JSONObject

/**
 * Notas feitas no aparelho (sobretudo com o PC fora do ar). Cada uma tem um id
 * estável: quando o Core volta, `POST /api/v1/notes/sync` manda as pendentes e o
 * Core deduplica pelo id, então reenviar depois de uma queda não duplica nada.
 */
class LocalNotes(private val store: LocalStore) {
    fun add(text: String) { store.addNote(text) }

    fun all(): JSONArray = json(store.notes()) { put("synced", it.synced) }

    fun pending(limit: Int = 50): JSONArray = json(store.notes(onlyPending = true, limit = limit)) {}

    fun markSynced(ids: Collection<String>) = store.markSynced(ids)

    fun delete(id: String) = store.deleteNote(id)

    private fun json(list: List<Note>, extra: JSONObject.(Note) -> Unit) = JSONArray().apply {
        list.forEach { n -> put(JSONObject().put("id", n.id).put("text", n.text).put("ts", n.ts).apply { extra(n) }) }
    }
}
