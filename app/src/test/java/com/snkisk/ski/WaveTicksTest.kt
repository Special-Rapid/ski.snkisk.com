package com.snkisk.ski

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class WaveTicksTest {
    @Test fun keepExactlyFittingLabelsAndProtectBothEdges() {
        assertArrayEquals(intArrayOf(0, 0, 0), tickRows(200, 8, 60, 64, 60))
        assertArrayEquals(intArrayOf(0, 1, 0), tickRows(200, 8, 61, 64, 60))
        assertArrayEquals(intArrayOf(0, 1, 0), tickRows(200, 8, 60, 64, 61))
        assertArrayEquals(intArrayOf(0, 1, 0), tickRows(201, 8, 95, 65, 98))
        assertArrayEquals(intArrayOf(0, 1, 2), tickRows(200, 8, 95, 65, 98))
    }

    @Test fun noSharedRowOverlapsForOddWidthsAndUnequalTimes() {
        for (width in 90..400) {
            for (sizes in listOf(listOf(16, 65, 86), listOf(81, 31, 44), listOf(80, 83, 84))) {
                val (a, b, c) = sizes
                val rows = tickRows(width, 8, a, b, c)
                val x = listOf(0, (width - b) / 2, width - c)
                for (i in 0..1) for (j in i + 1..2) {
                    if (rows[i] == rows[j]) assertTrue(x[i] + sizes[i] + 8 <= x[j])
                }
            }
        }
    }
}
