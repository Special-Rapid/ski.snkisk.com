package com.snkisk.ski

import android.os.Bundle
import android.os.SystemClock
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import kotlin.math.abs

class SelfActivity : PracticeScreen() {
    private class State(val result: SelfResult?, val message: Int)
    private var result: SelfResult? = null
    private var message = 0
    private var active: String? = null
    private var pad: SelfPad? = null
    private var resumed = false

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        val state = lastNonConfigurationInstance as? State
        val previous = state?.result
        if (previous != null) {
            showResult(previous)
        } else {
            val cancelled = saved?.getBoolean("interrupted") == true
            setup(state?.message ?: if (cancelled) R.string.rhythm_cancelled else 0)
        }
    }

    override fun onResume() {
        super.onResume()
        resumed = true
    }

    override fun onPause() {
        resumed = false
        stop()
        super.onPause()
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putBoolean("interrupted", active != null || message == R.string.rhythm_cancelled)
        super.onSaveInstanceState(out)
    }

    override fun onRetainNonConfigurationInstance(): Any = State(result, message)

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) stop()
    }

    override fun onDestroy() {
        release()
        super.onDestroy()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val target = pad
        if (target != null && event.keyCode == KeyEvent.KEYCODE_SPACE) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) target.press(event.eventTime)
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun setup(notice: Int = 0) {
        result = null
        message = notice
        page(R.string.self_entry)
        if (notice != 0) {
            val color = if (notice == R.string.rhythm_cancelled) teal else warning
            label(getString(notice), 16, color, true)
                .accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        label(getString(R.string.self_safe), 16, bold = true)
        label(getString(R.string.self_guide), 18)
        label(getString(R.string.self_measure))
        label(getString(R.string.self_scope), 15)
        button(R.string.rhythm_start, true) { start() }
        button(R.string.chart_close) { finish() }
    }

    private fun release() {
        val token = active ?: return
        active = null
        pad?.keepScreenOn = false
        pad?.setOnClickListener(null)
        pad = null
        RecordingService.control.endPractice(token)
    }

    private fun stop(notice: Int = R.string.rhythm_cancelled) {
        if (active == null) return
        release()
        if (!isFinishing) setup(notice)
    }

    private fun start() {
        if (!resumed || !hasWindowFocus() || active != null || isFinishing) return
        val token = RecordingService.control.beginPractice()
        if (token == null) {
            setup(R.string.rhythm_busy)
            return
        }
        active = token
        message = 0
        result = null
        page()
        body.setPadding(dp(12), dp(4), dp(12), dp(6))
        label(getString(R.string.self_live), 18, bold = true).gravity = Gravity.CENTER
        val surface = SelfPad(this).apply { keepScreenOn = true }
        pad = surface
        insert(surface)
        button(R.string.rhythm_stop) { stop() }
        surface.requestFocus()
        // As in tempo and chart practice, the setup layout is outside the round clock.
        surface.postOnAnimation {
            if (token == active) listen(surface, token)
        }
    }

    private fun listen(surface: SelfPad, token: String) {
        val round = SelfRound(SystemClock.uptimeMillis())
        fun advance() {
            when (round.state) {
                SelfRound.State.ACTIVE -> Unit
                SelfRound.State.INVALID_TIME -> stop(R.string.self_invalid)
                SelfRound.State.LATE -> stop(R.string.rhythm_late)
                SelfRound.State.IDLE -> stop(R.string.self_idle)
                SelfRound.State.STOPPED -> stop()
                SelfRound.State.DONE -> {
                    release()
                    showResult(checkNotNull(round.result()))
                }
            }
        }
        surface.setOnClickListener {
            if (token == active) {
                round.tap(surface.inputTime, SystemClock.uptimeMillis())
                if (round.state == SelfRound.State.ACTIVE) surface.display(round.count)
                advance()
            }
        }
        surface.postOnAnimation(object : Runnable {
            override fun run() {
                if (token != active) return
                round.frame(SystemClock.uptimeMillis())
                advance()
                if (token == active) surface.postOnAnimation(this)
            }
        })
    }

    private fun showResult(value: SelfResult) {
        result = value
        page(R.string.self_title)
        label(getString(R.string.rhythm_score, number(value.score)), 40, teal, true)
        label(getString(R.string.self_median, value.median), 19, bold = true)
        label(getString(R.string.rhythm_combo, value.maxCombo), 17)
        insert(IntervalPlot(this, value))
        label(getString(R.string.self_plot), 14)
        button(R.string.rhythm_retry, true) { start() }
        button(R.string.chart_close) { finish() }
        label(getString(R.string.self_compare))
        for ((i, ms) in value.intervals.withIndex()) {
            val diff = ms - value.median
            val offset = when {
                diff == 0 -> getString(R.string.self_equal)
                diff < 0 -> getString(R.string.self_short, abs(diff))
                else -> getString(R.string.self_long, diff)
            }
            val grade = value.grades[i]
            val text = getString(R.string.self_detail, i + 1, i + 2, ms, grade.name, offset)
            label(text, 16, if (grade == Grade.MISS) warning else ink)
        }
        label(getString(R.string.self_rules), 14)
        label(getString(R.string.self_scope), 14)
    }
}
