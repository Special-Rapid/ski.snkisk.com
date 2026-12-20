package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.time.Instant
import java.util.zip.ZipInputStream

class SessionMarkersTest {
    @get:Rule val folder = TemporaryFolder()
    private val files by lazy { folder.newFolder("records") }
    private val privateRoot by lazy { folder.newFolder("noBackup") }
    private val marks by lazy { SessionMarkers(privateRoot) }

    private fun opened(): Session {
        val log = Session(files.toPath(), 1_000L, Instant.EPOCH, false)
        log.configure(mapOf("gravity" to "active"))
        log.sample("gravity", 1_001L, 1_001L, Instant.EPOCH, 3, floatArrayOf(1f))
        return log
    }

    private fun close(log: Session): SavedSession {
        log.finish("stopped", 10_000_001_000L, Instant.EPOCH.plusSeconds(10))
        return SavedSession.read(log.dir.toFile())
    }

    @Test fun aSinglePendingTapBelongsToOneRunAndSurvivesProgress() {
        val control = RecordingControl()
        val id = control.begin(true)!!
        val requests = mutableListOf<Pair<Long, Int>>()
        control.markerWriter(id) { t, count -> requests.add(t to count) }
        assertFalse(control.mark(id, 10))
        control.update(id, Progress())
        assertFalse(control.mark("old", 15))
        assertTrue(control.mark(id, 20))
        assertFalse(control.mark(id, 21))
        control.update(id, Progress(seconds = 1))
        assertEquals(20L, control.state.markers.pending)
        control.markerResult("old", 20, 10)
        control.markerResult(id, 21, 11)
        assertEquals(0, control.state.markers.count)
        assertTrue(control.pause(id))
        assertFalse(control.mark(id, 22))
        control.markerResult(id, 20, 10)
        assertEquals(Phase.PAUSING, control.state.phase)
        assertEquals(MarkerState(1, 10), control.state.markers)
        control.update(id, Progress(paused = true))
        assertFalse(control.mark(id, 30))
        assertTrue(control.resume(id))
        assertFalse(control.mark(id, 40))
        control.update(id, Progress())
        assertTrue(control.mark(id, 50))
        control.markerResult(id, 50, null)
        assertTrue(control.state.markers.failed)
        assertEquals(1, control.state.markers.count)
        assertEquals(Phase.RECORDING, control.state.phase)
        assertTrue(control.mark(id, 60))
        control.stop(id, "stopped")
        assertFalse(control.mark(id, 70))
        control.markerResult(id, 60, 50)
        control.finish(id, "stopped")
        assertFalse(control.mark(id, 80))
        assertEquals(MarkerState(2, 50), control.state.markers)
        assertEquals(listOf(20L to 0, 50L to 1, 60L to 1), requests)
        val next = control.begin(false)!!
        control.update(next, Progress())
        control.markerResult(id, 60, 50)
        assertFalse(control.mark(next, 100))
        assertEquals(MarkerState(), control.state.markers)
        assertFalse(MarkerState(count = SessionMarkers.LIMIT).available)
    }

    @Test fun delayedTapUsesTheObservedTimeAndCannotCrossAPause() {
        val log = opened()
        assertThrows(IllegalStateException::class.java) { log.markerSession(999L) }
        val id = log.markerSession(1_001L)
        log.event(2_000_000_000L, "screen_on")
        val before = log.dir.resolve("events.csv").toFile().readBytes()
        val t = 1_234_567_890L
        marks.append(id, 0, t)
        assertArrayEquals(before, log.dir.resolve("events.csv").toFile().readBytes())
        log.pause(3_000_000_000L)
        assertThrows(IllegalStateException::class.java) { log.markerSession(3_000_000_001L) }
        log.resume(5_000_000_000L, Rate.STANDARD) { true }
        assertThrows(IllegalStateException::class.java) { log.markerSession(4_999_999_999L) }
        assertEquals(id, log.markerSession(5_000_000_000L))
        marks.append(id, 1, 5_000_000_000L - log.start)
        val session = close(log)
        assertThrows(IllegalStateException::class.java) { log.markerSession(8_000_000_000L) }
        assertEquals(listOf(t, 4_999_999_000L), marks.read(session))
        for (stamp in marks.read(session)) assertEquals(stamp, Interval.parseNs(Interval.seconds(stamp)))
    }

    @Test fun privateMarkersDoNotJoinEitherZipOrAnUnrelatedRecording() {
        val log = opened()
        val id = log.markerSession(2_000L)
        val session = close(log)
        val other = close(opened())
        assertTrue(marks.read(session).isEmpty())
        val travel = File(session.dir, "travel").apply { mkdir() }
        for (name in listOf("travel.csv", "travel-events.csv")) File(travel, name).writeText("fixture")
        fun export(gps: Boolean): Map<String, String> {
            val stream = ByteArrayOutputStream()
            MotionArchive.write(session.dir.toPath(), stream, gps)
            val files = mutableMapOf<String, String>()
            ZipInputStream(stream.toByteArray().inputStream()).use { zip ->
                while (true) {
                    val item = zip.nextEntry ?: break
                    files[item.name] = zip.readBytes().decodeToString()
                }
            }
            return files
        }
        val standard = export(false)
        val withTravel = export(true)
        marks.append(id, 0, 1_234_987L)
        assertEquals(standard, export(false))
        assertEquals(withTravel, export(true))
        assertTrue(marks.read(other).isEmpty())
        assertEquals(listOf(1_234_987L), marks.read(session))
        assertEquals(0, IntervalStore.read(session).revision)
    }

    @Test fun badFileOrFailedSaveLeavesPreviousReferencesAndSessionIntact() {
        val log = opened()
        val id = log.markerSession(2_000L)
        marks.append(id, 0, 100L)
        val directory = File(privateRoot, "session-markers")
        val file = File(directory, "$id.json")
        val original = file.readBytes()
        assertThrows(IllegalStateException::class.java) { marks.append(id, 0, 130L) }
        assertThrows(IllegalStateException::class.java) { marks.append(id, 1, 100L) }
        assertThrows(IllegalArgumentException::class.java) { marks.append(id, 1, 7_200_000_000_000L) }
        assertThrows(IllegalArgumentException::class.java) { marks.append(id, SessionMarkers.LIMIT, 300L) }
        assertTrue(File(directory, "$id.tmp").mkdir())
        assertThrows(java.io.IOException::class.java) { marks.append(id, 1, 200L) }
        assertArrayEquals(original, file.readBytes())
        log.sample("gravity", 2_001L, 2_001L, Instant.EPOCH, 3, floatArrayOf(1f))
        val session = close(log)
        assertEquals(2L, session.samples)
        assertEquals(listOf(100L), marks.read(session))
        assertThrows(IllegalArgumentException::class.java) { marks.read(session.copy(durationNs = 99L)) }
        file.writeText(original.decodeToString().replace(id, "unrelated"))
        assertThrows(IllegalArgumentException::class.java) { marks.read(session) }
        assertEquals(0, IntervalStore.read(session).revision)
        file.writeText("x".repeat(4097))
        assertThrows(IllegalArgumentException::class.java) { marks.read(session) }
    }
}
