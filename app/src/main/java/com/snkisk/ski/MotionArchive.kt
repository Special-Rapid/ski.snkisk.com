package com.snkisk.ski

import java.io.IOException
import java.io.OutputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** New data sources require an explicit decision before joining the standard export. */
internal object MotionArchive {
    private val standardFiles = setOf(
        "metadata.json", "end.json", "sensor-capabilities.json", "recording-quality.json",
        "events.csv", "device-status.csv", "time-anchors.csv", "annotations.json",
        "accelerometer.csv", "gyroscope.csv", "rotation-vector.csv", "game-rotation-vector.csv",
        "gravity.csv", "linear-acceleration.csv", "magnetometer.csv", "pressure.csv"
    )

    @JvmStatic
    @Throws(IOException::class)
    fun write(directory: Path, destination: OutputStream) {
        ZipOutputStream(destination).use { zip ->
            if (!Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) {
                throw IOException("Recording directory unavailable")
            }
            var ended = false
            Files.newDirectoryStream(directory).use { files ->
                for (file in files) {
                    val name = file.fileName.toString()
                    if (name !in standardFiles) continue
                    if (!Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS)) {
                        throw IOException("Recording member unavailable")
                    }
                    zip.putNextEntry(ZipEntry(name))
                    Files.copy(file, zip)
                    zip.closeEntry()
                    if (name == "end.json") ended = true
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
