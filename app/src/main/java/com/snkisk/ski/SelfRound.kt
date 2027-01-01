package com.snkisk.ski

import kotlin.math.abs

/** One attempt. No target clock, tempo fitting or filtering of inconvenient intervals. */
internal class SelfRound(startMs: Long) {
    enum class State { ACTIVE, STOPPED, INVALID_TIME, LATE, IDLE, DONE }

    companion object {
        const val TAPS = 8
        const val TIMEOUT_MS = 30_000L
        private const val MAX_DELAY_MS = 250L
    }

    init { require(startMs >= 0L) }

    private var lastInput = startMs
    private var lastFrame = startMs
    private var lastDelivery = startMs
    private val gaps = ArrayList<Int>(TAPS - 1)
    var count = 0
        private set
    var state = State.ACTIVE
        private set

    fun stop() {
        if (state == State.ACTIVE) state = State.STOPPED
    }

    private fun current(now: Long): Boolean {
        if (state != State.ACTIVE) return false
        if (now < lastDelivery || now - lastFrame > MAX_DELAY_MS) {
            state = State.LATE
            return false
        }
        lastDelivery = now
        return true
    }

    fun frame(now: Long) {
        if (!current(now)) return
        lastFrame = now
        // Allow the last in-flight input from before the deadline to be delivered.
        if (now - lastInput >= TIMEOUT_MS + MAX_DELAY_MS) state = State.IDLE
    }

    fun tap(event: Long, now: Long) {
        if (!current(now)) return
        when {
            event < lastInput || (count != 0 && event == lastInput) -> state = State.INVALID_TIME
            event > now || now - event > MAX_DELAY_MS -> state = State.LATE
            event - lastInput >= TIMEOUT_MS -> state = State.IDLE
            else -> {
                if (count != 0) gaps.add((event - lastInput).toInt())
                lastInput = event
                count++
                if (count == TAPS) state = State.DONE
            }
        }
    }

    fun result(): SelfResult? = if (state == State.DONE) SelfResult(gaps) else null
}

/** The eighth press completes seven intervals. Match rhythm-v1 self mode on the PC. */
internal class SelfResult(gaps: List<Int>) {
    val intervals = gaps.toList()

    init {
        require(intervals.size == SelfRound.TAPS - 1)
        require(intervals.all { it > 0 && it < SelfRound.TIMEOUT_MS })
    }

    val median = intervals.sorted()[intervals.size / 2]
    val grades = intervals.map { ms ->
        val delta = abs(ms - median)
        when {
            delta * 20 <= median -> Grade.PERFECT
            delta * 10 <= median -> Grade.GREAT
            delta * 5 <= median -> Grade.GOOD
            else -> Grade.MISS
        }
    }
    val score = (grades.sumOf { it.points } * 100 / intervals.size) / 100.0
    val maxCombo: Int

    init {
        var combo = 0
        maxCombo = grades.maxOf { grade ->
            combo = if (grade == Grade.MISS) 0 else combo + 1
            combo
        }
    }
}
