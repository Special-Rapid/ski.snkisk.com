package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.zip.ZipInputStream

class MotionArchiveTest {
    @get:Rule val folder = TemporaryFolder()

    private fun export(dir: File): Map<String, String> {
        val output = ByteArrayOutputStream()
        Session.export(dir.toPath(), output)
        val files = mutableMapOf<String, String>()
        ZipInputStream(output.toByteArray().inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                assertNull(files.put(entry.name, zip.readBytes().decodeToString()))
            }
        }
        return files
    }

    @Test fun keepsExistingStreamsAndExcludesUnselectedData() {
        val log = Session(folder.root.toPath(), 0, Instant.EPOCH, false)
        log.configure(MotionSensors.entries.associate { it.stream to "active" })
        log.finish("interrupted", 1000, Instant.EPOCH)
        val dir = log.dir.toFile()
        File(dir, "annotations.json").writeText("""{"history":[]}""")
        val expected = dir.listFiles()!!.associate { it.name to it.readText() }
        assertEquals(16, expected.size)
        for (name in listOf("location.csv", "location-status.json", "notes.json", "pending.csv",
                "gravity.csv.tmp", "annotations.tmp", "backup.zip")) {
            File(dir, name).writeText("private test value")
        }
        val nested = File(dir, "other")
        assertTrue(nested.mkdir())
        File(nested, "metadata.json").writeText("another test value")
        assertEquals(expected, export(dir))
        assertEquals("private test value", File(dir, "location.csv").readText())
        assertEquals(expected, export(dir))
    }

    @Test fun keepsLegacyLayoutAndRecoversOnlyKnownFiles() {
        val dir = folder.newFolder()
        val data = mapOf("metadata.json" to "{}", "gravity.csv" to "incomplete row",
            "sensor-capabilities.json" to """{"gravity":"active"}""")
        data.forEach { (name, content) -> File(dir, name).writeText(content) }
        File(dir, "raw-gps.json").writeText("test-only optional data")
        assertEquals(data + ("end.json" to """{"reason":"unclean"}"""), export(dir))
        assertFalse(File(dir, "end.json").exists())
        val end = """{"reason":"stopped"}"""
        File(dir, "end.json").writeText(end)
        assertEquals(data + ("end.json" to end), export(dir))
    }

    @Test fun invalidExpectedMemberDoesNotSilentlyDisappear() {
        val dir = folder.newFolder()
        val file = File(dir, "gravity.csv")
        assertTrue(file.mkdir())
        assertThrows(IOException::class.java) { export(dir) }
        assertTrue(file.delete())
        file.writeText("data")
        assertEquals("data", export(dir)["gravity.csv"])
    }
}
