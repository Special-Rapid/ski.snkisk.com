package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class TravelLogTest {
    @get:Rule val folder = TemporaryFolder()
    private val base = 9_777_777_777_777_777L

    @Test fun distinguishesStationaryNorthAndMissingReadings() {
        val still = TravelSample(base, base, 0f, 1.5f, 0f, 0.1f)
        assertEquals("0.0,1.5,0.0,0.1", still.values())
        val missing = TravelSample(base, base, null, 0f, null, 0f)
        assertEquals(",,,", missing.values())
        val invalid = TravelSample(base, base, -1f, 15f, 360f, 1f)
        assertEquals(",,,", invalid.values())
        assertEquals(",,,", TravelSample(base, base, Float.NaN, Float.NaN, Float.POSITIVE_INFINITY, -1f).values())
        assertEquals("7.5,,270.0,", TravelSample(base, base, 7.5f, -1f, 270f, null).values())
    }

    @Test fun rejectsOldUpdatesAndNeverRestartsAfterProviderLoss() {
        val log = TravelLog(folder.root, base)
        val point = TravelSample(base + 1, base + 3, 0f, null, null, null)
        log.record(point.copy(measuredNs = base - 1))
        log.record(point.copy(receivedNs = base - 1))
        assertEquals(0L, log.count)
        log.record(point)
        log.update(TravelState.DISABLED, base + 4)
        log.record(point)
        log.update(TravelState.RECEIVING, base + 6)
        assertEquals(1L, log.count)
        assertFalse(log.active)
        assertEquals(TravelState.DISABLED, log.state)
        assertEquals(listOf("sequence,measured_elapsed_ns,received_elapsed_ns,status," +
            "speed_mps,speed_accuracy_mps,bearing_deg,bearing_accuracy_deg", "1,1,3,ok,0.0,,,"),
            File(folder.root, "travel/travel.csv").readLines())
    }

    @Test fun noFixAndLateDeliveryDoNotDisplayPreviousSpeed() {
        val log = TravelLog(folder.root, base)
        log.tick(base + 4_999_999_999L)
        assertEquals(TravelState.WAITING, log.state)
        log.tick(base + 5_000_000_000L)
        assertEquals(TravelState.SILENT, log.state)
        val point = TravelSample(base + 6_000_000_000L, base + 6_001_000_000L, 1f, 1f, 90f, 5f)
        log.record(point)
        assertTrue(log.message.contains("1.0 m/s"))
        log.tick(point.receivedNs + 5_000_000_000L)
        assertEquals(TravelState.SILENT, log.state)
        assertFalse(log.message.contains("m/s"))
        log.update(TravelState.STOPPED, base + 12_000_000_000L)
        log.record(point)
        assertEquals(1L, log.count)
        assertEquals(listOf("waiting", "silent", "receiving", "silent", "stopped"),
            File(folder.root, "travel/travel-events.csv").readLines().drop(1).map { it.split(",")[1] })
    }

    @Test fun aPauseStopsUpdatesAndResumingCannotReplayTheLastFix() {
        val log = TravelLog(folder.root, base)
        fun sample(at: Long, received: Long = at) {
            log.record(TravelSample(base + at, base + received, 1f, 0.2f, null, null))
        }
        sample(1)
        log.update(TravelState.PAUSED, base + 2)
        sample(3)
        log.tick(base + 9_000_000_000L)
        assertFalse(log.active)
        assertEquals(TravelState.PAUSED, log.state)
        val restart = 10_000_000_000L
        log.update(TravelState.WAITING, base + restart)
        sample(4, restart)
        log.tick(base + restart + 1)
        assertEquals(TravelState.WAITING, log.state)
        assertEquals(1L, log.count)
        assertFalse(log.message.contains("m/s"))
        sample(restart + 2)
        assertEquals(2L, log.count)
        assertEquals(TravelState.RECEIVING, log.state)
        log.update(TravelState.PAUSED, base + restart + 3)
        log.update(TravelState.DENIED, base + restart + 4)
        log.update(TravelState.WAITING, base + restart + 5)
        sample(restart + 6)
        assertEquals(2L, log.count)
        assertEquals(TravelState.DENIED, log.state)
        assertEquals(listOf("waiting", "receiving", "paused", "waiting", "receiving", "paused", "denied"),
            File(folder.root, "travel/travel-events.csv").readLines().drop(1).map { it.split(",")[1] })
    }

    @Test fun unusualMeasurementOrderIsRetainedWithFlags() {
        val log = TravelLog(folder.root, base)
        for (offset in listOf(5, 5, 3, 19)) {
            log.record(TravelSample(base + offset, base + 8, null, null, null, null))
        }
        assertEquals(listOf("ok", "duplicate", "reversed", "early_receipt"),
            File(folder.root, "travel/travel.csv").readLines().drop(1).map { it.split(",")[3] })
    }
}
