package com.snkisk.ski

import android.hardware.SensorManager
import org.junit.Assert.*
import org.junit.Test

class TrialReadingTest {
    private val start = 10_000_000_000L
    private val high = SensorManager.SENSOR_STATUS_ACCURACY_HIGH
    private fun reading(motion: MotionSensors = MotionSensors.GRAVITY) =
        TrialReading(motion, 5_000).apply { state = TrialState.LISTENING }

    @Test fun nominalLimitIsNotTheActualFrequency() {
        val r = reading()
        assertEquals(200.0, r.nominalHz)
        assertNull(r.measuredHz)
        r.accept(start, start + 1, start, high, floatArrayOf())
        assertNull(r.measuredHz)
        r.accept(start, start + 34_000_000, start + 20_000_000, high, floatArrayOf())
        assertEquals(50.0, r.measuredHz)
        assertEquals(2, r.count)
        assertFalse(r.early || r.inconsistent)
        for (us in listOf(null, 0, -1)) assertNull(TrialReading(MotionSensors.PRESSURE, us).nominalHz)
    }

    @Test fun onlyRegisteredSamplesInsideThePreviewWindowAreAccepted() {
        val r = reading()
        for (state in TrialState.entries.filter { it != TrialState.LISTENING }) {
            r.state = state
            r.accept(start, start, start, high, floatArrayOf())
        }
        r.state = TrialState.LISTENING
        r.accept(start, start - 1, start - 1, high, floatArrayOf())
        r.accept(start, start + TrialReading.DURATION, start, high, floatArrayOf())
        assertEquals(0, r.count)
        val last = start + TrialReading.DURATION - 1
        r.accept(start, last, last, high, floatArrayOf())
        assertEquals(1, r.count)
        assertFalse(r.inconsistent)
    }

    @Test fun preStartPostExpiryDuplicateOrReversedMeasurementsSuppressTheRate() {
        for (bad in listOf(start - 1, start + TrialReading.DURATION, start + 4, start + 3)) {
            val r = reading()
            for (m in listOf(start + 4, bad, start + 9))
                r.accept(start, start + 10, m, high, floatArrayOf())
            assertTrue(r.inconsistent)
            assertEquals(3, r.count)
            assertNull(r.measuredHz)
        }
    }

    @Test fun earlyReceiptsAndAccuracyUseDistinctEvidence() {
        val r = reading()
        r.accept(start, start, start + 5, high, floatArrayOf())
        assertEquals("高", r.quality())
        r.accept(start, start + 20_000_010, start + 20_000_005, SensorManager.SENSOR_STATUS_UNRELIABLE, floatArrayOf())
        assertTrue(r.early)
        assertFalse(r.inconsistent)
        assertEquals(50.0, r.measuredHz)
        assertEquals("信頼性が低い", r.quality())
    }

    @Test fun reusedBuffersAndMissingBiasDoNotInventReadings() {
        for ((motion, unit) in listOf(MotionSensors.RAW_ACCELERATION to "m/s²",
            MotionSensors.RAW_GYROSCOPE to "rad/s", MotionSensors.RAW_MAGNETIC to "µT")) {
            val r = reading(motion)
            val buffer = floatArrayOf(1f, -2f, 3f, 4f, 5f, 6f)
            r.accept(start, start, start, high, buffer)
            buffer.fill(77f)
            val text = r.latest()
            assertTrue(text.contains("X 1.000") && text.contains("X 4.000") && text.contains(unit))
            r.accept(start, start + 2, start + 2, high, floatArrayOf(Float.NaN, 2f, 3f))
            assertTrue(r.latest().endsWith("不明"))
            assertTrue(r.latest().startsWith("X 不明"))
            assertFalse(r.latest().contains("6.000"))
        }
    }

    @Test fun pressureAndRotationVectorsShowOnlyTheirOwnComponents() {
        fun summary(sensor: MotionSensors, vararg v: Float) = reading(sensor).apply {
            accept(start, start, start, high, v)
        }.latest()
        assertEquals("987.500 hPa", summary(MotionSensors.PRESSURE, 987.5f))
        assertFalse(summary(MotionSensors.ROTATION, 0f, 0f, 1f).contains(" W "))
        val full = summary(MotionSensors.GEOMAGNETIC, 0f, 0f, 0f, 1f, 0.3f)
        assertTrue(full.contains("W 1.000") && full.contains("0.300 rad"))
        assertFalse(summary(MotionSensors.RELATIVE, 0f, 0f, 0f, 1f, 0f).contains("方位"))
        assertFalse(summary(MotionSensors.ROTATION, 0f, 0f, 0f, 1f, -1f).contains("方位"))
    }
}
