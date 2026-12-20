package com.snkisk.ski

import android.hardware.SensorManager
import org.junit.Assert.*
import org.junit.Test
import kotlin.math.sqrt

class StillWindowTest {
    private val acceleration = MotionSensors.ACCELERATION
    private val gyro = MotionSensors.GYROSCOPE
    private val good = SensorManager.SENSOR_STATUS_ACCURACY_MEDIUM
    private val start = 17_000_000_000L
    private val ms = 1_000_000L

    private fun reading(sensor: MotionSensors) =
        TrialReading(sensor, 5000).apply { state = TrialState.LISTENING }

    private fun trace(
        hz: Int = 50, omit: IntRange = IntRange.EMPTY,
        adjust: (MotionSensors, Int, FloatArray) -> Unit = { _, _, _ -> }
    ): Map<MotionSensors, TrialReading> {
        val inputs = listOf(acceleration, gyro).associateWith { reading(it) }
        for ((sensor, stream) in inputs) {
            val values = FloatArray(3)
            for (t in 0 until 5000 step (1000 / hz)) {
                if (t in omit && sensor == gyro) continue
                values.fill(0f)
                if (sensor == acceleration) {
                    values[0] = 5.88399f
                    values[2] = -7.84532f
                }
                adjust(sensor, t, values)
                val moment = start + t * ms
                stream.accept(start, moment + ms, moment, good, values)
            }
            values.fill(Float.NaN) // Android reuses the array after the listener returns.
        }
        return inputs
    }

    @Test fun setDownMovementIsIgnoredButStillIncludedInTheFiveSecondPreview() {
        for (hz in listOf(25, 50, 100)) {
            val inputs = trace(hz) { _, t, axes -> if (t < 1000) axes[0] = 20f }
            val result = StillWindow.evaluate(inputs, true)
            assertEquals(MotionHint.QUIET, result.hint)
            assertEquals(0.0, result.accelerationRms!!, 1e-6)
            assertEquals(0.0, result.gravityDifference!!, 1e-6)
            assertEquals(0.0, result.rateRms!!, 1e-6)
            assertEquals(hz * 5, inputs.getValue(acceleration).count)
            assertEquals(hz.toDouble(), inputs.getValue(gyro).measuredHz!!, 1e-6)
        }
    }

    @Test fun yawIsVisibleEvenWithConstantAcceleration() {
        for (hz in listOf(25, 50, 100)) {
            val inputs = trace(hz) { sensor, _, axes ->
                if (sensor == gyro) {
                    axes[0] = 0.06f
                    axes[2] = -0.08f
                }
            }
            val result = StillWindow.evaluate(inputs, true)
            assertEquals(MotionHint.CHANGE, result.hint)
            assertEquals(0.1, result.rateRms!!, 1e-6)
            assertEquals(0.1, result.ratePeak!!, 1e-6)
            assertEquals(0.0, result.accelerationPeak!!, 1e-6)
        }
    }

    @Test fun oneSampleImpulsesAtEitherEdgeAreNotAveragedAway() {
        for (hz in listOf(25, 50, 100)) {
            val first = trace(hz) { sensor, t, xyz -> if (sensor == acceleration && t == 1000) xyz[1] = 1f }
            val a = StillWindow.evaluate(first, true)
            assertEquals(MotionHint.CHANGE, a.hint)
            val fraction = 1.0 / (4 * hz)
            assertEquals(1.0 - fraction, a.accelerationPeak!!, 1e-6)
            assertEquals(sqrt(fraction * (1 - fraction)), a.accelerationRms!!, 1e-6)
            val last = trace(hz) { sensor, t, xyz ->
                if (sensor == gyro && t == 5000 - 1000 / hz) xyz[2] = 0.25f
            }
            val b = StillWindow.evaluate(last, true)
            assertEquals(MotionHint.CHANGE, b.hint)
            assertTrue(b.rateRms!! < 0.05)
        }
    }

    @Test fun changesInDirectionMatterEvenAtConstantMagnitude() {
        val inputs = trace { sensor, t, axes ->
            if (sensor == acceleration && t >= 3000) axes[0] = -axes[0]
        }
        val result = StillWindow.evaluate(inputs, true)
        assertEquals(MotionHint.CHANGE, result.hint)
        assertEquals(5.88399, result.accelerationRms!!, 1e-5)
    }

    @Test fun aConstantButUnphysicalVectorIsNotEvidenceOfLittleMotion() {
        val inputs = trace { sensor, _, values -> if (sensor == acceleration) values.fill(0f) }
        assertEquals(MotionHint.GRAVITY, StillWindow.evaluate(inputs, true).hint)
    }

    @Test fun gapsAtTheEdgesOrWithinEitherChannelLeaveTheResultUnknown() {
        for (missing in listOf(1000..1300, 2500..2800, 4700..5000)) {
            assertEquals(MotionHint.COVERAGE, StillWindow.evaluate(trace(omit = missing), true).hint)
        }
        assertEquals(MotionHint.COVERAGE, StillWindow.evaluate(trace(hz = 10), true).hint)
        assertEquals(MotionHint.COVERAGE, StillWindow.evaluate(trace(hz = 1000), true).hint)
    }

    @Test fun interruptedMissingAndUnselectedAreDistinctAndDoNotSurviveARetry() {
        val inputs = trace()
        assertEquals(MotionHint.STOPPED, StillWindow.evaluate(inputs, false).hint)
        assertEquals(MotionHint.SELECTION, StillWindow.evaluate(inputs - gyro, true).hint)
        for (state in TrialState.entries.filter { it != TrialState.LISTENING }) {
            inputs.getValue(acceleration).state = state
            assertEquals(MotionHint.MISSING, StillWindow.evaluate(inputs, true).hint)
        }
        assertEquals(MotionHint.MISSING, StillWindow.evaluate(trace(omit = 0..5000), true).hint)
        assertNull(reading(MotionSensors.RAW_ACCELERATION).window)
        assertEquals(MotionHint.QUIET, StillWindow.evaluate(trace(), true).hint)
    }

    @Test fun earlyReversedLateAndInvalidReadingsAreNotJudged() {
        fun test(measured: Int, received: Int, status: Int = good, values: FloatArray = FloatArray(3)): MotionHint {
            val stream = reading(gyro)
            fun moment(t: Int) = start + t * ms
            for (t in 0 until 5000 step 20) {
                if (t == 2000) stream.accept(start, moment(received), moment(measured), status, values)
                else stream.accept(start, moment(t + 1), moment(t), good, FloatArray(3))
            }
            return StillWindow.evaluate(trace() + (gyro to stream), true).hint
        }
        assertEquals(MotionHint.TIMING, test(2000, 1999))
        assertEquals(MotionHint.TIMING, test(2000, 2251))
        assertEquals(MotionHint.TIMING, test(1979, 2001))
        assertEquals(MotionHint.TIMING, test(1980, 2001))
        assertEquals(MotionHint.VALUES, test(2000, 2001, SensorManager.SENSOR_STATUS_UNRELIABLE))
        assertEquals(MotionHint.VALUES, test(2000, 2001, values = FloatArray(2)))
        assertEquals(MotionHint.VALUES, test(2000, 2001, values = floatArrayOf(0f, Float.NaN, 0f)))
    }
}
