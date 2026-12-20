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
    var plan: MotionOnlyPlan? = null
        private set
    var completed = 0L
        private set
    val externalPending get() = stage in setOf(Stage.PICKING, Stage.WRITING, Stage.STOPPING)
    private var listener: (() -> Unit)? = null
    private var next = 0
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

    fun inspect(saved: SavedSession) {
        if (stage != Stage.IDLE || control.state.active || control.state.filesBusy) return
        initial = control.state
        val ticket = ++next
        show(Stage.CHECKING)
        io.execute {
            val result = runCatching { MotionOnlyPlan.inspect(saved.dir) }.getOrNull()
            main.execute {
                if (next == ticket && stage == Stage.CHECKING) {
                    if (result?.session != saved || control.state !== initial) show(Stage.UNAVAILABLE)
                    else {
                        plan = result
                        show(Stage.CONFIRM)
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
        plan = null
        show(Stage.IDLE)
    }

    fun stop() {
        if (stage != Stage.WRITING) return
        cancelled = true
        show(Stage.STOPPING)
    }

    fun write(open: () -> OutputStream) {
        if (stage != Stage.PICKING) return
        val confirmed = requireNotNull(plan)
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
                require(MotionOnlyPlan.inspect(confirmed.session.dir) == confirmed)
                if (cancelled) throw CancellationException()
                opened = true
                open().use { out ->
                    MotionOnlyZip.write(confirmed, out, progress = { n ->
                        main.execute {
                            if (next == ticket && stage == Stage.WRITING) {
                                completed = n
                                listener?.invoke()
                            }
                        }
                    }, cancelled = { cancelled })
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
