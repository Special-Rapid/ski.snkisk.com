package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class SelfRoundTest {
    private fun SelfRound.tick(from: Long, through: Long) {
        for (t in from..through step 100L) frame(t)
    }

    @Test fun eightInputsGiveSevenIntervalsAndTheFirstIsOnlyAnOrigin() {
        val round = SelfRound(10L)
        val intervals = listOf(950, 1100, 1200, 1000, 799, 900, 1050)
        var t = 15_010L
        round.tick(10L, t)
        round.tap(t, t)
        assertEquals(1, round.count)
        for (gap in intervals) {
            assertNull(round.result())
            round.tick(t, t + gap)
            t += gap
            round.tap(t, t)
        }
        round.tap(t, t)
        round.frame(t + 100_000)
        round.stop()
        assertEquals(SelfRound.State.DONE, round.state)
        assertEquals(8, round.count)
        val result = round.result()!!
        assertEquals(intervals, result.intervals)
        assertEquals(1000, result.median)
        assertEquals(listOf(Grade.PERFECT, Grade.GREAT, Grade.GOOD, Grade.PERFECT,
            Grade.MISS, Grade.GREAT, Grade.PERFECT), result.grades)
        assertEquals(4, result.maxCombo)
        assertEquals(72.85, result.score, 0.0)
    }

    @Test fun allSevenIntervalsCountEvenForAnExtraPressOrASkippedBeat() {
        val result = SelfResult(listOf(1, 999, 1000, 1000, 2000, 1000, 1000))
        assertEquals(1000, result.median)
        assertEquals(Grade.MISS, result.grades[0])
        assertEquals(Grade.MISS, result.grades[4])
        assertEquals(3, result.maxCombo)
        assertEquals(71.42, result.score, 0.0)
    }

    @Test fun samePatternAtAnyScaleGetsTheSameGrades() {
        val pattern = listOf(16, 18, 19, 20, 21, 22, 24)
        val expected = listOf(Grade.GOOD, Grade.GREAT, Grade.PERFECT, Grade.PERFECT,
            Grade.PERFECT, Grade.GREAT, Grade.GOOD)
        for (factor in listOf(1, 7, 1000)) {
            val result = SelfResult(pattern.map { it * factor })
            assertEquals(20 * factor, result.median)
            assertEquals(expected, result.grades)
            assertEquals(80.0, result.score, 0.0)
        }
        assertEquals(100.0, SelfResult(List(7) { 29_999 }).score, 0.0)
        assertEquals(100.0, SelfResult(List(7) { 1 }).score, 0.0)
    }

    @Test fun simultaneousBackwardsAndPrematureInputsNeverProduceAScore() {
        for (event in listOf(9L, 10L, 11L)) {
            val round = SelfRound(10L)
            if (event != 9L) round.tap(11L, 12L)
            round.tap(event, 15L)
            assertEquals(SelfRound.State.INVALID_TIME, round.state)
            repeat(8) { round.tap(30L + it, 30L + it) }
            assertNull(round.result())
        }
    }

    @Test fun staleEventsFutureTimesAndDelayedFramesCancelEvenOnTheLastTap() {
        for ((event, now) in listOf(750L to 1001L, 1002L to 1001L, 900L to 999L)) {
            val round = SelfRound(500L)
            repeat(7) { round.tap(500L + it, 500L + it) }
            round.frame(750L)
            round.frame(1000L)
            round.tap(event, now)
            assertEquals(SelfRound.State.LATE, round.state)
            assertNull(round.result())
        }
        val round = SelfRound(0)
        repeat(7) { round.tap(it.toLong(), it.toLong()) }
        round.tap(250, 251)
        assertEquals(SelfRound.State.LATE, round.state)
        assertNull(round.result())
    }

    @Test fun inactivityBeforeOrAfterFirstInputAllowsAnOnTimeEventInFlight() {
        for (started in listOf(false, true)) {
            val waiting = SelfRound(0)
            if (started) waiting.tap(0, 0)
            waiting.tick(0, 30_200)
            waiting.tap(29_999, 30_249)
            assertEquals(SelfRound.State.ACTIVE, waiting.state)
            assertEquals(if (started) 2 else 1, waiting.count)
            waiting.tick(30_300, 60_200)
            waiting.frame(60_249)
            assertEquals(SelfRound.State.IDLE, waiting.state)
            assertNull(waiting.result())

            val late = SelfRound(0)
            if (started) late.tap(0, 0)
            late.tick(0, 30_000)
            late.tap(30_000, 30_000)
            assertEquals(SelfRound.State.IDLE, late.state)
            assertNull(late.result())
        }
    }

    @Test fun interruptedAttemptsStayEmptyAndMalformedSamplesAreRejected() {
        val round = SelfRound(0)
        round.tap(0, 0)
        round.stop()
        repeat(8) { round.tap(it.toLong(), it.toLong()) }
        assertEquals(SelfRound.State.STOPPED, round.state)
        assertNull(round.result())
        for (bad in listOf(List(6) { 1 }, List(8) { 1 }, List(7) { 0 }, List(7) { 30_000 })) {
            assertThrows(IllegalArgumentException::class.java) { SelfResult(bad) }
        }
    }
}
