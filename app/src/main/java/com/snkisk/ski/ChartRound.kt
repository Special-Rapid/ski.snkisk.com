package com.snkisk.ski

internal data class ChartHit(val grade: Grade, val errorMs: Double?)

private fun percent(points: Int, count: Int): Double = (points * 100 / count) / 100.0

internal class PartScore(val hits: List<ChartHit>, val unmatched: Int) {
    val points = hits.sumOf { it.grade.points }
    val score = percent(points, hits.size)
    val maxCombo: Int

    init {
        var combo = 0
        maxCombo = hits.maxOf {
            combo = if (it.grade == Grade.MISS) 0 else combo + 1
            combo
        }
    }
}

/** Kept in chart order. A rest has no score and cannot extend a combo. */
internal class ChartResult(val parts: List<PartScore?>, val outside: Int) {
    private val played = parts.filterNotNull()
    val score = percent(played.sumOf { it.points }, played.sumOf { it.hits.size })
    val maxCombo = played.maxOf { it.maxCombo }
    val unmatched = played.sumOf { it.unmatched }
}

/** All event and frame times are Android uptime in milliseconds. No audio or sensor clock. */
internal class ChartRound(val chart: SkiChart, private val startMs: Long) {
    enum class State { PLAYING, DONE, CANCELLED }

    companion object {
        private const val MAX_DELAY_MS = 250L
    }

    private val inputs = IntArray(chart.parts.size)
    private val chosen = chart.parts.map { arrayOfNulls<Long>(it.targets.size) }
    private var outside = 0
    private var lastFrame = startMs
    // At 240 BPM the last target can close only 200 ms before the end of the chart.
    private val finishMs = maxOf(chart.parts.last().endExclusiveMs,
        chart.parts.last { it.targets.isNotEmpty() }.targets.last().closeMs + MAX_DELAY_MS + 1)
    var state = State.PLAYING
        private set

    init { require(startMs >= 0) }

    fun cancel() {
        if (state == State.PLAYING) state = State.CANCELLED
    }

    fun frame(nowMs: Long): State {
        if (state != State.PLAYING) return state
        if (nowMs < lastFrame || nowMs - lastFrame > MAX_DELAY_MS) cancel()
        else if (nowMs - startMs >= finishMs) state = State.DONE
        lastFrame = nowMs
        return state
    }

    fun tap(eventMs: Long, nowMs: Long) {
        if (state != State.PLAYING) return
        if (eventMs < 0 || nowMs < eventMs || nowMs - eventMs > MAX_DELAY_MS) {
            cancel()
            return
        }
        val elapsed = eventMs - startMs
        val index = chart.partAt(elapsed)
        val targets = chart.parts.getOrNull(index)?.targets
        if (targets.isNullOrEmpty() || elapsed < targets.first().openMs || elapsed > targets.last().closeMs) {
            outside++
            return
        }
        inputs[index]++
        val slot = targets.indexOfFirst { elapsed in it.openMs..it.closeMs }
        if (slot < 0) return
        val taps = chosen[index]
        if (targets[slot].nearer(elapsed, taps[slot])) taps[slot] = elapsed
    }

    fun result(): ChartResult? {
        if (state != State.DONE) return null
        return ChartResult(chart.parts.mapIndexed { i, part ->
            if (part.targets.isEmpty()) null else {
                val taps = chosen[i]
                val hits = part.targets.mapIndexed { j, target -> target.judge(taps[j]) }
                PartScore(hits, inputs[i] - taps.count { it != null })
            }
        }, outside)
    }
}
