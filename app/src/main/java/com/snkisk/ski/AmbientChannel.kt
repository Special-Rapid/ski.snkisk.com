package com.snkisk.ski

import java.util.concurrent.atomic.AtomicInteger

/** Held for one recording only, outside the reusable motion profile. */
data class AmbientSelection(val light: Boolean = false, val proximity: Boolean = false) {
    internal val kinds get() = buildList {
        if (light) add(AmbientKind.LIGHT)
        if (proximity) add(AmbientKind.PROXIMITY)
    }
    val summary get() = kinds.joinToString("・") { it.label }
    internal val plannedBytes get() = kinds.size * AmbientLog.MAX_EVENTS * 384L
}

internal val AmbientKind.label get() = when (this) {
    AmbientKind.LIGHT -> "照度"
    AmbientKind.PROXIMITY -> "近接"
}

internal interface AmbientSource {
    /** Return a release callback, null for no hardware, or throw on registration failure. */
    fun listen(kind: AmbientKind, reading: (Long, Int, FloatArray) -> Unit): (() -> Unit)?
}

/** All file access and subscription changes are serialized on the motion writer. */
internal class AmbientChannel(
    private val log: AmbientLog,
    private val source: AmbientSource,
    private val window: RecordingWindow,
    private val clock: () -> Long,
    private val enqueue: (() -> Unit) -> Unit
) {
    private var release: (() -> Unit)? = null
    @Volatile private var current: Subscription? = null

    // Only the input thread calls receive. A distinct listener owns each continuous period.
    private inner class Subscription {
        private val pending = AtomicInteger()
        private var full = false

        fun receive(measured: Long, accuracy: Int, values: FloatArray) {
            if (current !== this || full) return
            val received = clock()
            if (window.expired(received)) return
            if (pending.incrementAndGet() > MAX_PENDING) {
                pending.decrementAndGet()
                full = true
                enqueue {
                    if (current === this) {
                        log.overload(received)
                        detach()
                    }
                }
                return
            }
            // Android reuses the event's buffer after the callback returns.
            val snapshot = if (values.size <= AmbientLog.MAX_VALUES) values.copyOf() else floatArrayOf()
            enqueue {
                pending.decrementAndGet()
                if (current === this) {
                    log.record(measured, received, accuracy, snapshot)
                    if (!log.active) detach()
                }
            }
        }
    }

    fun start() {
        if (log.state != AmbientState.NEW && log.state != AmbientState.PAUSED) return
        val listener = Subscription()
        current = listener
        val since = clock()
        val result = try {
            release = source.listen(log.kind, listener::receive)
            if (release != null) AmbientState.REGISTERED else AmbientState.UNSUPPORTED
        } catch (_: RuntimeException) {
            AmbientState.REGISTRATION_FAILED
        }
        log.registration(result, since)
        if (!log.active) detach()
    }

    private fun detach() {
        current = null
        val callback = release
        release = null
        try { callback?.invoke() } catch (_: RuntimeException) { /* Late callbacks are ignored. */ }
    }

    fun pause(now: Long) {
        detach()
        log.pause(now)
    }

    fun checkpoint() {
        log.checkpoint()
        if (!log.active) detach()
    }

    fun stop(now: Long) {
        detach()
        log.stop(now)
    }

    fun message(): String {
        val status = when (log.state) {
            AmbientState.NEW -> "準備中"
            AmbientState.REGISTERED -> if (log.count == 0) "受信待ち" else "記録中"
            AmbientState.PAUSED -> "一時停止中"
            AmbientState.UNSUPPORTED -> "非搭載"
            AmbientState.REGISTRATION_FAILED -> "登録できません"
            AmbientState.OVERLOADED -> "処理が追いつかず停止"
            AmbientState.INVALID -> "値を読み取れず停止"
            AmbientState.LIMIT -> "上限で停止"
            AmbientState.STOPPED -> "終了"
            AmbientState.IO_FAILED -> "保存を確認できません"
        }
        return "${log.kind.label}　$status（${log.count}件）"
    }

    companion object {
        const val MAX_PENDING = 32
    }
}
