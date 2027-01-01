package com.snkisk.ski

import java.io.IOException
import java.util.concurrent.Executor
import java.util.concurrent.RejectedExecutionException
import java.util.function.Consumer

/** One standard or GPS-inclusive export per process. All transitions run on the main thread. */
class StandardExport internal constructor(
    private val io: Executor, private val practicing: () -> Boolean
) {
    class Request internal constructor(val code: Int, val source: String, val includeTravel: Boolean)

    fun interface Write {
        @Throws(IOException::class)
        fun run()
    }

    private val observers = mutableSetOf<Runnable>()
    private var lastCode = 0
    var current: Request? = null
        private set
    var writing = false
        private set

    fun observe(observer: Runnable) {
        observers.add(observer)
        observer.run()
    }

    fun remove(observer: Runnable) {
        observers.remove(observer)
    }

    private fun update(request: Request?, writing: Boolean = false) {
        current = request
        this.writing = writing
        observers.toList().forEach { it.run() }
    }

    fun choose(source: String, includeTravel: Boolean): Request? {
        if (current != null || practicing()) return null
        // The document picker echoes the low 16 bits. Ignore results from earlier choices.
        lastCode = lastCode % 65535 + 1
        return Request(lastCode, source, includeTravel).also { update(it) }
    }

    fun restore(code: Int, source: String, includeTravel: Boolean): Request? {
        if (code !in 1..65535 || writing || practicing()) return null
        // After process death only the pending picker can be restored, never a write.
        if (lastCode == 0) {
            lastCode = code
            update(Request(code, source, includeTravel))
        }
        return current?.takeIf { it.code == code && it.source == source && it.includeTravel == includeTravel }
    }

    fun cancel(request: Request) {
        if (current === request && !writing) update(null)
    }

    fun write(request: Request, main: Executor, save: Write, report: Consumer<Boolean>) {
        if (current !== request || writing) return
        update(request, writing = true)
        fun finish(saved: Boolean) {
            if (current !== request || !writing) return
            update(null)
            report.accept(saved)
        }
        try {
            io.execute {
                val saved = try {
                    save.run()
                    true
                } catch (_: IOException) {
                    false
                } catch (_: RuntimeException) {
                    false
                }
                main.execute { finish(saved) }
            }
        } catch (_: RejectedExecutionException) {
            finish(false)
        }
    }
}
