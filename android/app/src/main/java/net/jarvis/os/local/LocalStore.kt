package net.jarvis.os.local

import android.content.ContentValues
import android.content.Context
import android.database.DefaultDatabaseErrorHandler
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.SecureRandom

data class Note(val id: String, val text: String, val ts: Long, val synced: Boolean)
data class ClockEntry(val id: String, val kind: String, val at: Long, val label: String, val seconds: Int)

/** Formato antigo: listas JSON em SharedPreferences. null = ilegível (não apagar o original). */
object LegacyData {
    fun notes(raw: String, newId: () -> String): List<Note>? = rows(raw)?.map { o ->
        Note(o.optString("id").ifEmpty(newId), o.optString("text"), o.optLong("ts"), o.optBoolean("synced"))
    }

    fun clock(raw: String): List<ClockEntry>? = rows(raw)?.filter { it.optString("id").isNotEmpty() && it.optLong("at") > 0 }?.map { o ->
        ClockEntry(o.optString("id"), o.optString("kind"), o.optLong("at"), o.optString("label"), o.optInt("seconds"))
    }

    private fun rows(raw: String): List<JSONObject>? {
        val arr = runCatching { JSONArray(raw) }.getOrNull() ?: return null
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }
    }
}

/**
 * Notas, timers e alarmes do aparelho em SQLite (o do próprio Android, sem biblioteca extra).
 * Cada mudança é uma transação. Clima, layout e dados do PC continuam em SharedPreferences:
 * são cópias que o Core manda de novo.
 */
