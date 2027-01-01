package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.BasicFileAttributes
import java.nio.file.attribute.FileTime
import java.util.UUID

private const val EVENTS_HEADER = "session_elapsed_ns,event"

/** Only motion channels without a north reference or calibration offsets are eligible. */
@ConsistentCopyVisibility
internal data class MotionOnlyPlan private constructor(
    val session: SavedSession,
    val start: Long,
    val requestedHz: Int,
    val counts: Map<MotionSensors, Long>,
    val events: String,
    val periods: List<Period>,
    val pauseCount: Int,
    val pausedNs: Long,
    val rateChanges: Int,
    val finalHz: Int,
    private val files: Map<String, Source>,
    val excludedRotationRows: Long = 0
) {
    data class Period(val start: Long, val until: Long, val failed: Set<String>)
    data class Source(val length: Long, val modified: FileTime, val key: Any?)

    val samples: Long get() = counts.values.sum()
    fun length(name: String) = files.getValue(name).length

    // Keep the original file snapshot, even for a channel the user agrees to leave out.
    private fun withoutRotation(): MotionOnlyPlan {
        val rotation = MotionSensors.RELATIVE
        return copy(
            counts = counts - rotation,
            events = events.lineSequence().filterNot { it.endsWith(",resume_failed_" + rotation.stream) }
                .joinToString("\n"),
            periods = periods.map { it.copy(failed = it.failed - rotation.stream) },
            excludedRotationRows = counts.getValue(rotation)
        )
    }

    fun requireCurrent() {
        val latest = snapshot(session.dir)
        require(this == if (excludedRotationRows == 0L) latest else latest.withoutRotation())
    }

    companion object {
        private val allowed = setOf(MotionSensors.ACCELERATION, MotionSensors.GYROSCOPE,
            MotionSensors.GRAVITY, MotionSensors.LINEAR, MotionSensors.RELATIVE)

        fun inspect(directory: File, cancelled: () -> Boolean = { false }): MotionOnlyPlan {
            val plan = snapshot(directory)
            if (MotionSensors.RELATIVE !in plan.counts) return plan
            val valid = MotionOnlyZip.checkRotations(plan, cancelled)
            plan.requireCurrent()
            return if (valid) plan else plan.withoutRotation()
        }

        // The on-device reader only needs this one stream. Do not preflight a full ZIP or
        // silently remove a malformed attitude channel as an export might do with consent.
        fun <T> withRelativeRotation(directory: File, read: (MotionOnlyPlan) -> T): T {
            val selection = setOf(MotionSensors.RELATIVE)
            val before = snapshot(directory, selection)
            val result = read(before)
            require(before == snapshot(directory, selection))
            return result
        }

        private fun snapshot(directory: File, selection: Set<MotionSensors> = allowed): MotionOnlyPlan {
            require(Files.isDirectory(directory.toPath(), NOFOLLOW_LINKS))
            val files = mutableMapOf<String, Source>()
            fun check(name: String, limit: Long): File {
                val file = File(directory, name)
                val info = Files.readAttributes(file.toPath(), BasicFileAttributes::class.java, NOFOLLOW_LINKS)
                require(info.isRegularFile && info.size() in 1L..limit)
                files[name] = Source(info.size(), info.lastModifiedTime(), info.fileKey())
                return file
            }
            val meta = JSONObject(check("metadata.json", 65536).readText())
            require(meta.get("schema") == 1 && meta.get("source") == "Android SensorEvent" &&
                meta.get("clock") == "elapsedRealtimeNanos")
            val id = meta.get("session_id") as String
            require(UUID.fromString(id).toString() == id && directory.name == "ski-session-$id")
            val start = (meta.get("start_ns") as String).toLong()
            require(start >= 0)
            check("end.json", 65536)
            check("sensor-capabilities.json", 65536)
            check("recording-quality.json", 65536)
            val report = SessionQuality.read(directory)
            val session = report.session
            require(report.consistent && session.sessionId == id && session.editable)
            require(session.durationNs in 1L..10_800_000_000_000L)
            val active = report.streams.filter { it.registration == "active" }
            val included = active.filter { it.sensor in selection && it.count != 0L }
            require(included.isNotEmpty())
            val counts = included.associate {
                val count = requireNotNull(it.count)
                require(count in 1L..2_000_000L && it.outsideSession != true &&
                    (it.duplicates ?: 0L) == 0L && (it.reversals ?: 0L) == 0L)
                check(it.sensor.stream + ".csv", 512L * 1024 * 1024)
                it.sensor to count
            }
            val eventFile = check("events.csv", 1024 * 1024)
            val requested = requireNotNull(report.requestedHz)
            val timeline = RecordingTimeline(requested, counts.keys.map { it.stream }.toSet(),
                active.map { it.sensor.stream }.toSet())
            timeline.read(eventFile, files.getValue("events.csv").length, report)
            return MotionOnlyPlan(session, start, requested, counts, timeline.events.toString(),
                timeline.periods, timeline.pauses, timeline.pausedNs, timeline.changes, timeline.hz, files)
        }
    }
}

