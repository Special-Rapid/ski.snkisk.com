package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class ChartCuesTest {
    private val quick = ChartSpec.Practice(240, 1, 1)
    private val rest = ChartSpec.Rest(250)
    private val sequence = SkiChart(listOf(rest, rest, quick, rest, rest, quick, quick, rest))

    @Test fun adjacentRestsShareOneCountdownAndStopBeforeTheNextCountIn() {
        val parts = listOf(ChartSpec.Rest(1200), ChartSpec.Rest(700), quick, rest, ChartSpec.Rest(2000))
        val cues = ChartCues(SkiChart(parts))
        assertEquals(2, cues.remainingRestSeconds(0, 380))
        assertEquals(1, cues.remainingRestSeconds(0, 900))
        assertEquals(1, cues.remainingRestSeconds(1, 1200))
        assertEquals(3, cues.remainingRestSeconds(3, 3150))
        assertEquals(2, cues.remainingRestSeconds(4, 3400))
        assertEquals(1, cues.remainingRestSeconds(4, 5399))
    }

    @Test fun onlyTheExpectedTargetWithinItsOwnBandCountsAsDrawn() {
        val cues = ChartCues(sequence)
        cues.drawn(5, 0, 1500)
        cues.drawn(2, 1, 1500)
        cues.drawn(2, 0, 1449)
        cues.drawn(2, 0, 1551)
        assertFalse(cues.missed(1550))
        assertTrue(cues.missed(1551))
    }

    @Test fun oneDrawPerTargetSurvivesRepeatsAndLeadingAdjacentOrTrailingRests() {
        val cues = ChartCues(sequence)
        for ((part, at) in listOf(2 to 1500L, 5 to 3250L, 6 to 4500L)) {
            assertFalse(cues.missed(at))
            cues.drawn(part, 0, at)
            cues.drawn(part, 0, at + 10)
            assertFalse(cues.missed(at + 60))
        }
        assertFalse(cues.missed(6000))
    }

    @Test fun missingAVisualCueCanPrecedeTheFrameDelayCutoff() {
        val chart = SkiChart(listOf(ChartSpec.Practice(240, 1, 120)))
        val cues = ChartCues(chart)
        cues.drawn(0, 0, 1000)
        assertFalse(cues.missed(1190))
        assertTrue(cues.missed(1310))
        cues.drawn(0, 2, 1500)
        assertTrue(cues.missed(1500))
    }

    @Test fun aFullLongPracticeOnlyNeedsItsActualTargets() {
        val chart = SkiChart(listOf(ChartSpec.Practice(40, 8, 120), quick))
        val cues = ChartCues(chart)
        for ((section, part) in chart.parts.withIndex()) {
            for ((i, target) in part.targets.withIndex()) {
                assertFalse(cues.missed(target.openMs))
                cues.drawn(section, i, target.closeMs)
                assertFalse(cues.missed(target.closeMs + 1))
            }
        }
        assertFalse(cues.missed(3_600_000))
    }
}
