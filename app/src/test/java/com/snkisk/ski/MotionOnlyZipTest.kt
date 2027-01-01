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
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.UUID
import java.util.concurrent.CancellationException
import java.util.zip.ZipInputStream

class MotionOnlyZipTest {
    @get:Rule val folder = TemporaryFolder()
    private val gyro = MotionSensors.GYROSCOPE
    private val rotation = MotionSensors.RELATIVE
    private val base = 234_567_890_123L
    private val utc = Instant.parse("2026-07-03T11:37:39Z")
    private val ms = 1_000_000L

    private fun log(vararg sensors: MotionSensors): Session {
        val profile = CaptureProfile(position = Position.CHEST, selection = MotionSelection.from(sensors.asList()))
        return Session(folder.root.toPath(), base, utc, false, profile).apply {
            configure(sensors.associate { it.stream to "active" },
                sensors.associate { sensor ->
                    sensor.stream to InitialSensor(0, 5000, 200_000, 0, 192)
                        .withMeasurements(sensor, { 17.453293f }, { 0.0001f })
                })
        }
    }

    private fun Session.put(t: Long, sensor: MotionSensors = gyro, received: Long = t + 1,
                            values: FloatArray = floatArrayOf(-1.25f, 2f, 0f)) {
        sample(sensor.stream, base + t * ms, base + received * ms, utc.plusMillis(received), 3, values)
    }

    private fun Session.stop(reason: String = "stopped", t: Long = 1000): File {
        finish(reason, base + t * ms, utc.plusMillis(t), StopSource.APP)
        return dir.toFile()
    }

    private fun members(output: ByteArrayOutputStream): Map<String, String> {
        val entries = linkedMapOf<String, String>()
        ZipInputStream(output.toByteArray().inputStream()).use { zip ->
            while (true) {
                val item = zip.nextEntry ?: break
                assertNull(item.extra)
                assertEquals(LocalDateTime.of(2000, 1, 1, 12, 0),
                    Instant.ofEpochMilli(item.time).atZone(ZoneId.systemDefault()).toLocalDateTime())
                assertNull(entries.put(item.name, zip.readBytes().decodeToString()))
            }
        }
        return entries
    }

    private fun export(plan: MotionOnlyPlan): Map<String, String> {
        val out = ByteArrayOutputStream()
        MotionOnlyZip.write(plan, out)
        return members(out)
    }

    @Test fun writeSyntheticArchiveForThePythonContract() {
        val sensors = listOf(gyro, rotation, MotionSensors.ACCELERATION, MotionSensors.GRAVITY, MotionSensors.LINEAR)
        val session = log(*sensors.toTypedArray())
        for (t in listOf(10L, 30L, 120L, 160L)) {
            if (t == 120L) {
                session.pause(base + 50 * ms)
                session.resume(base + 100 * ms, Rate.ECONOMY) { true }
            }
            for (sensor in sensors) {
                if (sensor == rotation) session.put(t, sensor, values = floatArrayOf(0f, 0f, 0f, 1f))
                else session.put(t, sensor)
            }
        }
        val plan = MotionOnlyPlan.inspect(session.stop(t = 180))
        assertTrue(session.dir.resolve("end.json").toFile().readText().contains("stop_source"))
        assertFalse(export(plan).values.any { "stop_source" in it })
        val fixture = File("build/test-recordings/android-motion.zip")
        fixture.parentFile!!.mkdirs()
        val progress = mutableListOf<Long>()
        fixture.outputStream().use { MotionOnlyZip.write(plan, it, progress = { count -> progress.add(count) }) }
        assertEquals(listOf(4L, 8L, 12L, 16L, 20L), progress)
        assertEquals(20L, plan.samples)
        assertTrue(fixture.length() > 0)
    }

