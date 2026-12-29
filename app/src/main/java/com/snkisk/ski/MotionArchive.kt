package com.snkisk.ski

import java.io.IOException
import java.io.OutputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.nio.file.attribute.BasicFileAttributes
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** New data sources require an explicit decision before joining the standard export. */
internal object MotionArchive {
    private val standardFiles = setOf(
        "metadata.json", "end.json", "sensor-capabilities.json", "recording-quality.json",
        "events.csv", "device-status.csv", "time-anchors.csv", "annotations.json",
        "accelerometer.csv", "gyroscope.csv", "rotation-vector.csv", "game-rotation-vector.csv",
        "gravity.csv", "linear-acceleration.csv", "magnetometer.csv", "pressure.csv",
        "accelerometer-uncalibrated.csv", "gyroscope-uncalibrated.csv",
        "magnetometer-uncalibrated.csv", "geomagnetic-rotation-vector.csv"
    )

    private val travelFiles = setOf("travel.csv", "travel-events.csv")

    internal fun recordingFile(name: String, travel: Boolean): Boolean =
        if (travel) name in travelFiles else name in standardFiles || name == "annotations.tmp" ||
            (name.endsWith(".json.tmp") && name.removeSuffix(".tmp") in standardFiles)

    // Count existing export sources. The recovery marker only exists in an exported ZIP.
    data class StoredFiles(val bytes: Long, val count: Int)

    fun standardSize(directory: Path) = measure(directory, standardFiles)

    fun travelSize(directory: Path) = measure(directory, travelFiles, TravelLog.SUBDIRECTORY)

    fun ambientSize(directory: Path) = measure(directory, AmbientKind.files, AmbientKind.DIRECTORY)

    private fun measure(directory: Path, allowed: Set<String>, subdirectory: String? = null): StoredFiles? {
        try {
            if (!Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) return null
            val source = if (subdirectory == null) directory else directory.resolve(subdirectory)
            if (subdirectory != null) {
                if (Files.notExists(source, LinkOption.NOFOLLOW_LINKS)) return StoredFiles(0, 0)
                if (!Files.isDirectory(source, LinkOption.NOFOLLOW_LINKS)) return null
            }
            var total = 0L
            var count = 0
            for (name in allowed) {
                val file = source.resolve(name)
                if (Files.notExists(file, LinkOption.NOFOLLOW_LINKS)) continue
                val attrs = Files.readAttributes(file, BasicFileAttributes::class.java, LinkOption.NOFOLLOW_LINKS)
                if (!attrs.isRegularFile || !Files.isReadable(file)) return null
                if (attrs.size() !in 0L..(Long.MAX_VALUE - total)) return null
                total += attrs.size()
                count++
            }
            return StoredFiles(total, count)
        } catch (_: IOException) {
            return null
        } catch (_: SecurityException) {
            return null
        }
    }

    fun hasTravel(directory: Path): Boolean {
        val source = directory.resolve(TravelLog.SUBDIRECTORY)
        return Files.isDirectory(source, LinkOption.NOFOLLOW_LINKS) && travelFiles.any {
            Files.isRegularFile(source.resolve(it), LinkOption.NOFOLLOW_LINKS)
        }
    }

    private fun copy(zip: ZipOutputStream, file: Path) {
        if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS)) {
            throw IOException("Recording member unavailable")
        }
        zip.putNextEntry(ZipEntry(file.fileName.toString()))
        Files.copy(file, zip)
        zip.closeEntry()
    }

    @JvmStatic
    @JvmOverloads
    @Throws(IOException::class)
    fun write(directory: Path, destination: OutputStream, includeTravel: Boolean = false) {
        ZipOutputStream(destination).use { zip ->
            if (!Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) {
                throw IOException("Recording directory unavailable")
            }
            var ended = false
            Files.newDirectoryStream(directory).use { files ->
                for (file in files) {
                    val name = file.fileName.toString()
                    if (name !in standardFiles) continue
                    copy(zip, file)
                    if (name == "end.json") ended = true
                }
            }
            if (includeTravel) {
                val travel = directory.resolve(TravelLog.SUBDIRECTORY)
                if (!hasTravel(directory)) throw IOException("No optional data")
                for (name in travelFiles) {
                    val file = travel.resolve(name)
                    if (!Files.notExists(file, LinkOption.NOFOLLOW_LINKS)) copy(zip, file)
                }
            }
            if (!ended) {
                zip.putNextEntry(ZipEntry("end.json"))
                zip.write("""{"reason":"unclean"}""".encodeToByteArray())
                zip.closeEntry()
            }
        }
    }
}
