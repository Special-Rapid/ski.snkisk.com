package com.snkisk.ski

import android.os.SystemClock
import android.widget.TextView

/** One view-bound, non-resumable playthrough. The activity owns the recording exclusion. */
internal class ChartPlayer(
    private val chart: SkiChart,
    val pad: BeatPad,
    private val status: TextView,
    private val finished: (ChartResult?) -> Unit
) {
    private val cues = ChartCues(chart)
    private var showing = -1
    private var value = 0
    private var active = false

    fun start() {
        active = true
        pad.keepScreenOn = true
        pad.requestFocus()
        pad.postOnAnimation {
            if (!active) return@postOnAnimation
            val start = SystemClock.uptimeMillis()
            val round = ChartRound(chart, start)
            pad.onTargetDrawn = { slot, now -> cues.drawn(showing, slot, now - start) }
            pad.setOnClickListener {
                if (active) {
                    round.tap(pad.inputTime, SystemClock.uptimeMillis())
                    if (round.state == ChartRound.State.CANCELLED) finished(null)
                }
            }
            val tick = object : Runnable {
                override fun run() {
                    if (!active) return
                    val now = SystemClock.uptimeMillis()
                    val elapsed = now - start
                    if (cues.missed(elapsed)) {
                        finished(null)
                        return
                    }
                    when (round.frame(now)) {
                        ChartRound.State.CANCELLED -> finished(null)
                        ChartRound.State.DONE -> finished(round.result())
                        ChartRound.State.PLAYING -> {
                            update(elapsed)
                            pad.postOnAnimation(this)
                        }
                    }
                }
            }
            tick.run()
        }
    }

    fun stop() {
        active = false
        pad.keepScreenOn = false
        pad.onTargetDrawn = null
        pad.setOnClickListener(null)
    }

    private fun update(elapsed: Long) {
        val index = chart.partAt(elapsed)
        val part = chart.parts.getOrNull(index)
        val context = pad.context
        if (part == null) {
            if (showing >= 0) {
                status.setText(R.string.chart_complete)
                pad.standby(context.getString(R.string.chart_wait))
                showing = -1
            }
            return
        }
        when (val spec = part.spec) {
            is ChartSpec.Rest -> {
                val seconds = cues.remainingRestSeconds(index, elapsed)
                if (index == showing && seconds == value) return
                value = seconds
                showing = index
                val next = chart.parts.asSequence().drop(index + 1).map { it.spec }
                    .filterIsInstance<ChartSpec.Practice>().firstOrNull()
                val label = if (next == null) context.getString(R.string.chart_last_rest)
                    else context.getString(R.string.chart_next, next.bpm, next.beats)
                status.text = context.getString(R.string.chart_break, label)
                pad.standby(context.getString(R.string.chart_no_tap, seconds))
            }
            is ChartSpec.Practice -> {
                val beat = (elapsed * 1_000_000 - part.startNs) * spec.bpm / 60_000_000_000.0
                val remaining = SkiChart.COUNT_IN - beat.toInt()
                val step = if (remaining > 0) -remaining else minOf(spec.targets, 1 - remaining / spec.beats)
                if (index != showing || step != value) {
                    showing = index
                    value = step
                    val progress = if (step < 0) context.getString(R.string.rhythm_count, -step)
                        else context.getString(R.string.chart_progress, step, spec.targets)
                    status.text = context.getString(R.string.chart_playing, index + 1, spec.bpm, progress)
                }
                pad.show(beat, spec.beats, spec.targets)
            }
        }
    }
}
