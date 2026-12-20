package com.snkisk.ski

import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.util.concurrent.CancellationException

internal const val RECORDING_HEADER = "session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns," +
    "received_elapsed_ns,received_utc,accuracy,status,values_native"

internal fun checkReaderRunning() {
    if (Thread.currentThread().isInterrupted) throw CancellationException()
}

/** Seek only to validated row boundaries. The logger writes one short ASCII line per event. */
internal inline fun readRecordingLines(file: File, start: Long, end: Long, visit: (Long, String) -> Unit) {
    val buffer = ByteArray(65536)
    val line = ByteArray(1024)
    FileInputStream(file).use { input ->
        input.channel.position(start)
        var from = start
        var offset = start
        var count = 0
        while (offset < end) {
            checkReaderRunning()
            val n = input.read(buffer, 0, minOf(buffer.size.toLong(), end - offset).toInt())
            if (n <= 0) throw IOException()
            for (i in 0 until n) {
                val b = buffer[i]
                if (b == 10.toByte()) {
                    visit(from, String(line, 0, count, Charsets.US_ASCII))
                    from = offset + i + 1
                    count = 0
                } else {
                    require(count < line.size)
                    line[count++] = b
                }
            }
            offset += n
        }
        require(count == 0)
    }
}