/** Validate stops and resumes for both readers. Only the filtered events can enter a motion ZIP. */
internal class RecordingTimeline(var hz: Int, val included: Set<String>, val active: Set<String>) {
    val events = StringBuilder(EVENTS_HEADER + "\n")
    val periods = mutableListOf<MotionOnlyPlan.Period>()
    var pauses = 0
    var pausedNs = 0L
    var changes = 0
    private var changed = false
    private var resumed = 0L
    private val failed = mutableSetOf<String>()
    private var pause: Long? = null

    fun read(file: File, length: Long, report: SessionQuality,
             observe: ((elapsed: Long, event: String, paused: Boolean) -> Unit)? = null) {
        val duration = report.session.durationNs
        var last = 0L
        readRecordingLines(file, 0, length) { offset, line ->
            if (offset == 0L) {
                require(line == EVENTS_HEADER)
            } else {
                val fields = line.split(',', limit = 3)
                require(fields.size == 2)
                val t = fields[0].toLong()
                require(t in last..duration)
                last = t
                val event = fields[1]
                if (retain(t, event)) events.append(t).append(',').append(event).append('\n')
                observe?.invoke(t, event, pause != null)
            }
        }
        val stopped = pause
        if (stopped == null) finishPeriod(duration + 1) else pausedNs += duration - stopped
        require(pauses.toLong() == (report.pauses ?: 0L) && pausedNs == (report.pausedNs ?: 0L))
        require(changes == (report.rateChanges ?: 0) && hz == (report.finalRequestedHz ?: report.requestedHz))
        for (row in report.streams.filter { it.sensor.stream in included }) {
            row.resumeFailures?.let { count ->
                require(periods.count { row.sensor.stream in it.failed }.toLong() == count)
            }
        }
    }

    private fun finishPeriod(until: Long) {
        require(failed != active)
        periods.add(MotionOnlyPlan.Period(resumed, until, failed.intersect(included)))
    }

    private fun retain(t: Long, event: String): Boolean {
        when {
            event == "pause" -> {
                require(pause == null && t > resumed && pauses < 2048)
                finishPeriod(t)
                pause = t
                pauses++
            }
            event == "resume" -> {
                val stop = requireNotNull(pause)
                require(t > stop)
                pausedNs += t - stop
                resumed = t
                failed.clear()
                changed = false
                pause = null
            }
            event.startsWith("resume_failed_") -> {
                val name = event.removePrefix("resume_failed_")
                require(resumed > 0 && t == resumed && name in active && failed.add(name))
                return name in included
            }
            event.startsWith("rate_") -> {
                val next = requireNotNull(Rate.entries.firstOrNull { "rate_" + it.hz + "hz" == event }).hz
                require(resumed > 0 && t == resumed && !changed && next != hz)
                changed = true
                changes++
                hz = next
            }
            else -> return false
        }
        return true
    }
}
