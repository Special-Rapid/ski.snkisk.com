package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class ChartRoundTest {
    private val start = 55_555_555_555L
    private val standard = ChartSpec.Practice(120, 2, 8)

    private class Driver(chart: SkiChart, private val start: Long) {
        val round = ChartRound(chart, start)
        private var frame = 0L
        fun advance(elapsed: Long) {
            require(elapsed >= frame)
            while (frame < elapsed) {
                frame = minOf(frame + 100, elapsed)
                round.frame(start + frame)
            }
        }
        fun tap(elapsed: Long, lag: Long = 0) {
            advance(elapsed + lag)
            round.tap(start + elapsed, start + elapsed + lag)
        }
    }

    private fun run(specs: List<ChartSpec>, vararg taps: Long): ChartResult {
        val driver = Driver(SkiChart(specs), start)
        taps.forEach { driver.tap(it) }
        driver.advance(driver.round.chart.durationNs / 1_000_000 + 300)
        return requireNotNull(driver.round.result())
    }

    @Test fun acceptsInclusiveEdgesAndChoosesOnlyTheClosestThenEarlierEvent() {
        val result = run(listOf(standard), 1799, 1800, 2899, 2900, 4050, 5051, 6100,
            7200, 7799, 8980, 9020, 9200, 9201)
        val single = result.parts.single()!!
        assertEquals(listOf(Grade.GOOD, Grade.GREAT, Grade.PERFECT, Grade.GREAT, Grade.GREAT,
            Grade.GOOD, Grade.MISS, Grade.PERFECT), single.hits.map { it.grade })
        assertEquals(-20.0, single.hits.last().errorMs!!, 0.0)
        assertNull(single.hits[6].errorMs)
        assertEquals(4, result.unmatched)
        assertEquals(2, result.outside)
        assertEquals(6, result.maxCombo)
        assertEquals(67.5, result.score, 0.0)
    }

    @Test fun scoreWeightsTargetsAndResetsComboEvenBetweenAdjacentSections() {
        val chart = listOf(ChartSpec.Practice(120, 1, 1), ChartSpec.Practice(60, 1, 2),
            ChartSpec.Rest(500), ChartSpec.Rest(1000), ChartSpec.Practice(90, 1, 3))
        val report = run(chart, 2000, 2499, 6500, 7500, 8500, 9200, 10000, 12667)
        assertEquals(2, report.maxCombo)
        assertEquals(66.66, report.score, 0.0)
        assertEquals(0, report.unmatched)
        assertEquals(4, report.outside)
        assertEquals(listOf(100.0, 100.0, null, null, 33.33), report.parts.map { it?.score })
        val last = report.parts.last()!!
        assertEquals(1.0 / 3, last.hits.first().errorMs!!, 1e-9)
        assertEquals(1, last.maxCombo)
    }

    @Test fun noStepRoundingAtRepeatingFractionsOrAfterManyChanges() {
        val track = SkiChart(List(60) { ChartSpec.Practice(90, 1, 1) })
        assertEquals(200_000_000_000L, track.durationNs)
        assertEquals(199_333_333_333L, track.parts.last().targets.single().timeNs)
        val chart = listOf(ChartSpec.Practice(90, 1, 6))
        val played = run(chart, 2700, 3367, 3933, 4600, 5466, 6134)
        assertEquals(listOf(Grade.PERFECT, Grade.GREAT, Grade.GOOD, Grade.GREAT, Grade.GOOD, Grade.MISS),
            played.parts.single()!!.hits.map { it.grade })
        assertEquals(1, played.outside)
        assertEquals(5, played.maxCombo)
    }

    @Test fun shortChartWaitsForDeliveryAtTheLastInclusiveBoundary() {
        val driver = Driver(SkiChart(listOf(ChartSpec.Practice(240, 1, 1))), start)
        driver.advance(1250)
        assertNull(driver.round.result())
        driver.tap(1050, 250)
        assertNull(driver.round.result())
        driver.advance(1301)
        assertEquals(ChartRound.State.DONE, driver.round.state)
        val result = driver.round.result()!!
        assertEquals(50.0, result.score, 0.0)
        driver.round.cancel()
        driver.round.tap(start + 1000, start + 1302)
        assertEquals(50.0, driver.round.result()!!.score, 0.0)
    }

    @Test fun earlierTapWinsEvenWhenDeliveredSecondAndIdenticalEventsDoNotStack() {
        val driver = Driver(SkiChart(listOf(ChartSpec.Practice(120, 2, 1))), start)
        driver.tap(2100)
        driver.tap(1900, 210)
        driver.tap(1900, 211)
        driver.advance(3000)
        val result = driver.round.result()!!
        assertEquals(-100.0, result.parts.single()!!.hits.single().errorMs!!, 0.0)
        assertEquals(2, result.unmatched)
        assertEquals(80.0, result.score, 0.0)
    }

    @Test fun interruptionLateFrameOrBadEventClockNeverFinishesWithAResult() {
        val chart = SkiChart(listOf(standard))
        val interruptions = listOf<(ChartRound) -> Unit>(
            { it.cancel() },
            { it.frame(start + 2251) },
            { it.frame(start + 1999) },
            { it.tap(start + 1800, start + 2051) },
            { it.tap(start + 2100, start + 2099) }
        )
        for (stop in interruptions) {
            val driver = Driver(chart, start)
            driver.tap(2000)
            stop(driver.round)
            driver.advance(11000)
            assertEquals(ChartRound.State.CANCELLED, driver.round.state)
            assertNull(driver.round.result())
        }
    }

    @Test fun longestAllowedHourDoesNotEndAtTheLastTarget() {
        val long = ChartSpec.Practice(40, 8, 120, ChartTurn.LONG, ChartSide.RIGHT)
        val driver = Driver(SkiChart(listOf(long, long, ChartSpec.Rest(600000), ChartSpec.Rest(108000))), start)
        driver.tap(6000)
        driver.tap(2_880_000)
        driver.advance(3_599_999)
        assertNull(driver.round.result())
        driver.advance(3_600_000)
        val report = driver.round.result()!!
        assertEquals(0.83, report.score, 0.0)
        assertEquals(1, report.maxCombo)
        assertNull(report.parts.last())
    }
}
