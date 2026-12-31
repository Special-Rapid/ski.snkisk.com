package com.snkisk.ski

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.nio.file.Files
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CancellationException
import java.util.zip.ZipInputStream

class AmbientZipTest {
    @get:Rule val folder = TemporaryFolder()
    private val start = 1_234_567_123_456L
    private val utc = Instant.parse("2026-07-03T11:37:39Z")

    private fun recording(): File {
        val session = Session(folder.root.toPath(), start, utc, false,
            CaptureProfile(selection = MotionSelection.from(listOf(MotionSensors.GYROSCOPE))))
        session.configure(mapOf("gyroscope" to "active"),
            mapOf("gyroscope" to InitialSensor(0, 5000, 200_000, 0, 192)))
        session.event(start, "start")
        session.deviceStatus(start, true, DeviceStatus(80, false, 800, ThermalState.NONE, true))
        for (ms in 0L..80L step 20) {
            val measured = start + ms * 1_000_000
            session.sample("gyroscope", measured, measured + 1000, utc.plusMillis(ms), 3, floatArrayOf(1f, 2f, 3f))
        }
        session.event(start + 100_000_000, "stopped")
        session.finish("stopped", start + 100_000_000, utc.plusMillis(100), StopSource.APP)
        val dir = session.dir
        val light = AmbientLog(dir, AmbientKind.LIGHT, start)
        light.registration(AmbientState.REGISTERED, start + 10)
        light.record(start, start + 12, 0, floatArrayOf(88f))
        light.record(start + 21, start + 22, 3, FloatArray(16) { it.toFloat() })
        light.record(start + 21, start + 23, -1, floatArrayOf(40f))
        light.stop(start + 100)
        val near = AmbientLog(dir, AmbientKind.PROXIMITY, start)
        near.registration(AmbientState.REGISTERED, start + 12)
        near.record(start + 23, start + 25, 0, floatArrayOf(0f))
        near.stop(start + 99)
        return dir.toFile()
    }

