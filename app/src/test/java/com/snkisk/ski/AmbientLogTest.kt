package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.io.StringWriter
import java.nio.file.Files

class AmbientLogTest {
    @get:Rule val folder = TemporaryFolder()
    private val dir by lazy { folder.newFolder().toPath() }
    private val light get() = dir.resolve("ambient/light.csv").toFile()
    private val proximity get() = dir.resolve("ambient/proximity.csv").toFile()

    private fun rows(file: File) = file.readLines().also { lines ->
        lines.forEach { assertEquals(7, it.split(',').size) }
    }.drop(1)

    @Test fun separateFilesKeepUnitsAndDoNotInventSamplesDuringSilence() {
        val a = AmbientLog(dir, AmbientKind.LIGHT, 40)
        val b = AmbientLog(dir, AmbientKind.PROXIMITY, 40)
        assertEquals(AmbientState.NEW, a.state)
        for (log in listOf(a, b)) log.registration(AmbientState.REGISTERED, 42)
        a.record(45, 47, 3, floatArrayOf(0f, 1.4f))
        b.record(47, 52, -1, floatArrayOf(5f))
        repeat(3) { a.checkpoint() }
        assertEquals(2, rows(light).size)
        for (log in listOf(a, b)) {
            log.stop(3_600_000_000_040)
            assertEquals(AmbientState.STOPPED, log.state)
            assertEquals(1, log.count)
            log.record(60, 65, 0, floatArrayOf(1f))
            log.registration(AmbientState.REGISTERED, 80)
            log.stop(90)
        }
        assertEquals(AmbientKind.LIGHT.header, light.readLines().first())
        assertTrue(light.readLines().first().endsWith("values_lx"))
        assertTrue(proximity.readLines().first().endsWith("values_cm"))
        assertEquals(listOf("2,registered,,,,,", "7,sample,1,5,3,ok,0.0 1.4",
            "3600000000000,stopped,,,,,"), rows(light))
        assertEquals("12,sample,1,7,-1,ok,5.0", rows(proximity)[1])
    }

    @Test fun pauseIgnoresCallbacksAndNewRegistrationRejectsCachedValues() {
        val log = AmbientLog(dir, AmbientKind.LIGHT, 20)
        fun send(measured: Long, received: Long) = log.record(measured, received, 3, floatArrayOf(12f))
        send(20, 21)
        log.registration(AmbientState.REGISTERED, 25)
        send(21, 26)
        send(26, 27)
        log.pause(30)
        send(32, 33)
        log.pause(34)
        log.registration(AmbientState.REGISTERED, 40)
        send(27, 29)
        send(35, 41)
        send(42, 42)
        send(42, 43)
        send(40, 44)
        send(48, 45)
        log.stop(50)
        assertEquals(5, log.count)
        assertEquals(listOf("5,registered,,,,,", "6,stale,,,,,", "7,sample,1,6,3,ok,12.0",
            "10,paused,,,,,", "20,registered,,,,,", "21,stale,,,,,", "22,sample,2,22,3,ok,12.0",
            "23,sample,3,22,3,duplicate,12.0", "24,sample,4,20,3,reversed,12.0",
            "25,sample,5,28,3,early_receipt,12.0", "30,stopped,,,,,"), rows(light))
    }

    @Test fun unsupportedAndFailedResumeStayTerminalEvenWithoutAnyReading() {
        val a = AmbientLog(dir, AmbientKind.LIGHT, 0)
        val b = AmbientLog(dir, AmbientKind.PROXIMITY, 0)
        a.registration(AmbientState.UNSUPPORTED, 5)
        b.registration(AmbientState.REGISTERED, 3)
        b.pause(7)
        b.registration(AmbientState.REGISTRATION_FAILED, 9)
        for (log in listOf(a, b)) {
            log.registration(AmbientState.REGISTERED, 11)
            log.overload(15)
            log.stop(25)
            assertFalse(log.active)
            assertEquals(0, log.count)
        }
        assertEquals(listOf("5,unsupported,,,,,"), rows(light))
        assertEquals(listOf("3,registered,,,,,", "7,paused,,,,,", "9,registration_failed,,,,,"), rows(proximity))
    }

    @Test fun cachedEventsAlsoCountTowardTheLimitAndOverloadOnlyStopsItsOwnStream() {
        val a = AmbientLog(dir, AmbientKind.LIGHT, 10, limit = 2)
        val b = AmbientLog(dir, AmbientKind.PROXIMITY, 10)
        for (log in listOf(a, b)) log.registration(AmbientState.REGISTERED, 10)
        b.overload(12)
        a.record(9, 15, 2, floatArrayOf(0f))
        a.record(20, 25, 2, floatArrayOf(10f))
        a.record(26, 29, 2, floatArrayOf(20f))
        assertEquals(AmbientState.OVERLOADED, b.state)
        assertEquals(AmbientState.LIMIT, a.state)
        assertEquals(1, a.count)
        assertEquals("2,overloaded,,,,,", rows(proximity).last())
        assertEquals("15,limit,,,,,", rows(light).last())
    }

    @Test fun invalidOrExcessiveValuesEndTheAffectedStream() {
        for (values in listOf(floatArrayOf(), floatArrayOf(Float.NaN), floatArrayOf(Float.POSITIVE_INFINITY),
                FloatArray(17))) {
            val log = AmbientLog(folder.newFolder().toPath(), AmbientKind.LIGHT, 0)
            log.registration(AmbientState.REGISTERED, 0)
            log.record(1, 2, 3, values)
            assertEquals(AmbientState.INVALID, log.state)
            assertEquals(0, log.count)
        }
    }

    @Test fun failedCheckpointAndUnavailablePathsLeaveTheOtherFileUsable() {
        var broken = false
        val a = AmbientLog(dir, AmbientKind.LIGHT, 0) {
            object : StringWriter() {
                override fun flush() { if (broken) throw IOException("full") }
            }
        }
        a.registration(AmbientState.REGISTERED, 1)
        broken = true
        a.checkpoint()
        a.stop(3)
        assertEquals(AmbientState.IO_FAILED, a.state)
        val b = AmbientLog(dir, AmbientKind.PROXIMITY, 0)
        b.registration(AmbientState.REGISTERED, 2)
        b.record(3, 4, 3, floatArrayOf(0f))
        b.stop(5)
        val original = proximity.readBytes()
        assertEquals(AmbientState.IO_FAILED, AmbientLog(dir, AmbientKind.PROXIMITY, 0).state)
        assertArrayEquals(original, proximity.readBytes())
        assertEquals("4,sample,1,3,3,ok,0.0", rows(proximity)[1])
        val blocked = folder.newFolder().toPath()
        Files.createFile(blocked.resolve("ambient"))
        assertEquals(AmbientState.IO_FAILED, AmbientLog(blocked, AmbientKind.LIGHT, 0).state)
    }
}
