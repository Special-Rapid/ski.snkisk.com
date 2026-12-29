package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.time.Instant
import java.util.concurrent.CancellationException

class WaveTest {
    @get:Rule val folder = TemporaryFolder()
    private val accel = MotionSensors.ACCELERATION
    private val gyro = MotionSensors.GYROSCOPE
    private val start = 9_000_000_000L
    private val ms = 1_000_000L

    private fun session(): Session {
        val selection = MotionSelection.from(listOf(accel, gyro))
        return Session(folder.root.toPath(), start, Instant.EPOCH, false,
            CaptureProfile(Rate.HIGH, selection = selection)).apply {
            configure(mapOf("accelerometer" to "active", "gyroscope" to "active"))
        }
    }

    private fun Session.put(t: Int, x: Float = 0f, received: Int = t, sensor: MotionSensors = accel) {
        sample(sensor.stream, start + t * ms, start + received * ms, Instant.EPOCH.plusMillis(received.toLong()),
            3, floatArrayOf(x, 2f, -1f))
    }

    private fun Session.close(t: Int, reason: String = "stopped"): SessionQuality {
        finish(reason, start + t * ms, Instant.EPOCH.plusMillis(t.toLong()))
        return SessionQuality.read(dir.toFile())
    }

    private fun Session.file(name: String = "accelerometer.csv") = dir.resolve(name).toFile()

    @Test fun oneColumnPreservesBothExtremesAndTheOrderOfSamples() {
        val s = session()
        listOf(0f, 8f, 2f, -5f, 4f).forEachIndexed { i, x -> s.put(10 * i, x) }
        val report = s.close(100)
        assertEquals(listOf(accel), report.waveChoices())
        val wave = WaveIndex.open(report, accel, 1).overview
        assertEquals(5, wave.samples)
        assertEquals(listOf(0f, 8f, -5f, 4f), wave.axes.first().columns.single().points.map { it.value })
        assertEquals(-5f, wave.axes[0].minimum)
        assertEquals(8f, wave.axes[0].maximum)
        assertEquals(2f, wave.axes[1].maximum)
        assertEquals(-1f, wave.axes[2].minimum)
        assertThrows(IllegalArgumentException::class.java) { WaveIndex.open(report, gyro, 10) }
    }

    @Test fun evenAShortPauseBreaksOneColumnAndTheEndCanBePaused() {
        val s = session()
        s.put(10)
        s.pause(start + 20 * ms)
        s.resume(start + 30 * ms, Rate.HIGH) { it != "gyroscope" }
        s.put(30, 9f)
        s.pause(start + 50 * ms)
        val trace = WaveIndex.open(s.close(500), accel, 1).overview
        assertEquals(1, trace.breaks)
        assertEquals(0, trace.gaps)
        assertEquals(2, trace.pauses.size)
        assertEquals(500 * ms, trace.pauses.last().end)
        assertEquals(listOf(true, true), trace.axes.first().columns.map { it.startsRun })
    }

    @Test fun missingNumbersAndLongIntervalsAreSeparateAndNeverBridged() {
        val s = session()
        for (t in listOf(0, 10, 20, 270, 521)) s.put(t)
        val report = s.close(600)
        val file = s.file()
        val lines = file.readLines().toMutableList()
        lines.removeAt(2)
        file.writeText(lines.joinToString("\n", postfix = "\n"))
        val wave = WaveIndex.open(report, accel, 1).overview
        assertEquals(1, wave.missing)
        assertEquals(1, wave.gaps)
        assertEquals(2, wave.breaks)
        assertEquals(3, wave.axes.first().columns.size)
        assertEquals(4, wave.samples)
    }

    private fun assertPageTotals(index: WaveIndex) {
        val pages = (0 until index.pageCount).map(index::page)
        assertNull(index.overview.leading)
        assertEquals(index.overview.samples, pages.sumOf { it.samples })
        assertEquals(index.overview.gaps, pages.sumOf { it.gaps } + pages.count { it.leading?.gap == true })
        assertEquals(index.overview.missing, pages.sumOf { it.missing + (it.leading?.missing ?: 0) })
    }

    @Test fun crossingTheBoundaryCountsOnlyAboveTheLimitAndOnlyOnTheLaterPage() {
        for (delta in listOf(0L, 1L)) {
            val s = session()
            val t = PAGE_NS - GAP_NS - delta
            s.sample(accel.stream, start + t, start + t, Instant.EPOCH.plusNanos(t), 3, FloatArray(3))
            s.put(10_000)
            s.put(10_500)
            val index = WaveIndex.open(s.close(20_000), accel, 1)
            val warning = if (delta == 0L) null else WaveBoundary(false, true, 0)
            assertNull(index.page(0).leading)
            val later = index.page(1)
            assertEquals(warning, later.leading)
            assertEquals(2, later.samples)
            assertEquals(1, later.gaps)
            assertEquals(1, later.breaks)
            assertPageTotals(index)
        }
    }

