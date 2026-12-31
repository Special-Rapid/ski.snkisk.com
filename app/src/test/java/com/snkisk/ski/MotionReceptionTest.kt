package com.snkisk.ski

import com.snkisk.ski.MotionReception.State
import java.time.Instant
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class MotionReceptionTest {
    @get:Rule val folder = TemporaryFolder()
    private val start = 9_000_000_000_001L
    private val second = 1_000_000_000L

    private fun session(vararg sensors: Pair<String, String>) =
        Session(folder.root.toPath(), start, Instant.EPOCH, true).apply {
            configure(mapOf(*sensors))
            sensorsReady(start)
        }

    private fun Session.receive(name: String, offset: Long, lag: Long = 0) {
        val values = if (name == "pressure") floatArrayOf(1000f) else floatArrayOf(1f, 0f, 0f)
        sample(name, start + offset - lag, start + offset, Instant.EPOCH.plusNanos(offset), 3, values)
    }

    @Test fun pressureAloneCannotHideMissingMotionAndRecoveryClearsTheWarning() {
        val log = session("accelerometer" to "active", "gyroscope" to "active", "pressure" to "active")
        for (name in listOf("accelerometer", "gyroscope", "pressure")) log.receive(name, 0)
        log.receive("pressure", 2 * second)
        assertEquals(State.ALL, log.reception(start + 2 * second).state)
        val later = start + 2 * second + 1
        assertEquals(State.PARTIAL, log.reception(later).state)
        assertTrue(log.state("gyroscope", later).contains("受信なし"))
        assertTrue(log.reception(later).warning)
        assertEquals(State.NONE, log.reception(start + 4 * second + 1).state)
        log.receive("accelerometer", 5 * second)
        log.receive("gyroscope", 5 * second)
        // The measurement was delayed, but its receipt is recent.
        log.receive("pressure", 5 * second, lag = 2 * second + 1)
        assertEquals(MotionReception(State.ALL), log.reception(start + 5 * second))
        assertEquals(7L, log.sampleCount())
        log.finish("stopped", start + 6 * second, Instant.EPOCH.plusSeconds(6))
        assertFalse(log.reception(start + 10 * second).warning)
    }

    @Test fun graceStartsWhenRegistrationCompletesAndNeverArrivingStreamsBecomeSilent() {
        val log = session("pressure" to "active", "gyroscope" to "active")
        log.sensorsReady(start + 4 * second)
        log.receive("pressure", 5 * second)
        val edge = start + 6 * second
        assertEquals(MotionReception(State.WAITING), log.reception(edge))
        assertTrue(log.state("gyroscope", edge).contains("受信待ち"))
        assertEquals(MotionReception(State.PARTIAL), log.reception(edge + 1))
        assertTrue(log.state("gyroscope", edge + 1).contains("受信なし"))
        log.pause(start + 7 * second)
        assertFalse(log.reception(start + 11 * second).warning)
        log.resume(start + 12 * second, Rate.HIGH) { true }
        log.sensorsReady(start + 13 * second)
        assertEquals(State.WAITING, log.reception(start + 15 * second).state)
        assertEquals(State.NONE, log.reception(start + 15 * second + 1).state)
        log.finish("stopped", start + 16 * second, Instant.EPOCH.plusSeconds(16))
    }

    @Test fun onlyRegisteredStreamsCountAndFailureIsDistinctFromSilence() {
        for (setup in listOf(emptyList(), listOf("accelerometer" to "unsupported"))) {
            val pressure = session("pressure" to "active", *setup.toTypedArray())
            pressure.receive("pressure", 3 * second)
            assertEquals(MotionReception(State.ALL), pressure.reception(start + 3 * second))
            pressure.finish("stopped", start + 4 * second, Instant.EPOCH.plusSeconds(4))
        }
        val log = session("pressure" to "active", "gyroscope" to "active", "accelerometer" to "failed")
        log.receive("pressure", 0)
        log.receive("gyroscope", 0)
        val failed = MotionReception(State.ALL, registrationFailed = true)
        assertTrue(failed.warning)
        assertEquals(failed, log.reception(start))
        log.pause(start + second)
        log.resume(start + 2 * second, Rate.STANDARD) { it == "pressure" }
        log.receive("pressure", 5 * second)
        assertEquals(failed.copy(resumeFailed = true), log.reception(start + 5 * second))
        log.pause(start + 6 * second)
        log.resume(start + 7 * second, Rate.STANDARD) { true }
        log.receive("gyroscope", 8 * second)
        log.receive("pressure", 8 * second)
        assertEquals(failed, log.reception(start + 8 * second))
        log.finish("stopped", start + 9 * second, Instant.EPOCH.plusSeconds(9))
    }

    @Test fun bothSurfacesKeepSetupAndTimingWarningsWhenReceptionChanges() {
        val timing = "測定時刻より早い受信があります。記録は続いています。"
        val partial = Progress(reception = MotionReception(State.PARTIAL), earlyReceipt = true)
        assertTrue(partial.needsLiveReview)
        assertEquals("一部のセンサーからデータが届いていません。\n$timing", partial.liveMessage(false) { timing })
        assertEquals("一部のセンサーで受信なし・時刻要確認", partial.liveMessage(true) { timing })
        val all = partial.copy(reception = MotionReception(State.ALL))
        assertTrue(all.needsLiveReview)
        assertEquals(timing, all.liveMessage(true) { timing })
        val normal = all.copy(earlyReceipt = false)
        assertFalse(normal.needsLiveReview)
        assertEquals("端末内に保存中", normal.liveMessage(false) { error("no clock issue") })
        val silent = partial.copy(reception = MotionReception(State.NONE, resumeFailed = true))
        assertEquals("センサーの受信なし・一部再開失敗・時刻要確認", silent.liveMessage(true) { timing })
        val setup = normal.copy(reception = MotionReception(State.ALL, registrationFailed = true))
        assertTrue(setup.needsLiveReview)
        assertEquals("一部のセンサーを登録できませんでした。", setup.liveMessage(false) { error("no clock issue") })
        assertFalse(Progress().needsLiveReview)
    }
}
