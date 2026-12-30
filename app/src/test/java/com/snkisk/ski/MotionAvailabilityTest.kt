package com.snkisk.ski

import org.junit.Assert.assertEquals
import org.junit.Test

class MotionAvailabilityTest {
    @Test fun noHardwareCannotBeFixedByChangingTheSelection() {
        assertEquals(MotionAvailability.NONE_FOUND,
            MotionAvailability.check(MotionSensors.defaults, emptySet()))
        assertEquals(MotionAvailability.NONE_FOUND,
            MotionAvailability.check(MotionSensors.entries, emptySet()))
    }

    @Test fun onlySuggestExtraSensorsWhenNoDefaultSensorIsAvailable() {
        val raw = setOf(MotionSensors.RAW_MAGNETIC)
        assertEquals(MotionAvailability.CHOOSE_EXTRA,
            MotionAvailability.check(MotionSensors.defaults, raw))
        assertEquals(MotionAvailability.CHOOSE_SENSOR,
            MotionAvailability.check(listOf(MotionSensors.GRAVITY), raw + MotionSensors.ACCELERATION))
        assertEquals(MotionAvailability.READY,
            MotionAvailability.check(listOf(MotionSensors.RAW_MAGNETIC), raw + MotionSensors.ACCELERATION))
    }

    @Test fun everySupportedSensorCanStartAloneAndNeedsAnExplicitSelection() {
        for (sensor in MotionSensors.entries) {
            val equipped = setOf(sensor)
            val option = if (sensor in MotionSensors.defaults) MotionAvailability.CHOOSE_SENSOR
                         else MotionAvailability.CHOOSE_EXTRA
            assertEquals(option, MotionAvailability.check(MotionSensors.entries - sensor, equipped))
            assertEquals(MotionAvailability.READY, MotionAvailability.check(listOf(sensor), equipped))
            assertEquals(MotionAvailability.READY, MotionAvailability.check(MotionSensors.entries, equipped))
        }
    }
}