    private fun export(plan: AmbientPlan, pair: Boolean = false): Map<String, String> {
        val bytes = ByteArrayOutputStream()
        AmbientZip.write(plan, bytes, pair)
        val files = mutableMapOf<String, String>()
        ZipInputStream(bytes.toByteArray().inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                assertNull(files.put(entry.name, zip.readBytes().decodeToString()))
            }
        }
        return files
    }

    @Test fun standaloneAndPairedExportsAreIndependentAndKeepTheOriginalPrivate() {
        val dir = recording()
        File(dir, "annotations.json").writeText("private-comment")
        File(dir, "ambient/unrelated.csv").writeText("unrelated")
        val plan = AmbientPlan.inspect(dir)
        assertFalse(plan.partial)
        assertEquals(8, plan.totalRows)
        val id = requireNotNull(plan.originalId)
        val standalone = export(plan)
        val paired = export(plan, pair = true)
        val another = export(plan, pair = true)
        val keys = listOf(standalone, paired, another).map { files ->
            assertEquals(setOf("metadata.json", "end.json", "light.csv", "proximity.csv"), files.keys)
            for (token in listOf(id, "private-comment", "unrelated", "gyroscope", "power_connected",
                    "initial_sensor", "min_delay_us", "stop_source", start.toString(), "2026-07")) {
                assertFalse(files.values.any { token in it })
            }
            val meta = JSONObject(files.getValue("metadata.json"))
            assertEquals(10, meta.getInt("schema"))
            assertEquals(files !== standalone, meta.has("pair_tag"))
            val key = meta.getString("session_id")
            assertEquals(4, UUID.fromString(key).version())
            assertEquals(2, JSONObject(files.getValue("end.json")).getJSONObject("light.csv").getInt("samples"))
            assertEquals(File(dir, "ambient/light.csv").readText(), files.getValue("light.csv"))
            key
        }
        assertEquals(3, keys.toSet().size)
        assertNotEquals(JSONObject(paired.getValue("metadata.json")).getString("pair_tag"),
            JSONObject(another.getValue("metadata.json")).getString("pair_tag"))
        assertEquals(plan, AmbientPlan.inspect(dir))
    }

    @Test fun writeSyntheticArchivesForPcVerification() {
        val dir = recording()
        val plan = AmbientPlan.inspect(dir)
        val output = File("build/test-recordings").apply { mkdirs() }
        File(output, "ambient.zip").outputStream().use { AmbientZip.write(plan, it, pair = true) }
        File(output, "ambient-standard.zip").outputStream().use { MotionArchive.write(dir.toPath(), it) }
        File(dir, "ambient/light.csv").appendText("unfinished")
        File(output, "ambient-recovered.zip").outputStream().use { AmbientZip.write(AmbientPlan.inspect(dir), it) }
    }

    @Test fun truncatedOrInvalidRowsPreserveOnlyTheValidatedPrefixAndTheOtherSensor() {
        val dir = recording()
        val file = File(dir, "ambient/light.csv")
        val input = file.readLines()
        for (bad in listOf("bad", "5,stopped,,,,,\n", "24,sample,3,21,0,ok,40.0\n",
                "24,sample,3,24,0,ok,NaN\n", "24,sample,3,24,0,ok,raw\n", "x".repeat(1100))) {
            file.writeText(input.dropLast(1).joinToString("\n", postfix = "\n") + bad + input.last() + "\n")
            val plan = AmbientPlan.inspect(dir)
            assertTrue(plan.partial)
            val files = export(plan)
            assertEquals(input.dropLast(1).joinToString("\n", postfix = "\n"), files["light.csv"])
            assertEquals("partial", JSONObject(files.getValue("end.json")).getJSONObject("light.csv").getString("state"))
            assertEquals(File(dir, "ambient/proximity.csv").readText(), files["proximity.csv"])
        }
        file.writeText("")
        val mixed = AmbientPlan.inspect(dir)
        assertTrue(mixed.partial)
        assertEquals(AmbientKind.LIGHT.header + "\n", export(mixed)["light.csv"])
        assertTrue(File(dir, "ambient/proximity.csv").delete())
        assertThrows(IllegalArgumentException::class.java) { AmbientPlan.inspect(dir) }
    }

    @Test fun missingIdentityPreventsPairingAndSameSizeEditsInvalidateThePreview() {
        val dir = recording()
        assertTrue(File(dir, "metadata.json").delete())
        val plan = AmbientPlan.inspect(dir)
        assertNull(plan.originalId)
        assertNotNull(export(plan))
        assertThrows(IllegalArgumentException::class.java) { export(plan, true) }
        val file = File(dir, "ambient/light.csv")
        val stamp = Files.getLastModifiedTime(file.toPath())
        file.writeText(file.readText().replace("40.0", "30.0"))
        Files.setLastModifiedTime(file.toPath(), stamp)
        assertThrows(IllegalArgumentException::class.java) { export(plan) }
    }

    @Test fun fullStreamStopsAtTheEventLimitAndRechecksAreCancellable() {
        val dir = recording()
        val file = File(dir, "ambient/light.csv")
        assertTrue(file.delete())
        val log = AmbientLog(dir.toPath(), AmbientKind.LIGHT, start)
        log.registration(AmbientState.REGISTERED, start)
        for (i in 1..AmbientLog.MAX_EVENTS) {
            log.record(start + i, start + i + 1, 3, floatArrayOf(28f))
        }
        val plan = AmbientPlan.inspect(dir)
        val light = plan.files.getValue(AmbientKind.LIGHT)
        assertFalse(plan.partial)
        assertEquals("limit", light.state)
        assertEquals(AmbientLog.MAX_EVENTS, light.samples)
        assertEquals(AmbientLog.MAX_EVENTS + 2, light.rows)
        var probes = 0
        val output = ByteArrayOutputStream()
        assertThrows(CancellationException::class.java) {
            AmbientZip.write(plan, output, cancelled = { ++probes >= 10 })
        }
        assertEquals(0, output.size())
        val path = File("build/test-recordings/ambient-limit.zip")
        path.parentFile!!.mkdirs()
        path.outputStream().use { AmbientZip.write(plan, it) }
        file.appendText("100002,sample,100001,100002,3,ok,29.0\n")
        val partial = AmbientPlan.inspect(dir)
        assertTrue(partial.partial)
        assertEquals(light.samples, partial.files.getValue(AmbientKind.LIGHT).samples)
    }

    @Test fun onlyAPlausibleSessionIdentifierAllowsPairing() {
        val dir = recording()
        val file = File(dir, "metadata.json")
        val metadata = JSONObject(file.readText())
        val id = metadata.getString("session_id")
        val other = id.replaceRange(14, 15, "1")
        val invalid = File(dir.parentFile, "ski-session-$other")
        file.writeText(metadata.put("session_id", other).toString())
        assertTrue(dir.renameTo(invalid))
        assertNull(AmbientPlan.inspect(invalid).originalId)
        assertTrue(invalid.renameTo(dir))
        file.writeBytes(metadata.put("session_id", id).toString().encodeToByteArray() + 0xff.toByte())
        assertNull(AmbientPlan.inspect(dir).originalId)
    }

    @Test fun cancellationDestinationFailureAndChangedSourcesDoNotCommitAnEndMarker() {
        val dir = recording()
        val plan = AmbientPlan.inspect(dir)
        val broken = object : OutputStream() {
            override fun write(value: Int) { throw IOException("full") }
        }
        assertThrows(IOException::class.java) { AmbientZip.write(plan, broken) }
        val output = ByteArrayOutputStream()
        var cancelled = false
        assertThrows(CancellationException::class.java) {
            AmbientZip.write(plan, output, progress = { cancelled = true }, cancelled = { cancelled })
        }
        assertFalse(output.toString("ISO-8859-1").contains("end.json"))
        assertEquals(plan, AmbientPlan.inspect(dir))
        val changed = ByteArrayOutputStream()
        assertThrows(IllegalArgumentException::class.java) {
            AmbientZip.write(plan, changed, progress = { File(dir, "ambient/light.csv").appendText("changed") })
        }
        assertFalse(changed.toString("ISO-8859-1").contains("end.json"))
    }
}
