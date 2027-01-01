package com.snkisk.ski

import kotlin.math.cos
import kotlin.math.sin
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

private const val MS = 1_000_000L

class RotationSeriesTest {
    private fun rotation(angle: Double, tilt: Double = 0.0, sign: Double = 1.0): DoubleArray {
        val c = cos(angle / 2) * sign
        val s = sin(angle / 2) * sign
        val x = sin(tilt / 2)
        val w = cos(tilt / 2)
        return doubleArrayOf(c * x, s * x, s * w, c * w)
    }

    // Same movement, wrap and clock as test_turn_candidates.OrientationTests.
    private fun sweep(ms: Int) = 3.0 + when {
        ms < 600 -> ms
        ms < 1200 -> 1200 - ms
        else -> ms - 1200
    } / 1000.0

    @Test fun referenceAxisAndThresholdMatchTheDesktopAtThreeRates() {
        for (hz in listOf(25, 50, 100)) {
            for (tilt in listOf(0.0, Math.PI / 2, Math.PI)) {
                val series = RotationSeries(2010 * MS, emptyList())
                for ((i, t) in (0..2000 step (1000 / hz)).withIndex()) {
                    val values = rotation(sweep(t), tilt, if (i % 2 == 0) 1.0 else -1.0)
                    series.add(i + 1L, t * MS, (t + 10) * MS, values)
                    values.fill(0.0) // A CSV reader may reuse its buffer.
                }
                val report = series.finish()
                assertEquals(listOf(640 * MS, 1240 * MS), report.changes.map { it.timeNs })
                assertEquals(listOf(false, true), report.changes.map { it.left })
                assertEquals(listOf(840 * MS, 1440 * MS), report.changes.map { it.confirmedNs })
                assertEquals(listOf(850 * MS, 1450 * MS), report.changes.map { it.lastReceiptNs })
                assertTrue(report.changes.first().rotationRad < -0.12)
                assertTrue(report.changes.last().rotationRad > 0.12)
                assertEquals(10 * MS, report.abstainedNs)
                assertFalse(report.review)
            }
        }
    }

    @Test fun threeComponentsAndHeadingAccuracyDoNotChangeTheResult() {
        fun run(length: Int): RotationReport {
            val series = RotationSeries(2000 * MS, emptyList())
            for ((i, ms) in (0..2000 step 20).withIndex()) {
                val q = rotation(sweep(ms) - 3.0).copyOf(length)
                if (length == 5) q[4] = -1.0
                series.add(i + 1L, ms * MS, ms * MS, q)
            }
            return series.finish()
        }
        val full = run(4)
        assertEquals(full, run(5))
        val short = run(3)
        assertEquals(2, short.changes.size)
        for ((a, b) in full.changes.zip(short.changes)) {
            assertEquals(a, b.copy(rotationRad = a.rotationRad))
            assertEquals(a.rotationRad, b.rotationRad, 1e-12)
        }
    }

    @Test fun noChangeOnTiltOrAfterStillnessAndBriefOppositeMovement() {
        for (mode in 0..2) {
            val series = RotationSeries(2000 * MS, emptyList())
            for ((i, t) in (0..2000 step 20).withIndex()) {
                val values = when (mode) {
                    0 -> rotation(0.0, sweep(t))
                    1 -> rotation(minOf(t, 550, 2000 - t) / 1000.0)
                    else -> rotation(if (t < 1900) t / 1000.0 else (3800 - t) / 1000.0)
                }
                series.add(i + 1L, t * MS, t * MS, values)
            }
            val report = series.finish()
            assertTrue(report.changes.isEmpty())
            assertFalse(report.review)
        }
    }

    @Test fun discontinuitiesResetRotationBeforeADirectionChange() {
        for (mode in listOf("pause", "sequence", "gap", "jump")) {
            val pauses = if (mode == "pause") listOf(TimeSpan(601 * MS, 620 * MS)) else emptyList()
            val series = RotationSeries(2000 * MS, pauses)
            var sequence = 0L
            for (t in 0..2000 step 20) {
                if (mode == "sequence" && t == 620) sequence += 2
                if (mode == "gap" && t in 620..880) continue
                val offset = if (mode == "jump" && t >= 620) 1.6 else 0.0
                series.add(++sequence, t * MS, t * MS, rotation(sweep(t) + offset))
            }
            val report = series.finish()
            assertEquals(listOf(1240 * MS), report.changes.map { it.timeNs })
            val end = if (mode == "gap") 900 * MS else 620 * MS
            assertEquals(listOf(TimeSpan(600 * MS, end)), report.unavailable)
            assertEquals(if (mode == "sequence") 2L else 0L, report.missingSequences)
            assertEquals(if (mode == "gap") 1 else 0, report.gaps)
            assertEquals(if (mode == "jump") 1 else 0, report.jumps)
            assertEquals(mode != "pause", report.review)
        }
    }

