package com.snkisk.ski

import java.io.OutputStream
import java.util.concurrent.CancellationException
import java.util.concurrent.Executor

/** Retained across configuration changes. All transitions run on the main thread. */
internal class MotionSave(
    private val control: RecordingControl,
    private val io: Executor,
    private val main: Executor
) {
    enum class Stage {
        IDLE, CHECKING, CONFIRM, PICKING, WRITING, STOPPING, SAVED, CANCELLED, UNAVAILABLE, CHANGED, FAILED, INTERRUPTED
    }

    var stage = Stage.IDLE
        private set
    private sealed interface Preview {
        val session: SavedSession
        data class Motion(val result: MotionOnlyPlan) : Preview {
            override val session get() = result.session
        }
        data class Ambient(override val session: SavedSession, val result: AmbientPlan) : Preview
    }

    private var preview: Preview? = null
    val plan get() = (preview as? Preview.Motion)?.result
    val ambientPlan get() = (preview as? Preview.Ambient)?.result
    val session get() = preview?.session
    var ambient = false
        private set
    var paired = false
        private set
    val canPair get() = session?.editable == true && ambientPlan?.originalId == session?.sessionId
    fun pair(allowed: Boolean) {
        if (stage == Stage.CONFIRM && canPair) paired = allowed
    }
    var completed = 0L
        private set
    val externalPending get() = stage in setOf(Stage.PICKING, Stage.WRITING, Stage.STOPPING)
    private var listener: (() -> Unit)? = null
    @Volatile private var next = 0
    private var initial: RecordingState? = null
    @Volatile private var cancelled = false

    fun observe(update: (() -> Unit)?) {
        listener = update
        update?.invoke()
    }

    private fun show(value: Stage) {
        stage = value
        listener?.invoke()
    }

    fun inspect(saved: SavedSession, sensors: Boolean = false) {
        if (stage != Stage.IDLE || control.state.active || control.state.filesBusy) return
        ambient = sensors
        paired = false
        initial = control.state
        val ticket = ++next
        show(Stage.CHECKING)
        io.execute {
            val result = runCatching {
                if (sensors) Preview.Ambient(SavedSession.read(saved.dir),
                    AmbientPlan.inspect(saved.dir) { ticket != next })
                else Preview.Motion(MotionOnlyPlan.inspect(saved.dir) { ticket != next })
            }.getOrNull()
            main.execute {
                if (next == ticket && stage == Stage.CHECKING) {
                    if (result?.session != saved || control.state !== initial) show(Stage.UNAVAILABLE)
                    else {
                        preview = result
                        show(if (plan?.counts?.isEmpty() == true) Stage.UNAVAILABLE else Stage.CONFIRM)
                    }
                }
            }
        }
    }

    fun pick(): Boolean {
        if (stage != Stage.CONFIRM) return false
        if (control.state !== initial) {
            show(Stage.UNAVAILABLE)
            return false
        }
        show(Stage.PICKING)
        return true
    }

    fun pickerFailed() {
        if (stage == Stage.PICKING) show(Stage.FAILED)
    }

    fun lostRequest() {
        if (stage == Stage.IDLE) show(Stage.INTERRUPTED)
    }

    fun dismiss() {
        if (stage == Stage.WRITING || stage == Stage.STOPPING) return
        ++next
        initial = null
        preview = null
        ambient = false
        paired = false
        show(Stage.IDLE)
    }

    fun stop() {
        if (stage != Stage.WRITING) return
        cancelled = true
        show(Stage.STOPPING)
    }

    fun write(open: () -> OutputStream) {
        if (stage != Stage.PICKING) return
        val confirmed = requireNotNull(preview)
        val includeTag = paired && canPair
        if (control.state !== initial || !control.beginMotionSave()) {
            show(Stage.CHANGED)
            return
        }
        val ticket = next
        completed = 0
        cancelled = false
        show(Stage.WRITING)
        io.execute {
            var opened = false
            val result = try {
                // Do not open a provider in truncate mode until the confirmed source is rechecked.
                if (cancelled) throw CancellationException()
                val dir = confirmed.session.dir
                when (confirmed) {
                    is Preview.Motion -> confirmed.result.requireCurrent()
                    is Preview.Ambient -> {
                        require(SavedSession.read(dir) == confirmed.session)
                        require(AmbientPlan.inspect(dir) { cancelled } == confirmed.result)
                    }
                }
                if (cancelled) throw CancellationException()
                opened = true
                open().use { out ->
                    fun progress(n: Long) {
                        main.execute {
                            if (next == ticket && stage == Stage.WRITING) {
                                completed = n
                                listener?.invoke()
                            }
                        }
                    }
                    when (confirmed) {
                        is Preview.Motion -> MotionOnlyZip.write(confirmed.result, out,
                            progress = ::progress, cancelled = { cancelled })
                        is Preview.Ambient -> AmbientZip.write(confirmed.result, out, includeTag,
                            progress = { progress(it.toLong()) }, cancelled = { cancelled })
                    }
                }
                Stage.SAVED
            } catch (_: CancellationException) {
                Stage.CANCELLED
            } catch (_: Exception) {
                if (opened) Stage.FAILED else Stage.CHANGED
            }
            main.execute {
                control.finishMotionSave()
                show(if (cancelled) Stage.CANCELLED else result)
            }
        }
    }
}
