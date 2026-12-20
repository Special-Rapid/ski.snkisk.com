package com.snkisk.ski

import android.hardware.Sensor

enum class MotionSensors(val type: Int, val stream: String, val label: String) {
    ACCELERATION(Sensor.TYPE_ACCELEROMETER, "accelerometer", "加速度"),
    GYROSCOPE(Sensor.TYPE_GYROSCOPE, "gyroscope", "角速度"),
    ROTATION(Sensor.TYPE_ROTATION_VECTOR, "rotation-vector", "回転ベクトル"),
    RELATIVE(Sensor.TYPE_GAME_ROTATION_VECTOR, "game-rotation-vector", "相対回転"),
    GRAVITY(Sensor.TYPE_GRAVITY, "gravity", "重力"),
    LINEAR(Sensor.TYPE_LINEAR_ACCELERATION, "linear-acceleration", "線形加速度"),
    MAGNETIC(Sensor.TYPE_MAGNETIC_FIELD, "magnetometer", "磁場"),
    PRESSURE(Sensor.TYPE_PRESSURE, "pressure", "気圧"),
    RAW_ACCELERATION(Sensor.TYPE_ACCELEROMETER_UNCALIBRATED, "accelerometer-uncalibrated", "未校正の加速度"),
    RAW_GYROSCOPE(Sensor.TYPE_GYROSCOPE_UNCALIBRATED, "gyroscope-uncalibrated", "未校正の角速度"),
    RAW_MAGNETIC(Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED, "magnetometer-uncalibrated", "未校正の磁場"),
    GEOMAGNETIC(Sensor.TYPE_GEOMAGNETIC_ROTATION_VECTOR, "geomagnetic-rotation-vector", "地磁気回転ベクトル");

    companion object {
        val byType = entries.associateBy { it.type }
        // A future stream must never implicitly broaden a previous choice.
        val defaults = listOf(ACCELERATION, GYROSCOPE, ROTATION, RELATIVE, GRAVITY, LINEAR, MAGNETIC, PRESSURE)
    }
}
