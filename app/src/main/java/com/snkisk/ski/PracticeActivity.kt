package com.snkisk.ski

import android.content.Intent
import android.content.res.ColorStateList
import android.os.Bundle
import android.os.SystemClock
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import java.util.UUID

class PracticeActivity : PracticeScreen() {
    private val control = RecordingService.control
    private var plan = BeatPlan()
    private var active: String? = null
    private var pad: BeatPad? = null
    private var interruption = 0
    private var result: PracticeUpdate? = null
        set(value) {
            field?.observer = null
            field = value
        }
    private var resumed = false

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        if (saved != null) {
            plan = BeatPlan(saved.getInt("bpm", plan.bpm), saved.getInt("beats", plan.beats))
            if (saved.getBoolean("interrupted")) interruption = R.string.rhythm_cancelled
        }
        val previous = lastNonConfigurationInstance as? PracticeUpdate
        if (previous != null) showResult(previous) else setup()
    }

    override fun onRetainNonConfigurationInstance(): Any? = result

    override fun onSaveInstanceState(out: Bundle) {
        out.putInt("bpm", plan.bpm)
        out.putInt("beats", plan.beats)
        out.putBoolean("interrupted", active != null || interruption != 0)
        super.onSaveInstanceState(out)
    }

    override fun onDestroy() {
        result?.observer = null
        super.onDestroy()
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 1 || resultCode != RESULT_OK || data == null) return
        val bpm = data.getIntExtra("bpm", 0)
        val beats = data.getIntExtra("beats", 0)
        if (bpm in BeatPlan.tempos && beats in BeatPlan.steps && active == null) {
            plan = BeatPlan(bpm, beats)
            interruption = 0
            setup()
        }
    }

    override fun onResume() {
        super.onResume()
        resumed = true
    }

    override fun onPause() {
        resumed = false
        interrupt()
        super.onPause()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) interrupt()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val current = pad
        if (current != null && event.keyCode == KeyEvent.KEYCODE_SPACE) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0)
                current.press(event.eventTime)
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun options(title: Int, values: List<Int>, selected: Int, choose: (Int) -> Unit) {
        val vertical = resources.configuration.run { screenWidthDp < 350 && fontScale > 1.3f || fontScale >= 1.7f }
        label(getString(title), 16, bold = true).setPadding(0, dp(15), 0, dp(2))
        val group = RadioGroup(this).apply {
            orientation = if (vertical) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
            contentDescription = getString(title)
        }
        val isTempo = title == R.string.rhythm_tempo
        for (value in values) {
            val choice = RadioButton(this).apply {
                id = View.generateViewId()
                text = if (isTempo) value.toString() else getString(R.string.rhythm_beats, value)
                minHeight = dp(48)
                textSize = 17f
                setTextColor(ink)
                buttonTintList = ColorStateList.valueOf(teal)
                setOnCheckedChangeListener { _, checked -> if (checked) choose(value) }
            }
            group.addView(choice, if (vertical) RadioGroup.LayoutParams(-1, -2)
                else RadioGroup.LayoutParams(0, -2, 1f))
            if (value == selected) group.check(choice.id)
        }
        body.addView(group, -1, -2)
    }

    private fun setup() {
        result = null
        page(R.string.rhythm_title)
        if (interruption != 0) {
            val color = if (interruption == R.string.rhythm_cancelled) teal else warning
            label(getString(interruption), 16, color, true)
        }
        label(getString(R.string.rhythm_safe), 15)
        val preview = BeatPad(this, preview = true)
        insert(preview)
        fun update(next: BeatPlan) {
            plan = next
            preview.text = getString(R.string.rhythm_interval, number(60.0 * next.beats / next.bpm))
            preview.show(BeatPlan.COUNT_IN.toDouble(), next.beats)
        }
        options(R.string.rhythm_tempo, BeatPlan.tempos, plan.bpm) { update(plan.copy(bpm = it)) }
        options(R.string.rhythm_step, BeatPlan.steps, plan.beats) { update(plan.copy(beats = it)) }
        label(getString(R.string.rhythm_guide))
        button(R.string.rhythm_start, true) { start() }
        label(getString(R.string.practice_local), 14)
        button(R.string.self_entry) { startActivity(Intent(this, SelfActivity::class.java)) }
        button(R.string.chart_entry) { startActivity(Intent(this, ChartActivity::class.java)) }
        button(R.string.practice_history) {
            @Suppress("DEPRECATION")
            startActivityForResult(Intent(this, PracticeHistoryActivity::class.java), 1)
        }
        button(R.string.rhythm_back) { finish() }
    }

    private fun start() {
        if (!resumed || !hasWindowFocus() || active != null || isFinishing) return
        val token = control.beginPractice()
        if (token == null) {
            interruption = R.string.rhythm_busy
            setup()
            return
        }
        active = token
        result = null
        interruption = 0
        page()
        val counter = label(getString(R.string.rhythm_count, BeatPlan.COUNT_IN), 28, bold = true)
        counter.gravity = Gravity.CENTER
        val surface = BeatPad(this)
        pad = surface
        insert(surface)
        surface.requestFocus()
        button(R.string.rhythm_stop) { interrupt() }
        label(getString(R.string.rhythm_plan, plan.bpm, plan.beats), 16, teal).gravity = Gravity.CENTER
        // Start the lead-in on the first frame. Recompute the phase on every draw.
        surface.keepScreenOn = true
        surface.postOnAnimation {
            if (active != token) return@postOnAnimation
            val round = RhythmRound(plan, SystemClock.uptimeMillis())
            surface.setOnClickListener {
                if (active == token && !round.tap(surface.inputTime, SystemClock.uptimeMillis()))
                    interrupt(R.string.rhythm_late)
            }
            var displayed = 0
            val tick = object : Runnable {
                override fun run() {
                    if (active != token) return
                    val now = SystemClock.uptimeMillis()
                    if (!round.frame(now)) {
                        interrupt(R.string.rhythm_late)
                        return
                    }
                    if (round.finished(now)) {
                        endRound()
                        showResult(PracticeUpdate(PracticeAttempt(UUID.fromString(token), plan, round.result())))
                        return
                    }
                    val beat = round.beatAt(now)
                    val left = BeatPlan.COUNT_IN - beat.toInt()
                    val current = if (left > 0) -left else 1 + (-left / plan.beats)
                    if (current != displayed) {
                        displayed = current
                        counter.text = if (left > 0) getString(R.string.rhythm_count, left)
                            else getString(R.string.rhythm_progress, current)
                    }
                    surface.show(beat, plan.beats)
                    surface.postOnAnimation(this)
                }
            }
            tick.run()
        }
    }

    private fun endRound() {
        val id = active ?: return
        active = null
        pad?.keepScreenOn = false
        pad = null
        control.endPractice(id)
    }

    private fun interrupt(reason: Int = R.string.rhythm_cancelled) {
        if (active == null) return
        endRound()
        interruption = reason
        setup()
    }

    private fun showResult(save: PracticeUpdate) {
        result = save
        plan = save.entry.plan
        val value = save.entry.result
        page(R.string.rhythm_result)
        label(getString(R.string.rhythm_plan, plan.bpm, plan.beats))
        label(getString(R.string.rhythm_score, number(value.score)), 40, teal, true)
        label(getString(R.string.rhythm_combo, value.maxCombo), 18, bold = true)
        label(getString(R.string.rhythm_extra, value.unmatched), 15)
        button(R.string.rhythm_retry, true) { start() }
        button(R.string.rhythm_change) { setup() }
        val message = label("", 14).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val store = button(R.string.practice_save) { save.submit(noBackupFilesDir) }
        val manage = button(R.string.practice_history) {
            startActivity(Intent(this, PracticeHistoryActivity::class.java).putExtra("manage", true))
        }
        save.observer = { state ->
            val showSave = state == PracticeUpdate.State.NEW || state == PracticeUpdate.State.ERROR ||
                state == PracticeUpdate.State.FULL
            store.visibility = if (showSave) View.VISIBLE else View.GONE
            manage.visibility = if (state == PracticeUpdate.State.FULL) View.VISIBLE else View.GONE
            message.setTextColor(when (state) {
                PracticeUpdate.State.DONE -> teal
                PracticeUpdate.State.NEW, PracticeUpdate.State.RUNNING -> ink
                else -> warning
            })
            message.text = when (state) {
                PracticeUpdate.State.NEW -> getString(R.string.practice_location)
                PracticeUpdate.State.RUNNING -> getString(R.string.practice_saving)
                PracticeUpdate.State.DONE -> getString(R.string.practice_saved)
                PracticeUpdate.State.ERROR -> getString(R.string.practice_save_error)
                PracticeUpdate.State.CHANGED -> getString(R.string.practice_changed)
                PracticeUpdate.State.FULL -> getString(R.string.practice_full, PracticeHistory.LIMIT)
            }
        }
        timing(value)
        button(R.string.rhythm_back) { finish() }
    }
}
