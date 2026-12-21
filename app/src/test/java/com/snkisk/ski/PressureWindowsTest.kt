package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.nio.file.Files
import java.time.Instant

class PressureWindowsTest {
    @get:Rule val folder = TemporaryFolder()
    private val second = 1_000_000_000L
    private val base = (1L shl 53) + 123

    private fun PressureWindows.feed(ns: Long, hPa: Float) =
        add(ns, ns, "ok", 3, floatArrayOf(hPa))

    private fun PressureWindows.rise(offset: Long = 0) {
        repeat(6) { i -> feed(offset + i * second, if (i < 3) 1013.25f else 1012.25f) }
    }

    @Test fun agreesWithOfflineWindowsAndDiscardsAnOutlierInEachWindow() {
        val estimate = PressureWindows()
        listOf(1013.25f, 1080f, 1013.25f, 1012.25f, 501f, 1012.25f).forEachIndexed { i, p ->
            estimate.feed(base + i * second, p)
            if (i < 5) assertNull(estimate.current(base + i * second))
        }
        val change = estimate.current(base + 5 * second)!!
        assertEquals(8.33, change.meters, 0.005)
        assertEquals(8, change.roundedMeters)
        assertEquals(base, change.referenceNs)
        assertEquals(base + 5 * second, change.measuredNs)
        assertNull(estimate.current(base + 5 * second - 1))
        assertNotNull(estimate.current(base + 7 * second))
        assertNull(estimate.current(base + 7 * second + 1))
        estimate.reset()
        repeat(6) { i -> estimate.feed(i * second, if (i < 3) 1001.25f else 1002.25f) }
        assertEquals(-8.40, estimate.current(5 * second)!!.meters, 0.005)
        assertEquals(-8, estimate.current(5 * second)!!.roundedMeters)
    }

    @Test fun takesBothMiddleValuesOfEvenSizedWindows() {
        val estimate = PressureWindows()
        listOf(1012f, 1080f, 1014f, 400f, 1013f, 1013f, 1013f, 1013f).forEachIndexed { i, p ->
            estimate.feed(i * 750_000_000L, p)
        }
        assertEquals(0.0, estimate.current(5_250_000_000L)!!.meters, 0.0)
    }

    @Test fun malformedSamplesAndUnreliableTimeClearEarlierResults() {
        fun rejects(time: Long = 6 * second, received: Long = time, status: String = "ok",
                    accuracy: Int = 3, values: FloatArray = floatArrayOf(1010f)) {
            val estimate = PressureWindows()
            estimate.rise()
            assertNotNull(estimate.current(5 * second))
            estimate.add(time, received, status, accuracy, values)
            assertNull(estimate.current(6 * second))
            estimate.rise(10 * second)
            assertEquals(10 * second, estimate.current(15 * second)!!.referenceNs)
        }
        rejects(time = -1)
        rejects(time = 5 * second)
        rejects(received = 6 * second - 1)
        rejects(received = 8 * second + 1)
        rejects(status = "clock_mismatch")
        rejects(status = "reversed")
        rejects(accuracy = 0)
        rejects(accuracy = 4)
        rejects(values = floatArrayOf())
        rejects(values = floatArrayOf(1013f, 1013f))
        for (p in listOf(Float.NaN, Float.POSITIVE_INFINITY, 299f, 1101f)) rejects(values = floatArrayOf(p))
    }

    @Test fun gapsAndReferenceAgeStartFreshWindows() {
        val estimate = PressureWindows()
        estimate.rise()
        val next = 7 * second + 1
        estimate.rise(next)
        assertEquals(next, estimate.current(next + 5 * second)!!.referenceNs)
        for (i in 6..299) estimate.feed(next + i * second, 1012.25f)
        assertEquals(next, estimate.current(next + 299 * second)!!.referenceNs)
        assertNull(estimate.current(next + 300 * second))
        estimate.rise(next + 300 * second)
        assertEquals(next + 300 * second, estimate.current(next + 305 * second)!!.referenceNs)
    }