    @Test fun writeAlignedArchiveForTheSwiftRecordingFixture() {
        // Match the physical inputs of RecordingTests.swift with an independent Android clock.
        val vectors = mapOf(
            gyro to floatArrayOf(1f, 2f, 3f),
            MotionSensors.GRAVITY to floatArrayOf(0f, 0f, 9.80665f),
            MotionSensors.LINEAR to floatArrayOf(4.903325f, 0f, 0f)
        )
        val session = log(*vectors.keys.toTypedArray())
        val received = 71 * ms
        for (measured in listOf(27 * ms + 1, 47 * ms, 67 * ms)) {
            for ((sensor, values) in vectors) {
                session.sample(sensor.stream, base + measured, base + received, utc.plusNanos(received), 3, values)
            }
        }
        val plan = MotionOnlyPlan.inspect(session.stop(t = 90))
        assertEquals(9L, plan.samples)
        val fixture = File("build/test-recordings/android-pair.zip")
        fixture.parentFile.mkdirs()
        fixture.outputStream().use { MotionOnlyZip.write(plan, it) }
        assertTrue(fixture.length() > 0)
    }

    @Test fun freshIdentityAndOnlySelectedChannelsWithRelativeTimes() {
        val session = log(*MotionSensors.entries.toTypedArray())
        for (sensor in MotionSensors.entries) {
            session.put(10, sensor, values = if (sensor == rotation)
                floatArrayOf(0f, 0f, 0f, 1f, -1f) else floatArrayOf(9.8f, 0f, 1f))
        }
        session.event(base + 20 * ms, "screen_off")
        session.deviceStatus(base + 20 * ms, false, DeviceStatus(80, false, 800, ThermalState.NONE, true))
        session.event(base + 25 * ms, "marker_private")
        val dir = session.stop("time_limit")
        val gps = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        File(gps, "travel.csv").writeText("private")
        File(dir, "ambient").mkdir()
        File(dir, "ambient/light.csv").writeText("private")
        File(dir, "annotations.json").writeText("private")
        File(dir, "notes.txt").writeText("private")
        val notes = SessionNotes(folder.newFolder("noBackup"))
        notes.save(SavedSession.read(dir), SessionNote(), "", "", SkiConditions(area = "private-hill"))
        fun snapshot() = dir.walk().filter(File::isFile).associate { it.name to it.readText() }
        val original = snapshot()
        val quality = original.getValue("recording-quality.json")
        assertTrue(quality.toByteArray().size < 65536)
        for (sensor in MotionSensors.entries) {
            assertTrue(JSONObject(quality).getJSONObject(sensor.stream).has("initial_sensor"))
        }
        val plan = MotionOnlyPlan.inspect(dir)
        val files = export(plan)
        val channels = setOf("gyroscope", "accelerometer", "gravity", "linear-acceleration", rotation.stream)
        assertEquals(channels.map { "$it.csv" }.toSet() +
            setOf("metadata.json", "end.json", "sensor-capabilities.json", "events.csv"), files.keys)
        assertEquals("end.json", files.keys.last())
        val metadata = JSONObject(files.getValue("metadata.json"))
        assertEquals(setOf("schema", "source", "clock", "start_ns", "session_id", "requested_hz"), metadata.keys().asSequence().toSet())
        assertEquals(4, metadata.getInt("schema"))
        assertEquals("sessionElapsed", metadata.getString("clock"))
        assertEquals("0", metadata.get("start_ns"))
        val id = metadata.getString("session_id")
        assertEquals(4, UUID.fromString(id).version())
        assertNotEquals(id, JSONObject(export(plan).getValue("metadata.json")).getString("session_id"))
        for (token in listOf("2026-", "chest", "private", "screen_off", "power_connected", "initial_sensor",
                "min_delay_us", "maximum_range", "resolution", base.toString(), plan.session.sessionId!!))
            assertTrue(files.values.none { token in it })
        for (name in channels) {
            val rows = files.getValue("$name.csv").lines()
            assertEquals("session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns,accuracy,status,values_native", rows[0])
            assertTrue(rows[1].startsWith("$id,$name,1,10000000,11000000,3,ok,"))
        }
        val end = JSONObject(files.getValue("end.json"))
        assertEquals("time_limit", end.getString("reason"))
        assertEquals(5L, end.getLong("samples"))
        assertEquals(channels, end.getJSONObject("stream_counts").keys().asSequence().toSet())
        assertEquals(channels, JSONObject(files.getValue("sensor-capabilities.json")).keys().asSequence().toSet())
        assertEquals("session_elapsed_ns,event\n", files["events.csv"])
        assertEquals(original, snapshot())
    }

