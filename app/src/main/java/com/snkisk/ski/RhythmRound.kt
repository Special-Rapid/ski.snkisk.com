package com.snkisk.ski

import kotlin.math.abs
import kotlin.math.roundToInt

internal data class BeatPlan(val bpm: Int = 120, val beats: Int = 2) {
    companion object {
        val tempos = listOf(60, 90, 120)
        val steps = listOf(1, 2, 4)
        const val COUNT_IN = 4
        const val TARGETS = 8
    }

    init {
        require(bpm in tempos && beats in steps)
    }

    // Times are in milliseconds multiplied by BPM, so a beat is exactly 60,000 units.
    val period = 60_000 * beats
    val first = 60_000 * COUNT_IN
    val last = first + period * (TARGETS - 1)
    val tolerance = period / 5
}

internal enum class Grade(val points: Int) { PERFECT(100), GREAT(80), GOOD(50), MISS(0) }

internal data class BeatHit(val grade: Grade, val errorMs: Int?, val units: Int?) {
    companion object {
        /** The displayed millisecond value can straddle a band edge at 90 BPM. */
        fun evaluate(plan: BeatPlan, error: Int?): BeatHit {
            require(error == null || error in -plan.tolerance..plan.tolerance)
            val grade = when {
                error == null -> Grade.MISS
                abs(error) * 20 <= plan.period -> Grade.PERFECT
                abs(error) * 10 <= plan.period -> Grade.GREAT
                else -> Grade.GOOD
            }
            return BeatHit(grade, error?.let { (it.toDouble() / plan.bpm).roundToInt() }, error)
        }
    }
}

internal data class PracticeResult(val hits: List<BeatHit>, val unmatched: Int) {
    val score = hits.sumOf { it.grade.points }.toDouble() / hits.size
    val maxCombo: Int
        get() {
            var combo = 0
            return hits.maxOf {
                combo = if (it.grade == Grade.MISS) 0 else combo + 1
                combo
            }
        }
}

/** One uninterrupted round. All clocks (including input events) use Android uptime. */
internal class RhythmRound(val plan: BeatPlan, private val startMs: Long) {
    companion object {
        private const val MAX_DELAY_MS = 250
    }

    private var lastFrame = startMs
    private val errors = arrayOfNulls<Int>(BeatPlan.TARGETS)
    private var inputs = 0

    fun frame(nowMs: Long): Boolean {
        val gap = nowMs - lastFrame
        lastFrame = nowMs
        return gap in 0L..MAX_DELAY_MS
    }

    fun beatAt(nowMs: Long) = (nowMs - startMs) * plan.bpm / 60_000.0

    // Give events queued just before the inclusive right edge time to arrive.
    fun finished(nowMs: Long) =
        (nowMs - startMs - MAX_DELAY_MS) * plan.bpm > plan.last + plan.tolerance

    fun tap(eventMs: Long, nowMs: Long = eventMs): Boolean {
        if (nowMs - eventMs !in 0L..MAX_DELAY_MS) return false
        val t = (eventMs - startMs) * plan.bpm
        if (t < plan.first - plan.tolerance || t > plan.last + plan.tolerance) return true
        inputs++
        // The ±20% windows cannot overlap. Keep a single closest tap per target.
        val i = ((t - plan.first + plan.period / 2) / plan.period).toInt()
        val error = (t - plan.first - i * plan.period).toInt()
        val previous = errors[i]
        if (abs(error) <= plan.tolerance && (previous == null || abs(error) < abs(previous) ||
                (abs(error) == abs(previous) && error < previous))) errors[i] = error
        return true
    }

    /** Matches the provisional rhythm-v1 beat mode in analysis/judge_rhythm.py. */
    fun result(): PracticeResult {
        val hits = errors.map { BeatHit.evaluate(plan, it) }
        return PracticeResult(hits, inputs - errors.count { it != null })
    }
}
