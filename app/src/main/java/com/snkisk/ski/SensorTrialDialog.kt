package com.snkisk.ski

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale
import java.util.function.BooleanSupplier
import kotlin.math.roundToInt

/** Preview the selected sensors without using a recording service or creating a log. */
class SensorTrialDialog(private val owner: Activity, private val eligible: BooleanSupplier) {
    private val manager = owner.getSystemService(SensorManager::class.java)
    private val handler = Handler(Looper.getMainLooper())
    private val ink = 0xff102e43.toInt()
    private val teal = 0xff00665f.toInt()
    private val red = 0xffa52c19.toInt()
    private var panel: Panel? = null
    private fun dp(n: Int) = (n * owner.resources.displayMetrics.density).roundToInt()
    private fun hz(rate: Double?) = rate?.let { String.format(Locale.ROOT, "%.1f Hz", it) } ?: "不明"

    fun show(profile: CaptureProfile) {
        if (panel != null || !eligible.asBoolean) return
        val next = Panel(profile)
        panel = next
        next.open()
    }

    fun interrupt() { panel?.stop(R.string.trial_stopped) }
    fun dismiss() { panel?.close() }

    private inner class Panel(private val profile: CaptureProfile) {
        private val page = LinearLayout(owner).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(6), dp(22), dp(18))
        }
        private val scroll = ScrollView(owner).apply { addView(page) }
        private val dialog = AlertDialog.Builder(owner)
            .setTitle(R.string.trial_title).setView(scroll)
            .setNegativeButton(R.string.trial_close, null)
            .setPositiveButton(R.string.trial_start, null).create()
        private val action get() = dialog.getButton(AlertDialog.BUTTON_POSITIVE)
        private val status = label(17, true)
        private val motionTitle = label(17, true).apply {
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        private val motionDetails = label(14).apply { visibility = View.GONE }
        private val permissions = label(14)
        private val instructions = label(14).apply { setText(R.string.trial_instructions) }
        private val latest = label(14, true).apply {
            setText(R.string.trial_latest)
            visibility = View.GONE
        }
        private val rows = linkedMapOf<MotionSensors, TextView>()
        private var trial: Trial? = null

        private fun label(size: Int, bold: Boolean = false): TextView = TextView(owner).apply {
            textSize = size.toFloat()
            setTextColor(ink)
            if (bold) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(if (bold) 12 else 4), 0, dp(3))
            page.addView(this)
        }

        fun open() {
            status.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            status.setTextColor(teal)
            status.text = owner.getString(R.string.trial_ready, profile.rate.hz, profile.selection.sensors.size)
            for (sensor in profile.selection.sensors) {
                label(17, true).text = sensor.label
                rows[sensor] = label(14)
            }
            label(14).setText(R.string.trial_limit)
            label(14).setText(R.string.trial_accuracy)
            dialog.setOnDismissListener {
                stop(null)
                if (panel === this) panel = null
            }
            dialog.show()
            updatePermissions()
            val preview = Trial()
            render(preview, false)
            if (preview.readings.values.all { it.state == TrialState.UNAVAILABLE }) {
                val availability = manager.motionInventory().check(profile.selection.sensors)
                if (availability != MotionAvailability.READY) {
                    status.setText(availability.notice)
                    status.setTextColor(red)
                    instructions.visibility = View.GONE
                    action.isEnabled = false
                }
            }
            action.setOnClickListener {
                if (trial != null) stop(R.string.trial_stopped)
                else if (eligible.asBoolean) start()
                else close()
            }
        }

        private fun updatePermissions() {
            val notify = if (RecordingService.notificationsEnabled(owner)) "許可" else "オフ"
            val fine = owner.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
            val position = if (fine == PackageManager.PERMISSION_GRANTED) "許可" else "未許可"
            permissions.text = owner.getString(R.string.trial_permissions, notify, position)
        }

        fun close() {
            stop(null)
            dialog.dismiss()
        }

        private fun start() {
            val next = Trial()
            motionTitle.visibility = View.GONE
            motionDetails.visibility = View.GONE
            latest.visibility = View.GONE
            instructions.visibility = View.VISIBLE
            updatePermissions()
            scroll.scrollTo(0, 0)
            action.setText(R.string.trial_cancel)
            trial = next
            next.start()
            if (next.readings.values.none { it.state == TrialState.LISTENING }) {
                stop(R.string.trial_unavailable)
                return
            }
            status.text = owner.getString(R.string.trial_running, profile.rate.hz)
            refresh.run()
        }

        fun stop(message: Int?) {
            val completed = trial ?: return
            trial = null
            handler.removeCallbacks(refresh)
            manager.unregisterListener(completed)
            if (message == null || !dialog.isShowing) return
            action.setText(R.string.trial_retry)
            status.text = owner.getString(R.string.trial_result, owner.getString(message), profile.rate.hz)
            if (message != R.string.trial_unavailable) {
                showMotion(StillWindow.evaluate(completed.readings, message == R.string.trial_done))
            }
            instructions.visibility = View.GONE
            latest.visibility = View.VISIBLE
            render(completed, true)
        }

        private fun showMotion(result: StillResult) {
            val title = when (result.hint) {
                MotionHint.QUIET -> R.string.trial_hint_quiet
                MotionHint.CHANGE -> R.string.trial_hint_change
                MotionHint.GRAVITY -> R.string.trial_hint_gravity
                MotionHint.TIMING -> R.string.trial_hint_time
                MotionHint.VALUES -> R.string.trial_hint_values
                MotionHint.COVERAGE -> R.string.trial_hint_coverage
                MotionHint.MISSING -> R.string.trial_hint_missing
                MotionHint.SELECTION -> R.string.trial_hint_selection
                MotionHint.STOPPED -> R.string.trial_hint_stopped
            }
            motionTitle.setText(title)
            motionTitle.visibility = View.VISIBLE
            if (result.accelerationRms != null) {
                motionDetails.text = owner.getString(
                    R.string.trial_hint_values_summary, result.accelerationRms, result.accelerationPeak,
                    result.gravityDifference, result.rateRms, result.ratePeak
                )
                motionDetails.visibility = View.VISIBLE
            }
        }

        private val refresh = object : Runnable {
            override fun run() {
                val current = trial ?: return
                val remaining = TrialReading.DURATION - (SystemClock.elapsedRealtimeNanos() - current.startNs)
                when {
                    !eligible.asBoolean || !dialog.isShowing -> close()
                    remaining <= 0 -> stop(R.string.trial_done)
                    else -> {
                        render(current, false)
                        handler.postDelayed(this, minOf(400L, remaining / 1_000_000L + 1))
                    }
                }
            }
        }

        private fun render(current: Trial, done: Boolean) {
            for ((sensor, text) in rows) {
                val value = current.readings.getValue(sensor)
                val warning = value.inconsistent || value.early ||
                    value.state in setOf(TrialState.FAILED, TrialState.DENIED) ||
                    (done && value.state == TrialState.LISTENING && value.count < 2)
                text.setTextColor(if (warning) red else ink)
                val limit = "上限の目安 ${hz(value.nominalHz)}"
                text.text = when (value.state) {
                    TrialState.READY -> limit
                    TrialState.UNAVAILABLE -> "非搭載"
                    TrialState.FAILED -> "センサーの取得または登録に失敗しました"
                    TrialState.DENIED -> "許可がないため利用できません"
                    TrialState.LISTENING -> when {
                        value.count == 0 -> (if (done) "受信なし" else "受信待ち") + "　$limit"
                        else -> {
                            val rate = when {
                                value.inconsistent -> "測定時刻が不整合のため頻度は不明"
                                value.early -> "受信先行・参考値 ${hz(value.measuredHz)}"
                                else -> "実測 ${hz(value.measuredHz)}"
                            }
                            "${value.count}件　$rate\n$limit　精度 ${value.quality()}\n${value.latest()}"
                        }
                    }
                }
            }
        }

        // A separate listener object per attempt isolates callbacks queued before a retry.
        private inner class Trial : SensorEventListener {
            private val sensors = mutableMapOf<MotionSensors, Sensor>()
            val readings = profile.selection.sensors.associateWith { motion ->
                val lookup = manager.lookup(motion)
                val sensor = lookup.sensor
                if (sensor != null) sensors[motion] = sensor
                val minimum = try { sensor?.minDelay } catch (_: RuntimeException) { null }
                TrialReading(motion, minimum).apply {
                    state = when (lookup.support) {
                        MotionSupport.AVAILABLE -> TrialState.READY
                        MotionSupport.DENIED -> TrialState.DENIED
                        MotionSupport.FAILED -> TrialState.FAILED
                        MotionSupport.UNSUPPORTED -> TrialState.UNAVAILABLE
                    }
                }
            }
            var startNs = 0L
                private set

            fun start() {
                startNs = SystemClock.elapsedRealtimeNanos()
                for ((motion, sensor) in sensors) {
                    readings.getValue(motion).state = try {
                        if (manager.registerListener(this, sensor, profile.rate.periodUs, handler))
                            TrialState.LISTENING else TrialState.FAILED
                    } catch (_: SecurityException) {
                        TrialState.DENIED
                    } catch (_: RuntimeException) {
                        TrialState.FAILED
                    }
                }
            }

            override fun onSensorChanged(event: SensorEvent) {
                if (trial !== this) return
                val now = SystemClock.elapsedRealtimeNanos()
                if (now - startNs >= TrialReading.DURATION) {
                    stop(R.string.trial_done)
                    return
                }
                val motion = MotionSensors.byType[event.sensor.type] ?: return
                readings[motion]?.accept(startNs, now, event.timestamp, event.accuracy, event.values)
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
        }
    }
}
