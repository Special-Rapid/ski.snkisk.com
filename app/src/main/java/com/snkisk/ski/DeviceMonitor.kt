package com.snkisk.ski

import android.os.Handler
import android.os.Looper
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.view.View
import android.widget.TextView

/** Query only while visible. Never run storage diagnostics on the UI thread. */
internal class DeviceMonitor(
    private val view: TextView, private val plan: TextView,
    private val ink: Int, private val red: Int
) {
    private var inventory: MotionInventory? = null
    private var ambient = AmbientSelection()
    private var profile: CaptureProfile? = null
    private var availableMiB: Long? = null
    private val handler = Handler(Looper.getMainLooper())
    private var generation = 0
    private val refresh = Runnable { update() }

    fun preview(next: CaptureProfile?, selection: AmbientSelection, checked: MotionInventory?) {
        inventory = checked
        ambient = selection
        profile = next
        showEstimate()
    }

    private fun showEstimate() {
        val next = profile
        plan.visibility = if (next == null) View.GONE else View.VISIBLE
        if (next == null) return
        val checked = checkNotNull(inventory)
        val amount = RecordingEstimate.forProfile(next, ambient) { it in checked.equipped || it in checked.uncertain }
        if (amount == null) {
            // The availability notice next to the profile already explains why recording is blocked.
            plan.visibility = View.GONE
            return
        }
        val warning = when (amount.notice(availableMiB)) {
            RecordingEstimate.Notice.BLOCKED -> plan.context.getString(R.string.capacity_blocked, RecordingSpace.START_MIB)
            RecordingEstimate.Notice.HALF_HOUR -> plan.context.getString(R.string.capacity_short)
            RecordingEstimate.Notice.TWO_HOURS -> plan.context.getString(R.string.capacity_long)
            null -> null
        }
        val estimate = plan.context.getString(R.string.capacity_estimate, amount.halfHourMiB, amount.twoHoursMiB)
        val detail = if (ambient.kinds.isEmpty()) "" else "\n照度・近接は選んだ項目ごとに10万件分を見込んでいます。"
        val unknown = if (next.selection.sensors.any { it in checked.uncertain })
            "\n" + plan.context.getString(R.string.sensors_unknown_size) else ""
        plan.showStatus(estimate + detail + unknown, warning)
    }

    private fun TextView.showStatus(summary: String, warning: String?) {
        setTextColor(ink)
        text = SpannableStringBuilder(summary).apply {
            if (!warning.isNullOrEmpty()) {
                append('\n')
                append(warning, ForegroundColorSpan(red), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }
    }

    fun start() {
        stop()
        availableMiB = null
        showEstimate()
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
                availableMiB = status.availableMiB
                showEstimate()
                view.showStatus(status.summary(), status.notice)
                handler.postDelayed(refresh, 15_000L)
            }
        }
    }
}
