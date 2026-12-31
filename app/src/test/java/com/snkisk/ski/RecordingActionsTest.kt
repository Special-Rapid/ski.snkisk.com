package com.snkisk.ski

import org.junit.Assert.assertEquals
import org.junit.Test

class RecordingActionsTest {
    @Test fun bothEqualColumnsFitTheLongestActionWithTheGap() {
        for (gap in listOf(12, 24, 33)) {
            for (labels in listOf(listOf(121, 96, 97), listOf(80, 121, 120), listOf(119, 120, 121))) {
                val (pause, resume, finish) = labels
                val width = recordingRowWidth(gap, pause, resume, finish)
                assertEquals(121, (width - gap) / 2)
                assertEquals(120, (width - 1 - gap) / 2)
            }
        }
    }

    @Test fun preserveEachMeasurementAsAUnitWhenTheLineDoesNotFit() {
        val prefix = "記録条件を変更"
        val rate = "100 Hz"
        val count = "12種類を選択"
        val details = "$rate　$count"
        val single = "$prefix　$details"
        fun at(width: Int) = profileRequest(prefix, rate, count) { it.length <= width }
        assertEquals(single, at(single.length))
        assertEquals("$prefix\n$details", at(single.length - 1))
        assertEquals("$prefix\n$details", at(details.length))
        assertEquals("$prefix\n$rate\n$count", at(details.length - 1))
    }

    @Test fun defaultSelectionKeepsTheRateAndOmitsTheCountInEveryPhase() {
        for (label in listOf("記録条件を変更", "記録条件", "休止前の記録条件")) {
            for (rate in Rate.entries) {
                val value = "${rate.hz} Hz"
                assertEquals("$label　$value", profileRequest(label, value, null) { true })
                assertEquals("$label\n$value", profileRequest(label, value, null) { false })
            }
        }
    }

    @Test fun aSplitHeadingKeepsTheMeasurementsOnTheirOwnLines() {
        val label = "休止前の\n記録条件"
        assertEquals("$label\n50 Hz", profileRequest(label, "50 Hz", null) { true })
        assertEquals("$label\n25 Hz　2種類を選択", profileRequest(label, "25 Hz", "2種類を選択") { true })
        assertEquals("$label\n100 Hz\n12種類を選択", profileRequest(label, "100 Hz", "12種類を選択") { false })
    }
}