    @Test fun pauseResumeAndRegistrationFailuresFollowOnlyTheIncludedChannels() {
        val session = log(gyro, MotionSensors.MAGNETIC, MotionSensors.PRESSURE, MotionSensors.GRAVITY)
        session.put(20)
        session.pause(base + 50 * ms)
        session.resume(base + 100 * ms, Rate.ECONOMY) { it == "pressure" }
        session.put(120, MotionSensors.PRESSURE, values = floatArrayOf(980f))
        session.pause(base + 200 * ms)
        session.resume(base + 300 * ms, Rate.HIGH) { true }
        session.put(320, received = 319)
        session.pause(base + 400 * ms)
        val plan = MotionOnlyPlan.inspect(session.stop())
        assertEquals(mapOf(gyro to 2L), plan.counts)
        val files = export(plan)
        assertEquals("session_elapsed_ns,event\n50000000,pause\n100000000,resume\n" +
            "100000000,resume_failed_gyroscope\n100000000,rate_25hz\n200000000,pause\n" +
            "300000000,resume\n300000000,rate_100hz\n400000000,pause\n", files["events.csv"])
        assertTrue(files.getValue("gyroscope.csv").contains(",2,320000000,319000000,3,"))
        val end = JSONObject(files.getValue("end.json"))
        assertEquals(3, end.getInt("pause_count"))
        assertEquals("750000000", end.get("paused_ns"))
        assertEquals(2, end.getInt("rate_changes"))
        assertEquals(100, end.getInt("final_requested_hz"))
    }

    @Test fun rotationWidthsAndClockWarningsArePreserved() {
        val session = log(rotation, gyro)
        session.put(0, rotation, values = floatArrayOf(0f, 0f, 0f))
        session.put(20, rotation, values = floatArrayOf(0f, 0f, 1f, 0f))
        session.put(400, rotation, values = floatArrayOf(0f, 0f, 0f, 1f, -1f))
        session.put(1800, received = 20)
        val files = export(MotionOnlyPlan.inspect(session.stop(t = 1900)))
        val rows = files.getValue("game-rotation-vector.csv").lines()
        assertTrue(rows[1].endsWith(",ok,0.0 0.0 0.0"))
        assertTrue(rows[2].endsWith(",ok,0.0 0.0 1.0 0.0"))
        assertTrue(rows[3].endsWith(",gap,0.0 0.0 0.0 1.0 -1.0"))
        assertTrue(",clock_mismatch," in files.getValue("gyroscope.csv"))
    }

    @Test fun excludeTheWholeRotationStreamForAnInvalidFirstMiddleOrLastOrientation() {
        val bad = listOf(FloatArray(4), floatArrayOf(0f, 0f, 0f, 0f, -1f), floatArrayOf(1.1f, 0f, 0f))
        for ((index, invalid) in bad.withIndex()) {
            val session = log(rotation, gyro)
            session.put(10)
            for (i in 0..2) {
                session.put(20L + i, rotation, values = if (i == index) invalid else FloatArray(3))
            }
            val dir = session.stop()
            val source = File(dir, rotation.stream + ".csv")
            val original = source.readText()
            val plan = MotionOnlyPlan.inspect(dir)
            assertEquals(3L, plan.excludedRotationRows)
            assertEquals(mapOf(gyro to 1L), plan.counts)
            val files = export(plan)
            assertTrue(files.none { (key, text) -> rotation.stream in key || rotation.stream in text })
            assertEquals(1L, JSONObject(files.getValue("end.json")).getLong("samples"))
            assertEquals(original, source.readText())
        }
    }

