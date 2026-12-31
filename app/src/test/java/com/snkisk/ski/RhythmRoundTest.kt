package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class RhythmRoundTest {
    private val start = 8_000_000_000L

    @Test fun sameInclusiveThresholdsAndScoreAsTheOfflineBeatGrid() {
        val round = RhythmRound(BeatPlan(120, 2), start)
        // 1 second per target. The first one falls on beat 4.
        val offsets = listOf(-50, 51, -100, 101, 200, -201, 0, -10)
        offsets.forEachIndexed { i, delay -> round.tap(start + 2_000 + 1_000 * i + delay) }
        val result = round.result()
        assertEquals(listOf("PERFECT", "GREAT", "GREAT", "GOOD", "GOOD", "MISS", "PERFECT", "PERFECT"),
            result.hits.map { it.grade.name })
        assertEquals(listOf(-50, 51, -100, 101, 200, null, 0, -10), result.hits.map { it.errorMs })
        assertEquals(70.0, result.score, 0.0)
        assertEquals(5, result.maxCombo)
        assertEquals(1, result.unmatched)
    }

    @Test fun countInAndLateInputsDoNotLeakIntoTheFirstOrLastWindow() {
        val round = RhythmRound(BeatPlan(60, 4), start)
        for (t in listOf(-1, 0, 3199, 3200, 32800, 32801)) round.tap(start + t)
        val result = round.result()
        assertEquals(-800, result.hits.first().errorMs)
        assertEquals(800, result.hits.last().errorMs)
        assertEquals(0, result.unmatched)
        assertEquals(12.5, result.score, 0.0)
        assertEquals(1, result.maxCombo)
    }

    @Test fun eachTargetKeepsOnlyTheClosestTapAndBreaksTiesTowardTheEarlierTime() {
        val round = RhythmRound(BeatPlan(120, 1), start)
        for (t in listOf(1900, 2020, 1980, 2020, 2100, 2300, 2500)) round.tap(start + t)
        val result = round.result()
        assertEquals(-20, result.hits.first().errorMs)
        assertEquals(5, result.unmatched)
        assertEquals(2, result.maxCombo)
        assertEquals(25.0, result.score, 0.0)
        repeat(2_000) { round.tap(start + 2_101) }
        assertEquals(2_005, round.result().unmatched)
        assertEquals(result.hits, round.result().hits)
    }

    @Test fun ninetyBpmUsesTheExactGridWithoutRoundingIndividualBeats() {
        val round = RhythmRound(BeatPlan(90, 1), start)
        // Targets are 2666 2/3, 3333 1/3, 4000, ... The good band is 133 1/3 ms.
        for (t in listOf(2700, 3367, 4134, 4800, 6666, 7466)) round.tap(start + t)
        val hits = round.result().hits
        assertEquals(listOf("PERFECT", "GREAT", "MISS", "GOOD", "MISS", "MISS", "PERFECT", "GOOD"),
            hits.map { it.grade.name })
        assertEquals(33, hits[0].errorMs)
        assertEquals(-1, hits[6].errorMs)
        assertFalse(round.finished(start + 7466))
        assertTrue(round.finished(start + 8000))
    }

    @Test fun everyOfferedTempoHasEightTargetsAfterFourBeats() {
        for (bpm in BeatPlan.tempos) for (beats in BeatPlan.steps) {
            val round = RhythmRound(BeatPlan(bpm, beats), start)
            assertEquals(0.0, round.result().score, 0.0)
            assertEquals(0, round.result().maxCombo)
            repeat(8) { round.tap(start + (4 + it * beats) * 60_000 / bpm) }
            assertEquals(100.0, round.result().score, 0.0)
            assertEquals(8, round.result().maxCombo)
            assertEquals(0, round.result().unmatched)
        }
    }

    @Test fun aLateFrameOrDelayedInputInvalidatesTheRound() {
        val round = RhythmRound(BeatPlan(120, 2), start)
        assertTrue(round.frame(start + 10))
        assertTrue(round.frame(start + 260))
        assertFalse(round.frame(start + 511))
        val late = RhythmRound(BeatPlan(120, 2), start)
        assertFalse(late.tap(start + 2_000, start + 2_450))
        assertTrue(late.tap(start + 2_000, start + 2_250))
        assertEquals(0, late.result().hits.first().errorMs)
        assertEquals(0, late.result().unmatched)
        assertFalse(late.finished(start + 9_450))
        assertTrue(late.finished(start + 9_451))
    }

    @Test fun practiceDoesNotRaceFileChangesOrEraseTheLastRecording() {
        val control = RecordingControl()
        val id = checkNotNull(control.begin(false))
        control.finish(id, "stopped", Progress(savedDirectory = "previous"))
        val finished = control.state
        assertTrue(control.beginRemoval())
        assertNull(control.beginPractice())
        control.finishRemoval(null)
        assertTrue(control.beginMotionSave())
        assertNull(control.beginPractice())
        control.finishMotionSave()
        val owner = checkNotNull(control.beginPractice())
        assertFalse(control.beginMotionSave())
        assertFalse(control.beginRemoval())
        control.endPractice(owner)
        assertEquals(finished, control.state)
    }

    @Test fun recordingAndPracticeCannotOwnTheSameInterval() {
        val control = RecordingControl()
        val first = checkNotNull(control.beginPractice())
        assertNull(control.begin(false))
        assertNull(control.beginPractice())
        control.endPractice(first)
        val next = checkNotNull(control.beginPractice())
        control.endPractice(first)
        assertNull(control.begin(true))
        control.endPractice(next)
        val id = checkNotNull(control.begin(true))
        assertNull(control.beginPractice())
        control.update(id, Progress())
        assertNull(control.beginPractice())
        assertTrue(control.pause(id))
        control.update(id, Progress(paused = true))
        assertNull(control.beginPractice())
        assertTrue(control.stop(id, StopSource.APP))
        assertNull(control.beginPractice())
        control.finish(id, "stopped")
        assertNotNull(control.beginPractice())
    }
}
