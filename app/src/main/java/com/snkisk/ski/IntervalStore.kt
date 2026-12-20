package com.snkisk.ski

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.time.Instant

/** The history and its projection are one atomic document, never separate commits. */
object IntervalStore {
    private const val NAME = "annotations.json"
    private const val MAX_BYTES = 1024 * 1024

    private fun encode(change: IntervalChange) = JSONObject().apply {
        put("revision", change.revision)
        put("id", change.id)
        put("action", change.action)
        put("at_utc", change.at.toString())
        change.value?.let {
            put("start_ns", it.startNs.toString())
            put("end_ns", it.endNs.toString())
            put("kind", it.kind.name.lowercase())
            put("confidence", it.confidence.name.lowercase())
        }
    }

    private fun decode(json: JSONObject): IntervalChange {
        val action = json.getString("action")
        val value = if (action == "delete") null else Interval(
            json.getString("start_ns").toLong(), json.getString("end_ns").toLong(),
            IntervalKind.valueOf(json.getString("kind").uppercase()),
            Confidence.valueOf(json.getString("confidence").uppercase())
        )
        val change = IntervalChange(json.getInt("revision"), json.getInt("id"),
            Instant.parse(json.getString("at_utc")), value)
        val canonical = encode(change)
        require(json.length() == canonical.length() &&
            canonical.keys().asSequence().all { json.get(it) == canonical.get(it) })
        return change
    }

    private fun collection(entries: Collection<IntervalChange>) =
        JSONArray().apply { entries.forEach { put(encode(it)) } }

    private fun changes(array: JSONArray) =
        List(array.length()) { decode(array.getJSONObject(it)) }

    fun read(session: SavedSession): IntervalLog {
        require(session.editable)
        val file = File(session.dir, NAME)
        if (Files.notExists(file.toPath())) return IntervalLog(session.durationNs)
        require(file.isFile && file.length() <= MAX_BYTES)
        val data = JSONObject(file.readText())
        require(data.get("schema") == 1 && data.get("session_id") == session.sessionId &&
            data.get("duration_ns") == session.durationNs.toString() &&
            data.get("author") == "self" && data.get("method") == "manual_after_session")
        val log = IntervalLog(session.durationNs, changes(data.getJSONArray("history")))
        require(data.get("revision") == log.revision &&
            changes(data.getJSONArray("current")) == log.current.values.toList())
        return log
    }

    // Reject stale forms, including repeats of a save that completed during rotation.
    @Synchronized
    fun save(session: SavedSession, expected: IntervalLog, id: Int?, value: Interval?): IntervalLog {
        check(session == SavedSession.read(session.dir))
        val log = read(session)
        check(log.history == expected.history && log.durationNs == expected.durationNs)
        val next = log.change(id, value)
        val bytes = JSONObject().apply {
            put("schema", 1)
            put("session_id", session.sessionId)
            put("duration_ns", session.durationNs.toString())
            put("author", "self")
            put("method", "manual_after_session")
            put("revision", next.revision)
            put("history", collection(next.history))
            put("current", collection(next.current.values))
        }.toString().toByteArray()
        require(bytes.size <= MAX_BYTES)
        val temp = File(session.dir, "annotations.tmp")
        try {
            FileOutputStream(temp).use {
                it.write(bytes)
                it.fd.sync()
            }
            Files.move(temp.toPath(), File(session.dir, NAME).toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            if (temp.isFile) temp.delete()
        }
        return next
    }
}
