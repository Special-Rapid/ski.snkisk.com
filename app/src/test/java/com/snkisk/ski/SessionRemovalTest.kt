package com.snkisk.ski

import com.snkisk.ski.SessionRemoval.Result
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.FutureTask
import java.util.concurrent.TimeUnit

class SessionRemovalTest {
    @get:Rule val folder = TemporaryFolder()
    private val files by lazy { folder.newFolder("files") }
    private val privateRoot by lazy { folder.newFolder("private") }
    private val removal by lazy { SessionRemoval(files, privateRoot) }

    private fun record(reason: String = "stopped"): SavedSession {
        val log = Session(files.toPath(), 0L, Instant.EPOCH, false)
        log.configure(mapOf("gravity" to "active"))
        log.sample("gravity", 0L, 0L, Instant.EPOCH, 3, floatArrayOf(1f))
        log.finish(reason, 2_000_000_000L, Instant.EPOCH.plusSeconds(2))
        return SavedSession.read(log.dir.toFile())
    }

    private fun richRecording(): SavedSession {
        val session = record()
        SessionNotes(privateRoot).save(session, SessionNote(), "室内", "試験")
        SessionMarkers(privateRoot).append(session.sessionId!!, 0, 20L)
        File(privateRoot, "session-notes/${session.sessionId}.json.tmp").writeText("pending")
        File(privateRoot, "session-markers/${session.sessionId}.tmp").writeText("pending")
        File(session.dir, "annotations.json").writeText("[]")
        val travel = File(session.dir, "travel")
        check(travel.mkdir())
        File(travel, "travel.csv").writeText("fixture")
        File(travel, "travel-events.csv").writeText("fixture")
        val ambient = File(session.dir, "ambient")
        check(ambient.mkdir())
        File(ambient, "light.csv").writeText("light")
        File(ambient, "proximity.csv").writeText("near")
        return SavedSession.read(session.dir)
    }

    @Test fun previewAndCancelAreReadOnlyThenOnlyTheConfirmedSessionIsRemoved() {
        val keep = richRecording()
        val selected = richRecording()
        val zip = folder.newFile("copy.zip")
        zip.outputStream().use { Session.export(selected.dir.toPath(), it) }
        val original = zip.readBytes()
        val other = removal.preview(keep)
        val first = removal.preview(selected)
        assertTrue(first.bytes > 0 && first.hasNote && first.hasMarkers && first.hasIntervals)
        assertTrue(first.hasAmbient)
        assertEquals("室内", first.title)
        assertEquals(first, removal.preview(selected))
        assertTrue(removal.retry())
        assertEquals(2, SessionHistory.list(files).size)
        assertEquals(Result.REMOVED, removal.remove(first))
        assertEquals(Result.UNCHANGED, removal.remove(first))
        assertEquals(listOf(keep), SessionHistory.list(files))
        assertEquals(other, removal.preview(keep))
        assertTrue(first.items.none { Files.exists(it.path) })
        assertArrayEquals(original, zip.readBytes())
    }

    @Test fun declineChangesAndConflictingIdentitiesBeforeTheMove() {
        val saved = record()
        val preview = removal.preview(saved)
        SessionNotes(privateRoot).save(saved, SessionNote(), "新しいタイトル", "新規")
        assertEquals(Result.UNCHANGED, removal.remove(preview))
        val current = removal.preview(saved)
        val target = File(files, ".ski-removing-${saved.sessionId}")
        assertTrue(target.mkdir())
        assertEquals(Result.UNCHANGED, removal.remove(current))
        assertFalse(removal.retry())
        assertTrue(target.isDirectory && saved.dir.isDirectory)
        assertEquals(current, removal.preview(saved))
        assertThrows(IllegalArgumentException::class.java) { removal.preview(saved.copy(dir = folder.root)) }
        assertThrows(IllegalArgumentException::class.java) { removal.preview(saved.copy(sessionId = null)) }
    }

