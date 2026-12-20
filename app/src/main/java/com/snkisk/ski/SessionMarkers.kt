package com.snkisk.ski

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.UUID

/** A pending tap has not yet changed the saved count. */
data class MarkerState(
    val count: Int = 0, val lastNs: Long? = null,
    val pending: Long? = null, val failed: Boolean = false
) {
    val available get() = pending == null && count < SessionMarkers.LIMIT
}

/** Outside the recording tree, so even older exporters cannot include these local references. */
internal class SessionMarkers(root: File) {
    private val directory = File(root, "session-markers")

    companion object {
        const val LIMIT = 128
        private const val MAX_BYTES = 4096L
        private const val LIMIT_NS = RecordingWindow.LIMIT_MS * 1_000_000L
    }

    private fun target(id: String): File {
        require(UUID.fromString(id).toString() == id)
        return File(directory, "$id.json")
    }

    fun read(session: SavedSession): List<Long> {
        require(session.editable)
        return read(requireNotNull(session.sessionId), session.durationNs)
    }

    private fun read(id: String, duration: Long): List<Long> {
        val file = target(id)
        if (Files.notExists(file.toPath())) return emptyList()
        require(file.isFile && file.length() in 1..MAX_BYTES)
        val data = JSONObject(file.readBytes().decodeToString(throwOnInvalidSequence = true))
        require(data.get("schema") == 1 && data.get("session_id") == id)
        val rows = data.getJSONArray("elapsed_ns")
        require(rows.length() in 1..LIMIT)
        var previous = -1L
        return List(rows.length()) { index ->
            val text = rows.get(index) as String
            val t = text.toLong()
            require(t.toString() == text && t > previous && t < LIMIT_NS && t <= duration)
            previous = t
            t
        }
    }

    // Called only on the recording writer. Replace the complete, bounded list in one move.
    fun append(id: String, expected: Int, elapsedNs: Long) {
        require(expected in 0 until LIMIT && elapsedNs in 0 until LIMIT_NS)
        val current = read(id, elapsedNs)
        check(current.size == expected && (current.lastOrNull() ?: -1L) < elapsedNs)
        val bytes = JSONObject().apply {
            put("schema", 1)
            put("session_id", id)
            put("elapsed_ns", JSONArray((current + elapsedNs).map { it.toString() }))
        }.toString().toByteArray()
        require(bytes.size <= MAX_BYTES)
        val file = target(id)
        check(directory.isDirectory || directory.mkdirs())
        val temp = File(directory, "$id.tmp")
        try {
            FileOutputStream(temp).use {
                it.write(bytes)
                it.fd.sync()
            }
            Files.move(temp.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE,
                StandardCopyOption.REPLACE_EXISTING)
        } finally {
            if (temp.isFile) temp.delete()
        }
    }
}
