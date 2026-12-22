package net.jarvis.os.local

/**
 * O PC desligou e o celular ficou com pouca carga: decide se é hora de avisar.
 * O app não recebe um "vou desligar" confiável do Windows (o Iniciar encerra o Core antes), então
 * vale o efeito real: o Core sumiu E a energia acabou, os dois por [GRACE_MS]. Reiniciar só o Core não
 * avisa (o cabo segue carregando) nem trocar o cabo do PC pelo da tomada.
 */
class LowBatteryWatch {
    private var armed = false
    private var since = 0L

    /** Chamado periodicamente. Devolve true uma única vez por desligamento, se a carga estiver abaixo do limite. */
    fun tick(now: Long, online: Boolean, plugged: Boolean, percent: Int): Boolean {
        if (online) { armed = true; since = 0; return false }
        if (!armed) return false
        if (plugged || percent < 0) { since = 0; return false }
        if (since == 0L) since = now
        if (now - since < GRACE_MS) return false
        armed = false
        return percent < MIN_PERCENT
    }

    companion object {
        const val MIN_PERCENT = 30
        const val GRACE_MS = 20_000L
    }
}
