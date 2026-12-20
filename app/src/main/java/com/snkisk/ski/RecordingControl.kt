package com.snkisk.ski

import java.util.UUID
import java.util.function.Consumer

enum class Phase { IDLE, STARTING, RECORDING, STOPPING, FINISHED }

/** All timestamps are elapsedRealtimeNanos, including time spent in deep sleep. */
internal class RecordingWindow(val startNs: Long) {
    companion object { const val LIMIT_MS = 2 * 60 * 60 * 1000L }
    fun expired(nowNs: Long) = nowNs - startNs >= LIMIT_MS * 1_000_000L
}

data class Progress(
    val seconds: Long = 0,
    val streams: Map<Int, String> = emptyMap(),
    val receiving: Boolean = false,
    val totalSamples: Long = 0,
    val clockWarning: Boolean = false,
    val travel: String? = null,
    val usingGps: Boolean = false
)

data class RecordingState(
    val id: String = "",
    val screenOff: Boolean = false,
    val phase: Phase = Phase.IDLE,
    val progress: Progress = Progress(),
    val reason: String = "",
    val profile: CaptureProfile = CaptureProfile(),
    val travelRequested: Boolean = false
) {
    val active get() = phase == Phase.STARTING || phase == Phase.RECORDING || phase == Phase.STOPPING
}

/** Main-thread only. A late notification must never stop a subsequent run. */
class RecordingControl {
    private val observers = mutableSetOf<Consumer<RecordingState>>()
    var state = RecordingState()
        private set(value) {
            field = value
            observers.toList().forEach { it.accept(value) }
        }

    fun observe(callback: Consumer<RecordingState>) {
        observers.add(callback)
        callback.accept(state)
    }

    fun remove(callback: Consumer<RecordingState>) { observers.remove(callback) }

    fun begin(screenOff: Boolean, profile: CaptureProfile = CaptureProfile(),
              travelRequested: Boolean = false): String? {
        if (state.active) return null
        val id = UUID.randomUUID().toString()
        state = RecordingState(id, screenOff, Phase.STARTING, profile = profile, travelRequested = travelRequested)
        return id
    }

    fun update(id: String, progress: Progress) {
        if (state.id == id && (state.phase == Phase.STARTING || state.phase == Phase.RECORDING))
            state = state.copy(phase = Phase.RECORDING, progress = progress)
    }

    fun stop(id: String, reason: String): Boolean {
        if (state.id != id || !state.active || state.phase == Phase.STOPPING) return false
        state = state.copy(phase = Phase.STOPPING, reason = reason)
        return true
    }

    fun finish(id: String, reason: String, progress: Progress = state.progress) {
        if (state.id == id && state.active)
            state = state.copy(phase = Phase.FINISHED, reason = reason, progress = progress)
    }
}
