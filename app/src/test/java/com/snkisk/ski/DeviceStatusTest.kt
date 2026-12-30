package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class DeviceStatusTest {
    @Test fun screenReadFailuresBreakObservedIntervalsUntilRecovery() {
        assertEquals("screen_unknown", DeviceStatus.screenEvent(true, null, null))
        assertNull(DeviceStatus.screenEvent(false, null, null))
        assertEquals("screen_off", DeviceStatus.screenEvent(false, null, false))
        assertEquals("screen_unknown", DeviceStatus.screenEvent(false, false, null))
        assertEquals("screen_on", DeviceStatus.screenEvent(false, null, true))
        assertNull(DeviceStatus.screenEvent(false, true, true))
    }

    @Test fun batteryScaleUsesValidBoundsOnly() {
        assertEquals(14, DeviceStatus.batteryPercent(14, 100))
        assertEquals(50, DeviceStatus.batteryPercent(2, 4))
        assertEquals(100, DeviceStatus.batteryPercent(Int.MAX_VALUE, Int.MAX_VALUE))
        assertEquals(0, DeviceStatus.batteryPercent(0, 100))
        assertNull(DeviceStatus.batteryPercent(2, 0))
        assertNull(DeviceStatus.batteryPercent(-1, 100))
        assertNull(DeviceStatus.batteryPercent(101, 100))
    }

    @Test fun unavailableThermalApiIsNotQueried() {
        val result = DeviceStatus.sample(26, { 100 }, { false }, { 1024L * 1024 + 97 }, thermal = {
            throw AssertionError("Thermal status requires Android 10")
        })
        assertEquals(ThermalState.UNSUPPORTED, result.thermal)
        assertEquals("100,false,1,unsupported,", result.csvFields())
        assertTrue(result.summary().contains("非対応"))
    }

    @Test fun powerConnectionKeepsOnlyAFlagAndDoesNotInferCharging() {
        for (source in listOf(1, 2, 4, 8, 0, -1, 3, 99, null)) {
            val result = DeviceStatus.sample(36, { 100 }, { false }, { 512L * 1024 * 1024 }, { 0 }, { source })
            val value = when (source) {
                0 -> "false"
                1, 2, 4, 8 -> "true"
                else -> ""
            }
            assertEquals("100,false,512,none,$value", result.csvFields())
            assertTrue(result.notice.isEmpty())
        }
    }

    @Test fun powerAndBatteryLookupsFailIndependently() {
        val noPower = DeviceStatus.sample(26, { 80 }, { true }, { 0 }, { null }, { throw SecurityException() })
        assertEquals("80,true,0,unsupported,", noPower.csvFields())
        val noPercent = DeviceStatus.sample(36, { throw IllegalStateException() }, { false }, { 0 }, { 0 }, { 2 })
        assertEquals(",false,0,none,true", noPercent.csvFields())
    }

    @Test fun failedQueriesLeaveOtherValuesIntact() {
        val status = DeviceStatus.sample(35, { throw IllegalStateException() }, { true },
            { throw IllegalArgumentException() }, { throw SecurityException() })
        assertEquals(",true,,,", status.csvFields())
        assertTrue(status.summary().contains("省電力 オン"))
        assertTrue(status.summary().contains("電池 不明"))
        assertTrue(status.notice.isEmpty())
        val missing = DeviceStatus.sample(29, { Int.MIN_VALUE }, { throw IllegalStateException() },
            { -1 }, { 300 })
        assertEquals(",,,,", missing.csvFields())
        assertTrue(missing.summary().contains("省電力 不明"))
        assertTrue(missing.summary().contains("熱状態 不明"))
    }

    @Test fun zeroIsDistinctFromAnUnavailableReading() {
        val status = DeviceStatus.sample(35, { 0 }, { false }, { 0 }, { 0 })
        assertEquals("0,false,0,none,", status.csvFields())
        assertTrue(status.notice.contains("電池") && status.notice.contains("空き"))
        assertTrue(status.summary().contains("制限の報告なし"))
    }

    @Test fun advisoryThresholdsDoNotPredictRuntimeOrTemperature() {
        val normal = DeviceStatus.sample(35, { 16 }, { true }, { 512L * 1024 * 1024 }, { 2 })
        assertEquals("16,true,512,moderate,", normal.csvFields())
        assertTrue(normal.notice.isEmpty())
        val low = DeviceStatus.sample(35, { 15 }, { false }, { 512L * 1024 * 1024 - 1 }, { 3 })
        assertEquals("15,false,511,severe,", low.csvFields())
        for (text in listOf("電池", "空き", "熱による強い制限")) assertTrue(low.notice.contains(text))
        assertEquals(ThermalState.SHUTDOWN, ThermalState.from(6))
        assertNull(ThermalState.from(7))
    }
}
