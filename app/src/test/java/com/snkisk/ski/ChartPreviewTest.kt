package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class ChartPreviewTest {
    private val example = SkiChart(listOf(ChartSpec.Practice(120, 2, 8)))
    private val first = SkiChart(listOf(ChartSpec.Practice(90, 1, 4)))
    private val second = SkiChart(listOf(ChartSpec.Practice(100, 1, 3)))
    private val preview = ChartPreview(example)

    private class Source : ChartRequest {
        lateinit var reply: (ChartRead) -> Unit
        var cancelled = false
        override fun start(complete: (ChartRead) -> Unit) { reply = complete }
        override fun cancel() {
            cancelled = true
            reply(ChartRead.Problem.CANCELLED)
        }
    }

    private fun open(chart: SkiChart) {
        val source = Source()
        preview.choose(source)
        source.reply(ChartRead.Loaded(chart))
    }

    @Test fun targetDisplayAgreesWithPcPreviewAtHalfMillisecondEdges() {
        val targets = SkiChart(listOf(ChartSpec.Practice(192, 1, 6))).parts.first().targets
        assertEquals(listOf(1250L, 1562L, 1875L, 2188L, 2500L, 2812L),
            targets.map { previewMillis(it.timeNs) })
        assertEquals(60_000L, previewMillis(59_999_999_999))
        assertEquals(3_600_000L, previewMillis(3_600_000_000_000))
    }

    @Test fun onlyTheCurrentSelectionCanReplaceThePreviousPlan() {
        open(first)
        preview.expanded = 0
        val slow = Source()
        preview.choose(slow)
        assertSame(first, preview.chart)
        assertTrue(preview.loading)
        val newest = Source()
        preview.choose(newest)
        assertTrue(slow.cancelled)
        slow.reply(ChartRead.Loaded(example))
        assertSame(first, preview.chart)
        assertTrue(preview.loading)
        assertNull(preview.problem)
        newest.reply(ChartRead.Loaded(second))
        assertSame(second, preview.chart)
        assertNull(preview.expanded)
        assertFalse(preview.isExample)
        assertFalse(preview.loading)
        slow.reply(ChartRead.Problem.TIMEOUT)
        newest.reply(ChartRead.Problem.OPEN)
        assertNull(preview.problem)
    }

    @Test fun failedCancelledOrTimedOutReadsKeepTheSelectedChartAndSection() {
        open(first)
        preview.expanded = 0
        for (problem in ChartRead.Problem.entries) {
            val source = Source()
            preview.choose(source)
            source.reply(problem)
            source.reply(ChartRead.Loaded(second))
            assertSame(first, preview.chart)
            assertEquals(0, preview.expanded)
            assertFalse(preview.loading)
            assertEquals(problem, preview.problem)
        }
        preview.useExample()
        assertTrue(preview.isExample)
        assertNull(preview.expanded)
        assertNull(preview.problem)
    }

    @Test fun detachingDuringARotationDeliversOnlyToTheReplacementScreen() {
        var old = 0
        var current = 0
        preview.changed = { old++ }
        val source = Source()
        preview.choose(source)
        preview.changed = null
        preview.changed = { current++ }
        source.reply(ChartRead.Loaded(first))
        assertEquals(1, old)
        assertEquals(1, current)
        assertSame(first, preview.chart)
        val pending = Source()
        preview.choose(pending)
        preview.changed = null
        preview.discard()
        assertTrue(pending.cancelled)
        pending.reply(ChartRead.Loaded(second))
        assertEquals(2, current)
        assertSame(first, preview.chart)
    }

    @Test fun usersCanCancelAndChooseAgainWithoutWaitingForTheOldProvider() {
        val source = Source()
        preview.choose(source)
        preview.failed(ChartRead.Problem.CANCELLED)
        assertTrue(source.cancelled)
        assertFalse(preview.loading)
        assertTrue(preview.isExample)
        open(second)
        source.reply(ChartRead.Loaded(first))
        assertSame(second, preview.chart)
        assertNull(preview.problem)
    }
}
