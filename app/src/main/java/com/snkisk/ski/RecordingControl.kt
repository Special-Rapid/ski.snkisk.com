package com.snkisk.ski

import java.util.UUID
import java.util.concurrent.Executor
import java.util.function.Consumer

enum class Phase { IDLE, STARTING, RECORDING, PAUSING, PAUSED, RESUMING, STOPPING, FINISHED }

enum class StopSource(val code: String) {
    APP("app"), NOTIFICATION_ACTION("notification_action"), NOTIFICATION_DELETE("notification_delete")
}

/** All timestamps are elapsedRealtimeNanos, including time spent in deep sleep. */
internal class RecordingWindow(val startNs: Long) {
    companion object { const val LIMIT_MS = 2 * 60 * 60 * 1000L }
    fun expired(nowNs: Long) = nowNs - startNs >= LIMIT_MS * 1_000_000L
}

data class Progress(
    val seconds: Long = 0,
    val streams: Map<Int, String> = emptyMap(),
    val reception: MotionReception = MotionReception(),
    val totalSamples: Long = 0,
    val clockWarning: Boolean = false,
    val travel: String? = null,
    val usingGps: Boolean = false,
    val paused: Boolean = false,
    val resumableGps: Boolean = false,
    val earlyReceipt: Boolean = false,
    val outsideSession: Boolean = false,
    val savedDirectory: String? = null,
    val estimatingHeight: Boolean = false,
    val heightChange: HeightChange? = null,
    val ambientStatus: String? = null
) {
    val needsTimingReview get() = clockWarning || earlyReceipt || outsideSession
    val needsLiveReview get() = reception.warning || needsTimingReview

    fun liveMessage(compact: Boolean, text: (Int) -> String): String {
        val timing = if (needsTimingReview) text(timingMessage(false)) else null
        return reception.message(compact, timing)
    }

    fun timingMessage(finished: Boolean): Int = when {
        outsideSession -> if (finished) R.string.outside_finished else R.string.outside_recording
        clockWarning -> if (finished) R.string.clock_warning_finished else R.string.clock_warning
        earlyReceipt -> if (finished) R.string.early_finished else R.string.early_recording
        else -> error("No timing warning")
    }
}

data class RecordingState(
    val id: String = "",
    val screenOff: Boolean = false,
    val phase: Phase = Phase.IDLE,
    val progress: Progress = Progress(),
    val reason: String = "",
    val profile: CaptureProfile = CaptureProfile(),
    val travelRequested: Boolean = false,
    val currentRate: Rate = profile.rate,
    val nextRate: Rate = currentRate,
    val markers: MarkerState = MarkerState(),
    val removing: Boolean = false,
    val savingMotion: Boolean = false,
    val ambient: AmbientSelection = AmbientSelection(),
    val stopSource: StopSource? = null,
    val practiceId: String? = null
) {
    val active get() = phase != Phase.IDLE && phase != Phase.FINISHED
    val filesBusy get() = removing || savingMotion
    val canBegin get() = !active && !filesBusy && practiceId == null
}

/** Main-thread only. A late notification must never stop a subsequent run. */
class RecordingControl(historyIo: Executor = SessionHistory.io) {
    private val observers = mutableSetOf<Consumer<RecordingState>>()
    private var writeMarker: ((Long, Int) -> Unit)? = null
    var state = RecordingState()
        private set(value) {
            field = value
            observers.toList().forEach { it.accept(value) }
        }

    // A normal recording can run during an export. A timed practice session cannot.
    val standardExport = StandardExport(historyIo) { state.practiceId != null }

    fun observe(callback: Consumer<RecordingState>) {
        observers.add(callback)
        callback.accept(state)
    }

    fun remove(callback: Consumer<RecordingState>) { observers.remove(callback) }

    internal fun beginPractice(): String? {
        if (!state.canBegin || standardExport.current != null) return null
        val id = UUID.randomUUID().toString()
        state = state.copy(practiceId = id)
        return id
    }

    internal fun endPractice(id: String) {
        if (state.practiceId == id) state = state.copy(practiceId = null)
    }

