package com.snkisk.ski

import java.util.function.Consumer
import org.junit.Assert.*
import org.junit.Test

class RecordingControlTest {
    @Test fun notifyClockWarningsWithoutConflatingEarlyReceiptsAndLargeOffsets() {
        val early = Progress(earlyReceipt = true)
        assertTrue(early.needsTimingReview)
        assertEquals(R.string.early_recording, early.timingMessage(false))
        assertEquals(R.string.early_finished, early.timingMessage(true))
        val shifted = early.copy(clockWarning = true)
        assertEquals(R.string.clock_warning, shifted.timingMessage(false))
        assertEquals(R.string.clock_warning_finished, shifted.timingMessage(true))
        val outside = shifted.copy(outsideSession = true)
        assertEquals(R.string.outside_recording, outside.timingMessage(false))
        assertEquals(R.string.outside_finished, outside.timingMessage(true))
        assertFalse(Progress().needsTimingReview)
    }

    @Test fun changesArePendingUntilResumeAndDoNotMutateTheStartingProfile() {
        val control = RecordingControl()
        val profile = CaptureProfile(rate = Rate.HIGH, position = Position.WAIST)
        val id = control.begin(true, profile, true)!!
        control.update(id, Progress())
        assertFalse(control.chooseRate(id, Rate.ECONOMY))
        assertTrue(control.pause(id))
        assertFalse(control.chooseRate(id, Rate.ECONOMY))
        control.update(id, Progress(paused = true))
        assertFalse(control.chooseRate("previous", Rate.ECONOMY))
        assertTrue(control.chooseRate(id, Rate.ECONOMY))
        control.update(id, Progress(seconds = 60, paused = true))
        assertEquals(Rate.HIGH, control.state.currentRate)
        assertEquals(Rate.ECONOMY, control.state.nextRate)
        assertEquals(Phase.PAUSED, control.state.phase)
        assertTrue(control.resume(id))
        assertFalse(control.chooseRate(id, Rate.STANDARD))
        control.update(id, Progress(paused = true))
        assertEquals(Rate.HIGH, control.state.currentRate)
        control.update(id, Progress())
        assertEquals(Rate.ECONOMY, control.state.currentRate)
        assertEquals(profile, control.state.profile)
        assertTrue(control.state.travelRequested)
        assertTrue(control.pause(id))
        control.update(id, Progress(paused = true))
        assertEquals(Rate.ECONOMY, control.state.nextRate)
        assertTrue(control.chooseRate(id, Rate.STANDARD))
        assertTrue(control.stop(id, "stopped"))
        assertEquals(Rate.ECONOMY, control.state.nextRate)
        control.finish(id, "stopped")
        assertFalse(control.chooseRate(id, Rate.HIGH))
        control.begin(false)
        assertEquals(Rate.STANDARD, control.state.nextRate)
    }

    private val control = RecordingControl()

    @Test fun travelSelectionAndProgressAreBoundToOneRun() {
        val first = checkNotNull(control.begin(true, travelRequested = true))
        assertTrue(control.state.travelRequested)
        control.update(first, Progress(travel = "active", usingGps = true))
        assertTrue(control.state.progress.usingGps)
        control.stop(first, "stopped")
        control.finish(first, "stopped")
        val second = checkNotNull(control.begin(true))
        control.update(first, Progress(travel = "late", usingGps = true))
        assertEquals(second, control.state.id)
        assertFalse(control.state.travelRequested)
        assertFalse(control.state.progress.usingGps)
        assertNull(control.state.progress.travel)
    }

    @Test fun deadlineIncludesSleepEvenWhenHandlerHasNotFired() {
        val start = 9_900_000_000_000_001L
        val window = RecordingWindow(start)
        val limit = start + 7_200_000_000_000L
        assertFalse(window.expired(start))
        assertFalse(window.expired(limit - 1))
        assertTrue(window.expired(limit))
        assertTrue(window.expired(limit + 3_600_000_000_000L))
    }

    @Test fun onlyTheWriterCanConfirmAnExplicitPauseOrResume() {
        val id = checkNotNull(control.begin(true, travelRequested = true))
        assertFalse(control.pause(id))
        control.update(id, Progress(totalSamples = 6, usingGps = true))
        assertFalse(control.pause("earlier"))
        assertTrue(control.pause(id))
        assertFalse(control.pause(id))
        assertFalse(control.resume(id))
        control.update(id, Progress(totalSamples = 8))
        assertEquals(Phase.PAUSING, control.state.phase)
        control.update(id, Progress(totalSamples = 9, paused = true, resumableGps = true))
        assertEquals(Phase.PAUSED, control.state.phase)
        assertTrue(control.state.active)
        assertTrue(control.state.progress.resumableGps)
        assertNull(control.begin(true))
        assertFalse(control.resume("earlier"))
        assertTrue(control.resume(id))
        assertFalse(control.resume(id))
        control.update(id, Progress(paused = true))
        assertEquals(Phase.RESUMING, control.state.phase)
        control.update(id, Progress(totalSamples = 10))
        assertEquals(Phase.RECORDING, control.state.phase)
        assertEquals(id, control.state.id)
        assertEquals(10L, control.state.progress.totalSamples)
    }

