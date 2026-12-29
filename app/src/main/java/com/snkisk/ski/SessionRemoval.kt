package com.snkisk.ski

import org.json.JSONObject
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.Path
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.attribute.BasicFileAttributes
import java.nio.file.attribute.FileTime
import java.util.UUID
import java.util.concurrent.locks.ReentrantReadWriteLock
import kotlin.concurrent.read
import kotlin.concurrent.write

/** Called on SessionHistory.io, with new recordings excluded until the move is settled. */
internal class SessionRemoval(
    files: File,
    privateFiles: File,
    private val erase: (Path) -> Unit = Files::delete
) {
    private val root = files.toPath()
    private val local = privateFiles.toPath()

    companion object {
        private const val PENDING = ".ski-removing-"
        private val access = ReentrantReadWriteLock(true)

        @JvmStatic fun retryPending(files: File, privateFiles: File?): Boolean =
            privateFiles != null && SessionRemoval(files, privateFiles).retry()

        // Wave pages have their own background executor. Finish a page read before moving the source.
        fun <T> readWave(load: () -> T): T = access.read(load)

        private fun valid(id: String) = runCatching { UUID.fromString(id).toString() == id }.getOrDefault(false)
    }

    enum class Result { UNCHANGED, PENDING_CLEANUP, REMOVED }

    data class Item(val path: Path, val bytes: Long, val modified: FileTime, val key: Any?)
    data class Preview(val session: SavedSession, val items: List<Item>, val note: SessionNote?) {
        val bytes get() = items.fold(0L) { size, item -> Math.addExact(size, item.bytes) }
        val title get() = note?.title?.takeIf { it.isNotBlank() }
        val hasConditions get() = note?.conditions?.empty == false
        val hasNote get() = note?.hasText == true || (note == null && items.any {
            it.path.parent.fileName.toString() == "session-notes"
        })
        val hasMarkers get() = items.any { it.path.parent.fileName.toString() == "session-markers" }
        val hasAmbient get() = items.any { it.path.parent.fileName.toString() == AmbientKind.DIRECTORY }
        val hasIntervals get() = items.any { it.path.fileName.toString() == "annotations.json" }
    }

    private fun sidecars(id: String): List<Path> {
        val notes = local.resolve("session-notes")
        val marks = local.resolve("session-markers")
        check(Files.isDirectory(local, NOFOLLOW_LINKS))
        for (directory in listOf(notes, marks)) {
            check(Files.notExists(directory, NOFOLLOW_LINKS) || Files.isDirectory(directory, NOFOLLOW_LINKS))
        }
        return listOf(notes.resolve("$id.json"), notes.resolve("$id.json.tmp"),
            marks.resolve("$id.json"), marks.resolve("$id.tmp"))
            .filterNot { Files.notExists(it, NOFOLLOW_LINKS) }
            .onEach { check(Files.isRegularFile(it, NOFOLLOW_LINKS)) }
    }

    private fun contents(directory: Path, id: String): List<Path> {
        check(Files.isDirectory(directory, NOFOLLOW_LINKS))
        val children = mutableListOf<Path>()
        val travel = directory.resolve(TravelLog.SUBDIRECTORY)
        val ambient = directory.resolve(AmbientKind.DIRECTORY)
        val header = directory.resolve("metadata.json")
        Files.newDirectoryStream(directory).use { paths ->
            paths.forEach { path ->
                if (path == travel || path == ambient) {
                    check(Files.isDirectory(path, NOFOLLOW_LINKS))
                    Files.newDirectoryStream(path).use { nested ->
                        nested.forEach {
                            val name = it.fileName.toString()
                            if (path == travel) check(MotionArchive.recordingFile(name, travel = true))
                            else check(name in AmbientKind.files)
                            check(Files.isRegularFile(it, NOFOLLOW_LINKS))
                            children.add(it)
                        }
                    }
                    children.add(path)
                } else {
                    check(MotionArchive.recordingFile(path.fileName.toString(), travel = false))
                    check(Files.isRegularFile(path, NOFOLLOW_LINKS))
                    if (path != header) children.add(path)
                }
            }
        }
        val external = sidecars(id)
        // The header is removed last. Only an empty directory can remain after that step.
        if (Files.notExists(header, NOFOLLOW_LINKS)) {
            check(children.isEmpty() && external.isEmpty() && directory.fileName.toString() == PENDING + id)
            return emptyList()
        }
        check(Files.size(header) in 1..65536L)
        val metadata = JSONObject(header.toFile().readText())
        check(metadata.get("schema") == 1 && metadata.get("session_id") == id &&
            metadata.get("source") == "Android SensorEvent")
        return external + children + listOf(header)
    }

    fun preview(saved: SavedSession): Preview {
        val id = requireNotNull(saved.sessionId)
        require(valid(id) && Files.isDirectory(root, NOFOLLOW_LINKS))
        val directory = root.resolve("ski-session-$id")
        require(saved.dir.toPath() == directory)
        val files = contents(directory, id)
        val items = (files + listOf(directory)).sortedBy { it.toString() }.map {
            val info = Files.readAttributes(it, BasicFileAttributes::class.java, NOFOLLOW_LINKS)
            Item(it, if (info.isDirectory) 0 else info.size(), info.lastModifiedTime(), info.fileKey())
        }
        check(saved == SavedSession.read(saved.dir))
        val note = runCatching { SessionNotes(local.toFile()).read(saved) }.getOrNull()
        return Preview(saved, items, note)
    }

    fun remove(confirmed: Preview): Result = access.write {
        val saved = confirmed.session
        val id = saved.sessionId ?: return@write Result.UNCHANGED
        val pending = root.resolve(PENDING + id)
        try {
            check(confirmed == preview(saved) && Files.notExists(pending, NOFOLLOW_LINKS))
            // The rename is the commit point and the durable intent to finish cleanup.
            Files.move(saved.dir.toPath(), pending, ATOMIC_MOVE)
        } catch (_: Exception) {
            return@write Result.UNCHANGED
        }
        if (cleanup(pending, id)) Result.REMOVED else Result.PENDING_CLEANUP
    }

    private fun cleanup(pending: Path, id: String): Boolean = try {
        check(valid(id) && Files.notExists(root.resolve("ski-session-$id"), NOFOLLOW_LINKS))
        val contents = contents(pending, id)
        contents.forEach { erase(it) }
        check(sidecars(id).isEmpty())
        erase(pending)
        Files.notExists(pending, NOFOLLOW_LINKS)
    } catch (_: Exception) {
        false
    }

    /** Retry only names committed by remove. Normal recordings are never candidates. */
    fun retry(): Boolean = access.write {
        try {
            check(Files.isDirectory(root, NOFOLLOW_LINKS))
            var complete = true
            Files.newDirectoryStream(root, "$PENDING*").use { directories ->
                directories.forEach { path ->
                    if (!cleanup(path, path.fileName.toString().removePrefix(PENDING))) complete = false
                }
            }
            complete
        } catch (_: Exception) {
            false
        }
    }
}
