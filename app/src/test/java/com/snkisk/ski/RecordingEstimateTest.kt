package com.snkisk.ski

import com.snkisk.ski.RecordingEstimate.Notice
import org.junit.Assert.*
import org.junit.Test

class RecordingEstimateTest {
    private val all = MotionSelection.from(MotionSensors.entries)
    private fun estimate(profile: CaptureProfile) = RecordingEstimate.forProfile(profile) { true }!!

    @Test fun defaultAndDensePlansRoundEachDurationIndependently() {
        val usual = estimate(CaptureProfile())
        assertEquals(123L, usual.halfHourMiB)
        assertEquals(490L, usual.twoHoursMiB)
        val dense = estimate(CaptureProfile(Rate.HIGH, selection = all))
        assertEquals(398L, dense.halfHourMiB)
        assertEquals(1590L, dense.twoHoursMiB)
    }

    @Test fun rateScalesTheUnroundedByteCount() {
        val selection = MotionSelection.from(listOf(MotionSensors.ACCELERATION))
        for ((rate, sizes) in listOf(Rate.ECONOMY to (8L to 31L), Rate.STANDARD to (16L to 61L),
                                     Rate.HIGH to (31L to 122L))) {
            val result = estimate(CaptureProfile(rate, selection = selection))
            assertEquals(sizes.first, result.halfHourMiB)
            assertEquals(sizes.second, result.twoHoursMiB)
        }
    }

    @Test fun countsOnlySelectedAvailableSensors() {
        val pressure = MotionSensors.PRESSURE
        val result = RecordingEstimate.forProfile(CaptureProfile(Rate.HIGH, selection = all)) { it == pressure }!!
        assertEquals(26L, result.halfHourMiB)
        assertEquals(102L, result.twoHoursMiB)
        assertNull(RecordingEstimate.forProfile(CaptureProfile()) { it == MotionSensors.RAW_GYROSCOPE })
        assertNull(RecordingEstimate.forProfile(CaptureProfile(selection = all)) { false })
    }

    @Test fun unknownSpaceDoesNotBlockAndTheStartThresholdWins() {
        val dense = estimate(CaptureProfile(Rate.HIGH, selection = all))
        assertNull(dense.notice(null))
        assertNull(dense.notice(-1))
        assertEquals(Notice.BLOCKED, dense.notice(0))
        assertEquals(Notice.BLOCKED, dense.notice(127))
        assertEquals(Notice.HALF_HOUR, dense.notice(128))
        assertEquals(Notice.HALF_HOUR, dense.notice(461))
        assertEquals(Notice.TWO_HOURS, dense.notice(462))
        assertEquals(Notice.TWO_HOURS, dense.notice(1653))
        assertNull(dense.notice(1654))
        assertNull(dense.notice(Long.MAX_VALUE))
        val tiny = estimate(CaptureProfile(Rate.ECONOMY, selection = MotionSelection.from(listOf(MotionSensors.PRESSURE))))
        assertEquals(Notice.BLOCKED, tiny.notice(127))
        assertNull(tiny.notice(128))
    }
}
