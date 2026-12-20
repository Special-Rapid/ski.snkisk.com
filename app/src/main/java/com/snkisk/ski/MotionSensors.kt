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
    PRESSURE(Sensor.TYPE_PRESSURE, "pressure", "気圧");

    companion object {
        val byType = entries.associateBy { it.type }
    }
}
