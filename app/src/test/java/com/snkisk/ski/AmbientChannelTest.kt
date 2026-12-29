package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.StringWriter

class AmbientChannelTest {
    @get:Rule val folder = TemporaryFolder()
    private val dir by lazy { folder.newFolder() }
    private val window = RecordingWindow(1_000L)
    private var now = window.startNs
    private val waiting = ArrayDeque<() -> Unit>()
    private val listeners = mutableListOf<(Long, Int, FloatArray) -> Unit>()
    private var releases = 0
    private var failListen = false
    private var unsupported = false
    private val source = object : AmbientSource {
        override fun listen(kind: AmbientKind, reading: (Long, Int, FloatArray) -> Unit): (() -> Unit)? {
            if (unsupported) return null
            check(!failListen)
            listeners.add(reading)
            return { releases++ }
        }
    }

    private fun channel(log: AmbientLog) = AmbientChannel(log, source, window, { now }, waiting::addLast)

    private fun drain() {
        while (waiting.isNotEmpty()) waiting.removeFirst()()
    }

    @Test fun eventValuesAreCopiedAndCallbacksStayBoundToTheirOwnPeriod() {
        val log = AmbientLog(dir.toPath(), AmbientKind.LIGHT, now)
        val stream = channel(log)
        stream.start()
        stream.start()
        assertTrue(stream.message().contains("受信待ち"))
        val original = listeners.single()
        val sample = floatArrayOf(11f)
        original(++now, 3, sample)
        sample[0] = 99f
        drain()
        original(++now, 3, sample)
        stream.pause(++now)
        stream.start()
        original(++now, 3, sample)
        listeners.last()(++now, 3, floatArrayOf(22f))
        drain()
        assertEquals(2, log.count)
        assertTrue(stream.message().contains("2件"))
        stream.stop(++now)
        listeners.last()(++now, 3, sample)
        drain()
        stream.stop(now)
        assertEquals(2, releases)
        assertEquals(listOf("11.0", "22.0"), File(dir, "ambient/light.csv").readLines()
            .filter { it.contains(",sample,") }.map { it.substringAfterLast(',') })
    }

    @Test fun overflowIsBoundedAndIndependentOfOtherCallbacks() {
        val light = AmbientLog(dir.toPath(), AmbientKind.LIGHT, now)
        val near = AmbientLog(dir.toPath(), AmbientKind.PROXIMITY, now)
        val a = channel(light)
        val b = channel(near)
        a.start()
        b.start()
        repeat(200) { listeners.first()(++now, 3, floatArrayOf(1f)) }
        assertEquals(AmbientChannel.MAX_PENDING + 1, waiting.size)
        listeners.last()(++now, 2, floatArrayOf(0f))
        drain()
        assertEquals(AmbientChannel.MAX_PENDING, light.count)
        assertEquals(AmbientState.OVERLOADED, light.state)
        assertEquals(1, releases)
        assertTrue(near.active)
        assertEquals(1, near.count)
        b.stop(++now)
        a.stop(now)
        assertEquals(2, releases)
    }

    @Test fun unsupportedAndFailedRegistrationsHaveDistinctResults() {
        val a = AmbientLog(dir.toPath(), AmbientKind.LIGHT, now)
        unsupported = true
        channel(a).start()
        assertEquals(AmbientState.UNSUPPORTED, a.state)
        unsupported = false
        val b = AmbientLog(dir.toPath(), AmbientKind.PROXIMITY, now)
        val stream = channel(b)
        stream.start()
        stream.pause(++now)
        failListen = true
        stream.start()
        listeners.single()(++now, 3, floatArrayOf(0f))
        drain()
        assertEquals(AmbientState.REGISTRATION_FAILED, b.state)
        assertEquals(0, b.count)
        assertEquals(1, releases)
    }

    @Test fun aFailedFlushReleasesTheListenerAndKeepsTheErrorAfterStop() {
        val log = AmbientLog(dir.toPath(), AmbientKind.LIGHT, now) {
            object : StringWriter() {
                var first = true
                override fun flush() {
                    check(first)
                    first = false
                }
            }
        }
        val stream = channel(log)
        stream.start()
        stream.checkpoint()
        stream.stop(++now)
        assertEquals(AmbientState.IO_FAILED, log.state)
        assertEquals(1, releases)
    }

    @Test fun expiredWindowAndClosedFilesRefuseMoreReadings() {
        val log = AmbientLog(dir.toPath(), AmbientKind.LIGHT, now, limit = 1)
        val stream = channel(log)
        stream.start()
        now += RecordingWindow.LIMIT_MS * 1_000_000L
        listeners.single()(now, 3, floatArrayOf(1f))
        assertTrue(waiting.isEmpty())
        stream.stop(now)
        assertEquals(0, log.count)
        assertEquals(1, releases)
    }

    @Test fun selectionIncreasesTheEstimateAndIsConsumedOnlyForOneRun() {
        val control = RecordingControl()
        val choice = AmbientSelection(light = true, proximity = true)
        val id = control.begin(false, ambient = choice)!!
        assertEquals(choice, control.state.ambient)
        control.update(id, Progress(ambientStatus = "ready"))
        assertTrue(control.pause(id))
        control.update(id, Progress(paused = true))
        assertTrue(control.resume(id))
        assertEquals(choice, control.state.ambient)
        control.stop(id, "stopped")
        control.finish(id, "stopped")
        assertNotNull(control.begin(true))
        assertTrue(control.state.ambient.kinds.isEmpty())
        val profile = CaptureProfile()
        val base = RecordingEstimate.forProfile(profile) { true }!!
        val withLight = RecordingEstimate.forProfile(profile, AmbientSelection(light = true)) { true }!!
        val withBoth = RecordingEstimate.forProfile(profile, choice) { true }!!
        assertTrue(base.halfHourMiB < withLight.halfHourMiB && withLight.halfHourMiB < withBoth.halfHourMiB)
        assertTrue(base.twoHoursMiB < withLight.twoHoursMiB && withLight.twoHoursMiB < withBoth.twoHoursMiB)
        assertNull(RecordingEstimate.forProfile(profile, choice) { false })
    }
}
