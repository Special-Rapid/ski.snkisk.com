package com.snkisk.ski

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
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
        private const val DISMISS = "com.snkisk.ski.DISMISS"
        @JvmField val control = RecordingControl()

        @JvmStatic fun notificationsEnabled(context: Context): Boolean {
            val manager = context.getSystemService(NotificationManager::class.java)
            return manager.areNotificationsEnabled() &&
                manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
        }

        @JvmStatic fun start(context: Context, screenOff: Boolean, profile: CaptureProfile,
                             travelRequested: Boolean, ambient: AmbientSelection) {
            val id = control.begin(screenOff, profile, travelRequested, ambient) ?: return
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
    private var observedPhase: Phase? = null
    private val controlObserver = Consumer<RecordingState> { state ->
        val engine = capture
        // A marker can finish while pause or stop is pending. Dispatch the request only once.
        if (state.id == runId && engine != null && observedPhase != state.phase) {
            observedPhase = state.phase
            when (state.phase) {
                Phase.PAUSING -> engine.pause()
                Phase.RESUMING -> requestResume(engine, state.nextRate)
                Phase.STOPPING -> engine.stop(state.reason, state.stopSource)
                else -> Unit
            }
        }
    }

    private fun requestResume(engine: MotionCapture, rate: Rate) {
        val now = elapsedRealtimeNanos()
        if (engine.window.expired(now)) {
            control.stop(runId, "time_limit")
            return
        }
        if (background) {
            if (!notificationsEnabled(this)) {
                control.stop(runId, "notifications_disabled")
                return
            }
            try {
                val elapsedMs = (now - engine.window.startNs) / 1_000_000L
                lock?.acquire(RecordingWindow.LIMIT_MS - elapsedMs + 30_000L)
            } catch (_: RuntimeException) {
                control.stop(runId, "error")
                return
            }
        }
        engine.resume(rate)
    }

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val id = intent?.getStringExtra(RUN)
        val state = control.state
        val action = intent?.action
        if (action == STOP || action == DISMISS) {
            if (id != null) control.stop(id, if (action == STOP) StopSource.NOTIFICATION_ACTION
                else StopSource.NOTIFICATION_DELETE)
        } else if (id == state.id && state.active && capture == null) {
            runId = id
            background = state.screenOff
            lastMessage = null
            try {
                val useGps = state.travelRequested && state.phase == Phase.STARTING
                val blocked = if (background) startVisibleRecording(useGps) else null
                val engine = MotionCapture(this, background, state.profile, useGps, blocked,
                    if (state.phase == Phase.STARTING) state.ambient else AmbientSelection(),
                    { progress -> main.post { publish(id, progress) } },
                    { reason, progress -> main.post { complete(id, reason, progress) } })
                capture = engine
                observedPhase = null
                control.markerWriter(id) { pressed, expected ->
                    engine.mark(pressed, expected) { saved ->
                        main.post { control.markerResult(id, pressed, saved) }
                    }
                }
                engine.start()
                control.observe(controlObserver)
                main.postDelayed(deadline, RecordingWindow.LIMIT_MS)
            } catch (_: RuntimeException) {
                complete(id, "start_failed", Progress())
            }
        }
        if (!control.state.active) stopSelfResult(startId)
        return START_NOT_STICKY
    }

    private fun startVisibleRecording(requested: Boolean): TravelState? {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(
            CHANNEL, "運動の記録", NotificationManager.IMPORTANCE_LOW
        ))
        var blocked = if (requested) TravelCapture.unavailable(this) else null
        val prepare = "センサーの受信を待っています"
        val useGps = requested && blocked == null
        if (Build.VERSION.SDK_INT >= 29) {
            // Never inherit all manifest types on a motion-only start.
            val base = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_HEALTH else 0
            if (useGps) {
                try {
                    startForeground(NOTIFICATION, notification("GPSとセンサーの受信を待っています"),
                        base or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION)
                } catch (_: SecurityException) {
                    blocked = TravelState.DENIED
                    startForeground(NOTIFICATION, notification(prepare), base)
                }
            } else startForeground(NOTIFICATION, notification(prepare), base)
        } else startForeground(NOTIFICATION, notification(if (useGps) "GPSとセンサーの受信を待っています" else prepare))
        check(notificationsEnabled(this))
        val power = getSystemService(PowerManager::class.java)
        lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SkiMotion:Exercise")
        lock?.acquire(RecordingWindow.LIMIT_MS + 30_000L)
        return blocked
    }

    private fun notification(message: String, paused: Boolean = false): Notification {
        val launch = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        // Intent extras alone cannot distinguish the two PendingIntents or successive runs.
        fun stopIntent(action: String): PendingIntent {
            val stop = Intent(this, RecordingService::class.java).setAction(action)
                .setData(Uri.fromParts("ski-motion", runId, null)).putExtra(RUN, runId)
            return PendingIntent.getService(this, 0, stop, PendingIntent.FLAG_IMMUTABLE)
        }
        val openApp = PendingIntent.getActivity(this, 0, launch, PendingIntent.FLAG_IMMUTABLE)
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_recording)
            .setContentTitle(if (paused) "Ski Motion ・ 一時停止中" else "Ski Motion ・ 運動を記録中")
            .setContentText(message)
            .setContentIntent(openApp)
            .setDeleteIntent(stopIntent(DISMISS))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .addAction(Notification.Action.Builder(null, "記録を終了", stopIntent(STOP)).build())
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
        if (!background || control.state.phase !in setOf(Phase.RECORDING, Phase.PAUSED)) return
        if (progress.paused) lock?.let { if (it.isHeld) it.release() }
        if (!notificationsEnabled(this)) {
            control.stop(id, "notifications_disabled")
        } else {
            val status = when {
                progress.paused -> "アプリを開いて再開できます。休止中も2時間の上限に含まれます。"
                !progress.receiving -> "センサーのデータが届いていません"
                progress.needsTimingReview -> getString(progress.timingMessage(finished = false))
                else -> "センサーのデータを端末に保存しています"
            }
            val text = if (progress.usingGps) "GPS使用中　$status" else status
            if (lastMessage == text) return
            try {
                getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification(text, progress.paused))
                lastMessage = text
            } catch (_: SecurityException) {
                control.stop(id, "notifications_disabled")
            }
        }
    }

    private fun release() {
        main.removeCallbacks(deadline)
        control.markerWriter(runId, null)
        control.remove(controlObserver)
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