class LocalStore private constructor(private val app: Context, private val name: String, private val legacyName: String) :
    SQLiteOpenHelper(app, name, null, VERSION, KeepCorruptCopy()) {

    init { setWriteAheadLoggingEnabled(false) } // diário comum: o commit só volta depois de gravado no disco

    private val legacy get() = app.getSharedPreferences(legacyName, Context.MODE_PRIVATE)
    private var unreadable = emptySet<String>()

    /** Roda dentro da transação que cria o banco: ou cria e importa tudo, ou nada. */
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE notes (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, text TEXT NOT NULL, ts INTEGER NOT NULL, synced INTEGER NOT NULL DEFAULT 0)")
        db.execSQL("CREATE TABLE clock (id TEXT PRIMARY KEY, kind TEXT NOT NULL, at INTEGER NOT NULL, label TEXT NOT NULL, seconds INTEGER NOT NULL)")
        val bad = HashSet<String>()
        legacy.getString("notes", null)?.let { raw ->
            LegacyData.notes(raw, ::newNoteId)?.forEach { insert(db, it) } ?: bad.add("notes")
        }
        legacy.getString("clock", null)?.let { raw ->
            LegacyData.clock(raw)?.forEach { insert(db, it) } ?: bad.add("clock")
        }
        unreadable = bad
    }

    /** Só depois do commit da importação o original sai; o ilegível fica guardado com outro nome. */
    override fun onOpen(db: SQLiteDatabase) {
        val p = legacy
        val keys = listOf("notes", "clock").filter { p.contains(it) }
        if (keys.isEmpty()) return
        val ed = p.edit()
        for (k in keys) {
            if (k in unreadable) ed.putString("${k}_ilegivel", p.getString(k, ""))
            ed.remove(k)
        }
        ed.commit()
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit // só existe a versão 1

    // -- notas

    @Synchronized fun addNote(text: String, now: Long = System.currentTimeMillis()): Note {
        val n = Note(newNoteId(), text, now, false)
        tx { db ->
            insert(db, n)
            // Limite só para as que já estão no PC; uma nota pendente nunca é descartada.
            db.execSQL("DELETE FROM notes WHERE synced = 1 AND seq <= (SELECT MAX(seq) FROM notes) - $KEEP_NOTES")
        }
        return n
    }

    @Synchronized fun notes(onlyPending: Boolean = false, limit: Int = -1): List<Note> =
        readableDatabase.rawQuery(
            "SELECT id, text, ts, synced FROM notes ${if (onlyPending) "WHERE synced = 0" else ""} ORDER BY seq LIMIT $limit", null,
        ).use { c ->
            ArrayList<Note>(c.count).apply { while (c.moveToNext()) add(Note(c.getString(0), c.getString(1), c.getLong(2), c.getInt(3) == 1)) }
        }

    @Synchronized fun markSynced(ids: Collection<String>) {
        if (ids.isNotEmpty()) tx { db -> ids.forEach { db.execSQL("UPDATE notes SET synced = 1 WHERE id = ?", arrayOf(it)) } }
    }

    @Synchronized fun deleteNote(id: String): Boolean = writableDatabase.delete("notes", "id = ?", arrayOf(id)) > 0

    // -- timers e alarmes

    @Synchronized fun clock(): List<ClockEntry> =
        readableDatabase.rawQuery("SELECT id, kind, at, label, seconds FROM clock ORDER BY at", null).use { c ->
            ArrayList<ClockEntry>(c.count).apply {
                while (c.moveToNext()) add(ClockEntry(c.getString(0), c.getString(1), c.getLong(2), c.getString(3), c.getInt(4)))
            }
        }

    @Synchronized fun putClock(e: ClockEntry) = tx { insert(it, e) }

    @Synchronized fun removeClock(ids: Collection<String>) {
        if (ids.isNotEmpty()) tx { db -> ids.forEach { db.delete("clock", "id = ?", arrayOf(it)) } }
    }

    private inline fun tx(block: (SQLiteDatabase) -> Unit) {
        val db = writableDatabase
        db.beginTransaction()
        try { block(db); db.setTransactionSuccessful() } finally { db.endTransaction() }
    }

    private fun insert(db: SQLiteDatabase, n: Note) {
        db.insertWithOnConflict("notes", null, ContentValues().apply {
            put("id", n.id); put("text", n.text); put("ts", n.ts); put("synced", if (n.synced) 1 else 0)
        }, SQLiteDatabase.CONFLICT_IGNORE).also { if (it < 0) Log.w(TAG, "nota repetida ignorada") }
    }

    private fun insert(db: SQLiteDatabase, e: ClockEntry) {
        if (db.insertWithOnConflict("clock", null, ContentValues().apply {
                put("id", e.id); put("kind", e.kind); put("at", e.at); put("label", e.label); put("seconds", e.seconds)
            }, SQLiteDatabase.CONFLICT_REPLACE) < 0) error("timer não gravado")
    }

    /** O padrão do Android apaga o banco corrompido; aqui uma cópia fica para recuperação. */
    private class KeepCorruptCopy : android.database.DatabaseErrorHandler {
        override fun onCorruption(db: SQLiteDatabase) {
            runCatching { File(db.path).let { it.copyTo(File(it.path + ".corrompido"), overwrite = true) } }
            Log.e(TAG, "banco local corrompido; cópia guardada")
            DefaultDatabaseErrorHandler().onCorruption(db)
        }
    }

    companion object {
        private const val TAG = "JarvisStore"
        private const val VERSION = 1
        const val KEEP_NOTES = 200
        private val rnd = SecureRandom()
        private fun newNoteId() = "n-" + (1..16).map { "0123456789abcdef"[rnd.nextInt(16)] }.joinToString("")

        @Volatile private var instance: LocalStore? = null

        /** Uma conexão só por processo. */
        fun get(context: Context): LocalStore = instance ?: synchronized(this) {
            instance ?: LocalStore(context.applicationContext, "jarvis.db", "jarvis_local").also { instance = it }
        }

        /** Para os testes no aparelho: banco e dados antigos com outros nomes. */
        fun open(context: Context, name: String, legacyName: String) = LocalStore(context, name, legacyName)
    }
}
