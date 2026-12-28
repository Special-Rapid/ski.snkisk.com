package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.concurrent.Executors

/** History reads, edits and ZIP exports run on one queue in this process. */
object SessionHistory {
    @JvmField val io = Executors.newSingleThreadExecutor()

    data class Entry(
        val session: SavedSession, val title: String?, val hasNote: Boolean, val unreadable: Boolean,
        val hasConditions: Boolean = false
    )

    @JvmStatic fun entries(root: File, privateRoot: File?): List<Entry> = list(root).map { saved ->
        if (!saved.editable) return@map Entry(saved, null, false, false)
        val note = runCatching { SessionNotes(requireNotNull(privateRoot)).read(saved) }.getOrNull()
        Entry(saved, note?.title?.takeIf { it.isNotBlank() }, note?.empty == false, note == null,
            note?.conditions?.empty == false)
    }

    @JvmStatic fun list(root: File): List<SavedSession> =
        root.listFiles { file -> file.isDirectory && file.name.startsWith("ski-session-") }
            .orEmpty().map { SavedSession.read(it) }.sortedByDescending { it.startMs }
}

data class SavedSession(
    val dir: File,
    val startMs: Long,
    val reason: String,
    val durationNs: Long,
    val samples: Long,
    val sessionId: String?,
    val hasTravel: Boolean = false,
    val lowStorage: Boolean = false
) {
    val displayReason: String get() = if (reason == "interrupted" && lowStorage) "low_storage" else reason
    val editable: Boolean get() = sessionId != null && samples > 0 && durationNs > 0 &&
        (reason == "stopped" || reason == "time_limit")

    companion object {
        fun read(dir: File): SavedSession {
            val metadata = File(dir, "metadata.json")
            val meta = runCatching { JSONObject(metadata.readText()) }.getOrNull()
            val id = meta?.optString("session_id")?.takeIf {
                it.isNotEmpty() && dir.name == "ski-session-$it" && meta.optInt("schema") == 1
            }
            // Annotations change the directory timestamp. Prefer the recorded start even for old logs.
            val start = runCatching { Instant.parse(meta?.getString("start_utc")).toEpochMilli() }
                .getOrElse { metadata.lastModified().takeIf { it != 0L } ?: dir.lastModified() }
            val end = runCatching { JSONObject(File(dir, "end.json").readText()) }.getOrNull()
            val duration = end?.optString("elapsed_ns")?.toLongOrNull() ?: 0L
            val samples = end?.optString("samples")?.toLongOrNull() ?: 0L
            return SavedSession(dir, start, end?.optString("reason") ?: "", duration, samples, id,
                MotionArchive.hasTravel(dir.toPath()), end?.optString("stop_detail") == "low_storage")
        }
    }
}