    @Test fun recoverAfterEveryUnlinkIncludingTheLastHeader() {
        val keep = richRecording()
        val before = removal.preview(keep)
        for (interruptAt in before.items.indices) {
            val current = richRecording()
            var step = 0
            val interrupted = SessionRemoval(files, privateRoot) {
                if (step++ == interruptAt) throw IOException("try later")
                Files.delete(it)
            }
            val preview = interrupted.preview(current)
            assertEquals(Result.PENDING_CLEANUP, interrupted.remove(preview))
            assertFalse(current.dir.exists())
            assertEquals(listOf(keep), SessionHistory.list(files))
            assertTrue(SessionRemoval(files, privateRoot).retry())
            assertTrue(removal.retry())
            assertEquals(listOf(keep.dir), files.listFiles()!!.toList())
            assertTrue(preview.items.none { Files.exists(it.path) })
            assertEquals(before, removal.preview(keep))
        }
    }

    @Test fun lateAmbientChangesRequireNewConfirmationAndUnknownFilesPreventRemoval() {
        val saved = richRecording()
        val first = removal.preview(saved)
        val ambient = File(saved.dir, "ambient")
        File(ambient, "light.csv").appendText("new")
        assertEquals(Result.UNCHANGED, removal.remove(first))
        val revised = removal.preview(saved)
        assertEquals(first.bytes + 3L, revised.bytes)
        val unknown = File(ambient, "travel.csv")
        unknown.writeText("unrelated")
        assertEquals(Result.UNCHANGED, removal.remove(revised))
        assertEquals("unrelated", unknown.readText())
        assertTrue(unknown.delete())
        assertEquals(Result.REMOVED, removal.remove(removal.preview(saved)))
    }

    @Test fun unfinishedFilesCanBeRemovedButUnexpectedItemsCannot() {
        val saved = record("interrupted")
        File(saved.dir, "end.json").delete()
        val interrupted = SavedSession.read(saved.dir)
        val candidate = removal.preview(interrupted)
        val extra = File(saved.dir, "unrelated")
        extra.writeText("untouched")
        assertEquals(Result.UNCHANGED, removal.remove(candidate))
        assertEquals("untouched", extra.readText())
        extra.delete()
        assertEquals(Result.REMOVED, removal.remove(removal.preview(interrupted)))
    }

    @Test fun reserveTheIdleRecorderUntilCleanupIsSettled() {
        val control = RecordingControl()
        val id = control.begin(false)!!
        assertFalse(control.beginRemoval())
        control.stop(id, "stopped")
        assertFalse(control.beginRemoval())
        control.finish(id, "stopped", Progress(savedDirectory = "current"))
        assertTrue(control.beginRemoval())
        assertNull(control.begin(false))
        assertFalse(control.beginRemoval())
        control.finishRemoval("another")
        assertEquals(Phase.FINISHED, control.state.phase)
        assertTrue(control.beginRemoval())
        control.finishRemoval("current")
        assertEquals(RecordingState(), control.state)
        assertNotNull(control.begin(false))
    }

    @Test fun waitForAnOutstandingWaveReadBeforeTheMove() {
        val saved = record()
        val preview = removal.preview(saved)
        val reading = CountDownLatch(1)
        val release = CountDownLatch(1)
        val reader = FutureTask {
            SessionRemoval.readWave {
                reading.countDown()
                check(release.await(5, TimeUnit.SECONDS))
                saved.dir.isDirectory
            }
        }
        Thread(reader).start()
        assertTrue(reading.await(5, TimeUnit.SECONDS))
        val attempt = FutureTask { removal.remove(preview) }
        try {
            Thread(attempt).start()
            assertThrows(java.util.concurrent.TimeoutException::class.java) {
                attempt.get(100, TimeUnit.MILLISECONDS)
            }
        } finally {
            release.countDown()
        }
        assertTrue(reader.get(5, TimeUnit.SECONDS))
        assertEquals(Result.REMOVED, attempt.get(5, TimeUnit.SECONDS))
    }
}
