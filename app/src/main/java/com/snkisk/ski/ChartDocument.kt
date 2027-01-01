package com.snkisk.ski

import android.content.ContentResolver
import android.net.Uri
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import java.io.InputStream
import java.nio.charset.CharacterCodingException
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.SynchronousQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** Use the application resolver. A stalled document provider must not block recording I/O. */
internal class ChartDocument(
    private val resolver: ContentResolver,
    private val uri: Uri
) : ChartRequest {
    companion object {
        private const val TIMEOUT_MS = 10_000L
        private fun pool() = ThreadPoolExecutor(0, 2, 30, TimeUnit.SECONDS, SynchronousQueue())
        private val reads = pool()
        private val stops = pool()
    }

    private val main = Handler(Looper.getMainLooper())
    private val signal = CancellationSignal()
    private val stream = AtomicReference<InputStream?>()
    private var listener: ((ChartRead) -> Unit)? = null
    @Volatile private var stopped = false
    private val timeout = Runnable {
        val notify = listener
        cancel()
        notify?.invoke(ChartRead.Problem.TIMEOUT)
    }

    override fun start(complete: (ChartRead) -> Unit) {
        require(listener == null && !stopped)
        listener = complete
        main.postDelayed(timeout, TIMEOUT_MS)
        try {
            reads.execute {
                val result = read()
                main.post { deliver(result) }
            }
        } catch (_: RejectedExecutionException) {
            deliver(ChartRead.Problem.BUSY)
        }
    }

    private fun deliver(result: ChartRead) {
        main.removeCallbacks(timeout)
        val notify = listener
        listener = null
        notify?.invoke(result)
    }

    private fun read(): ChartRead = try {
        val file = resolver.openAssetFileDescriptor(uri, "r", signal)
        if (file == null) ChartRead.Problem.OPEN else file.use {
            it.createInputStream().use { input ->
                stream.set(input)
                if (stopped) ChartRead.Problem.CANCELLED else ChartRead.Loaded(ChartReader.read(input))
            }
        }
    } catch (_: CharacterCodingException) {
        ChartRead.Problem.INVALID
    } catch (_: IllegalArgumentException) {
        ChartRead.Problem.INVALID
    } catch (_: Exception) {
        ChartRead.Problem.OPEN
    } finally {
        stream.set(null)
    }

    override fun cancel() {
        if (stopped) return
        stopped = true
        listener = null
        main.removeCallbacks(timeout)
        // Either operation can involve another process. Never wait for it on the UI thread.
        try {
            stops.execute {
                runCatching { signal.cancel() }
                runCatching { stream.getAndSet(null)?.close() }
            }
        } catch (_: RejectedExecutionException) {
            // A late reader still owns and closes its descriptor. No callback can reach this screen.
        }
    }
}
