package com.snkisk.ski

import android.os.Handler
import android.os.Looper
import java.io.File
import java.util.concurrent.Executor

/** Survives configuration changes, without keeping views or an activity alive. */
internal class PracticeUpdate(
    val entry: PracticeAttempt,
    private val removeAt: Long? = null,
    private val io: Executor = SessionHistory.io,
    private val ui: Executor = Executor { Handler(Looper.getMainLooper()).post(it) }
) {
    enum class State { NEW, RUNNING, DONE, FULL, CHANGED, ERROR }
    private var expected: Long? = null // SessionHistory.io only
    private var state = State.NEW
    var observer: ((State) -> Unit)? = null
        set(value) {
            field = value
            value?.invoke(state)
        }

    fun submit(root: File?) {
        if (state != State.NEW && state != State.ERROR && state != State.FULL) return
        state = State.RUNNING
        observer?.invoke(state)
        io.execute {
            val outcome = try {
                val history = PracticeHistory(checkNotNull(root))
                if (removeAt == null) {
                    val revision = expected ?: history.read().revision.also { expected = it }
                    history.save(revision, entry)
                } else {
                    history.remove(removeAt, entry)
                }
                State.DONE
            } catch (_: HistoryFull) {
                // No write took place. The user may free space and retry this same exercise.
                expected = null
                State.FULL
            } catch (_: HistoryChanged) {
                State.CHANGED
            } catch (_: Exception) {
                State.ERROR
            }
            ui.execute {
                state = outcome
                observer?.invoke(outcome)
            }
        }
    }
}
