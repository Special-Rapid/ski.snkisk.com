package com.snkisk.ski

import org.junit.Assert.assertEquals
import org.junit.Test

class MotionAvailabilityTest {
    private val gyro = MotionSensors.GYROSCOPE
    private val pressure = MotionSensors.PRESSURE

    private fun inventory(query: (MotionSensors) -> Int?) =
        MotionInventory { sensor -> MotionLookup.read { query(sensor) }.support }

    @Test fun oneFailedLookupDoesNotPreventAnotherSelectionOrForceAnExtra() {
        val checked = mutableListOf<MotionSensors>()
        val result = inventory {
            checked.add(it)
            when (it) {
                gyro -> 1
                pressure -> throw IllegalStateException("private")
                MotionSensors.RAW_MAGNETIC -> throw SecurityException()
                else -> null
            }
        }
        assertEquals(MotionSensors.entries.toList(), checked)
        assertEquals(setOf(gyro), result.equipped)
        assertEquals(MotionSupport.FAILED, result.support(pressure))
        assertEquals(MotionSupport.DENIED, result.support(MotionSensors.RAW_MAGNETIC))
        assertEquals(MotionSupport.UNSUPPORTED, result.support(MotionSensors.GRAVITY))
        assertEquals(MotionSupport.AVAILABLE, result.support(gyro))
        assertEquals(MotionAvailability.READY, result.check(listOf(gyro, pressure)))
        assertEquals(MotionAvailability.READY, result.check(listOf(gyro)))
        assertEquals(MotionAvailability.RECHECK, result.check(listOf(pressure)))
        assertEquals(MotionAvailability.CHOOSE_SENSOR, result.check(listOf(MotionSensors.GRAVITY)))
    }

    @Test fun onlyVerifiedAbsenceCanClaimThereAreNoSensors() {
        val unknown = inventory { if (it == pressure) throw SecurityException() else null }
        assertEquals(MotionAvailability.RECHECK, unknown.check(listOf(gyro)))
        val failed = inventory { throw IllegalStateException() }
        assertEquals(emptySet<MotionSensors>(), failed.equipped)
        assertEquals(MotionAvailability.RECHECK, failed.check(MotionSensors.entries))
        assertEquals(MotionAvailability.NONE_FOUND, inventory { null }.check(MotionSensors.entries))
        val recovered = inventory { if (it == gyro) 1 else null }
        assertEquals(MotionAvailability.READY, recovered.check(listOf(gyro)))
    }

    @Test fun lookupAndRegistrationFailuresDoNotClaimMissingHardware() {
        var attempts = 0
        fun register(sensor: Int): Boolean { attempts++; return sensor > 0 }
        val results = listOf<() -> Int?>({ throw SecurityException() }, { null }, { -1 },
            { throw IllegalStateException() }, { 1 }).map { MotionLookup.read(it).registration(::register) }
        assertEquals(listOf("failed", "unsupported", "failed", "failed", "active"), results)
        assertEquals(2, attempts)
    }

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