    @Test fun exportOnlyRelevantResumeFailuresAfterExclusionForThePythonReader() {
        val session = log(rotation, gyro, MotionSensors.GRAVITY)
        session.put(10, rotation, values = FloatArray(4))
        session.put(20)
        session.put(25, MotionSensors.GRAVITY)
        session.pause(base + 50 * ms)
        session.resume(base + 100 * ms, Rate.ECONOMY) { it == MotionSensors.GRAVITY.stream }
        session.put(120, MotionSensors.GRAVITY)
        session.pause(base + 150 * ms)
        session.resume(base + 200 * ms, Rate.HIGH) { true }
        session.put(210, rotation, values = FloatArray(3))
        session.put(220)
        val plan = MotionOnlyPlan.inspect(session.stop(t = 230))
        assertEquals(2L, plan.excludedRotationRows)
        assertEquals(setOf(gyro.stream), plan.periods[1].failed)
        val out = ByteArrayOutputStream()
        MotionOnlyZip.write(plan, out)
        val files = members(out)
        assertEquals("session_elapsed_ns,event\n50000000,pause\n100000000,resume\n" +
            "100000000,resume_failed_gyroscope\n100000000,rate_25hz\n150000000,pause\n" +
            "200000000,resume\n200000000,rate_100hz\n", files["events.csv"])
        assertTrue(files.none { (key, text) -> rotation.stream in key || rotation.stream in text })
        val fixture = File("build/test-recordings/android-motion-filtered.zip")
        fixture.parentFile!!.mkdirs()
        fixture.writeBytes(out.toByteArray())
    }

    @Test fun invalidOrientationCannotHideLaterDamageOrMissingRows() {
        val dir = log(rotation, gyro).apply {
            put(10, rotation, values = FloatArray(4))
            put(20, rotation, values = FloatArray(3))
            put(30)
        }.stop()
        val file = File(dir, rotation.stream + ".csv")
        val text = file.readText()
        val row = text.lines()[2]
        fun change(index: Int, value: String) = text.replace(row,
            row.split(',').toMutableList().apply { set(index, value) }.joinToString(","))
        for (variant in listOf(change(2, "3"), change(4, "0"), change(5, "1"), change(7, "4"),
                change(8, "unknown"), change(9, "0 0"), change(9, "NaN 0 0"), text.dropLast(1),
                text.replace(row + "\n", ""), text + row + "\n")) {
            file.writeText(variant)
            assertThrows(IllegalArgumentException::class.java) { MotionOnlyPlan.inspect(dir) }
        }
        assertTrue(file.delete())
        assertThrows(IOException::class.java) { MotionOnlyPlan.inspect(dir) }
    }

    @Test fun cancelInspectionAndRejectChangesToAnExcludedFile() {
        val dir = log(rotation, gyro).apply {
            put(10)
            for (i in 1L..600) put(i, rotation, values = FloatArray(4))
        }.stop()
        var calls = 0
        assertThrows(CancellationException::class.java) { MotionOnlyPlan.inspect(dir) { ++calls == 2 } }
        val plan = MotionOnlyPlan.inspect(dir)
        assertEquals(600L, plan.excludedRotationRows)
        val out = ByteArrayOutputStream()
        assertThrows(IllegalArgumentException::class.java) {
            MotionOnlyZip.write(plan, out, progress = { File(dir, rotation.stream + ".csv").appendText("extra") })
        }
        assertFalse("end.json" in members(out))
    }

    @Test fun refuseUnfinishedInterruptedUnusableOrEmptyMotion() {
        val open = log(gyro)
        open.put(1)
        assertThrows(IOException::class.java) { MotionOnlyPlan.inspect(open.dir.toFile()) }
        val interrupted = open.stop("interrupted")
        val other = log(MotionSensors.MAGNETIC).apply { put(10, MotionSensors.MAGNETIC) }.stop()
        val duplicate = log(gyro).apply { put(10); put(10) }.stop()
        val outside = log(gyro).apply { put(1001) }.stop()
        val mismatch = log(gyro).apply { put(5) }.stop()
        File(mismatch, "events.csv").appendText("50000000,pause\n")
        for (dir in listOf(interrupted, other, duplicate, outside, mismatch)) {
            assertThrows(IllegalArgumentException::class.java) { MotionOnlyPlan.inspect(dir) }
        }
    }

