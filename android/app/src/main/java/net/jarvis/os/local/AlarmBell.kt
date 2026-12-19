package net.jarvis.os.local

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import net.jarvis.os.MainActivity
import net.jarvis.os.R
import net.jarvis.os.RingActivity
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Caminho único do toque, com o app aberto ou fechado: o AlarmManager do Android guarda só o
 * próximo horário, acorda o [AlarmReceiver], que sobe o [RingService]. A lista fica no [LocalStore].
 */
object AlarmBell {
    private const val TAG = "JarvisAlarm"

    /** Ouvinte do HUD, quando existe: lista do que tocou agora (vazia = parou). */
    @Volatile var listener: ((List<ClockEntry>) -> Unit)? = null
    /** HUD na tela: ele mostra o aviso, a notificação fica discreta. */
    @Volatile var hudVisible = false
    /** O que está tocando agora (para o HUD que abrir no meio do toque). */
    @Volatile var ringing: List<ClockEntry> = emptyList()
        internal set
    /** Já tocados neste processo: se o disco não deixar apagar, não tocam em laço. */
    private val rung = HashSet<String>()

    /** Programa o próximo horário. Vencido também conta: o Android dispara na hora. */
    @Synchronized fun schedule(context: Context) {
        val app = context.applicationContext
        val am = app.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val pi = PendingIntent.getBroadcast(app, 1, Intent(app, AlarmReceiver::class.java), FLAGS)
        val next = LocalStore.get(app).clock().firstOrNull { it.id !in rung }
        if (next == null) { am.cancel(pi); return }
        if (Build.VERSION.SDK_INT >= 31 && !am.canScheduleExactAlarms()) {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next.at, pi) // pode atrasar alguns minutos
            return
        }
        val show = PendingIntent.getActivity(app, 2, Intent(app, MainActivity::class.java), FLAGS)
        am.setAlarmClock(AlarmManager.AlarmClockInfo(next.at, show), pi)
    }

    @Synchronized internal fun takeDue(app: Context): List<ClockEntry> {
        val now = System.currentTimeMillis()
        return LocalStore.get(app).clock().filter { it.at <= now && it.id !in rung }.also { due -> rung += due.map { it.id } }
    }

    fun stop(context: Context) { context.stopService(Intent(context, RingService::class.java)) }

    internal fun notifyListener(list: List<ClockEntry>) { runCatching { listener?.invoke(list) }.onFailure { Log.e(TAG, "ouvinte", it) } }

    fun title(list: List<ClockEntry>) = when {
        list.any { it.kind == "alarm" && it.label.isEmpty() } -> "ALARME"
        list.any { it.kind == "alarm" } -> "LEMBRETE"
        else -> "TIMER"
    }

    fun detail(list: List<ClockEntry>): String = list.joinToString(" · ") {
        it.label.ifEmpty { if (it.kind == "alarm") SimpleDateFormat("HH:mm", Locale("pt", "BR")).format(Date(it.at)) else "tempo esgotado" }
    }

    internal const val FLAGS = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
}

class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val i = Intent(context, RingService::class.java)
        runCatching { if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i) else context.startService(i) }
            .onFailure { Log.e("JarvisAlarm", "toque não iniciado", it) }
    }
}

/** Toca, mostra a notificação com PARAR e, com a tela apagada ou bloqueada, abre a [RingActivity]. */
class RingService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private var ringtone: Ringtone? = null
    private var wake: PowerManager.WakeLock? = null
    private val timeout = Runnable { stopSelf() }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) { stopSelf(); return START_NOT_STICKY }
        val due = runCatching { AlarmBell.takeDue(this) }.onFailure { Log.e(TAG, "banco", it) }.getOrDefault(emptyList())
        val all = AlarmBell.ringing + due
        show(all) // o Android exige a notificação logo, mesmo sem nada a tocar
        if (due.isNotEmpty()) {
            AlarmBell.ringing = all
            val ms = if (all.any { it.kind == "alarm" }) ALARM_MS else TIMER_MS
            if (wake == null) wake = (getSystemService(Context.POWER_SERVICE) as PowerManager)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jarvis:alarme").apply { setReferenceCounted(false) }
            wake?.acquire(ms + 5_000)
            play()
            main.removeCallbacks(timeout)
            main.postDelayed(timeout, ms) // não toca para sempre
            // Só sai do disco depois de tocar: se o app cair antes, toca de novo ao abrir.
            runCatching { LocalStore.get(this).removeClock(due.map { it.id }) }.onFailure { Log.e(TAG, "não apagado", it) }
            AlarmBell.notifyListener(due)
        }
        runCatching { AlarmBell.schedule(this) }.onFailure { Log.e(TAG, "próximo não agendado", it) }
        if (all.isEmpty()) stopSelf()
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        main.removeCallbacks(timeout)
        ringtone?.let { runCatching { it.stop() } }
        ringtone = null
        wake?.let { if (it.isHeld) it.release() }
        if (AlarmBell.ringing.isNotEmpty()) {
            AlarmBell.ringing = emptyList()
            AlarmBell.notifyListener(emptyList())
            sendBroadcast(Intent(ACTION_STOPPED).setPackage(packageName))
        }
        super.onDestroy()
    }

    private fun play() {
        if (ringtone?.isPlaying == true) return
        val uri = RingtoneManager.getActualDefaultRingtoneUri(this, RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
        ringtone = runCatching { RingtoneManager.getRingtone(this, uri) }.getOrNull()?.apply {
            audioAttributes = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build()
            if (Build.VERSION.SDK_INT >= 28) isLooping = true
            runCatching { play() }
        }
    }

    private fun show(list: List<ClockEntry>) {
        val quiet = AlarmBell.hudVisible || list.isEmpty()
        val channel = if (quiet) "jarvis_alarme_discreto" else "jarvis_alarme"
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val b = if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(
                NotificationChannel(
                    channel, if (quiet) "Alarme com o JARVIS aberto" else "Alarmes e timers",
                    if (quiet) NotificationManager.IMPORTANCE_LOW else NotificationManager.IMPORTANCE_HIGH,
                ).apply { setSound(null, null); lockscreenVisibility = Notification.VISIBILITY_PUBLIC },
            )
            Notification.Builder(this, channel)
        } else @Suppress("DEPRECATION") Notification.Builder(this).setPriority(if (quiet) Notification.PRIORITY_LOW else Notification.PRIORITY_MAX)
        val open = PendingIntent.getActivity(this, 3, Intent(this, RingActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), AlarmBell.FLAGS)
        val stop = PendingIntent.getService(this, 4, Intent(this, RingService::class.java).setAction(ACTION_STOP), AlarmBell.FLAGS)
        b.setSmallIcon(R.drawable.ic_alarm)
            .setContentTitle("JARVIS · ${AlarmBell.title(list)}")
            .setContentText(AlarmBell.detail(list))
            .setCategory(Notification.CATEGORY_ALARM)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "PARAR", stop).build())
        if (!quiet) b.setFullScreenIntent(open, true)
        if (Build.VERSION.SDK_INT >= 29) startForeground(ID, b.build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        else startForeground(ID, b.build())
    }

    companion object {
        private const val TAG = "JarvisAlarm"
        private const val ID = 41
        private const val TIMER_MS = 60_000L
        private const val ALARM_MS = 5 * 60_000L
        const val ACTION_STOP = "net.jarvis.os.RING_STOP"
        const val ACTION_STOPPED = "net.jarvis.os.RING_STOPPED"
    }
}
