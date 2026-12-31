package com.snkisk.ski

import android.app.Activity
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Bundle
import android.os.SystemClock
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

class PracticeActivity : Activity() {
    private val ink = 0xff102e43.toInt()
    private val teal = 0xff00665f.toInt()
    private val pale = 0xffd9eeec.toInt()
    private val warning = 0xffa52c19.toInt()
    private val control = RecordingService.control
    private var plan = BeatPlan()
    private var active: String? = null
    private var pad: BeatPad? = null
    private var interruption = 0
    private var result: PracticeResult? = null
    private var resumed = false
    private lateinit var body: LinearLayout
    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()
    private fun number(n: Double) = String.format(Locale.ROOT, "%.2f", n).trimEnd('0').trimEnd('.')

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        if (saved != null) {
            plan = BeatPlan(saved.getInt("bpm", plan.bpm), saved.getInt("beats", plan.beats))
            if (saved.getBoolean("interrupted")) interruption = R.string.rhythm_cancelled
        }
        val previous = lastNonConfigurationInstance as? PracticeResult
        if (previous != null) showResult(previous) else setup()
    }

    override fun onRetainNonConfigurationInstance(): Any? = result

    override fun onSaveInstanceState(out: Bundle) {
        out.putInt("bpm", plan.bpm)
        out.putInt("beats", plan.beats)
        out.putBoolean("interrupted", active != null || interruption != 0)
        super.onSaveInstanceState(out)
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

    private fun page(title: Int? = null) {
        val edge = dp(if (resources.configuration.screenWidthDp < 360) 16 else 24)
        val top = dp(if (title == null) 8 else 18)
        body = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(edge, top, edge, dp(16))
        }
        val screen = ScreenLayout.scroll(window, body)
        if (title == null) {
            screen.isFillViewport = true
            body.gravity = Gravity.CENTER_VERTICAL
        }
        setContentView(screen)
        if (title != null) {
            label(getString(R.string.rhythm_kicker), 14, teal).letterSpacing = .07f
            label(getString(title), 28, bold = true)
        }
    }

    private fun label(copy: String, size: Int = 16, color: Int = ink, bold: Boolean = false) =
        TextView(this).apply {
            text = copy
            textSize = size.toFloat()
            setTextColor(color)
            if (bold) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(5), 0, dp(5))
            body.addView(this, -1, -2)
        }

    private fun insert(view: View) {
        body.addView(view, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
    }

    private fun button(copy: Int, primary: Boolean = false, action: () -> Unit) {
        insert(Button(this).apply {
            setText(copy)
            isAllCaps = false
            textSize = 16f
            minHeight = dp(50)
            setTextColor(if (primary) Color.WHITE else teal)
            background = StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), ColorDrawable(if (primary) ink else 0xffb5dfd9.toInt()))
                addState(intArrayOf(android.R.attr.state_focused), ColorDrawable(if (primary) ink else 0xffb5dfd9.toInt()))
                addState(intArrayOf(), ColorDrawable(if (primary) teal else pale))
            }
            setOnClickListener { if (isAttachedToWindow) action() }
        })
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
        label(getString(R.string.rhythm_local), 14)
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
                        showResult(round.result())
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

    private fun showResult(value: PracticeResult) {
        result = value
        page(R.string.rhythm_result)
        label(getString(R.string.rhythm_plan, plan.bpm, plan.beats))
        label(getString(R.string.rhythm_score, number(value.score)), 40, teal, true)
        label(getString(R.string.rhythm_combo, value.maxCombo), 18, bold = true)
        label(getString(R.string.rhythm_extra, value.unmatched), 15)
        button(R.string.rhythm_retry, true) { start() }
        button(R.string.rhythm_change) { setup() }
        label(getString(R.string.rhythm_timing), 20, bold = true).setPadding(0, dp(18), 0, dp(6))
        value.hits.forEachIndexed { i, hit ->
            val error = hit.errorMs
            val offset = when {
                error == null -> getString(R.string.rhythm_no_hit)
                error < 0 -> getString(R.string.rhythm_early, abs(error))
                error > 0 -> getString(R.string.rhythm_after, error)
                else -> getString(R.string.rhythm_on_time)
            }
            val copy = getString(R.string.rhythm_detail, i + 1, hit.grade.name, offset)
            label(copy, 16, if (error == null) warning else ink)
        }
        label(getString(R.string.rhythm_note), 14)
        label(getString(R.string.rhythm_rules), 14)
        button(R.string.rhythm_back) { finish() }
    }
}