    @Test fun changedSourceIsRejectedBeforeOpeningTheArchive() {
        val dir = log(gyro).apply { put(10) }.stop()
        val plan = MotionOnlyPlan.inspect(dir)
        File(dir, "gyroscope.csv").appendText("extra\n")
        val out = ByteArrayOutputStream()
        assertThrows(IllegalArgumentException::class.java) { MotionOnlyZip.write(plan, out) }
        assertEquals(0, out.size())
    }

    @Test fun invalidRowsOrCountsCannotCommitAnEndRecord() {
        val session = log(gyro)
        session.put(10)
        session.pause(base + 30 * ms)
        session.resume(base + 80 * ms, Rate.STANDARD) { true }
        session.put(100)
        val dir = session.stop()
        val csv = File(dir, "gyroscope.csv")
        val text = csv.readText()
        val row = text.lines()[1]
        val fields = row.split(',')
        fun changing(index: Int, value: String) = text.replace(row,
            fields.toMutableList().apply { set(index, value) }.joinToString(","))
        val bad = listOf(changing(0, "other"), changing(1, "gravity"), changing(2, "2"),
            changing(3, "0"), changing(4, "0"), changing(5, "30000000"), changing(7, "4"),
            changing(8, "private"), changing(8, "clock_mismatch"), changing(9, "NaN 0 1"),
            changing(9, "1.0 2 3.4e15"), changing(9, "1 2"), changing(9, "1 2 3 4"),
            changing(9, "0".repeat(1025)), text.dropLast(1), text + row + "\n",
            text.replace(row + "\n", ""), text.substringBefore(row) + row + "\n")
        for (variant in bad) {
            csv.writeText(variant)
            val out = ByteArrayOutputStream()
            val plan = MotionOnlyPlan.inspect(dir)
            assertThrows(IllegalArgumentException::class.java) { MotionOnlyZip.write(plan, out) }
            assertFalse("end.json" in members(out))
        }
    }

    @Test fun rejectImpossibleRotationsAndRowsInAFailedPeriod() {
        val invalid = log(rotation).apply { put(10, rotation) }.stop()
        assertThrows(IllegalArgumentException::class.java) { export(MotionOnlyPlan.inspect(invalid)) }
        val session = log(gyro, MotionSensors.PRESSURE)
        session.put(20)
        session.pause(base + 30 * ms)
        session.resume(base + 80 * ms, Rate.STANDARD) { it != gyro.stream }
        val dir = session.stop()
        val file = File(dir, "gyroscope.csv")
        val later = (base + 100 * ms).toString()
        file.writeText(file.readText().replace((base + 20 * ms).toString() +
            ",20000000,21000000", "$later,100000000,101000000"))
        assertThrows(IllegalArgumentException::class.java) { export(MotionOnlyPlan.inspect(dir)) }
    }

    @Test fun cancelMidStreamOrFailOnDestinationCloseWithoutChangingSource() {
        val dir = log(gyro).apply { for (i in 1L..800) put(i) }.stop()
        val plan = MotionOnlyPlan.inspect(dir)
        val out = ByteArrayOutputStream()
        var calls = 0
        assertThrows(CancellationException::class.java) {
            MotionOnlyZip.write(plan, out) { ++calls >= 7 }
        }
        assertFalse("end.json" in members(out))
        for (onClose in listOf(false, true)) {
            val destination = object : OutputStream() {
                override fun write(b: Int) { if (!onClose) throw IOException() }
                override fun close() { if (onClose) throw IOException() }
            }
            assertThrows(IOException::class.java) { MotionOnlyZip.write(plan, destination) }
        }
        assertEquals(plan, MotionOnlyPlan.inspect(dir))
        assertEquals(800L, JSONObject(export(plan).getValue("end.json")).getLong("samples"))
    }
}
