package com.snkisk.ski

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.Instant
import java.util.zip.ZipInputStream

class MotionArchiveTest {
    @get:Rule val folder = TemporaryFolder()

    private fun export(dir: File, withTravel: Boolean = false): Map<String, String> {
        val output = ByteArrayOutputStream()
        if (withTravel) MotionArchive.write(dir.toPath(), output, includeTravel = true)
        else Session.export(dir.toPath(), output)
        val files = mutableMapOf<String, String>()
        ZipInputStream(output.toByteArray().inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                assertNull(files.put(entry.name, zip.readBytes().decodeToString()))
            }
        }
        return files
    }

    @Test fun onlyACompletedManualStopCanHaveAnOrigin() {
        val reasons = listOf("stopped", "time_limit", "low_storage", "error",
            "notifications_disabled", "interrupted", "overloaded")
        for (reason in reasons) {
            for (source in StopSource.entries + null) {
                val session = Session(folder.root.toPath(), 0, Instant.EPOCH, true)
                session.configure(mapOf("gyroscope" to "active"))
                session.finish(reason, 100, Instant.EPOCH, source)
                val dir = session.dir.toFile()
                val saved = File(dir, "end.json").readText()
                val end = JSONObject(saved)
                assertEquals(if (reason == "low_storage") "interrupted" else reason, end.getString("reason"))
                if (reason == "stopped" && source != null) {
                    assertEquals(source.code, end.getString("stop_source"))
                } else assertFalse(end.has("stop_source"))
                assertEquals(saved, export(dir)["end.json"])
            }
        }
    }

    @Test fun powerSnapshotsStayInStandardExportsWithOrWithoutTravel() {
        val profile = CaptureProfile(selection = MotionSelection.from(listOf(MotionSensors.GYROSCOPE)))
        val log = Session(folder.root.toPath(), 0L, Instant.EPOCH, true, profile)
        log.configure(mapOf("gyroscope" to "active"),
            mapOf("gyroscope" to InitialSensor(0, 25_000, 100_000, 0, 128)))
        val status = DeviceStatus(85, false, 900L, ThermalState.NONE, false)
        log.event(0, "start")
        log.event(0, "screen_on")
        log.deviceStatus(0, true, status)
        for (ms in 0L..80L step 20) {
            val t = ms * 1_000_000
            if (ms == 20L || ms == 80L) {
                val awake = ms == 80L
                log.event(t, if (awake) "screen_on" else "screen_off")
                log.deviceStatus(t, awake, status.copy(powerConnected = !awake))
            }
            log.sample("gyroscope", t, t, Instant.EPOCH.plusMillis(ms), 3, floatArrayOf(0f, 0f, 1f))
        }
        log.event(100_000_000, "stopped")
        log.deviceStatus(100_000_000, true, status)
        log.finish("stopped", 100_000_000, Instant.EPOCH.plusMillis(100), StopSource.NOTIFICATION_ACTION)
        val dir = log.dir.toFile()
        val gps = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        File(gps, "travel.csv").writeText("private")
        val standard = export(dir)
        assertEquals("notification_action", JSONObject(standard.getValue("end.json")).getString("stop_source"))
        assertEquals(standard["end.json"], export(dir, withTravel = true)["end.json"])
        assertFalse(standard.containsKey("travel.csv"))
        val quality = standard.getValue("recording-quality.json")
        assertEquals(quality, export(dir, withTravel = true)["recording-quality.json"])
        val sensor = JSONObject(quality).getJSONObject("gyroscope").getJSONObject("initial_sensor")
        assertEquals(25_000, sensor.getInt("min_delay_us"))
        assertEquals(128, sensor.getInt("fifo_max_events"))
        val csv = standard.getValue("device-status.csv")
        assertTrue(csv.contains("20000000,false,85,false,900,none,true\n"))
        assertEquals(csv, export(dir, withTravel = true)["device-status.csv"])
        val output = File("build/test-recordings").apply { mkdirs() }
        File(output, "power-standard.zip").outputStream().use { MotionArchive.write(log.dir, it) }

        val file = File(dir, "device-status.csv")
        for (columns in listOf(4, 6)) {
            val old = csv.trimEnd().lines().joinToString("\n", postfix = "\n") {
                it.split(",").take(columns).joinToString(",")
            }
            file.writeText(old)
            assertEquals(old, export(dir)["device-status.csv"])
            assertEquals(old, file.readText())
        }
    }

    @Test fun initialSensorFieldsCanFailIndependentlyAndDoNotReplaceRegistrationState() {
        val info = InitialSensor.read({ 0 }, { throw SecurityException() }, { 60_000 },
            { throw IllegalStateException() }, { 0 })
        val session = Session(folder.root.toPath(), 0L, Instant.EPOCH, true)
        session.configure(mapOf("gyroscope" to "active", "pressure" to "failed"),
            mapOf("gyroscope" to info, "pressure" to info))
        session.pause(100)
        session.resume(200, Rate.HIGH) { true }
        session.finish("stopped", 300, Instant.EPOCH)
        val files = export(session.dir.toFile())
        val summary = JSONObject(files.getValue("recording-quality.json"))
        assertFalse(summary.has("pressure"))
        assertEquals("failed", JSONObject(files.getValue("sensor-capabilities.json")).getString("pressure"))
        val sensor = summary.getJSONObject("gyroscope").getJSONObject("initial_sensor")
        assertEquals(setOf("reporting_mode", "min_delay_us", "max_delay_us", "fifo_reserved_events",
            "fifo_max_events"), sensor.keys().asSequence().toSet())
        assertEquals(0, sensor.getInt("reporting_mode"))
        assertTrue(sensor.isNull("min_delay_us"))
        assertEquals(60_000, sensor.getInt("max_delay_us"))
        assertTrue(sensor.isNull("fifo_reserved_events"))
        assertEquals(0, sensor.getInt("fifo_max_events"))
    }

    @Test fun onlyCalibratedAccelerationAndGyroscopeRequestOptionalMeasurementProperties() {
        val timing = InitialSensor(0, 5000, 200_000, 0, 128)
        for (sensor in MotionSensors.values()) {
            var queries = 0
            val info = timing.withMeasurements(sensor, { queries++; 10f }, { queries++; 0.01f })
            val eligible = sensor == MotionSensors.ACCELERATION || sensor == MotionSensors.GYROSCOPE
            assertEquals(if (eligible) 2 else 0, queries)
            assertEquals(eligible, info.json().has("maximum_range"))
            assertEquals(eligible, info.json().has("resolution"))
        }
        val gyro = MotionSensors.GYROSCOPE
        for (bad in listOf(-1f, -0f, 0f, Float.NaN, Float.POSITIVE_INFINITY, Float.NEGATIVE_INFINITY)) {
            assertEquals(timing, timing.withMeasurements(gyro, { bad }, { bad }))
        }
        val partial = timing.withMeasurements(gyro, { throw SecurityException() }, { 0.01f })
        assertEquals(timing.copy(resolution = 0.01f), partial)
        val remaining = timing.withMeasurements(gyro, { 10f }, { throw IllegalStateException() })
        assertEquals(timing.copy(maximumRange = 10f), remaining)
    }

    @Test fun measurementLimitsAndCsvUseTheSameDecimalAndSurviveAResume() {
        val sensor = MotionSensors.GYROSCOPE
        val profile = CaptureProfile(selection = MotionSelection.from(listOf(sensor)))
        val session = Session(folder.root.toPath(), 0L, Instant.EPOCH, false, profile)
        val maximum = 17.453293f
        val info = InitialSensor(0, 5000, 200_000, 0, 32).withMeasurements(sensor, { maximum }, { 0.0001f })
        session.configure(mapOf(sensor.stream to "active"), mapOf(sensor.stream to info))
        session.event(0, "start")
        fun row(ms: Long, vararg values: Float) {
            session.sample(sensor.stream, ms * 1_000_000, ms * 1_000_000, Instant.EPOCH.plusMillis(ms), 3, values)
        }
        row(10, Math.nextDown(maximum), -Math.nextDown(maximum), 0f)
        row(30, maximum, -maximum, 0f)
        row(50, 0f, 0f, -Math.nextUp(maximum))
        session.pause(70_000_000)
        session.resume(90_000_000, Rate.STANDARD) { true }
        row(100, 0f, 0f, 30f)
        session.finish("stopped", 120_000_000, Instant.EPOCH.plusMillis(120))
        val files = export(session.dir.toFile())
        val fields = JSONObject(files.getValue("recording-quality.json"))
            .getJSONObject(sensor.stream).getJSONObject("initial_sensor")
        val csv = files.getValue("gyroscope.csv").lines()[2].substringAfterLast(',').substringBefore(' ')
        assertEquals(maximum.toString(), csv)
        assertEquals(csv.toDouble(), fields.getDouble("maximum_range"), 0.0)
        assertEquals(0.0001, fields.getDouble("resolution"), 0.0)
        val output = File("build/test-recordings").apply { mkdirs() }
        File(output, "range-standard.zip").outputStream().use { MotionArchive.write(session.dir, it) }
    }

    @Test fun sizesCountOnlyTheStoredMembersOfEachExportChoice() {
        val dir = folder.newFolder()
        File(dir, "metadata.json").writeText("記録")
        File(dir, "gravity.csv").writeText("data")
        File(dir, "notes.txt").writeText("private")
        val standard = MotionArchive.standardSize(dir.toPath())
        assertEquals(MotionArchive.StoredFiles(10, 2), standard)
        assertEquals(MotionArchive.StoredFiles(0, 0), MotionArchive.travelSize(dir.toPath()))
        assertEquals(10L, export(dir).filterKeys { it != "end.json" }.values.sumOf { it.encodeToByteArray().size.toLong() })
        assertFalse(File(dir, "end.json").exists())
        val gps = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        File(gps, "travel.csv").writeText("travel")
        File(gps, "travel-events.csv").writeText("events")
        File(gps, "other.csv").writeText("unrelated")
        assertEquals(standard, MotionArchive.standardSize(dir.toPath()))
        assertEquals(MotionArchive.StoredFiles(12, 2), MotionArchive.travelSize(dir.toPath()))
        val full = export(dir, withTravel = true)
        assertEquals(22L, full.filterKeys { it != "end.json" }.values.sumOf { it.encodeToByteArray().size.toLong() })
    }

    @Test fun deletedIntervalsStayInStandardHistoryAndTravelRequiresAChoiceEachTime() {
        val log = Session(folder.root.toPath(), 0, Instant.EPOCH, true, CaptureProfile())
        log.configure(mapOf("gravity" to "active"))
        log.sample("gravity", 0, 0, Instant.EPOCH, 3, floatArrayOf(1f))
        log.finish("stopped", 2_000_000_000L, Instant.EPOCH.plusSeconds(2))
        val dir = log.dir.toFile()
        val saved = SavedSession.read(dir)
        fun revise(id: Int?, value: Interval?) =
            IntervalStore.save(saved, IntervalStore.read(saved), id, value)
        val first = Interval(0, 1_000_000_000L, IntervalKind.WALKING, Confidence.MEDIUM)
        revise(null, first)
        revise(1, first.copy(kind = IntervalKind.STOPPED))
        revise(1, null)
        val expected = dir.listFiles()!!.associate { it.name to it.readText() }
        val gps = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        val optional = mapOf("travel.csv" to "speed", "travel-events.csv" to "status")
        optional.forEach { (name, value) -> File(gps, name).writeText(value) }
        File(dir, "notes.json").writeText("private")
        File(dir, "markers.json").writeText("private")
        File(dir, "ambient").mkdir()
        File(dir, "ambient/light.csv").writeText("private")

        val standard = export(dir)
        assertEquals(expected, standard)
        val document = JSONObject(standard.getValue("annotations.json"))
        assertEquals(0, document.getJSONArray("current").length())
        val history = document.getJSONArray("history")
        assertEquals(listOf("create", "update", "delete"),
            (0 until history.length()).map { history.getJSONObject(it).getString("action") })
        assertEquals("walking", history.getJSONObject(0).getString("kind"))
        assertEquals("stopped", history.getJSONObject(1).getString("kind"))
        assertEquals(standard + optional, export(dir, withTravel = true))
        assertEquals(standard, export(dir))
    }

    @Test fun optionalLightAndProximityAreMeasuredSeparatelyAndNeitherArchiveCopiesThem() {
        val dir = folder.newFolder()
        File(dir, "gravity.csv").writeText("data")
        val gps = File(dir, "travel").apply { mkdir() }
        File(gps, "travel.csv").writeText("travel")
        val standard = export(dir)
        val full = export(dir, withTravel = true)
        val path = dir.toPath()
        assertEquals(MotionArchive.StoredFiles(0, 0), MotionArchive.ambientSize(path))
        val ambient = File(dir, "ambient").apply { mkdir() }
        File(ambient, "light.csv").writeText("light")
        File(ambient, "proximity.csv").writeText("near")
        assertEquals(MotionArchive.StoredFiles(9, 2), MotionArchive.ambientSize(path))
        assertEquals(standard, export(dir))
        assertEquals(full, export(dir, withTravel = true))
        File(ambient, "light.csv").delete()
        File(ambient, "light.csv").mkdir()
        assertNull(MotionArchive.ambientSize(path))
        assertEquals(standard, export(dir))
    }

    @Test fun brokenMembersNeverProduceAPartialOrZeroByteTotal() {
        val dir = folder.newFolder()
        File(dir, "gravity.csv").writeText("data")
        File(dir, "pressure.csv").mkdir()
        assertNull(MotionArchive.standardSize(dir.toPath()))
        val gps = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        File(gps, "travel.csv").createNewFile()
        assertEquals(MotionArchive.StoredFiles(0, 1), MotionArchive.travelSize(dir.toPath()))
        File(gps, "travel-events.csv").mkdir()
        assertNull(MotionArchive.travelSize(dir.toPath()))
        val absent = File(dir, "missing").toPath()
        assertNull(MotionArchive.standardSize(absent))
        assertNull(MotionArchive.travelSize(absent))
    }

    @Test fun unreadableContentWithVisibleSizeOnlyInvalidatesItsOwnGroup() {
        val dir = folder.newFolder()
        val gps = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        val standard = File(dir, "gravity.csv").apply { writeText("data") }
        val travel = File(gps, "travel.csv").apply { writeText("gps") }
        for (file in listOf(standard, travel)) {
            try {
                assertTrue(file.setReadable(false, false))
                // A privileged process may retain read access even with no read bits.
                org.junit.Assume.assumeFalse(Files.isReadable(file.toPath()))
                assertTrue(Files.size(file.toPath()) > 0)
                assertEquals(if (file == standard) null else MotionArchive.StoredFiles(4, 1),
                    MotionArchive.standardSize(dir.toPath()))
                assertEquals(if (file == travel) null else MotionArchive.StoredFiles(3, 1),
                    MotionArchive.travelSize(dir.toPath()))
            } finally {
                assertTrue(file.setReadable(true, true))
            }
        }
    }

    @Test fun sparseRecordingSizeDoesNotRequireLoadingTheStreamOrFittingInAnInt() {
        val dir = folder.newFolder()
        val expected = Int.MAX_VALUE + 1024L
        java.io.RandomAccessFile(File(dir, "gravity.csv"), "rw").use { it.setLength(expected) }
        assertEquals(MotionArchive.StoredFiles(expected, 1), MotionArchive.standardSize(dir.toPath()))
    }

    @Test fun keepsExistingStreamsAndExcludesUnselectedData() {
        val log = Session(folder.root.toPath(), 0, Instant.EPOCH, false,
            CaptureProfile(selection = MotionSelection.from(MotionSensors.entries)))
        log.configure(MotionSensors.entries.associate { it.stream to "active" })
        log.finish("interrupted", 1000, Instant.EPOCH)
        val dir = log.dir.toFile()
        File(dir, "annotations.json").writeText("""{"history":[]}""")
        val expected = dir.listFiles()!!.associate { it.name to it.readText() }
        assertEquals(20, expected.size)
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

    @Test fun optionalChannelsKeepVariablePayloadsTimingAndAccuracyAcrossResume() {
        val extra = MotionSensors.entries - MotionSensors.defaults.toSet()
        val profile = CaptureProfile(selection = MotionSelection.from(extra))
        val log = Session(folder.root.toPath(), 0L, Instant.EPOCH, true, profile)
        log.configure(extra.associate { it.stream to "active" })
        val samples = extra.associate { it.stream to if (it == MotionSensors.GEOMAGNETIC)
            floatArrayOf(0f, 0f, 0f, 1f, 0.06f) else floatArrayOf(1f, -2f, 3f, -0.01f, 0f, 0.015f) }
        for ((name, raw) in samples) {
            log.sample(name, 1_000_000, 3_000_000, Instant.EPOCH.plusMillis(3), 3, raw)
        }
        log.pause(4_000_000)
        log.resume(20_000_000, Rate.ECONOMY) { true }
        for ((name, raw) in samples) {
            log.sample(name, 30_000_000, 32_000_000, Instant.EPOCH.plusMillis(32), 1, raw + 7f)
        }
        log.finish("stopped", 50_000_000, Instant.EPOCH.plusMillis(50))
        val dir = log.dir.toFile()
        val entries = export(dir)
        for ((name, raw) in samples) {
            val rows = entries.getValue("$name.csv").trimEnd().lines()
            assertEquals(3, rows.size)
            assertTrue(rows[1].endsWith(",$name,1,1000000,1000000,3000000,1970-01-01T00:00:00.003Z,3,ok," +
                raw.joinToString(" ")))
            assertTrue(rows[2].endsWith(",1,ok," + (raw + 7f).joinToString(" ")))
        }
        assertTrue(MotionSensors.defaults.none { "${it.stream}.csv" in entries })
        val summary = SessionQuality.read(dir)
        assertTrue(summary.consistent)
        assertEquals(4, summary.streams.count { it.count == 2L })
        assertEquals(8, summary.streams.count { it.registration == "unselected" })
        assertEquals(25, summary.finalRequestedHz)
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

    @Test fun onlyThisExportCanAddTravelToAnInterruptedRecording() {
        val dir = folder.newFolder()
        File(dir, "events.csv").writeText("events")
        val standard = export(dir)
        assertFalse(SavedSession.read(dir).hasTravel)
        val log = TravelLog(dir, 300L)
        log.record(TravelSample(400, 401, 3.45f, 0.2f, 5f, 2f))
        File(dir, "travel.csv").writeText("legacy name")
        File(dir, "travel/gps-location.json").writeText("other")
        assertTrue(SavedSession.read(dir).hasTravel)
        assertEquals(standard, export(dir))
        val selected = export(dir, withTravel = true)
        assertEquals(standard.keys + setOf("travel.csv", "travel-events.csv"), selected.keys)
        assertEquals(File(dir, "travel/travel.csv").readText(), selected["travel.csv"])
        assertEquals(File(dir, "travel/travel-events.csv").readText(), selected["travel-events.csv"])
        assertEquals(standard, export(dir))
        assertTrue(File(dir, "travel/travel.csv").isFile)
    }

    @Test fun travelFailureDoesNotAffectTheStandardArchive() {
        val dir = folder.newFolder()
        val baseline = export(dir)
        assertTrue(File(dir, "travel").mkdir())
        File(dir, "travel/travel-events.csv").writeText("waiting")
        assertTrue(File(dir, "travel/travel.csv").mkdir())
        assertTrue(SavedSession.read(dir).hasTravel)
        assertThrows(IOException::class.java) { export(dir, withTravel = true) }
        assertEquals(baseline, export(dir))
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
