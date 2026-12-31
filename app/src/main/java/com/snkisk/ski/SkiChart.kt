package com.snkisk.ski

import java.math.BigInteger

internal enum class ChartTurn { ANY, LONG, MIDDLE, SHORT }
internal enum class ChartSide { ANY, LEFT, RIGHT }

internal sealed class ChartSpec {
    data class Rest(val ms: Int) : ChartSpec() {
        init { require(ms in 1..600_000) }
    }

    data class Practice(
        val bpm: Int, val beats: Int, val targets: Int,
        val turn: ChartTurn = ChartTurn.ANY, val first: ChartSide = ChartSide.ANY
    ) : ChartSpec() {
        init { require(bpm in 40..240 && beats in 1..8 && targets in 1..120) }

        fun direction(i: Int) = when {
            i % 2 == 0 || first == ChartSide.ANY -> first
            first == ChartSide.LEFT -> ChartSide.RIGHT
            else -> ChartSide.LEFT
        }
    }
}

/** One tick scale for the whole chart. Only preview times use nanosecond rounding. */
internal class SkiChart(specs: List<ChartSpec>) {
    companion object {
        const val COUNT_IN = 4
        const val MAX_SECTIONS = 64
        private const val MAX_MS = 3_600_000
    }

    val parts: List<ChartPart>
    val targetCount: Int
    val durationNs get() = parts.last().endNs

    init {
        require(specs.size in 1..MAX_SECTIONS)
        val practice = specs.filterIsInstance<ChartSpec.Practice>()
        targetCount = practice.sumOf { it.targets }
        require(targetCount in 1..1024)

        // The LCM keeps every beat exact across tempo changes. It can exceed 64 bits.
        val scale = practice.fold(BigInteger.ONE) { multiple, part ->
            val bpm = part.bpm.toBigInteger()
            multiple / multiple.gcd(bpm) * bpm
        }
        var now = BigInteger.ZERO
        parts = specs.map { spec ->
            val start = now
            val targets = when (spec) {
                is ChartSpec.Rest -> {
                    now += spec.ms.toBigInteger() * scale
                    emptyList()
                }
                is ChartSpec.Practice -> {
                    val beat = 60_000.toBigInteger() * (scale / spec.bpm.toBigInteger())
                    val period = beat * spec.beats.toBigInteger()
                    now += beat * COUNT_IN.toBigInteger()
                    List(spec.targets) { i ->
                        val target = ChartTarget(spec.direction(i), now, period, scale)
                        now += period
                        target
                    }
                }
            }
            require(now <= MAX_MS.toBigInteger() * scale)
            ChartPart(spec, start.previewNs(scale), now.previewNs(scale), now.ceilMs(scale), targets)
        }
    }

    fun partAt(elapsedMs: Long): Int = if (elapsedMs < 0) -1 else
        parts.indexOfFirst { elapsedMs < it.endExclusiveMs }
}

internal class ChartPart(
    val spec: ChartSpec, val startNs: Long, val endNs: Long,
    val endExclusiveMs: Long, val targets: List<ChartTarget>
)

internal class ChartTarget(
    val direction: ChartSide,
    private val at: BigInteger,
    private val period: BigInteger,
    private val scale: BigInteger
) {
    val timeNs = at.previewNs(scale)
    // Each period contains a whole multiple of 60,000 ticks, so division by five is exact.
    val openMs = (at - period / 5.toBigInteger()).ceilMs(scale)
    val closeMs = ((at + period / 5.toBigInteger()) / scale).toLong()

    private fun offset(ms: Long) = ms.toBigInteger() * scale - at

    fun nearer(tapMs: Long, previousMs: Long?): Boolean {
        if (previousMs == null) return true
        val order = offset(tapMs).abs().compareTo(offset(previousMs).abs())
        return order < 0 || (order == 0 && tapMs < previousMs)
    }

    fun judge(ms: Long?): ChartHit {
        if (ms == null) return ChartHit(Grade.MISS, null)
        require(ms in openMs..closeMs)
        val error = offset(ms)
        val grade = when {
            error.abs() * 20.toBigInteger() <= period -> Grade.PERFECT
            error.abs() * 10.toBigInteger() <= period -> Grade.GREAT
            else -> Grade.GOOD
        }
        return ChartHit(grade, error.toDouble() / scale.toDouble())
    }
}

private fun BigInteger.ceilMs(scale: BigInteger) = ((this + scale - BigInteger.ONE) / scale).toLong()

/** Match Python's round(Fraction) including ties to even. Times are non-negative. */
private fun BigInteger.previewNs(scale: BigInteger): Long {
    val (whole, remainder) = (this * 1_000_000.toBigInteger()).divideAndRemainder(scale)
    val twice = remainder.shiftLeft(1)
    return if (twice > scale || (twice == scale && whole.testBit(0))) whole.toLong() + 1 else whole.toLong()
}
