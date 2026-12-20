package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.nio.file.Files
import java.nio.file.LinkOption
import java.util.concurrent.CancellationException
import kotlin.math.abs

private const val CSV_LIMIT = 512L * 1024 * 1024
private const val EVENT_LIMIT = 1024L * 1024
private const val ROW_LIMIT = 2_000_000
private const val HEADER = "session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns," +
    "received_elapsed_ns,received_utc,accuracy,status,values_native"

internal val waveSensors = listOf(MotionSensors.ACCELERATION, MotionSensors.GYROSCOPE)

internal fun SessionQuality.waveChoices() = streams.filter {
    consistent && session.editable && it.sensor in waveSensors && it.registration == "active" &&
        (it.count ?: 0L) > 0
}.map { it.sensor }

private fun checkRunning() {
    if (Thread.currentThread().isInterrupted) throw CancellationException()
}

private fun size(file: File, maximum: Long): Long {
    require(Files.isRegularFile(file.toPath(), LinkOption.NOFOLLOW_LINKS))
    val length = Files.size(file.toPath())
    if (length > maximum) throw WaveLimit()
    return length
}

/** Seek only to validated row boundaries. The logger writes one short ASCII line per event. */
private inline fun readLines(file: File, start: Long, end: Long, visit: (Long, String) -> Unit) {
    val buffer = ByteArray(65536)
    val line = ByteArray(1024)
    FileInputStream(file).use { input ->
        input.channel.position(start)
        var from = start
        var offset = start
        var count = 0
        while (offset < end) {
            checkRunning()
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

private fun readPauses(report: SessionQuality): List<TimeSpan> {
    val file = File(report.session.dir, "events.csv")
    if (Files.notExists(file.toPath(), LinkOption.NOFOLLOW_LINKS)) {
        require((report.pauses ?: 0L) == 0L)
        return emptyList()
    }
    val duration = report.session.durationNs
    val spans = mutableListOf<TimeSpan>()
    var last = 0L
    var open: Long? = null
    val length = size(file, EVENT_LIMIT)
    require(length > 0)
    readLines(file, 0, length) { offset, line ->
        if (offset == 0L) {
            require(line == "session_elapsed_ns,event")
        } else {
            val pair = line.split(',', limit = 3)
            require(pair.size == 2)
            val t = pair[0].toLong()
            require(t in last..duration)
            last = t
            when (pair[1]) {
                "pause" -> {
                    require(open == null && t > (spans.lastOrNull()?.end ?: 0L) && spans.size < 2048)
                    open = t
                }
                "resume" -> {
                    val paused = requireNotNull(open)
                    require(t > paused)
                    spans.add(TimeSpan(paused, t))
                    open = null
                }
            }
        }
    }
    open?.let { spans.add(TimeSpan(it, duration, false)) }
    require(spans.size.toLong() == (report.pauses ?: 0L))
    require(spans.sumOf { it.end - it.start } == (report.pausedNs ?: 0L))
    return spans
}

/** Parse just the logged three-axis channels. Never interpolate a row or replace a bad time. */
private class SensorRow(val session: String, val sensor: MotionSensors, val origin: Long, val duration: Long) {
    private val prefix = session + "," + sensor.stream + ","
    val xyz = FloatArray(3)
    var sequence = 0
    var measured = 0L
    var received = 0L

    fun read(line: String) {
        require(line.startsWith(prefix))
        var at = prefix.length
        fun field(): String {
            val comma = line.indexOf(',', at)
            require(comma > at)
            val value = line.substring(at, comma)
            at = comma + 1
            return value
        }
        sequence = field().toInt()
        val native = field().toLong()
        measured = field().toLong()
        received = field().toLong()
        require(sequence in 1..ROW_LIMIT)
        if (measured !in 0..duration || received !in 0..duration || native < origin ||
            native - origin != measured) throw WaveTiming()
        field() // Receipt UTC is not used for the horizontal axis.
        field().toInt()
        val status = field()
        if (status == "reversed" || status == "duplicate" || status == "before_start") throw WaveTiming()
        require(status == "ok" || status == "gap" || status == "clock_mismatch")
        for (axis in 0..2) {
            val end = if (axis == 2) line.length else line.indexOf(' ', at)
            require(end > at)
            val v = line.substring(at, end).toFloat()
            require(v.isFinite() && abs(v) <= 1.0e12f)
            xyz[axis] = v
            at = end + 1
        }
    }
}

/** One sequential pass plus a sparse, in-memory offset per ten seconds. */
internal class WaveIndex private constructor(
    val overview: Wave,
    private val file: File,
    private val modified: Long,
    private val offsets: LongArray,
    private val parser: SensorRow,
    private val width: Int
) {
    val pageCount get() = offsets.size - 1

    val emptyTailNs get() = (overview.end - pageCount * PAGE_NS).coerceAtLeast(0L)

    fun bounds(number: Int): TimeSpan {
        require(number in 0 until pageCount)
        val start = number * PAGE_NS
        return TimeSpan(start, if (number == pageCount - 1) overview.end else start + PAGE_NS)
    }

    fun page(number: Int): Wave {
        val (start, end) = bounds(number)
        checkRunning()
        require(file.lastModified() == modified && size(file, CSV_LIMIT) == offsets.last())
        val trace = WaveBuilder(start, end, width, overview.pauses)
        val row = SensorRow(parser.session, parser.sensor, parser.origin, parser.duration)
        readLines(file, offsets[number], offsets[number + 1]) { _, line ->
            row.read(line)
            trace.add(row.measured, row.received, row.sequence, row.xyz)
        }
        return trace.finish()
    }

    companion object {
        fun open(report: SessionQuality, sensor: MotionSensors, width: Int): WaveIndex {
            checkRunning()
            require(sensor in report.waveChoices())
            val expected = requireNotNull(report.streams.single { it.sensor == sensor }.count)
            val saved = report.session
            val duration = saved.durationNs
            if (duration > 10_800_000_000_000L || expected > ROW_LIMIT) throw WaveLimit()
            val file = File(saved.dir, sensor.stream + ".csv")
            val length = size(file, CSV_LIMIT)
            val modified = file.lastModified()
            val metadata = File(saved.dir, "metadata.json")
            size(metadata, 65536L)
            val header = JSONObject(metadata.readText())
            require(header.getString("source") == "Android SensorEvent" &&
                header.getString("clock") == "elapsedRealtimeNanos")
            val origin = header.getString("start_ns").toLong()
            require(origin >= 0)
            val parser = SensorRow(requireNotNull(saved.sessionId), sensor, origin, duration)
            val trace = WaveBuilder(0, duration, width, readPauses(report))
            val pages = ((duration + PAGE_NS - 1) / PAGE_NS).toInt()
            val offsets = LongArray(pages + 1) { length }
            var next = 0
            readLines(file, 0, length) { offset, line ->
                if (offset == 0L) {
                    require(line == HEADER)
                } else {
                    parser.read(line)
                    trace.add(parser.measured, parser.received, parser.sequence, parser.xyz)
                    while (next < pages && parser.measured >= next * PAGE_NS) offsets[next++] = offset
                }
            }
            require(parser.sequence.toLong() == expected && file.lastModified() == modified && file.length() == length)
            // A short delay while closing at the time limit can leave a final, empty page.
            // Keep the exact end, and never move a sample on or after the boundary.
            val extra = duration - RecordingWindow.LIMIT_MS * 1_000_000L
            val mergeTail = saved.reason == "time_limit" && extra in 1L..GAP_NS && offsets[pages - 1] == length
            val positions = if (mergeTail) offsets.copyOf(pages) else offsets
            return WaveIndex(trace.finish(), file, modified, positions, parser, width)
        }
    }
}
