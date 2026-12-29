package com.snkisk.ski

import kotlin.math.min

internal const val PAGE_NS = 10_000_000_000L
internal const val GAP_NS = 250_000_000L

internal data class WavePoint(val ns: Long, val value: Float)
internal data class WaveRun(val points: List<WavePoint>, val startsRun: Boolean)
internal data class AxisTrace(val minimum: Float, val maximum: Float, val columns: List<WaveRun>)
internal data class TimeSpan(val start: Long, val end: Long, val resumed: Boolean = true)
internal data class WaveBoundary(val firstInRecording: Boolean, val gap: Boolean, val missing: Int)
internal data class Wave(
    val start: Long, val end: Long, val samples: Int, val axes: List<AxisTrace>,
    val breaks: Int, val missing: Int, val early: Int, val gaps: Int, val pauses: List<TimeSpan>,
    val leading: WaveBoundary? = null
) {
    val pausedNs: Long get() = pauses.sumOf { minOf(it.end, end) - maxOf(it.start, start) }
}

/** A column knows the order of the two extrema, including spikes shorter than a pixel. */
private class WaveColumn(val index: Int, val startsRun: Boolean, ns: Long, value: Float) {
    private val first = WavePoint(ns, value)
    private var lastTime = ns
    private var lastValue = value
    var low = first
        private set
    var high = first
        private set

    fun add(t: Long, y: Float) {
        if (y < low.value) low = WavePoint(t, y)
        if (y > high.value) high = WavePoint(t, y)
        lastTime = t
        lastValue = y
    }

    fun freeze(): WaveRun {
        val points = listOf(first, low, high, WavePoint(lastTime, lastValue)).distinctBy { it.ns }.sortedBy { it.ns }
        return WaveRun(points, startsRun)
    }
}

internal class WaveBuilder(
    private val start: Long,
    private val end: Long,
    private val width: Int,
    private val pauses: List<TimeSpan>
) {
    private val columns = List(3) { ArrayList<WaveColumn>() }
    private var samples = 0
    private var cuts = 0
    private var missing = 0
    private var early = 0
    private var gaps = 0
    private var nextPause = 0
    private var previous = -1L
    private var lastReceipt = -1L
    private var sequence = 0

    init {
        require(start >= 0 && start < end && end <= 10_800_000_000_000L && width in 1..2048)
    }

    // Only the overview sees the previous sample when a page begins.
    fun add(t: Long, receipt: Long, seq: Int, xyz: FloatArray): WaveBoundary? {
        require(seq > sequence)
        if (t !in start..end || t <= previous || receipt < lastReceipt) throw WaveTiming()
        // Preserve the elapsed clock. Reject rows whose delivery straddles either edge of a pause.
        val segment = nextPause
        while (nextPause < pauses.size && pauses[nextPause].resumed && t >= pauses[nextPause].end) nextPause++
        if (nextPause > 0 && receipt < pauses[nextPause - 1].end) throw WaveTiming()
        if (nextPause < pauses.size && maxOf(t, receipt) >= pauses[nextPause].start) throw WaveTiming()
        val resumed = nextPause != segment
        val gap = if (previous < 0 && start != 0L) false else if (resumed) {
            val left = if (previous < 0) 0 else pauses[segment].start - previous
            val right = t - pauses[nextPause - 1].end
            left > GAP_NS || right > GAP_NS ||
                (segment + 1 until nextPause).any { pauses[it].start - pauses[it - 1].end > GAP_NS }
        } else previous >= 0 && t - previous > GAP_NS
        val skipped = if (previous < 0 && start != 0L) 0 else seq - sequence - 1
        val cut = previous >= 0 && (resumed || gap || skipped > 0)
        if (cut && ++cuts > 2048) throw WaveLimit()
        if (gap) gaps++
        if (receipt < t) early++
        missing += skipped
        val x = min(width - 1, ((t - start) * width / (end - start)).toInt())
        for (i in 0..2) {
            val axis = columns[i]
            val last = axis.lastOrNull()
            if (cut || last == null || last.index != x) {
                axis.add(WaveColumn(x, last == null || cut, t, xyz[i]))
            } else {
                last.add(t, xyz[i])
            }
        }
        val warning = if (gap || skipped > 0) WaveBoundary(previous < 0, gap, skipped) else null
        previous = t
        lastReceipt = receipt
        sequence = seq
        samples++
        return warning
    }

    fun finish(): Wave {
        val traces = if (samples == 0) emptyList() else columns.map { axis ->
            AxisTrace(axis.minOf { it.low.value }, axis.maxOf { it.high.value }, axis.map { it.freeze() })
        }
        return Wave(start, end, samples, traces, cuts, missing, early, gaps,
            pauses.filter { it.start < end && it.end > start })
    }
}

internal class WaveLimit : IllegalArgumentException()
internal class WaveTiming : IllegalArgumentException()
