package com.snkisk.ski

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.SystemClock.elapsedRealtimeNanos
import java.time.Instant
import java.util.concurrent.atomic.AtomicInteger

/** One run. The input thread timestamps callbacks, the writer serializes all file access. */
internal class MotionCapture(
    private val context: Context,
    private val screenOff: Boolean,
    private val profile: CaptureProfile,
    travelRequested: Boolean,
    private val travelBlocked: TravelState?,
    private val ambientSelection: AmbientSelection,
    private val onProgress: (Progress) -> Unit,
    private val onFinished: (String, Progress) -> Unit
) {
    val window = RecordingWindow(elapsedRealtimeNanos())
    private val startedAt = Instant.now()
    private val root = context.filesDir.toPath()
    private val space = RecordingSpace { DeviceStatus.availableBytes(context) }
    private val sensors = context.getSystemService(SensorManager::class.java)
    private val power = context.getSystemService(PowerManager::class.java)
    private val inputThread = HandlerThread("motion-input").apply { start() }
    private val input = Handler(inputThread.looper)
    private val writerThread = HandlerThread("motion-writer").apply { start() }
    private val writer = Handler(writerThread.looper)
    private val travel = if (travelRequested) TravelCapture(context, input, writer, window) else null
    private val ambient = mutableListOf<AmbientChannel>()
    private val pending = AtomicInteger()
    private var session: Session? = null
    private val capabilities = mutableMapOf<String, String>()
    private var lastStatus: Long? = null
    private var lastScreen: Boolean? = null
    private var closed = false
    @Volatile private var stopping = false
    @Volatile private var listener: Subscription? = null

    fun start() {
        writer.post {
            guard {
                if (space.deferStart(elapsedRealtimeNanos())) {
                    finish("storage_start")
                    return@guard
                }
                val log = Session(root, window.startNs, startedAt, screenOff, profile)
                session = log
                val current = Subscription().also { listener = it }
                val initial = mutableMapOf<String, InitialSensor>()
                for (motion in profile.selection.sensors) {
                    capabilities[motion.stream] = sensors.lookup(motion).registration { sensor ->
                        val active = register(sensor, current, profile.rate)
                        if (active) initial[motion.stream] = InitialSensor.read(sensor, motion)
                        active
                    }
                }
                log.configure(capabilities, initial)
                log.event(elapsedRealtimeNanos(), "start")
                travel?.start(log.dir.toFile(), travelBlocked)
                for (kind in ambientSelection.kinds) {
                    if (stopping) break
                    val store = AmbientLog(log.dir, kind, window.startNs)
                    val channel = AmbientChannel(store, AndroidAmbientSource(sensors, input), window,
                        ::elapsedRealtimeNanos) { task -> writer.post { if (!closed) task() } }
                    ambient.add(channel)
                    channel.start()
                }
                // Callbacks cannot reach the writer until setup returns.
                log.sensorsReady(elapsedRealtimeNanos())
                tick.run()
            }
        }
    }

    private fun register(sensor: Sensor, current: Subscription, rate: Rate): Boolean = try {
        sensors.registerListener(current, sensor, rate.periodUs, input)
    } catch (_: RuntimeException) {
        false
    }

    // A queued callback belongs to exactly one period of continuous recording.
    private inner class Subscription : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            val received = elapsedRealtimeNanos()
            // A delivery may arrive immediately on wake, before the main-thread timer.
            if (listener !== this || window.expired(received)) return
            val utc = Instant.now()
            val sensor = MotionSensors.byType[event.sensor.type] ?: return
            if (!profile.selection.includes(sensor)) return
            val stream = sensor.stream
            val measured = event.timestamp
            val accuracy = event.accuracy
            val values = event.values.copyOf()
            // Explicitly flag an overloaded writer instead of silently dropping or growing forever.
            if (pending.incrementAndGet() > 4096) {
                sensors.unregisterListener(this)
                pending.decrementAndGet()
                writer.post { if (listener === this) finish("overloaded") }
                return
            }
            writer.post {
                pending.decrementAndGet()
                if (listener === this) guard { session?.sample(stream, measured, received, utc, accuracy, values) }
            }
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
    }

    fun mark(pressedNs: Long, expected: Int, result: (Long?) -> Unit) {
        // Queue before any later pause or stop. Never change the motion timeline on failure.
        if (!writer.post {
            val saved = runCatching {
                check(!closed && !window.expired(pressedNs))
                val id = checkNotNull(session).markerSession(pressedNs)
                val elapsed = pressedNs - window.startNs
                val available = DeviceStatus.availableBytes(context)
                check(available >= RecordingSpace.STOP_MIB * 1_048_576L + 4096L)
                SessionMarkers(context.noBackupFilesDir).append(id, expected, elapsed)
                elapsed
            }.getOrNull()
            result(saved)
        }) result(null)
    }

    fun pause() {
        writer.post {
            guard {
                val log = checkNotNull(session)
                if (stopping || log.paused()) return@guard
                val now = elapsedRealtimeNanos()
                if (window.expired(now)) {
                    finish("time_limit")
                    return@guard
                }
                if (stopForStorage(now, force = true)) return@guard
                listener?.let { sensors.unregisterListener(it) }
                listener = null
                ambient.forEach { it.pause(now) }
                travel?.pause(now)
                log.pause(now)
                recordDeviceState(log, now, force = true)
                onProgress(snapshot(log, now))
            }
        }
    }

    fun resume(rate: Rate) {
        writer.post {
            guard {
                val log = checkNotNull(session)
                if (stopping || !log.paused()) return@guard
                val now = elapsedRealtimeNanos()
                if (window.expired(now)) {
                    finish("time_limit")
                    return@guard
                }
                if (stopForStorage(now, force = true)) return@guard
                // Observe a wake before resume so it cannot create a zero-length screen-off run.
                recordDeviceState(log, now, force = true)
                val current = Subscription().also { listener = it }
                log.resume(now, rate) { stream ->
                    val motion = MotionSensors.entries.first { it.stream == stream }
                    val sensor = sensors.lookup(motion).sensor
                    sensor != null && register(sensor, current, rate)
                }
                ambient.forEach { it.start() }
                travel?.resume(now)
                log.sensorsReady(elapsedRealtimeNanos())
                onProgress(snapshot(log, now))
            }
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            guard {
                val log = checkNotNull(session)
                val now = elapsedRealtimeNanos()
                if (stopping || stopForStorage(now)) return@guard
                log.checkpoint(now)
                recordDeviceState(log, now)
                ambient.forEach { it.checkpoint() }
                travel?.tick(now)
                onProgress(snapshot(log, now))
                writer.postDelayed(this, 500)
            }
        }
    }

    private fun recordDeviceState(log: Session, now: Long, force: Boolean = false) {
        val interactive = try { power.isInteractive } catch (_: RuntimeException) { null }
        val event = DeviceStatus.screenEvent(lastStatus == null, lastScreen, interactive)
        if (event != null) {
            log.event(now, event)
            lastScreen = interactive
        } else if (!force && lastStatus?.let { now - it < 60_000_000_000L } == true) {
            return
        }
        log.deviceStatus(now, interactive, DeviceStatus.read(context))
        lastStatus = now
    }

    private fun snapshot(log: Session, now: Long): Progress {
        val states = MotionSensors.entries.associate { motion ->
            val state = when (capabilities[motion.stream]) {
                null -> if (profile.selection.includes(motion)) "登録状態不明" else "未選択"
                "unsupported" -> "非搭載"
                else -> log.state(motion.stream, now)
            }
            motion.type to state
        }
        return Progress((now - log.start) / 1_000_000_000L, states,
            log.reception(now), log.sampleCount(), log.clockWarning(),
            travel?.message, travel?.active == true, log.paused(), travel?.resumable == true,
            log.earlyReceipt(), log.outsideSession(), log.dir.fileName.toString(),
            estimatingHeight = log.estimatingHeight(), heightChange = log.heightChange(now),
            ambientStatus = ambient.takeIf { it.isNotEmpty() }?.joinToString("\n") { it.message() })
    }

    private fun stopForStorage(now: Long, force: Boolean = false): Boolean {
        if (!space.shouldStop(now, force)) return false
        stop("low_storage")
        return true
    }

    /** Registration completes on the writer before input is drained, even on an immediate stop. */
    @Synchronized fun stop(reason: String, source: StopSource? = null) {
        if (stopping) return
        stopping = true
        travel?.cancel()
        writer.post {
            if (!closed) {
                travel?.stop()
                val now = elapsedRealtimeNanos()
                ambient.forEach { it.stop(now) }
                writer.removeCallbacks(tick)
                listener?.let { sensors.unregisterListener(it) }
                input.post { writer.post { finish(reason, source) } }
            }
        }
    }

    private inline fun guard(block: () -> Unit) {
        if (closed) return
        try { block() } catch (_: Exception) { finish("error") }
    }

    private fun finish(reason: String, source: StopSource? = null) {
        if (closed) return
        closed = true
        travel?.stop()
        writer.removeCallbacks(tick)
        listener?.let { sensors.unregisterListener(it) }
        listener = null
        inputThread.quitSafely()
        val now = elapsedRealtimeNanos()
        ambient.forEach { it.stop(now) }
        val finishedAt = Instant.now()
        var result = reason
        val log = session
        try {
            if (log != null) {
                try {
                    recordDeviceState(log, now, force = true)
                    log.event(now, if (reason == "low_storage") "interrupted" else reason)
                } catch (_: Exception) {
                    result = "error"
                }
                log.finish(result, now, finishedAt, source)
            }
        } catch (_: Exception) {
            result = "error"
        } finally {
            session = null
            writerThread.quitSafely()
            // Closing can detect a wall clock correction after the final sensor event.
            onFinished(result, if (log == null) Progress() else snapshot(log, now))
        }
    }
}
