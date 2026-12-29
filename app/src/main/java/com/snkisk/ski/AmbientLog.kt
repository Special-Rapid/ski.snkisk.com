package com.snkisk.ski

import java.io.Writer
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.Path
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.WRITE

/** These streams report changes. They have no requested rate or motion gap statistic. */
internal enum class AmbientKind(val file: String, val unit: String) {
    LIGHT("light.csv", "lx"),
    PROXIMITY("proximity.csv", "cm");

    val header get() = "received_elapsed_ns,event,sequence,measured_elapsed_ns,accuracy,status,values_$unit"

    companion object {
        const val DIRECTORY = "ambient"
        val files = entries.map { it.file }.toSet()
    }
}

internal enum class AmbientState {
    NEW, REGISTERED, PAUSED, UNSUPPORTED, REGISTRATION_FAILED, OVERLOADED, INVALID, LIMIT, STOPPED, IO_FAILED
}

/** One independent file per selected sensor. All calls run on the recording writer. */
internal class AmbientLog(
    directory: Path,
    val kind: AmbientKind,
    private val start: Long,
    private val limit: Int = MAX_EVENTS,
    open: (Path) -> Writer = { Files.newBufferedWriter(it, CREATE_NEW, WRITE) }
) {
    companion object {
        const val MAX_EVENTS = 100_000
        const val MAX_VALUES = 16
    }

    private var output: Writer? = null
    var state = AmbientState.NEW
        private set
    val active get() = state == AmbientState.REGISTERED
    var count = 0
        private set
    private var events = 0
    private var since = start
    private var lastReceipt = start
    private var lastMeasurement: Long? = null

    init {
        require(limit in 1..MAX_EVENTS)
        write {
            val folder = directory.resolve(AmbientKind.DIRECTORY)
            if (Files.notExists(folder, NOFOLLOW_LINKS)) Files.createDirectory(folder)
            check(Files.isDirectory(folder, NOFOLLOW_LINKS))
            output = open(folder.resolve(kind.file))
            output!!.write(kind.header + "\n")
        }
    }

    private inline fun write(block: () -> Unit) {
        try {
            block()
        } catch (_: Exception) {
            state = AmbientState.IO_FAILED
            try { output?.close() } catch (_: Exception) { /* Keep the failure state. */ }
            output = null
        }
    }

    private fun transition(next: AmbientState, now: Long) {
        val stream = output ?: return
        write {
            val time = maxOf(now, lastReceipt)
            val result = if (now < lastReceipt) AmbientState.INVALID else next
            stream.write("${time - start},${result.name.lowercase()},,,,,\n")
            if (result == AmbientState.REGISTERED || result == AmbientState.PAUSED) stream.flush()
            else {
                stream.close()
                output = null
            }
            state = result
            lastReceipt = time
        }
    }

    fun registration(result: AmbientState, now: Long) {
        if (state != AmbientState.NEW && state != AmbientState.PAUSED) return
        require(result == AmbientState.REGISTERED || result == AmbientState.REGISTRATION_FAILED ||
            result == AmbientState.UNSUPPORTED)
        since = now
        lastMeasurement = null
        transition(result, now)
    }

    fun pause(now: Long) {
        if (active) transition(AmbientState.PAUSED, now)
    }

    fun stop(now: Long) = transition(AmbientState.STOPPED, now)

    fun overload(now: Long) {
        if (active) transition(AmbientState.OVERLOADED, now)
    }

    fun checkpoint() = write { output?.flush() }

    fun record(measured: Long, received: Long, accuracy: Int, values: FloatArray) {
        val stream = output ?: return
        if (!active || received < lastReceipt) return
        val last = lastMeasurement
        val status = when {
            measured < since -> "stale"
            values.size !in 1..MAX_VALUES || values.any { !it.isFinite() } ->
                return transition(AmbientState.INVALID, received)
            measured > received -> "early_receipt"
            last != null && measured == last -> "duplicate"
            last != null && measured < last -> "reversed"
            else -> "ok"
        }
        write {
            if (status == "stale") {
                // A cached value can predate registration. Keep only the receipt.
                stream.write("${received - start},stale,,,,,\n")
            } else {
                stream.write("${received - start},sample,${count + 1},${measured - start},$accuracy,$status," +
                    values.joinToString(" ") + "\n")
                count++
                lastMeasurement = measured
            }
            lastReceipt = received
            events++
            if (events == limit) transition(AmbientState.LIMIT, received)
        }
    }
}
