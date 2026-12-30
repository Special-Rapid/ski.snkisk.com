package com.snkisk.ski

import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.BasicFileAttributes

/** Observed non-interactive periods during recording. Sensor coverage is checked separately. */
internal data class ScreenOffHistory(val count: Int, val longestNs: Long, val incomplete: Boolean) {
    val wholeSeconds get() = longestNs / 1_000_000_000L

    companion object {
        fun read(report: SessionQuality): ScreenOffHistory? {
            if (!report.consistent || !report.session.editable) return null
            val file = File(report.session.dir, "events.csv")
            fun attributes() = Files.readAttributes(file.toPath(), BasicFileAttributes::class.java, NOFOLLOW_LINKS)
            return try {
                val before = attributes()
                require(before.isRegularFile && before.size() in 1L..1_048_576L)
                val result = ScreenEvents(report).read(file, before.size())
                val after = attributes()
                require(after.isRegularFile && before.fileKey() == after.fileKey() &&
                    before.size() == after.size() && before.lastModifiedTime() == after.lastModifiedTime())
                result
            } catch (_: IOException) {
                null
            } catch (_: IllegalArgumentException) {
                null
            } catch (_: SecurityException) {
                null
            }
        }
    }
}

private class ScreenEvents(private val report: SessionQuality) {
    private val duration = report.session.durationNs
    private var screen: String? = null
    private var known = false
    private var incomplete = false
    private var off: Long? = null
    private var longest = 0L
    private var count = 0

    fun read(file: File, length: Long): ScreenOffHistory {
        val active = report.streams.filter { it.registration == "active" }.map { it.sensor.stream }.toSet()
        val timeline = RecordingTimeline(requireNotNull(report.requestedHz), active, active)
        var started = false
        var ended = false
        timeline.read(file, length, report) { t, event, paused ->
            require(!ended)
            when {
                !started -> {
                    require(event == "start")
                    started = true
                }
                event == report.session.reason -> {
                    require(t == duration)
                    ended = true
                }
                event == "screen_on" || event == "screen_off" || event == "screen_unknown" -> {
                    require(screen != event && t > (off ?: -1L))
                    screen = event
                    if (event == "screen_unknown") incomplete = true else if (t < duration) known = true
                }
                else -> require(event == "pause" || event == "resume" ||
                    event.startsWith("rate_") || event.startsWith("resume_failed_"))
            }
            if (screen == "screen_off" && !paused && !ended) {
                if (off == null) off = t
            } else close(t)
        }
        require(ended && known)
        return ScreenOffHistory(count, longest, incomplete)
    }

    private fun close(t: Long) {
        val start = off ?: return
        if (t > start) {
            longest = maxOf(longest, t - start)
            count++
        }
        off = null
    }
}
