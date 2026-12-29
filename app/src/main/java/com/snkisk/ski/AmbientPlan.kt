package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.BasicFileAttributes
import java.nio.file.attribute.FileTime
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.CancellationException

/** Immutable preview of the two optional files. Never include a line after the first invalid row. */
@ConsistentCopyVisibility
internal data class AmbientPlan private constructor(
    val directory: File,
    val originalId: String?,
    val files: Map<AmbientKind, Part>
) {
    data class Part(
        val length: Long, val modified: FileTime, val key: Any?, val digest: List<Byte>,
        val validBytes: Long, val rows: Int, val samples: Int, val state: String
    )

    val partial get() = files.values.any { it.state == "partial" }
    val totalRows get() = files.values.sumOf { it.rows }

    companion object {
        private const val MAX_FILE = 48L * 1024 * 1024

        fun inspect(directory: File, cancelled: () -> Boolean = { false }): AmbientPlan {
            fun checkActive() {
                checkReaderRunning()
                if (cancelled()) throw CancellationException()
            }
            checkActive()
            val root = directory.toPath()
            val folder = root.resolve(AmbientKind.DIRECTORY)
            require(Files.isDirectory(root, NOFOLLOW_LINKS) && Files.isDirectory(folder, NOFOLLOW_LINKS))
            val id = sourceId(directory)
            val parts = mutableMapOf<AmbientKind, Part>()
            for (kind in AmbientKind.entries) {
                val path = folder.resolve(kind.file)
                if (Files.notExists(path, NOFOLLOW_LINKS)) continue
                val info = Files.readAttributes(path, BasicFileAttributes::class.java, NOFOLLOW_LINKS)
                require(info.isRegularFile && info.size() in 0..MAX_FILE)
                val parser = AmbientRows()
                val digest = MessageDigest.getInstance("SHA-256")
                var validBytes = 0L
                var complete = false
                try {
                    readRecordingLines(path.toFile(), 0, info.size()) { offset, line ->
                        if (parser.rows % 256 == 0) checkActive()
                        if (offset == 0L) require(line == kind.header)
                        else parser.read(line)
                        val bytes = (line + "\n").encodeToByteArray()
                        digest.update(bytes)
                        validBytes += bytes.size
                    }
                    complete = parser.terminal
                } catch (_: IllegalArgumentException) {
                    // A torn last line, malformed reading or overlong row ends this recoverable prefix.
                }
                parts[kind] = Part(info.size(), info.lastModifiedTime(), info.fileKey(),
                    digest.digest().toList(), validBytes, parser.rows, parser.samples,
                    if (complete) parser.state else "partial")
            }
            checkActive()
            require(parts.values.any { it.rows > 0 })
            return AmbientPlan(directory, id, parts)
        }

        private fun sourceId(directory: File): String? {
            val file = File(directory, "metadata.json")
            if (!Files.isRegularFile(file.toPath(), NOFOLLOW_LINKS) || file.length() !in 1..65_536L) return null
            return try {
                val data = JSONObject(file.readBytes().decodeToString(throwOnInvalidSequence = true))
                val id = data.get("session_id") as String
                val uuid = UUID.fromString(id)
                id.takeIf { data.get("schema") == 1 && data.get("source") == "Android SensorEvent" &&
                    data.get("clock") == "elapsedRealtimeNanos" && uuid.version() == 4 &&
                    uuid.variant() == 2 && uuid.toString() == id &&
                    directory.name == "ski-session-$id" }
            } catch (_: Exception) {
                null
            }
        }
    }
}

internal class AmbientRows {
    var state = "new"
        private set
    val terminal get() = state !in OPEN
    var rows = 0
        private set
    var samples = 0
        private set
    private var events = 0
    private var since = 0L
    private var lastReceipt = 0L
    private var lastMeasurement: Long? = null

    fun read(line: String) {
        require(!terminal && rows < 110_000)
        val fields = line.split(',')
        require(fields.size == 7)
        val now = elapsed(fields[0])
        val event = fields[1]
        require(now >= lastReceipt)
        if (events == AmbientLog.MAX_EVENTS) require(event == "limit")
        if (event != "sample") require(fields.drop(2).all { it.isEmpty() })
        when (event) {
            "registered", "unsupported", "registration_failed" -> {
                require(state == "new" || state == "paused")
                state = event
                since = now
                lastMeasurement = null
            }
            "sample" -> {
                require(state == "registered" && fields[2] == (samples + 1).toString())
                val measured = elapsed(fields[3])
                require(measured >= since && fields[4].toInt().toString() == fields[4])
                val previous = lastMeasurement
                val status = when {
                    measured > now -> "early_receipt"
                    measured == previous -> "duplicate"
                    previous != null && measured < previous -> "reversed"
                    else -> "ok"
                }
                require(fields[5] == status)
                val values = fields[6].split(' ')
                require(values.size in 1..AmbientLog.MAX_VALUES)
                for (value in values) {
                    val parsed = value.toFloat()
                    require(parsed.isFinite() && parsed.toString() == value)
                }
                lastMeasurement = measured
                samples++
                events++
            }
            "stale" -> {
                require(state == "registered")
                events++
            }
            "paused", "invalid", "overloaded", "limit" -> {
                require(state == "registered")
                if (event == "limit") require(events == AmbientLog.MAX_EVENTS && now == lastReceipt)
                state = event
            }
            "stopped" -> {
                require(state == "registered" || state == "paused")
                state = event
            }
            else -> throw IllegalArgumentException()
        }
        rows++
        lastReceipt = now
    }

    private fun elapsed(text: String) = text.toLong().also {
        require(it in 0L..10_800_000_000_000L && text == it.toString())
    }

    companion object {
        private val OPEN = setOf("new", "registered", "paused")
    }
}
