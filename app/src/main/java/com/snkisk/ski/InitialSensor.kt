package com.snkisk.ski

import android.hardware.Sensor
import org.json.JSONObject

/** Timing declarations of the first successfully registered sensor, in Android units. */
internal data class InitialSensor(
    val reportingMode: Int?,
    val minDelayUs: Int?,
    val maxDelayUs: Int?,
    val fifoReservedEvents: Int?,
    val fifoMaxEvents: Int?
) {
    fun json() = JSONObject().apply {
        put("reporting_mode", reportingMode ?: JSONObject.NULL)
        put("min_delay_us", minDelayUs ?: JSONObject.NULL)
        put("max_delay_us", maxDelayUs ?: JSONObject.NULL)
        put("fifo_reserved_events", fifoReservedEvents ?: JSONObject.NULL)
        put("fifo_max_events", fifoMaxEvents ?: JSONObject.NULL)
    }

    companion object {
        fun read(sensor: Sensor) = read(
            { sensor.reportingMode }, { sensor.minDelay }, { sensor.maxDelay },
            { sensor.fifoReservedEventCount }, { sensor.fifoMaxEventCount }
        )

        fun read(mode: () -> Int, min: () -> Int, max: () -> Int, reserved: () -> Int, capacity: () -> Int) =
            InitialSensor(field(mode), field(min), field(max), field(reserved), field(capacity))

        // A driver may expose only some properties. Do not catch registration or file errors here.
        private fun field(query: () -> Int) = try { query() } catch (_: RuntimeException) { null }
    }
}
