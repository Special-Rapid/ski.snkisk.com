package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS

/** Statistics published at close. Missing fields in older logs stay unknown. */
internal data class StreamQuality(
    val sensor: MotionSensors,
    val registration: String?,
    val count: Long?,
    val measuredHz: Double?,
    val anomalies: Long?,
    val gaps: Long?,
    val reversals: Long?,
    val duplicates: Long?,
    val maxIntervalNs: Long?,
    val maxDelayNs: Long?,
    val earlyReceipts: Long?,
    val maxEarlyNs: Long?,
    val pauseWarning: Boolean,
    val resumeFailures: Long?,
    val outsideSession: Boolean?
) {
    val needsReview: Boolean get() = registration == "failed" ||
        (registration == "active" && (count == null || count < 2 || measuredHz == null ||
            anomalies != 0L || gaps != 0L || earlyReceipts != 0L || pauseWarning ||
            (reversals ?: 0) > 0 || (duplicates ?: 0) > 0))

    companion object {
        fun read(sensor: MotionSensors, registration: String?, summary: JSONObject?): StreamQuality {
            val row = summary?.takeIf { registration == "active" }
            val count = row?.nonnegative("count")?.takeIf { it <= Int.MAX_VALUE }
            fun events(key: String) = row?.nonnegative(key)?.takeIf { count != null && it <= count }
            val early = events("early_receipts")
            val reversals = events("reversals")
            val duplicates = events("duplicates")
            val multiple = count != null && count >= 2
            val pauseWarning = row?.opt("pause_coverage_warning") == true
            val outside = row?.opt("outside_session") as? Boolean
            val boundsAllowRate = row?.has("outside_session") != true || outside == false
            val hz = (row?.opt("measured_hz") as? Number)?.toDouble()?.takeIf {
                boundsAllowRate && multiple && it.isFinite() && it > 0 && (reversals ?: 0) == 0L && (duplicates ?: 0) == 0L
            }
            return StreamQuality(sensor, registration, count, hz, events("anomalies"), events("gaps"),
                reversals, duplicates, row?.nonnegative("max_interval_ns")?.takeIf { multiple || (count == 1L && pauseWarning) },
                row?.nonnegative("max_delay_ns")?.takeIf { count != null && count > 0 && early != count },
                early, row?.nonnegative("max_early_ns")?.takeIf { (early ?: 0) > 0 && it > 0 },
                pauseWarning, row?.nonnegative("resume_failures")?.takeIf { it <= 2048 }, outside)
        }
    }
}

/** Settings reported at capture time. Never substitute today's app or user preferences. */
internal data class RecordedSettings(
    val version: String?,
    val build: Int?,
    val screenOff: Boolean?,
    val position: Position?,
    val topEdge: TopEdge?,
    val attachment: Attachment?
) {
    companion object {
        private val versionPattern = Regex("""(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}""")

        fun from(metadata: JSONObject?): RecordedSettings {
            val placement = metadata?.optJSONObject("placement")?.takeIf { it.opt("source") == "self_reported" }
            return RecordedSettings(
                (metadata?.opt("app_version") as? String)?.takeIf { it.length <= 32 && versionPattern.matches(it) },
                (metadata?.opt("app_build") as? Int)?.takeIf { it in 1..2_100_000_000 },
                metadata?.opt("screen_off_enabled") as? Boolean,
                Position.entries.find { it.name.lowercase() == placement?.opt("position") },
                TopEdge.entries.find { it.name.lowercase() == placement?.opt("top_edge") },
                Attachment.entries.find { it.name.lowercase() == placement?.opt("attachment") }
            )
        }
    }
}

