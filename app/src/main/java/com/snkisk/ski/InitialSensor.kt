package com.snkisk.ski

import android.hardware.Sensor
import org.json.JSONObject

/** Declarations of the first successfully registered sensor, in Android units. */
internal data class InitialSensor(
    val reportingMode: Int?,
    val minDelayUs: Int?,
    val maxDelayUs: Int?,
    val fifoReservedEvents: Int?,
    val fifoMaxEvents: Int?,
    val maximumRange: Float? = null,
    val resolution: Float? = null
) {
    fun json() = JSONObject().apply {
        put("reporting_mode", reportingMode ?: JSONObject.NULL)
        put("min_delay_us", minDelayUs ?: JSONObject.NULL)
        put("max_delay_us", maxDelayUs ?: JSONObject.NULL)
        put("fifo_reserved_events", fifoReservedEvents ?: JSONObject.NULL)
        put("fifo_max_events", fifoMaxEvents ?: JSONObject.NULL)
        // Match the decimal representation of the CSV. Widening the binary Float directly
        // can turn a sample equal to the declared range into one just below it.
        maximumRange?.let { put("maximum_range", it.toString().toDouble()) }
        resolution?.let { put("resolution", it.toString().toDouble()) }
    }

    fun withMeasurements(motion: MotionSensors, maximum: () -> Float, increment: () -> Float): InitialSensor {
        if (motion != MotionSensors.ACCELERATION && motion != MotionSensors.GYROSCOPE) return this
        return copy(maximumRange = positive(maximum), resolution = positive(increment))
    }

    companion object {
        fun read(sensor: Sensor, motion: MotionSensors) = read(
            { sensor.reportingMode }, { sensor.minDelay }, { sensor.maxDelay },
            { sensor.fifoReservedEventCount }, { sensor.fifoMaxEventCount }
        ).withMeasurements(motion, { sensor.maximumRange }, { sensor.resolution })

        fun read(mode: () -> Int, min: () -> Int, max: () -> Int, reserved: () -> Int, capacity: () -> Int) =
            InitialSensor(field(mode), field(min), field(max), field(reserved), field(capacity))

        // A driver may expose only some properties. Do not catch registration or file errors here.
        private fun <T> field(query: () -> T) = try { query() } catch (_: RuntimeException) { null }

        private fun positive(query: () -> Float) = field(query)?.takeIf { it.isFinite() && it > 0f }
    }
}
