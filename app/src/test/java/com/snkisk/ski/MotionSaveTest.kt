package com.snkisk.ski

import com.snkisk.ski.MotionSave.Stage
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.concurrent.Executor

class MotionSaveTest {
    @get:Rule val folder = TemporaryFolder()
    private val tasks = ArrayDeque<Runnable>()
    private val callbacks = ArrayDeque<Runnable>()
    private val control = RecordingControl()
    private val job = MotionSave(control, Executor { tasks.addLast(it) }, Executor { callbacks.addLast(it) })

    private fun recording(reason: String = "stopped"): SavedSession {
        val selection = MotionSelection.from(listOf(MotionSensors.GYROSCOPE))
        val log = Session(folder.root.toPath(), 0, Instant.EPOCH, false, CaptureProfile(selection = selection))
        log.configure(mapOf("gyroscope" to "active"))
        log.sample("gyroscope", 1, 2, Instant.EPOCH, 3, floatArrayOf(0f, 0f, 1f))
        log.finish(reason, 3, Instant.EPOCH)
        return SavedSession.read(log.dir.toFile())
    }

    private fun deliver() {
        tasks.removeFirst().run()
        while (callbacks.isNotEmpty()) callbacks.removeFirst().run()
    }

    private fun pick(saved: SavedSession = recording()) {
        job.inspect(saved)
        assertEquals(Stage.CHECKING, job.stage)
        deliver()
        assertEquals(Stage.CONFIRM, job.stage)
        assertEquals(saved, job.plan!!.session)
        assertTrue(job.pick())
        assertFalse(job.pick())
    }

    @Test fun stalePreviewAndLostPickerNeverOpenADocument() {
        val first = recording()
        job.inspect(first)
        job.dismiss()
        val second = recording()
        job.inspect(second)
        deliver()
        assertEquals(Stage.CHECKING, job.stage)
        deliver()
        assertEquals(second, job.plan!!.session)
        job.dismiss()
        job.write { error("No confirmation") }
        job.lostRequest()
        job.write { error("No retained plan") }
        assertEquals(Stage.INTERRUPTED, job.stage)
        assertTrue(tasks.isEmpty())
    }

    @Test fun cancelPickerAndUnavailableSessionsLeaveNoWritePending() {
        job.inspect(recording("interrupted"))
        deliver()
        assertEquals(Stage.UNAVAILABLE, job.stage)
        job.dismiss()
        pick()
        assertTrue(job.externalPending)
        job.dismiss()
        assertFalse(job.externalPending)
        job.write { error("Picker was dismissed") }
        assertTrue(tasks.isEmpty())
        pick()
        job.pickerFailed()
        assertEquals(Stage.FAILED, job.stage)
        assertFalse(control.state.filesBusy)
    }

    @Test fun recheckFilesBeforeOpeningProviderAndHandleOpenAndCloseFailures() {
        val session = recording()
        pick(session)
        var opened = false
        job.write { opened = true; ByteArrayOutputStream() }
        assertTrue(File(session.dir, "end.json").delete())
        deliver()
        assertFalse(opened)
        assertEquals(Stage.CHANGED, job.stage)
        assertFalse(control.state.filesBusy)
        job.dismiss()
        pick()
        job.write { throw IOException() }
        deliver()
        assertEquals(Stage.FAILED, job.stage)
        assertFalse(control.state.filesBusy)
        job.dismiss()
        pick()
        job.write { object : ByteArrayOutputStream() { override fun close() { throw IOException() } } }
        deliver()
        assertEquals(Stage.FAILED, job.stage)
        assertFalse(control.state.filesBusy)
    }

    @Test fun pickerCannotRaceRemovalOrNewCapture() {
        pick()
        assertTrue(control.beginRemoval())
        job.write { error("Removal in progress") }
        assertEquals(Stage.CHANGED, job.stage)
        assertTrue(control.state.removing)
        control.finishRemoval(null)
        job.dismiss()
        pick()
        val id = control.begin(false)!!
        control.finish(id, "stopped")
        job.write { error("Recording state changed") }
        assertEquals(Stage.CHANGED, job.stage)
        assertTrue(tasks.isEmpty())
    }

    @Test fun stopBeforeWritingOrWhileFinishingReleasesTheReservationOnlyOnce() {
        pick()
        var opened = false
        job.write { opened = true; ByteArrayOutputStream() }
        job.dismiss()
        job.stop()
        job.stop()
        assertEquals(Stage.STOPPING, job.stage)
        assertFalse(control.beginRemoval())
        assertNull(control.begin(false))
        deliver()
        assertFalse(opened)
        assertEquals(Stage.CANCELLED, job.stage)
        assertFalse(control.state.filesBusy)
        job.dismiss()
        pick()
        job.write { ByteArrayOutputStream() }
        tasks.removeFirst().run()
        job.stop()
        while (callbacks.isNotEmpty()) callbacks.removeFirst().run()
        assertEquals(Stage.CANCELLED, job.stage)
        assertFalse(control.state.filesBusy)
    }

    @Test fun progressSurvivesReattachmentAndDoubleSubmissionDoesNotWriteTwice() {
        pick()
        val out = ByteArrayOutputStream()
        val old = mutableListOf<Stage>()
        job.observe { old += job.stage }
        job.write { out }
        job.observe(null)
        job.write { error("Duplicate result") }
        assertEquals(1, tasks.size)
        assertTrue(control.state.savingMotion)
        assertFalse(control.beginMotionSave())
        assertFalse(control.beginRemoval())
        assertNull(control.begin(false))
        val current = mutableListOf<Stage>()
        job.observe { current += job.stage }
        deliver()
        assertEquals(listOf(Stage.PICKING, Stage.WRITING), old)
        assertEquals(listOf(Stage.WRITING, Stage.WRITING, Stage.SAVED), current)
        assertEquals(1L, job.completed)
        assertTrue(out.size() > 0)
        assertFalse(control.state.filesBusy)
        assertNotNull(control.begin(false))
    }
}
