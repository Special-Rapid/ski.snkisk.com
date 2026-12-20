package com.snkisk.ski

import android.hardware.SensorManager
import java.util.Locale

internal enum class TrialState { READY, LISTENING, UNAVAILABLE, DENIED, FAILED }

/** One in-memory preview. No timestamps, hardware IDs or values leave this screen. */
internal class TrialReading(val sensor: MotionSensors, val minimumUs: Int?) {
    val window = when (sensor) {
        MotionSensors.ACCELERATION, MotionSensors.GYROSCOPE -> StillWindow()
        else -> null
    }
    var state = TrialState.READY
    var count = 0
        private set
    var early = false
        private set
    var inconsistent = false
        private set
    private var firstNs = 0L
    private var lastNs = 0L
    private var accuracy: Int? = null
    private val components = FloatArray(6)
    private var size = 0

    val nominalHz get() = minimumUs?.takeIf { it > 0 }?.let { 1_000_000.0 / it }
    val measuredHz get() = if (count >= 2 && !inconsistent)
        (count - 1) * 1e9 / (lastNs - firstNs) else null

    fun accept(start: Long, received: Long, measured: Long, status: Int, values: FloatArray) {
        if (state != TrialState.LISTENING || received - start !in 0L until DURATION) return
        if (measured < start || measured - start >= DURATION || (count > 0 && measured <= lastNs)) {
            inconsistent = true
        }
        if (measured > received) early = true
        if (count++ == 0) firstNs = measured
        lastNs = measured
        accuracy = status
        window?.accept(measured - start, received - start, status, values)
        // SensorEvent and its buffer can be reused immediately after the callback.
        size = minOf(components.size, values.size)
        values.copyInto(components, endIndex = size)
    }

    fun quality() = when (accuracy) {
        SensorManager.SENSOR_STATUS_ACCURACY_HIGH -> "高"
        SensorManager.SENSOR_STATUS_ACCURACY_MEDIUM -> "中"
        SensorManager.SENSOR_STATUS_ACCURACY_LOW -> "低"
        SensorManager.SENSOR_STATUS_UNRELIABLE -> "信頼性が低い"
        else -> "不明"
    }

    fun latest(): String {
        fun value(i: Int) = if (i >= size || !components[i].isFinite()) "不明"
            else String.format(Locale.ROOT, "%.3f", components[i])
        fun axes(offset: Int = 0) = "X ${value(offset)}   Y ${value(offset + 1)}   Z ${value(offset + 2)}"
        fun raw(unit: String, label: String): String {
            val bias = if (size == 6) axes(3) else "不明"
            return "${axes()} $unit\n$label  $unit\n$bias"
        }
        return when (sensor) {
            MotionSensors.PRESSURE -> "${value(0)} hPa"
            MotionSensors.GYROSCOPE -> "${axes()} rad/s"
            MotionSensors.MAGNETIC -> "${axes()} µT"
            MotionSensors.RAW_ACCELERATION -> raw("m/s²", "推定バイアス")
            MotionSensors.RAW_GYROSCOPE -> raw("rad/s", "推定ドリフト")
            MotionSensors.RAW_MAGNETIC -> raw("µT", "推定オフセット")
            MotionSensors.ROTATION, MotionSensors.RELATIVE, MotionSensors.GEOMAGNETIC -> {
                val scalar = if (size >= 4) "   W ${value(3)}" else ""
                val heading = if (sensor != MotionSensors.RELATIVE && size >= 5 && components[4] >= 0f)
                    "\n方位精度 ${value(4)} rad" else ""
                axes() + scalar + heading
            }
            else -> "${axes()} m/s²"
        }
    }

    companion object { const val DURATION = 5_000_000_000L }
}
