package com.snkisk.ski

import android.hardware.SensorManager

/** Only motion channels can start a recording. Registration and delivery are separate checks. */
internal enum class MotionAvailability(val notice: Int) {
    READY(0),
    RECHECK(R.string.sensors_unconfirmed),
    NONE_FOUND(R.string.sensors_not_found),
    CHOOSE_SENSOR(R.string.sensors_choose),
    CHOOSE_EXTRA(R.string.sensors_choose_extra);

    companion object {
        fun check(selected: Collection<MotionSensors>, equipped: Set<MotionSensors>,
                  uncertain: Set<MotionSensors> = emptySet()) = when {
            selected.any { it in equipped } -> READY
            selected.any { it in uncertain } || (equipped.isEmpty() && uncertain.isNotEmpty()) -> RECHECK
            equipped.isEmpty() -> NONE_FOUND
            equipped.none { it in MotionSensors.defaults } -> CHOOSE_EXTRA
            else -> CHOOSE_SENSOR
        }
    }
}

internal fun SensorManager.motionInventory() = MotionInventory { lookup(it).support }