    @Test fun lateOrNonMonotonicDeliveryCannotJoinReadings() {
        val estimate = PressureWindows()
        estimate.rise()
        estimate.add(6 * second, 7 * second + 1, "gap", 1, floatArrayOf(1013f))
        assertNull(estimate.current(7 * second + 1))
        estimate.add(7 * second, 7 * second, "ok", 2, floatArrayOf(1013f))
        estimate.rise(8 * second)
        assertEquals(8 * second, estimate.current(13 * second)!!.referenceNs)
    }

    @Test fun excessiveCadenceOnlyDisablesTheEstimateForThisRecording() {
        val session = Session(folder.root.toPath(), base, Instant.EPOCH, false)
        session.configure(mapOf("pressure" to "active"))
        repeat(1026) { i ->
            val t = i * 1_000_000L
            session.sample("pressure", base + t, base + t, Instant.EPOCH.plusNanos(t), 3, floatArrayOf(1013f))
        }
        assertFalse(session.estimatingHeight())
        session.pause(base + 2 * second)
        session.resume(base + 3 * second, Rate.STANDARD) { true }
        assertFalse(session.estimatingHeight())
        session.finish("stopped", base + 4 * second, Instant.EPOCH.plusSeconds(4))
        assertEquals(1026L, session.sampleCount())
        assertEquals(1027, Files.readAllLines(session.dir.resolve("pressure.csv")).size)
    }

    @Test fun onlyCurrentActivePressureCanPublishAndTheArchiveStaysRaw() {
        val session = Session(folder.root.toPath(), base, Instant.EPOCH, false)
        session.configure(mapOf("pressure" to "active", "gravity" to "active"))
        fun sample(i: Int) {
            val t = base + i * second
            session.sample("pressure", t, t, Instant.EPOCH.plusSeconds(i.toLong()), 3,
                floatArrayOf(if (i < 3) 1013.25f else 1012.25f))
        }
        assertTrue(session.estimatingHeight())
        repeat(6, ::sample)
        assertEquals(8, session.heightChange(base + 5 * second)!!.roundedMeters)
        session.pause(base + 6 * second)
        assertFalse(session.estimatingHeight())
        assertNull(session.heightChange(base + 6 * second))
        session.resume(base + 7 * second, Rate.STANDARD) { it == "gravity" }
        sample(7)
        assertFalse(session.estimatingHeight())
        session.pause(base + 8 * second)
        session.resume(base + 9 * second, Rate.HIGH) { true }
        assertTrue(session.estimatingHeight())
        for (i in 9..13) {
            sample(i)
            assertNull(session.heightChange(base + i * second))
        }
        sample(14)
        val change = session.heightChange(base + 14 * second)!!
        assertEquals(0, change.roundedMeters)
        assertEquals(9 * second, change.referenceNs)
        session.finish("stopped", base + 15 * second, Instant.EPOCH.plusSeconds(15))
        assertFalse(session.estimatingHeight())
        assertNull(session.heightChange(base + 15 * second))
        val rows = Files.readAllLines(session.dir.resolve("pressure.csv"))
        assertEquals(13, rows.size)
        assertTrue(rows[0].endsWith("accuracy,status,values_native"))
        assertTrue(rows[1].endsWith(",3,ok,1013.25"))
        assertTrue(rows.last().endsWith(",3,gap,1012.25"))
        assertFalse(session.dir.toFile().list()!!.any { "height" in it })
    }

    @Test fun noPressureStreamDoesNotOfferAnEstimate() {
        for (states in listOf(mapOf("gravity" to "active"),
                mapOf("gravity" to "active", "pressure" to "unsupported"))) {
            val session = Session(folder.root.toPath(), base, Instant.EPOCH, false)
            session.configure(states)
            assertFalse(session.estimatingHeight())
            assertNull(session.heightChange(base + second))
            session.finish("stopped", base + second, Instant.EPOCH.plusSeconds(1))
            assertFalse(Files.exists(session.dir.resolve("pressure.csv")))
        }
    }
}