    fun beginMotionSave(): Boolean {
        if (!state.canBegin) return false
        state = state.copy(savingMotion = true)
        return true
    }

    fun finishMotionSave() {
        if (state.savingMotion) state = state.copy(savingMotion = false)
    }

    fun beginRemoval(): Boolean {
        if (!state.canBegin) return false
        state = state.copy(removing = true)
        return true
    }

    fun finishRemoval(directory: String?) {
        if (!state.removing) return
        state = if (directory != null && state.progress.savedDirectory == directory) RecordingState()
            else state.copy(removing = false)
    }

    fun begin(screenOff: Boolean, profile: CaptureProfile = CaptureProfile(),
              travelRequested: Boolean = false, ambient: AmbientSelection = AmbientSelection()): String? {
        if (!state.canBegin) return null
        writeMarker = null
        val id = UUID.randomUUID().toString()
        state = RecordingState(id, screenOff, Phase.STARTING, profile = profile,
            travelRequested = travelRequested, ambient = ambient)
        return id
    }

    fun update(id: String, progress: Progress) {
        if (state.id != id) return
        val expectedPause = when (state.phase) {
            Phase.STARTING, Phase.RECORDING, Phase.RESUMING -> false
            Phase.PAUSING, Phase.PAUSED -> true
            else -> return
        }
        // A progress message already queued on the main thread cannot undo a user request.
        if (progress.paused != expectedPause) return
        state = state.copy(phase = if (progress.paused) Phase.PAUSED else Phase.RECORDING,
            progress = progress, currentRate = if (state.phase == Phase.RESUMING) state.nextRate else state.currentRate)
    }

    internal fun markerWriter(id: String, write: ((Long, Int) -> Unit)?) {
        if (state.id == id) writeMarker = write
    }

    fun mark(id: String, pressedNs: Long): Boolean {
        val write = writeMarker ?: return false
        val markers = state.markers
        if (state.id != id || state.phase != Phase.RECORDING || !markers.available) return false
        state = state.copy(markers = markers.copy(pending = pressedNs, failed = false))
        write(pressedNs, markers.count)
        return true
    }

    internal fun markerResult(id: String, pressedNs: Long, savedNs: Long?) {
        val markers = state.markers
        if (state.id != id || !state.active || markers.pending != pressedNs) return
        val result = if (savedNs == null) markers.copy(pending = null, failed = true)
            else MarkerState(count = markers.count + 1, lastNs = savedNs)
        state = state.copy(markers = result)
    }

    fun pause(id: String): Boolean {
        if (state.id != id || state.phase != Phase.RECORDING) return false
        state = state.copy(phase = Phase.PAUSING)
        return true
    }

    fun chooseRate(id: String, rate: Rate): Boolean {
        if (state.id != id || state.phase != Phase.PAUSED) return false
        if (state.nextRate != rate) state = state.copy(nextRate = rate)
        return true
    }

    fun resume(id: String): Boolean {
        if (state.id != id || state.phase != Phase.PAUSED) return false
        state = state.copy(phase = Phase.RESUMING)
        return true
    }

    fun stop(id: String, source: StopSource): Boolean {
        if (source != StopSource.APP && !state.screenOff) return false
        return requestStop(id, "stopped", source)
    }

    fun stop(id: String, reason: String) = requestStop(id, reason, null)

    private fun requestStop(id: String, reason: String, source: StopSource?): Boolean {
        if (state.id != id || !state.active || state.phase == Phase.STOPPING) return false
        state = state.copy(phase = Phase.STOPPING, reason = reason, stopSource = source,
            nextRate = state.currentRate)
        return true
    }

    fun finish(id: String, reason: String, progress: Progress = state.progress) {
        if (state.id != id || !state.active) return
        writeMarker = null
        val marks = state.markers
        state = state.copy(phase = Phase.FINISHED, reason = reason, progress = progress,
            stopSource = state.stopSource.takeIf { reason == "stopped" },
            nextRate = state.currentRate, markers = marks.copy(pending = null, failed = marks.failed || marks.pending != null))
    }
}
