package com.snkisk.ski

import org.json.JSONObject
import java.io.BufferedOutputStream
import java.io.File
import java.io.OutputStream
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.security.MessageDigest
import java.util.Calendar
import java.util.GregorianCalendar
import java.util.UUID
import java.util.concurrent.CancellationException
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** A standalone relative-time export. Pairing is optional and scoped to a fresh export ID. */
internal object AmbientZip {
    fun write(plan: AmbientPlan, destination: OutputStream, pair: Boolean = false,
              progress: (Int) -> Unit = {}, cancelled: () -> Boolean = { false }) {
        fun checkActive() {
            checkReaderRunning()
            if (cancelled()) throw CancellationException()
        }
        checkActive()
        val original = if (pair) requireNotNull(plan.originalId) else null
        require(AmbientPlan.inspect(plan.directory, cancelled) == plan)
        val id = UUID.randomUUID().toString()
        val metadata = JSONObject().put("schema", 10).put("source", "Android SensorEvent")
            .put("clock", "sessionElapsed").put("session_id", id)
        if (original != null) {
            val input = "ski-ambient-v1\n$id\n$original".encodeToByteArray()
            val tag = MessageDigest.getInstance("SHA-256").digest(input)
            metadata.put("pair_tag", tag.joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') })
        }
        val result = JSONObject()
        val stamp = GregorianCalendar().apply {
            clear()
            set(2000, Calendar.JANUARY, 1, 12, 0, 0)
        }.timeInMillis
        ZipOutputStream(BufferedOutputStream(destination, 65536)).use { zip ->
            fun member(name: String, emit: () -> Unit) {
                checkActive()
                zip.putNextEntry(ZipEntry(name).apply { time = stamp })
                emit()
                zip.closeEntry()
            }
            member("metadata.json") { zip.write(metadata.toString().encodeToByteArray()) }
            var processed = 0
            val folder = File(plan.directory, AmbientKind.DIRECTORY)
            for ((kind, part) in plan.files) {
                member(kind.file) {
                    val file = File(folder, kind.file)
                    require(Files.isDirectory(folder.toPath(), NOFOLLOW_LINKS))
                    require(Files.isRegularFile(file.toPath(), NOFOLLOW_LINKS))
                    val parser = AmbientRows()
                    val digest = MessageDigest.getInstance("SHA-256")
                    if (part.validBytes == 0L) {
                        // The other sensor can still be usable. This stream has no verified events.
                        zip.write((kind.header + "\n").encodeToByteArray())
                    }
                    readRecordingLines(file, 0, part.validBytes) { offset, line ->
                        if (offset == 0L) require(line == kind.header)
                        else {
                            if (processed % 256 == 0) checkActive()
                            parser.read(line)
                            processed++
                            if (processed % 4096 == 0) progress(processed)
                        }
                        val bytes = (line + "\n").encodeToByteArray()
                        digest.update(bytes)
                        zip.write(bytes)
                    }
                    require(parser.rows == part.rows && parser.samples == part.samples)
                    require(digest.digest().toList() == part.digest)
                }
                result.put(kind.file, JSONObject().put("rows", part.rows)
                    .put("samples", part.samples).put("state", part.state))
                progress(processed)
            }
            checkActive()
            require(AmbientPlan.inspect(plan.directory, cancelled) == plan)
            member("end.json") { zip.write(result.toString().encodeToByteArray()) }
        }
    }
}
