package com.snkisk.ski

import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler

internal val AmbientKind.type get() = when (this) {
    AmbientKind.LIGHT -> Sensor.TYPE_LIGHT
    AmbientKind.PROXIMITY -> Sensor.TYPE_PROXIMITY
}

internal class AndroidAmbientSource(
    private val manager: SensorManager, private val input: Handler
) : AmbientSource {
    override fun listen(kind: AmbientKind, reading: (Long, Int, FloatArray) -> Unit): (() -> Unit)? {
        val sensor = manager.getDefaultSensor(kind.type) ?: return null
        val listener = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                if (event.sensor.type == kind.type) reading(event.timestamp, event.accuracy, event.values)
            }
            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
        }
        try {
            check(manager.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_NORMAL, input))
        } catch (error: RuntimeException) {
            try { manager.unregisterListener(listener) } catch (_: RuntimeException) { /* No active stream. */ }
            throw error
        }
        return { manager.unregisterListener(listener) }
    }
}
