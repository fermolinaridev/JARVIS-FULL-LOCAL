@file:Suppress("DEPRECATION")

package net.jarvis.os.local

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.test.AndroidTestCase
import java.io.File

/** Roda num aparelho de verdade (docs/RELEASE.md). Usa banco e preferências próprios, nunca os do app. */
class LocalStoreTest : AndroidTestCase() {
    private val db = "teste.db"
    private val old = "teste_antigo"
    private val prefs get() = context.getSharedPreferences(old, Context.MODE_PRIVATE)
    private fun open() = LocalStore.open(context, db, old)
    private fun file(s: String = "") = File(context.getDatabasePath(db).path + s)

    override fun setUp() = clean()
    override fun tearDown() = clean()
    private fun clean() { context.deleteDatabase(db); file(".corrompido").delete(); prefs.edit().clear().commit() }

    fun testMigraUmaVezSo() {
        prefs.edit().putString("notes", """[{"id":"n-1","text":"pão","ts":1,"synced":true},{"text":"leite","ts":2}]""")
            .putString("clock", """[{"id":"a","kind":"alarm","at":99,"label":"x","seconds":0}]""").putString("layout", "fica").commit()
        open().use { s ->
            assertEquals(listOf("pão", "leite"), s.notes().map { it.text })
            assertEquals(listOf("leite"), s.notes(onlyPending = true).map { it.text })
            assertEquals(listOf(ClockEntry("a", "alarm", 99, "x", 0)), s.clock())
            s.deleteNote("n-1"); s.removeClock(listOf("a"))
        }
        assertFalse(prefs.contains("notes")); assertEquals("fica", prefs.getString("layout", ""))
        open().use { s -> assertEquals(listOf("leite"), s.notes().map { it.text }); assertTrue(s.clock().isEmpty()) }
    }

    fun testOriginalIlegivelFicaGuardado() {
        prefs.edit().putString("notes", "[{quebrado").commit()
        open().use { assertTrue(it.notes().isEmpty()) }
        assertEquals("[{quebrado", prefs.getString("notes_ilegivel", ""))
    }

    fun testPendenteNuncaSaiPeloLimite() = open().use { s ->
        val first = s.addNote("antiga pendente")
        val sent = (1..50).map { s.addNote("enviada $it").id }
        s.markSynced(sent)
        repeat(LocalStore.KEEP_NOTES) { s.addNote("nova $it") }
        val ids = s.notes().map { it.id }
        assertTrue(first.id in ids)
        assertTrue(sent.none { it in ids })
        assertEquals(50, s.notes(onlyPending = true, limit = 50).size)
        assertEquals(first.id, s.notes(onlyPending = true, limit = 50).first().id)
    }

    fun testTextoComAspasESql() = open().use { s ->
        val t = "d'água \"x\"; DROP TABLE notes;-- 🎵"
        s.addNote(t); assertEquals(t, s.notes().single().text)
    }

    fun testFalhaNaTransacaoDesfazTudo() = open().use { s ->
        s.addNote("fica")
        s.writableDatabase.execSQL("CREATE TRIGGER falha AFTER INSERT ON notes BEGIN SELECT RAISE(ABORT, 'simulada'); END")
        assertTrue(runCatching { s.addNote("não entra") }.isFailure)
        assertEquals(listOf("fica"), s.notes().map { it.text })
    }

    fun testCorrompidoGuardaCopiaESegueFuncionando() {
        open().use { s -> repeat(200) { i -> s.addNote("nota $i") } }
        file().writeBytes(ByteArray(8192) { 7 })
        open().use { s -> s.addNote("depois"); assertEquals(listOf("depois"), s.notes().map { it.text }) }
        assertTrue(file(".corrompido").length() > 0)
    }

    fun testGravacaoDuravel() = open().use { s ->
        s.addNote("x")
        s.writableDatabase.rawQuery("PRAGMA journal_mode", null).use { it.moveToFirst(); assertFalse("wal" == it.getString(0)) }
        s.writableDatabase.rawQuery("PRAGMA synchronous", null).use { it.moveToFirst(); assertTrue(it.getInt(0) >= 2) }
        SQLiteDatabase.openDatabase(file().path, null, SQLiteDatabase.OPEN_READONLY).use { d ->
            d.rawQuery("SELECT COUNT(*) FROM notes", null).use { it.moveToFirst(); assertEquals(1, it.getInt(0)) }
        }
    }
}
