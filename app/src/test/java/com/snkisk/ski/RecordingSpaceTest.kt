package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Test

class RecordingSpaceTest {
    private val mib = 1024L * 1024L

    @Test fun reserveForStartingIsLargerThanForFinishing() {
        for (bytes in listOf(0L, 64 * mib - 1, 64 * mib, 64 * mib + 1, 128 * mib - 1,
            128 * mib, 128 * mib + 1, Long.MAX_VALUE)) {
            val space = RecordingSpace { bytes }
            assertEquals(bytes < 128 * mib, space.deferStart(0))
            assertEquals(bytes < 64 * mib, space.shouldStop(1, force = true))
        }
    }

    @Test fun aDeclineIsCheckedAtFiveSecondsWithoutPollingEverySample() {
        var reads = 0
        val space = RecordingSpace { if (++reads == 1) 200 * mib else 0 }
        assertFalse(space.deferStart(7))
        assertFalse(space.shouldStop(7))
        assertFalse(space.shouldStop(5_000_000_006))
        assertEquals(1, reads)
        assertTrue(space.shouldStop(5_000_000_007))
        assertEquals(2, reads)
    }

    @Test fun pauseAndResumeCanRecheckImmediatelyAndSleepCounts() {
        var bytes = 130 * mib
        val space = RecordingSpace { bytes }
        assertFalse(space.deferStart(0))
        bytes = 80 * mib
        assertFalse(space.shouldStop(20, force = true))
        bytes = 0
        assertTrue(space.shouldStop(30, force = true))
        assertTrue(space.shouldStop(3_600_000_000_000))
    }

    @Test fun unknownCanRecoverAndIsNeverCountedAsZero() {
        var reads = 0
        val space = RecordingSpace {
            when (++reads) {
                1 -> throw IllegalStateException()
                2 -> -1L
                else -> 0L
            }
        }
        assertFalse(space.deferStart(0))
        assertFalse(space.shouldStop(5_000_000_000))
        assertTrue(space.shouldStop(10_000_000_000))
    }
}
