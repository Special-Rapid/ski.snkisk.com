package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.UUID

internal data class SessionNote(
    val revision: Int = 0,
    val title: String = "",
    val memo: String = "",
    val conditions: SkiConditions = SkiConditions()
) {
    val hasText get() = title.isNotBlank() || memo.isNotBlank()
    val empty get() = !hasText && conditions.empty

    companion object {
        const val TITLE_LIMIT = 60
        const val MEMO_LIMIT = 1500
    }

    init {
        conditions.validate()
        require(revision >= 0 && title.length <= TITLE_LIMIT && memo.length <= MEMO_LIMIT)
        require(title.none { it == '\r' || it == '\n' })
        require(title.toByteArray().decodeToString() == title && memo.toByteArray().decodeToString() == memo)
    }
}

/** The base directory is Context.noBackupFilesDir, outside all archive sources. */
internal class SessionNotes(root: File) {
    private val directory = File(root, "session-notes")

    private fun target(session: SavedSession): File {
        require(session.editable)
        val id = requireNotNull(session.sessionId)
        require(UUID.fromString(id).toString() == id)
        return File(directory, "$id.json")
    }

    fun read(session: SavedSession): SessionNote {
        val file = target(session)
        if (Files.notExists(file.toPath())) return SessionNote()
        require(file.isFile && file.length() in 1L..16384L)
        val data = JSONObject(file.readBytes().decodeToString(throwOnInvalidSequence = true))
        require(data.get("session_id") == session.sessionId)
        val conditions = when (data.get("schema")) {
            1 -> SkiConditions().also { require(!data.has("conditions")) }
            2 -> SkiConditions.read(data.getJSONObject("conditions"))
            else -> error("Unsupported session note format")
        }
        val revision = data.get("revision") as Int
        require(revision > 0)
        return SessionNote(revision, data.get("title") as String, data.get("memo") as String, conditions)
    }

    // All calls run on SessionHistory.io. An empty record preserves the revision after deletion.
    fun save(
        session: SavedSession, expected: SessionNote, title: String, memo: String,
        conditions: SkiConditions = expected.conditions
    ): SessionNote {
        check(session == SavedSession.read(session.dir))
        check(read(session) == expected)
        val next = SessionNote(Math.addExact(expected.revision, 1), title.trim(), memo.trim(), conditions.trimmed())
        val bytes = JSONObject().apply {
            put("schema", if (next.conditions.empty) 1 else 2)
            if (!next.conditions.empty) put("conditions", next.conditions.json())
            put("session_id", session.sessionId)
            put("revision", next.revision)
            put("title", next.title)
            put("memo", next.memo)
        }.toString().toByteArray()
        require(bytes.size <= 16384)
        val file = target(session)
        check(directory.isDirectory || directory.mkdirs())
        val temp = File(directory, "${file.name}.tmp")
        try {
            FileOutputStream(temp).use {
                it.write(bytes)
                it.fd.sync()
            }
            Files.move(temp.toPath(), file.toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            if (temp.isFile) temp.delete()
        }
        return next
    }
}