    @Test fun longGapAndSkippedNumbersCanSpanEmptyPagesAndEndOnTheLastBoundary() {
        val s = session()
        for (t in listOf(9_900, 9_910, 9_920, 40_000)) s.put(t)
        val report = s.close(40_000)
        val lines = s.file().readLines()
        s.file().writeText((lines.take(2) + lines.last()).joinToString("\n", postfix = "\n"))
        val index = WaveIndex.open(report, accel, 60)
        assertEquals(4, index.pageCount)
        for (i in 1..2) {
            assertNull(index.page(i).leading)
            assertEquals(0, index.page(i).samples)
        }
        val last = index.page(3)
        assertEquals(WaveBoundary(false, true, 2), last.leading)
        assertEquals(1, last.samples)
        assertEquals(0, last.gaps)
        assertEquals(0, last.breaks)
        assertEquals(0, last.missing)
        assertPageTotals(index)
    }

    @Test fun delayedFirstSampleOnlyReportsEvidenceFromTheOverview() {
        val s = session()
        s.put(20_010)
        s.put(20_020)
        val report = s.close(25_000)
        val intact = WaveIndex.open(report, accel, 2)
        assertNull(intact.page(2).leading)
        assertPageTotals(intact)
        val lines = s.file().readLines()
        s.file().writeText(lines.first() + "\n" + lines.last() + "\n")
        val skipped = WaveIndex.open(report, accel, 2)
        assertEquals(WaveBoundary(true, false, 1), skipped.page(2).leading)
        assertPageTotals(skipped)
    }

    @Test fun spanningAPauseNeedsAnActiveGapToShowAWarning() {
        for (after in listOf(250, 251)) {
            val s = session()
            s.put(9_970)
            s.pause(start + 9_980 * ms)
            s.resume(start + 20_000 * ms, Rate.HIGH) { true }
            s.put(20_000 + after)
            val index = WaveIndex.open(s.close(25_000), accel, 2)
            assertNull(index.page(1).leading)
            val warning = if (after == 250) null else WaveBoundary(false, true, 0)
            assertEquals(warning, index.page(2).leading)
            assertEquals(1, index.overview.breaks)
            assertPageTotals(index)
        }
    }

    @Test fun aResumeBeforeTheFirstSampleCanExposeAnActiveGap() {
        val s = session()
        s.pause(start + 5 * ms)
        s.resume(start + 20_000 * ms, Rate.HIGH) { true }
        s.put(20_251)
        val index = WaveIndex.open(s.close(25_000), accel, 20)
        assertEquals(WaveBoundary(true, true, 0), index.page(2).leading)
        assertPageTotals(index)
    }

    @Test fun indexedWindowsNeverReuseASampleAtABoundary() {
        val s = session()
        for (t in listOf(10_000, 10_010, 39_999, 40_000)) s.put(t, t / 1000f)
        val index = WaveIndex.open(s.close(40_000), accel, 80)
        assertEquals(4, index.pageCount)
        assertTrue(index.page(0).axes.isEmpty())
        assertEquals(2, index.page(1).samples)
        assertEquals(0, index.page(2).samples)
        assertEquals(2, index.page(3).samples)
        assertEquals(40f, index.page(3).axes[0].maximum)
        assertEquals(index.overview.samples, (0 until index.pageCount).sumOf { index.page(it).samples })
        s.file().appendText("changed")
        assertThrows(IllegalArgumentException::class.java) { index.page(1) }
    }

    @Test fun emptyTailAfterAutomaticStopJoinsTheLastPageWithoutLosingTimeOrPauses() {
        val limit = RecordingWindow.LIMIT_MS * ms
        for (extra in listOf(1L, 5_680_808L, GAP_NS)) {
            val s = session()
            s.put(10)
            s.put(7_190_000)
            s.pause(start + limit - ms)
            s.finish("time_limit", start + limit + extra, Instant.EPOCH.plusNanos(limit + extra))
            val index = WaveIndex.open(SessionQuality.read(s.dir.toFile()), accel, 90)
            assertEquals(720, index.pageCount)
            assertEquals(extra, index.emptyTailNs)
            val last = index.page(719)
            assertEquals(limit - PAGE_NS, last.start)
            assertEquals(limit + extra, last.end)
            assertEquals(last.end, index.bounds(719).end)
            assertEquals(1, last.samples)
            assertEquals(ms + extra, last.pausedNs)
            assertEquals(WaveBoundary(false, true, 0), last.leading)
            assertPageTotals(index)
            assertEquals(index.overview.samples, (0 until index.pageCount).sumOf { index.page(it).samples })
            assertThrows(IllegalArgumentException::class.java) { index.page(720) }
        }
    }