    @Test fun longestActiveIntervalCountsOnceEvenAcrossSeveralPauses() {
        val duration = 3000 * MS
        val pauses = listOf(TimeSpan(260 * MS, 500 * MS), TimeSpan(610 * MS, 880 * MS),
            TimeSpan(1200 * MS, 1960 * MS), TimeSpan(2550 * MS, duration, false))
        val series = RotationSeries(duration, pauses)
        val q = rotation(0.0)
        series.add(3, 510 * MS, 505 * MS, q)
        series.add(4, 1960 * MS, 1960 * MS, q)
        series.add(5, 2210 * MS, 2210 * MS, q)
        val result = series.finish()
        assertEquals(3, result.gaps) // leading, interior and trailing
        assertEquals(2L, result.missingSequences)
        assertEquals(1, result.earlyReceipts)
        assertEquals(listOf(TimeSpan(0, 1960 * MS), TimeSpan(2210 * MS, duration)), result.unavailable)
        assertEquals(duration - 250 * MS, result.abstainedNs)
        assertTrue(result.review)
    }

    @Test fun rejectInvalidRowsWithoutReturningAPartialReport() {
        val q = rotation(0.0)
        fun reject(action: (RotationSeries) -> Unit) {
            val series = RotationSeries(2_000 * MS, listOf(TimeSpan(800 * MS, 1100 * MS)))
            series.add(1, 100 * MS, 115 * MS, q)
            assertThrows(IllegalArgumentException::class.java) { action(series) }
            assertThrows(IllegalStateException::class.java) { series.finish() }
        }
        reject { it.add(1, 120 * MS, 120 * MS, q) }
        reject { it.add(2, 100 * MS, 150 * MS, q) }
        reject { it.add(2, 50 * MS, 150 * MS, q) }
        reject { it.add(2, 120 * MS, 110 * MS, q) }
        reject { it.add(2, 120 * MS, 800 * MS, q) }
        reject { it.add(2, 800 * MS, 1200 * MS, q) }
        reject { it.add(2, 1100 * MS, 1099 * MS, q) }
        reject { it.add(2, 1200 * MS, 2001 * MS, q) }
        reject { it.add(2, 2100 * MS, 2000 * MS, q) }
        for (bad in listOf(DoubleArray(2), DoubleArray(4), DoubleArray(6), doubleArrayOf(2.0, 0.0, 0.0),
                q + Double.NaN, q + Double.POSITIVE_INFINITY, q + 1e13)) {
            reject { it.add(2, 150 * MS, 150 * MS, bad) }
        }
        assertThrows(IllegalArgumentException::class.java) {
            RotationSeries(20, emptyList()).add(1, 0, 0, DoubleArray(4))
        }
    }

    @Test fun distinguishAnEmptySeriesFromAnUnobservableSession() {
        assertThrows(IllegalArgumentException::class.java) { RotationSeries(100, emptyList()).finish() }
        val one = RotationSeries(100, listOf(TimeSpan(70, 100, false)))
        one.add(1, 50, 50, rotation(1.0))
        val result = one.finish()
        assertTrue(result.review)
        assertEquals(listOf(TimeSpan(0, 100)), result.unavailable)
        assertThrows(IllegalStateException::class.java) { one.finish() }
        assertThrows(IllegalStateException::class.java) { one.add(2, 60, 60, rotation(1.0)) }
    }

    @Test fun boundTheClockAndTheNumberOfSeparatedGaps() {
        assertThrows(RotationLimit::class.java) { RotationSeries(RotationSeries.MAX_DURATION + 1, emptyList()) }
        assertThrows(RotationLimit::class.java) { RotationSeries(100, List(2049) { TimeSpan(1, 2) }) }
        assertThrows(IllegalArgumentException::class.java) {
            RotationSeries(100, listOf(TimeSpan(10, 20), TimeSpan(15, 30)))
        }
        val q = rotation(0.0)
        val many = RotationSeries(RotationSeries.MAX_DURATION, emptyList())
        var seq = 0L
        var t = 0L
        repeat(50_000) {
            many.add(++seq, t, t, q)
            seq++
            t += 20 * MS
            many.add(++seq, t, t, q)
            t += MS
        }
        // A tail adjoining the last gap would be merged. First establish another valid step.
        many.add(++seq, t, t, q)
        assertThrows(RotationLimit::class.java) { many.finish() }
    }
}