    @Test fun aStopDuringAPauseOrTransitionCannotBeUndone() {
        for (phase in listOf(Phase.PAUSING, Phase.PAUSED, Phase.RESUMING)) {
            val id = checkNotNull(control.begin(false))
            control.update(id, Progress())
            control.pause(id)
            if (phase != Phase.PAUSING) control.update(id, Progress(paused = true))
            if (phase == Phase.RESUMING) control.resume(id)
            assertEquals(phase, control.state.phase)
            assertTrue(control.stop(id, "time_limit"))
            assertFalse(control.resume(id))
            control.update(id, Progress())
            control.update(id, Progress(paused = true))
            assertEquals(Phase.STOPPING, control.state.phase)
            control.finish(id, "time_limit")
            assertFalse(control.state.active)
        }
    }

    @Test fun onlyFirstStopCanFinalizeTheSession() {
        val phases = mutableListOf<Phase>()
        control.observe { phases.add(it.phase) }
        val id = checkNotNull(control.begin(screenOff = true))
        assertNull(control.begin(false))
        control.update(id, Progress(seconds = 11))
        assertTrue(control.stop(id, "stopped"))
        assertFalse(control.stop(id, "interrupted"))
        assertNull(control.begin(false))
        control.update(id, Progress(seconds = 100))
        assertEquals(11L, control.state.progress.seconds)
        control.finish(id, "stopped", Progress(seconds = 12, clockWarning = true))
        control.finish(id, "error")
        assertEquals("stopped", control.state.reason)
        assertEquals(12L, control.state.progress.seconds)
        assertTrue(control.state.progress.clockWarning)
        assertEquals(listOf(Phase.IDLE, Phase.STARTING, Phase.RECORDING,
            Phase.STOPPING, Phase.FINISHED), phases)
    }

    @Test fun onlyTheFirstAcceptedStopRouteSurvivesRepeatedOrStaleActions() {
        var previous = ""
        for (source in StopSource.entries) {
            val id = checkNotNull(control.begin(true))
            assertNull(control.state.stopSource)
            control.update(id, Progress())
            assertTrue(control.pause(id))
            control.update(id, Progress(paused = true))
            assertEquals(Phase.PAUSED, control.state.phase)
            assertFalse(control.stop(previous, StopSource.NOTIFICATION_DELETE))
            assertTrue(control.stop(id, source))
            assertEquals(source, control.state.stopSource)
            for (later in StopSource.entries) assertFalse(control.stop(id, later))
            assertFalse(control.stop(id, "time_limit"))
            assertEquals("stopped", control.state.reason)
            control.finish(id, "stopped")
            assertEquals(source, control.state.stopSource)
            previous = id
        }
    }

    @Test fun failedOrAutomaticStopsCannotClaimAUserAction() {
        val first = checkNotNull(control.begin(false))
        assertFalse(control.stop(first, StopSource.NOTIFICATION_ACTION))
        assertFalse(control.stop(first, StopSource.NOTIFICATION_DELETE))
        assertTrue(control.stop(first, StopSource.APP))
        control.finish(first, "error")
        assertNull(control.state.stopSource)
        val next = checkNotNull(control.begin(true))
        assertTrue(control.stop(next, "time_limit"))
        assertFalse(control.stop(next, StopSource.NOTIFICATION_ACTION))
        control.finish(next, "time_limit")
        assertNull(control.state.stopSource)
    }

    @Test fun returningToAnActiveCaptureReplaysLatestCounts() {
        val first = mutableListOf<RecordingState>()
        val observer = Consumer<RecordingState> { first.add(it) }
        control.observe(observer)
        val id = checkNotNull(control.begin(true))
        control.remove(observer)
        control.update(id, Progress(seconds = 350, totalSamples = 140000))
        assertEquals(2, first.size)
        val resumed = mutableListOf<RecordingState>()
        control.observe { resumed.add(it) }
        assertEquals(140000L, resumed.single().progress.totalSamples)
        assertTrue(resumed.single().screenOff)
        assertTrue(resumed.single().active)
    }

    @Test fun staleNotificationOrWriterCannotAffectNextRun() {
        val old = checkNotNull(control.begin(true))
        assertTrue(control.stop(old, "time_limit"))
        control.finish(old, "time_limit")
        val fresh = checkNotNull(control.begin(false))
        assertNotEquals(old, fresh)
        assertFalse(control.stop(old, "stopped"))
        control.update(old, Progress(totalSamples = 200))
        control.finish(old, "error")
        assertEquals(RecordingState(fresh, false, Phase.STARTING), control.state)
    }

    @Test fun handlesStopDuringStartupAndFailedStarts() {
        val id = checkNotNull(control.begin(false))
        assertTrue(control.stop(id, "interrupted"))
        control.update(id, Progress())
        assertEquals(Phase.STOPPING, control.state.phase)
        control.finish(id, "error")
        assertEquals("error", control.state.reason)
        val next = checkNotNull(control.begin(true))
        control.finish(next, "start_failed")
        assertFalse(control.state.active)
        assertNotNull(control.begin(false))
    }
}
