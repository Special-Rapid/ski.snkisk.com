package com.snkisk.ski

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock.elapsedRealtimeNanos
import java.util.function.Consumer

/** User-started exercise capture. No boot receiver or automatic restart. */
class RecordingService : Service() {
    companion object {
        private const val CHANNEL = "motion-recording"
        private const val NOTIFICATION = 1
        private const val RUN = "run"
        private const val STOP = "com.snkisk.ski.STOP"
        @JvmField val control = RecordingControl()

        @JvmStatic fun notificationsEnabled(context: Context): Boolean {
            val manager = context.getSystemService(NotificationManager::class.java)
            return manager.areNotificationsEnabled() &&
                manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
        }

        @JvmStatic fun start(context: Context, screenOff: Boolean, profile: CaptureProfile) {
            val id = control.begin(screenOff, profile) ?: return
            val intent = Intent(context, RecordingService::class.java).putExtra(RUN, id)
            try {
                if (screenOff) context.startForegroundService(intent)
                else context.startService(intent)
            } catch (_: RuntimeException) {
                control.finish(id, "start_failed")
            }
        }
    }

    private val main = Handler(Looper.getMainLooper())
    private var capture: MotionCapture? = null
    private var lock: PowerManager.WakeLock? = null
    private var runId = ""
    private var background = false
    private var lastMessage: String? = null
    private val deadline = Runnable { control.stop(runId, "time_limit") }
    private val stopObserver = Consumer<RecordingState> { state ->
        if (state.id == runId && state.phase == Phase.STOPPING) capture?.stop(state.reason)
    }

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val id = intent?.getStringExtra(RUN)
        val state = control.state
        if (intent?.action == STOP) {
            if (id != null) control.stop(id, "stopped")
        } else if (id == state.id && state.active && capture == null) {
            runId = id
            background = state.screenOff
            lastMessage = null
            try {
                if (background) startVisibleRecording()
                val engine = MotionCapture(this, background, state.profile,
                    { progress -> main.post { publish(id, progress) } },
                    { reason, progress -> main.post { complete(id, reason, progress) } })
                capture = engine
                engine.start()
                control.observe(stopObserver)
                main.postDelayed(deadline, RecordingWindow.LIMIT_MS)
            } catch (_: RuntimeException) {
                complete(id, "start_failed", Progress())
            }
        }
        if (!control.state.active) stopSelfResult(startId)
        return START_NOT_STICKY
    }

    private fun startVisibleRecording() {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(
            CHANNEL, "運動の記録", NotificationManager.IMPORTANCE_LOW
        ))
        startForeground(NOTIFICATION, notification("センサーの受信を待っています"))
        check(notificationsEnabled(this))
        val power = getSystemService(PowerManager::class.java)
        lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SkiMotion:Exercise")
        lock?.acquire(RecordingWindow.LIMIT_MS + 30_000L)
    }

    private fun notification(message: String): Notification {
        val launch = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val stop = Intent(this, RecordingService::class.java).setAction(STOP)
            .setData(Uri.fromParts("ski-motion", runId, null)).putExtra(RUN, runId)
        val openApp = PendingIntent.getActivity(this, 0, launch, PendingIntent.FLAG_IMMUTABLE)
        val end = PendingIntent.getService(this, 0, stop, PendingIntent.FLAG_IMMUTABLE)
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_recording)
            .setContentTitle("Ski Motion ・ 運動を記録中")
            .setContentText(message)
            .setContentIntent(openApp)
            .setDeleteIntent(end)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .addAction(Notification.Action.Builder(null, "記録を終了", end).build())
        if (Build.VERSION.SDK_INT >= 31)
            builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
        return builder.build()
    }

    private fun publish(id: String, progress: Progress) {
        val engine = capture ?: return
        if (id != runId) return
        // Handler deadlines pause in deep sleep. Check elapsed time on every progress report.
        if (engine.window.expired(elapsedRealtimeNanos())) {
            control.stop(id, "time_limit")
            return
        }
        control.update(id, progress)
        if (!background || control.state.phase != Phase.RECORDING) return
        if (!notificationsEnabled(this)) {
            control.stop(id, "notifications_disabled")
        } else {
            val text = when {
                !progress.receiving -> "センサーのデータが届いていません"
                progress.clockWarning -> getString(R.string.clock_warning)
                else -> "センサーのデータを端末に保存しています"
            }
            if (lastMessage == text) return
            try {
                getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification(text))
                lastMessage = text
            } catch (_: SecurityException) {
                control.stop(id, "notifications_disabled")
            }
        }
    }

    private fun release() {
        main.removeCallbacks(deadline)
        control.remove(stopObserver)
        lock?.let { if (it.isHeld) it.release() }
        lock = null
        if (background) stopForeground(STOP_FOREGROUND_REMOVE)
    }

    private fun complete(id: String, reason: String, progress: Progress) {
        if (id != runId) return
        capture = null
        release()
        stopSelf()
        control.finish(id, reason, progress)
    }

    override fun onDestroy() {
        capture?.stop("interrupted")
        release()
        super.onDestroy()
    }
}
