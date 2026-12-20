package com.snkisk.ski

import android.hardware.SensorManager
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.sqrt

internal enum class MotionHint { QUIET, CHANGE, GRAVITY, TIMING, VALUES, COVERAGE, MISSING, SELECTION, STOPPED }

internal data class StillResult(
    val hint: MotionHint,
    val accelerationRms: Double? = null,
    val accelerationPeak: Double? = null,
    val gravityDifference: Double? = null,
    val rateRms: Double? = null,
    val ratePeak: Double? = null
)

/** Four seconds of one selected stream. The first second lets the user set the phone down. */
internal class StillWindow {
    private val samples = FloatArray(3 * CAPACITY)
    private var count = 0
    private var previous = START
    private var problem: MotionHint? = null

    fun accept(measured: Long, received: Long, accuracy: Int, values: FloatArray) {
        if (problem != null || measured < START) return
        problem = when {
            measured < previous || measured >= TrialReading.DURATION ||
                received - measured !in 0L..MAX_GAP -> MotionHint.TIMING
            count == CAPACITY || measured - previous > MAX_GAP -> MotionHint.COVERAGE
            values.size < 3 || (0..2).any { !values[it].isFinite() } ||
                accuracy !in SensorManager.SENSOR_STATUS_ACCURACY_LOW..SensorManager.SENSOR_STATUS_ACCURACY_HIGH ->
                MotionHint.VALUES
            else -> null
        }
        if (problem != null) return
        previous = measured
        values.copyInto(samples, count * 3, 0, 3)
        count++
    }

    private fun incomplete(): MotionHint? = problem ?: when {
        count < MIN_COUNT || TrialReading.DURATION - previous > MAX_GAP -> MotionHint.COVERAGE
        else -> null
    }

    private fun mean(): DoubleArray {
        val sum = DoubleArray(3)
        for (i in 0 until count * 3) sum[i % 3] += samples[i].toDouble()
        return DoubleArray(3) { sum[it] / count }
    }

    private fun deviations(center: DoubleArray): Pair<Double, Double> {
        var sum = 0.0
        var peak = 0.0
        for (i in 0 until count) {
            var square = 0.0
            for (axis in 0..2) {
                val delta = samples[3 * i + axis] - center[axis]
                square += delta * delta
            }
            sum += square
            peak = max(peak, square)
        }
        return sqrt(sum / count) to sqrt(peak)
    }

    companion object {
        private const val START = 1_000_000_000L
        private const val MAX_GAP = 250_000_000L
        private const val MIN_COUNT = 80
        private const val CAPACITY = 2048

        fun evaluate(readings: Map<MotionSensors, TrialReading>, completed: Boolean): StillResult {
            if (!completed) return StillResult(MotionHint.STOPPED)
            val acceleration = readings[MotionSensors.ACCELERATION] ?: return StillResult(MotionHint.SELECTION)
            val rate = readings[MotionSensors.GYROSCOPE] ?: return StillResult(MotionHint.SELECTION)
            for (reading in listOf(acceleration, rate)) {
                if (reading.state != TrialState.LISTENING || reading.count == 0) return StillResult(MotionHint.MISSING)
                if (reading.inconsistent || reading.early) return StillResult(MotionHint.TIMING)
                reading.window!!.incomplete()?.let { return StillResult(it) }
            }
            val motion = acceleration.window!!
            val center = motion.mean()
            val gravity = abs(sqrt(center.sumOf { it * it }) - 9.80665)
            val (scatter, impulse) = motion.deviations(center)
            val (spin, fastest) = rate.window!!.deviations(DoubleArray(3))
            // Experimental indicators for a tabletop trial. Never calibrate or gate recording.
            val hint = when {
                scatter > 0.15 || impulse > 0.6 || spin > 0.05 || fastest > 0.20 -> MotionHint.CHANGE
                gravity > 0.35 -> MotionHint.GRAVITY
                else -> MotionHint.QUIET
            }
            return StillResult(hint, scatter, impulse, gravity, spin, fastest)
        }
    }
}
