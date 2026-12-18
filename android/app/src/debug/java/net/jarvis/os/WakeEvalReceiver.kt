package net.jarvis.os

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import org.vosk.Recognizer
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * adb: lê files/wake_eval/<n>.wav (16 kHz mono); grammar.txt tem uma gramática JSON por
 * linha (linha "-" = vocabulário livre). Quatro em paralelo.
 * Saída em result.txt: gramática, arquivo, áudio ms, decodificação ms, textos.
 */
class WakeEvalReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val app = context.applicationContext
        if (intent.hasExtra("kill_voice")) { // simula a queda da biblioteca nativa
            val am = app.getSystemService(Context.ACTIVITY_SERVICE) as android.app.ActivityManager
            am.runningAppProcesses.filter { it.processName.endsWith(":voice") }.forEach { android.os.Process.killProcess(it.pid) }
            return
        }
        intent.getStringExtra("play")?.let { name -> // toca no alto-falante para o microfone real ouvir
            android.media.MediaPlayer().apply {
                setDataSource(File(app.filesDir, "wake_eval/" + File(name).name).absolutePath)
                setOnCompletionListener { it.release() }
                prepare(); start()
            }
            return
        }
        Thread {
            val dir = File(app.filesDir, "wake_eval")
            val out = File(dir, "result.tmp").printWriter()
            try {
                val model = VoskModel.get(app)
                val grammars = File(dir, "grammar.txt").readLines().filter { it.isNotBlank() }
                val files = dir.listFiles { x -> x.extension == "wav" }!!.sorted()
                val pool = Executors.newFixedThreadPool(4)
                for (f in files) grammars.forEachIndexed { g, grammar -> pool.execute { run(model, g, grammar, f, out) } }
                pool.shutdown()
                pool.awaitTermination(10, TimeUnit.MINUTES)
            } catch (e: Throwable) {
                Log.e("WakeEval", "falhou", e)
            }
            out.close()
            File(dir, "result.tmp").renameTo(File(dir, "result.txt"))
        }.start()
    }

    /** Mesmo caminho do app: portão de som + WakeDetector. */
    private fun wake(model: org.vosk.Model, g: Int, f: File, out: java.io.PrintWriter) {
        val raw = f.readBytes().let { it.copyOfRange(44, it.size) } + ByteArray(32000)
        val pcm = ShortArray(raw.size / 2)
        java.nio.ByteBuffer.wrap(raw).order(java.nio.ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(pcm)
        val gate = SoundGate()
        var at = -1
        val t = System.nanoTime()
        WakeDetector(model).use { d ->
            var i = 0
            val recent = ArrayDeque<ShortArray>()
            var was = false
            while (i + 1600 <= pcm.size) {
                val b = pcm.copyOfRange(i, i + 1600)
                val open = gate.update(b, 1600)
                if (open) {
                    if (!was) while (recent.isNotEmpty()) d.feed(recent.removeFirst(), 1600)
                    if (d.feed(b, 1600)) { at = i / 16; break }
                } else { if (was && d.finish()) { at = i / 16; break }; recent.addLast(b); if (recent.size > 5) recent.removeFirst() }
                was = open
                i += 1600
            }
        }
        synchronized(out) { out.println("$g\t${f.name}\t${pcm.size / 16}\t${(System.nanoTime() - t) / 1_000_000}\tF:${if (at >= 0) "SIM" else "nao"}"); out.flush() }
    }

    private fun run(model: org.vosk.Model, g: Int, grammar: String, f: File, out: java.io.PrintWriter) {
        if (grammar == "wake") { wake(model, g, f, out); return }
        val rec = if (grammar == "-") Recognizer(model, 16000f) else Recognizer(model, 16000f, grammar)
        val raw = f.readBytes().let { it.copyOfRange(44, it.size) } + ByteArray(32000)
        val pcm = ShortArray(raw.size / 2)
        java.nio.ByteBuffer.wrap(raw).order(java.nio.ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(pcm)
        val seen = LinkedHashSet<String>()
        val t = System.nanoTime()
        var i = 0
        while (i < pcm.size) {
            val n = minOf(1600, pcm.size - i)
            val chunk = pcm.copyOfRange(i, i + n).also { VoskModel.dither(it, n) }
            val json = if (rec.acceptWaveForm(chunk, n)) rec.result else rec.partialResult
            Regex("\"(text|partial)\" : \"(.+?)\"").find(json)?.let { seen += (if (it.groupValues[1] == "text") "F:" else "p:") + it.groupValues[2] }
            i += n
        }
        Regex("\"text\" : \"(.+?)\"").find(rec.finalResult)?.let { seen += "F:" + it.groupValues[1] }
        val ms = (System.nanoTime() - t) / 1_000_000
        synchronized(out) { out.println("$g\t${f.name}\t${pcm.size / 16}\t$ms\t${seen.joinToString("|")}"); out.flush() }
        rec.close()
    }
}