internal data class SessionQuality(
    val session: SavedSession,
    val requestedHz: Int?,
    val streams: List<StreamQuality>,
    val consistent: Boolean,
    val clockShifts: Long?,
    val clockMismatch: Boolean?,
    val pauses: Long?,
    val pausedNs: Long?,
    val rateChanges: Int?,
    val finalRequestedHz: Int?,
    val settings: RecordedSettings,
    val standardSize: MotionArchive.StoredFiles?,
    val travelSize: MotionArchive.StoredFiles?,
    val ambientSize: MotionArchive.StoredFiles?,
    val suggestRecovery: Boolean
) {
    val hasEarlyReceipts get() = streams.any { (it.earlyReceipts ?: 0) > 0 }
    val hasOutsideTimes get() = streams.any { it.outsideSession == true }
    val needsClockReview get() = hasOutsideTimes || hasEarlyReceipts || clockMismatch == true || (clockShifts ?: 0) > 0

    companion object {
        // Only a missing end file gets the unclean marker during export. Leave row checks to the PC.
        private fun missingEndWithMotion(dir: File, active: List<StreamQuality>): Boolean = try {
            Files.notExists(dir.toPath().resolve("end.json"), NOFOLLOW_LINKS) && active.any {
                val file = File(dir, "${it.sensor.stream}.csv")
                Files.isRegularFile(file.toPath(), NOFOLLOW_LINKS) && file.length() > 0
            }
        } catch (_: SecurityException) {
            false
        }

        fun read(dir: File): SessionQuality {
            val session = SavedSession.read(dir)
            fun json(name: String) = runCatching {
                val file = File(dir, "$name.json")
                require(file.length() in 1L..65536L)
                JSONObject(file.readText())
            }.getOrNull()
            val metadata = json("metadata")
            val requested = metadata?.nonnegative("requested_hz")
            val selection = metadata?.optJSONArray("requested_streams")?.let { array ->
                MotionSelection.decode(List(array.length()) { array.optString(it) })
            }
            val hz = Rate.entries.firstOrNull { it.hz.toLong() == requested }?.hz
            val caps = json("sensor-capabilities")
            val quality = json("recording-quality")
            val end = json("end")
            val states = setOf("active", "unsupported", "failed")
            val keys = caps?.keys()?.asSequence()?.toSet().orEmpty()
            val validRegistrations = keys.isNotEmpty() && keys.all { name ->
                MotionSensors.entries.any { it.stream == name } && caps?.opt(name) in states
            }
            val selectionMatches = validRegistrations && (metadata?.has("requested_streams") != true ||
                (selection != null && selection.sensors.map { it.stream }.toSet() == keys))
            val streams = MotionSensors.entries.map { sensor ->
                val state = (caps?.opt(sensor.stream) as? String)?.takeIf { it in states }
                    ?: "unselected".takeIf { selectionMatches && selection?.includes(sensor) == false }
                StreamQuality.read(sensor, state, quality?.optJSONObject(sensor.stream))
            }
            val active = streams.filter { it.registration == "active" }
            val pauses = end?.nonnegative("pause_count")?.takeIf { it <= 2048 }
            val pausedNs = end?.nonnegative("paused_ns")?.takeIf { it <= session.durationNs }
            val legacy = end?.has("pause_count") != true && end?.has("paused_ns") != true
            val pauseSummary = legacy || (pauses != null && pausedNs != null && (pauses == 0L) == (pausedNs == 0L))
            val changes = end?.opt("rate_changes") as? Int
            val finalHz = end?.opt("final_requested_hz") as? Int
            val unchangedFormat = end?.has("rate_changes") != true && end?.has("final_requested_hz") != true
            val validRates = hz != null && Rate.entries.any { it.hz == finalHz } &&
                changes != null && changes in 0..(pauses ?: 0L).toInt() &&
                (changes != 0 || finalHz == hz) && (changes != 1 || finalHz != hz)
            val consistent = pauseSummary && (unchangedFormat || validRates) && selectionMatches && session.sessionId != null && session.durationNs > 0 &&
                session.reason in setOf("stopped", "time_limit", "interrupted", "notifications_disabled",
                    "overloaded", "error") &&
                active.isNotEmpty() && active.all {
                    it.count != null && (it.outsideSession != null ||
                        quality?.optJSONObject(it.sensor.stream)?.has("outside_session") != true)
                } && quality?.length() == active.size &&
                end?.nonnegative("samples") == active.sumOf { it.count!! }
            val standardSize = MotionArchive.standardSize(dir.toPath())
            val suggestRecovery = end == null && metadata != null && session.sessionId != null &&
                selectionMatches && standardSize != null && missingEndWithMotion(dir, active)
            return SessionQuality(session, hz, streams, consistent,
                end?.nonnegative("clock_shifts"), end?.opt("sensor_clock_mismatch") as? Boolean,
                pauses.takeIf { pauseSummary }, pausedNs.takeIf { pauseSummary },
                changes.takeIf { validRates }, finalHz.takeIf { validRates },
                RecordedSettings.from(metadata.takeIf { session.sessionId != null }),
                standardSize, MotionArchive.travelSize(dir.toPath()),
                MotionArchive.ambientSize(dir.toPath()), suggestRecovery)
        }
    }
}

private fun JSONObject.nonnegative(key: String) = opt(key)?.toString()?.toLongOrNull()?.takeIf { it >= 0 }
