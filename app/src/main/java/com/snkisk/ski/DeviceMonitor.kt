package com.snkisk.ski

import android.os.Handler
import android.os.Looper
import android.widget.TextView

/** Query only while visible. Never run storage diagnostics on the UI thread. */
internal class DeviceMonitor(private val view: TextView, private val ink: Int, private val red: Int) {
    private val handler = Handler(Looper.getMainLooper())
    private var generation = 0
    private val refresh = Runnable { update() }

    fun start() {
        stop()
        update()
    }

    fun stop() {
        generation++
        handler.removeCallbacks(refresh)
    }

    private fun update() {
        val current = generation
        val app = view.context.applicationContext
        SessionHistory.io.execute {
            val status = DeviceStatus.read(app)
            handler.post {
                if (generation != current) return@post
                val notice = status.notice
                view.text = listOf(status.summary(), notice).filter { it.isNotEmpty() }.joinToString("\n")
                view.setTextColor(if (notice.isEmpty()) ink else red)
                handler.postDelayed(refresh, 15_000L)
            }
        }
    }
}