    @Test fun exactLimitBoundaryReadingsLongOverrunsAndManualStopsKeepTheirOriginalIntervals() {
        val limit = RecordingWindow.LIMIT_MS * ms
        for ((reason, extra) in listOf("time_limit" to 0L, "time_limit" to GAP_NS + 1L,
            "time_limit" to ms, "stopped" to ms)) {
            val s = session()
            s.put(7_199_990)
            s.put(7_200_000, sensor = gyro)
            s.finish(reason, start + limit + extra, Instant.EPOCH.plusNanos(limit + extra))
            val report = SessionQuality.read(s.dir.toFile())
            val index = WaveIndex.open(report, gyro, 90)
            assertEquals(if (extra == 0L) 720 else 721, index.pageCount)
            assertEquals(0L, index.emptyTailNs)
            assertEquals(1, index.page(index.pageCount - 1).samples)
            val other = WaveIndex.open(report, accel, 90)
            val merged = reason == "time_limit" && extra == ms
            assertEquals(if (extra == 0L || merged) 720 else 721, other.pageCount)
            assertEquals(if (merged) ms else 0L, other.emptyTailNs)
            assertEquals(limit + extra, other.bounds(other.pageCount - 1).end)
        }
    }

    @Test fun emptyPagesIdentifyFullPartialAndAbsentPauses() {
        val s = session()
        s.put(10)
        s.pause(start + 11000 * ms)
        s.resume(start + 30000 * ms, Rate.HIGH) { true }
        val index = WaveIndex.open(s.close(40000), accel, 60)
        assertEquals(9_000 * ms, index.page(1).pausedNs)
        assertEquals(PAGE_NS, index.page(2).pausedNs)
        assertEquals(0L, index.page(3).pausedNs)
        for (i in 1..3) assertTrue(index.page(i).axes.isEmpty())
    }

    @Test fun oldRecordWithoutPauseSummaryOrEventsStillOpens() {
        val s = session()
        s.put(5, 4f, received = 4)
        s.close(100)
        val end = s.file("end.json")
        val fields = org.json.JSONObject(end.readText())
        for (key in listOf("pause_count", "paused_ns", "rate_changes", "final_requested_hz")) fields.remove(key)
        end.writeText(fields.toString())
        s.file("events.csv").delete()
        val trace = WaveIndex.open(SessionQuality.read(s.dir.toFile()), accel, 20).overview
        assertEquals(1, trace.early)
        assertEquals(1, trace.axes[0].columns.single().points.size)
    }

    @Test fun invalidTimesIncompleteRecordsAndConflictingEventsFailClosed() {
        for ((t, receipt) in listOf(4 to 20, 10 to 20, 20 to 9, 210 to 210)) {
            val s = session()
            s.put(10)
            s.put(t, received = receipt)
            val report = s.close(200)
            assertThrows(WaveTiming::class.java) { WaveIndex.open(report, accel, 5) }
        }
        val interrupted = session().apply { put(2) }.close(100, "interrupted")
        assertTrue(interrupted.waveChoices().isEmpty())
        val s = session()
        s.put(10)
        val report = s.close(200)
        s.file("events.csv").appendText("11000000,pause\n")
        assertThrows(IllegalArgumentException::class.java) { WaveIndex.open(report, accel, 30) }
    }

    @Test fun lateDeliveryAcrossAPauseIsNotConnected() {
        val s = session()
        s.put(10, received = 25)
        s.pause(start + 20 * ms)
        val report = s.close(100)
        assertThrows(WaveTiming::class.java) { WaveIndex.open(report, accel, 100) }
    }

    @Test fun truncationBadValuesAndWrongStreamAreRejected() {
        val s = session()
        s.put(1)
        val report = s.close(100)
        val csv = s.file()
        val original = csv.readText()
        for (bad in listOf(original.dropLast(1), original.lineSequence().first() + "\n",
                original.replace("0.0 2.0", "NaN 2.0"), original.replace(",accelerometer,", ",gyroscope,"),
                original + "0".repeat(2000))) {
            csv.writeText(bad)
            assertThrows(IllegalArgumentException::class.java) { WaveIndex.open(report, accel, 80) }
        }
    }

    @Test fun twoHoursAt100HzUseAtMostOneColumnPerPixelWithoutBreaks() {
        val chart = WaveBuilder(0, 7_200_000 * ms, 280, emptyList())
        val vector = FloatArray(3)
        for (i in 0 until 720_000) {
            vector[1] = if (i == 344_019) 7f else 0f
            chart.add(i * 10 * ms, i * 10 * ms, i + 1, vector)
        }
        val result = chart.finish()
        assertEquals(720_000, result.samples)
        assertEquals(7f, result.axes[1].maximum)
        assertEquals(280, result.axes[1].columns.size)
        assertEquals(0, result.breaks)
    }

    @Test fun excessiveBreaksAndCancelledReadsNeverPublishAPartialResult() {
        val chart = WaveBuilder(0, 1000_000 * ms, 1, emptyList())
        assertThrows(WaveLimit::class.java) {
            for (i in 0..2050) chart.add(i * 300 * ms, i * 300 * ms, i + 1, FloatArray(3))
        }
        val report = session().apply { put(1) }.close(10)
        try {
            Thread.currentThread().interrupt()
            assertThrows(CancellationException::class.java) { WaveIndex.open(report, accel, 1) }
        } finally {
            Thread.interrupted()
        }
    }
}
