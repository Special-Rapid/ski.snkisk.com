package com.snkisk.ski

import com.snkisk.ski.MotionSave.Stage
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.concurrent.Executor
import java.util.zip.ZipInputStream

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

    private fun invalidRotation(withGyroscope: Boolean): SavedSession {
        val sensors = listOfNotNull(MotionSensors.RELATIVE, MotionSensors.GYROSCOPE.takeIf { withGyroscope })
        val profile = CaptureProfile(selection = MotionSelection.from(sensors))
        val log = Session(folder.root.toPath(), 0, Instant.EPOCH, false, profile)
        log.configure(sensors.associate { it.stream to "active" })
        log.sample(MotionSensors.RELATIVE.stream, 1, 2, Instant.EPOCH, 3, FloatArray(4))
        if (withGyroscope) log.sample("gyroscope", 2, 3, Instant.EPOCH, 3, FloatArray(3))
        log.finish("stopped", 4, Instant.EPOCH)
        return SavedSession.read(log.dir.toFile())
    }

    @Test fun noPickerWhenInvalidRotationIsTheOnlyChannelOrAnExclusionIsDeclined() {
        job.inspect(invalidRotation(withGyroscope = false))
        deliver()
        assertEquals(Stage.UNAVAILABLE, job.stage)
        assertEquals(1L, job.plan!!.excludedRotationRows)
        assertFalse(job.pick())
        job.dismiss()
        val saved = invalidRotation(withGyroscope = true)
        job.inspect(saved)
        deliver()
        assertEquals(Stage.CONFIRM, job.stage)
        assertEquals(1L, job.plan!!.excludedRotationRows)
        job.observe(null)
        job.observe { if (job.stage == Stage.CONFIRM) assertEquals(1L, job.plan!!.samples) }
        job.dismiss()
        assertFalse(job.pick())
        job.write { error("Unconfirmed exclusion") }
        assertTrue(tasks.isEmpty())
        assertFalse(control.state.filesBusy)
    }

    @Test fun excludedRotationStillParticipatesInTheCheckBeforeOpeningTheDestination() {
        val saved = invalidRotation(withGyroscope = true)
        pick(saved)
        assertEquals(1L, job.plan!!.excludedRotationRows)
        File(saved.dir, MotionSensors.RELATIVE.stream + ".csv").appendText("extra")
        var opened = false
        job.write { opened = true; ByteArrayOutputStream() }
        deliver()
        assertEquals(Stage.CHANGED, job.stage)
        assertFalse(opened)
        assertFalse(control.state.filesBusy)
    }

    private fun ambientRecording(): SavedSession {
        val saved = recording()
        val light = AmbientLog(saved.dir.toPath(), AmbientKind.LIGHT, 0)
        light.registration(AmbientState.REGISTERED, 0)
        light.record(1, 2, 3, floatArrayOf(91f))
        light.stop(3)
        return saved
    }

    private fun confirmAmbient(saved: SavedSession) {
        job.inspect(saved, sensors = true)
        deliver()
        assertEquals(Stage.CONFIRM, job.stage)
        assertEquals(saved, job.session)
        assertNull(job.plan)
        assertEquals(1, job.ambientPlan!!.files.size)
        assertFalse(job.paired)
    }

    @Test fun pairingBelongsToOneConfirmedAmbientExportOnly() {
        val saved = ambientRecording()
        confirmAmbient(saved)
        job.pair(true)
        assertTrue(job.paired)
        job.observe(null)
        job.observe { assertTrue(job.ambient) }
        assertTrue(job.pick())
        job.pair(false)
        assertTrue(job.paired)
        val bytes = ByteArrayOutputStream()
        job.write { bytes }
        assertTrue(control.state.filesBusy)
        assertFalse(control.beginRemoval())
        assertNull(control.begin(false))
        deliver()
        assertEquals(Stage.SAVED, job.stage)
        assertEquals(3L, job.completed)
        assertFalse(control.state.filesBusy)
        val zip = ByteArrayInputStream(bytes.toByteArray())
        ZipInputStream(zip).use { input ->
            assertEquals("metadata.json", input.nextEntry.name)
            val metadata = JSONObject(input.readBytes().decodeToString())
            assertTrue(metadata.has("pair_tag"))
            assertNotEquals(saved.sessionId, metadata.getString("session_id"))
            assertEquals("light.csv", input.nextEntry.name)
            assertEquals("end.json", input.nextEntry.name)
            assertNull(input.nextEntry)
        }
        job.observe(null)
        job.dismiss()
        confirmAmbient(saved)
        assertTrue(job.pick())
        job.dismiss()
        job.write { error("Dismissed picker") }
        pick(saved)
        job.pair(true)
        assertFalse(job.paired)
        assertFalse(job.ambient)
        assertNull(job.ambientPlan)
    }

    @Test fun ambientExportRechecksSourceBeforeOpeningAndReleasesOnFailure() {
        val saved = ambientRecording()
        confirmAmbient(saved)
        assertTrue(job.pick())
        File(saved.dir, "ambient/light.csv").appendText("torn")
        var opened = false
        job.write { opened = true; ByteArrayOutputStream() }
        deliver()
        assertFalse(opened)
        assertEquals(Stage.CHANGED, job.stage)
        assertFalse(control.state.filesBusy)
        job.dismiss()
        confirmAmbient(saved)
        assertTrue(job.ambientPlan!!.partial)
        assertTrue(job.pick())
        job.write { throw IOException() }
        deliver()
        assertEquals(Stage.FAILED, job.stage)
        assertFalse(control.state.filesBusy)
        job.dismiss()
        confirmAmbient(saved)
        assertTrue(job.pick())
        job.write { opened = true; ByteArrayOutputStream() }
        job.stop()
        deliver()
        assertFalse(opened)
        assertEquals(Stage.CANCELLED, job.stage)
        assertFalse(control.state.filesBusy)
    }

    @Test fun missingIdentityAllowsStandaloneOnlyAndAChangedControlAborts() {
        val saved = ambientRecording()
        assertTrue(File(saved.dir, "metadata.json").delete())
        confirmAmbient(SavedSession.read(saved.dir))
        job.pair(true)
        assertFalse(job.canPair)
        assertFalse(job.paired)
        assertTrue(job.pick())
        assertTrue(control.beginRemoval())
        job.write { error("Already removing") }
        assertEquals(Stage.CHANGED, job.stage)
        assertTrue(tasks.isEmpty())
        assertTrue(control.state.filesBusy)
    }

    @Test fun staleAmbientPreviewCannotReplaceAMotionPlan() {
        val saved = ambientRecording()
        job.inspect(saved, sensors = true)
        job.dismiss()
        job.inspect(saved)
        deliver()
        assertEquals(Stage.CHECKING, job.stage)
        deliver()
        assertEquals(Stage.CONFIRM, job.stage)
        assertFalse(job.ambient)
        assertNotNull(job.plan)
        job.dismiss()
        job.inspect(recording(), sensors = true)
        deliver()
        assertEquals(Stage.UNAVAILABLE, job.stage)
        assertNull(job.ambientPlan)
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
