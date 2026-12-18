package net.jarvis.os

import android.content.Context
import org.vosk.Model
import java.io.File

/**
 * Modelo Vosk PT-BR empacotado no APK (assets/vosk-pt). A biblioteca nativa só lê
 * arquivos, então ele é copiado uma vez para a área privada do app. Uma instância
 * serve à palavra de ativação e ao reconhecimento offline.
 */
object VoskModel {
    private const val ASSET = "vosk-pt"
    private const val VERSION = "small-pt-0.3"
    private var model: Model? = null

    /** O APK pode ter sido compilado sem o modelo (ele não fica no Git). */
    fun packaged(context: Context): Boolean =
        runCatching { context.assets.list(ASSET)?.contains("final.mdl") == true }.getOrDefault(false)

    /** Lento na primeira vez: nunca chamar na thread principal. */
    @Synchronized fun get(context: Context): Model {
        model?.let { return it }
        val dir = File(context.filesDir, ASSET)
        val done = File(dir, ".ok")
        if (!done.isFile || done.readText() != VERSION) {
            dir.deleteRecursively()
            copy(context, ASSET, dir)
            done.writeText(VERSION)
        }
        return Model(dir.absolutePath).also { model = it }
    }

    private var seed = 0x2545F491

    /**
     * Ruído de ±3 (inaudível, -80 dB): com silêncio digital perfeito a estimativa de
     * i-vector do Kaldi aborta o processo (visto no A20). O Android entrega zeros quando
     * outro app está usando o microfone.
     */
    fun dither(pcm: ShortArray, n: Int) {
        var s = seed
        for (i in 0 until n) {
            s = s xor (s shl 13); s = s xor (s ushr 17); s = s xor (s shl 5)
            pcm[i] = (pcm[i] + ((s ushr 8) % 7 - 3)).coerceIn(-32768, 32767).toShort()
        }
        seed = s
    }

    private fun copy(context: Context, asset: String, to: File) {
        val children = context.assets.list(asset).orEmpty()
        if (children.isEmpty()) {
            context.assets.open(asset).use { i -> to.outputStream().use { i.copyTo(it) } }
            return
        }
        to.mkdirs()
        for (c in children) copy(context, "$asset/$c", File(to, c))
    }
}
