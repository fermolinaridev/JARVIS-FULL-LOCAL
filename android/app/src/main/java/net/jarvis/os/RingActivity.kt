package net.jarvis.os

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import net.jarvis.os.local.AlarmBell
import net.jarvis.os.local.RingService

/**
 * Aviso de alarme sobre a tela bloqueada. Só mostra o motivo e o PARAR: o HUD não aparece por
 * cima do bloqueio, senão daria acesso ao JARVIS sem o PIN do aparelho.
 */
class RingActivity : Activity() {
    private lateinit var title: TextView
    private lateinit var detail: TextView

    private val stopped = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) = finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true) }
        else @Suppress("DEPRECATION") window.addFlags(
            WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val gold = Color.parseColor("#f0a830")
        val d = resources.displayMetrics.density
        title = TextView(this).apply { textSize = 44f; setTextColor(gold); gravity = Gravity.CENTER; letterSpacing = .15f }
        detail = TextView(this).apply { textSize = 24f; setTextColor(Color.parseColor("#ffe2a0")); gravity = Gravity.CENTER }
        val stop = Button(this).apply {
            text = "PARAR"; textSize = 28f; setTextColor(Color.parseColor("#06080f")); setBackgroundColor(gold)
            setOnClickListener { AlarmBell.stop(this@RingActivity); finish() }
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#06080f"))
            setPadding((32 * d).toInt(), 0, (32 * d).toInt(), 0)
            addView(title); addView(detail)
            addView(stop, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (96 * d).toInt()).apply { topMargin = (32 * d).toInt() })
        })
        val f = IntentFilter(RingService.ACTION_STOPPED)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(stopped, f, Context.RECEIVER_NOT_EXPORTED)
        else @Suppress("UnspecifiedRegisterReceiverFlag") registerReceiver(stopped, f)
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); draw() }

    override fun onResume() {
        super.onResume()
        if (AlarmBell.ringing.isEmpty()) finish() else draw()
    }

    private fun draw() {
        title.text = AlarmBell.title(AlarmBell.ringing)
        detail.text = AlarmBell.detail(AlarmBell.ringing)
    }

    override fun onDestroy() { unregisterReceiver(stopped); super.onDestroy() }
}
