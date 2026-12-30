package com.snkisk.ski

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files
import java.time.Instant

class SessionQualityTest {
    @get:Rule val folder = TemporaryFolder()
    private val base = 1_000_000_000L

    private fun record(vararg frames: Pair<Long, Long>, reason: String = "stopped"): File {
        val requested = MotionSelection.from(listOf(MotionSensors.GRAVITY, MotionSensors.PRESSURE,
            MotionSensors.ACCELERATION, MotionSensors.GYROSCOPE))
        val session = Session(folder.root.toPath(), base, Instant.EPOCH, false,
            CaptureProfile(Rate.HIGH, selection = requested))
        session.configure(mapOf("gravity" to "active", "pressure" to "unsupported",
            "accelerometer" to "failed", "gyroscope" to "active"))
        for ((measured, received) in frames) {
            session.sample("gravity", base + measured, base + received, Instant.EPOCH.plusNanos(received),
                3, floatArrayOf(0f, 0f, 9.8f))
        }
        session.finish(reason, base + 2_000_000_000L, Instant.EPOCH.plusSeconds(2))
        return session.dir.toFile()
    }

    private fun SessionQuality.row(sensor: MotionSensors = MotionSensors.GRAVITY) =
        streams.single { it.sensor == sensor }

    @Test fun settingsReflectCaptureEvenBeforeARecordingHasAnEndMarker() {
        val profile = CaptureProfile(Rate.HIGH, Position.WAIST, TopEdge.DOWN, Attachment.FIXED)
        val log = Session(folder.root.toPath(), base, Instant.EPOCH, true, profile)
        val dir = log.dir.toFile()
        val file = File(dir, "metadata.json")
        val metadata = JSONObject(file.readText()).put("app_version", "0.0.7").put("app_build", 123)
        file.writeText(metadata.toString())
        val original = file.readText()
        val report = SessionQuality.read(dir)
        assertFalse(report.consistent)
        assertEquals(RecordedSettings("0.0.7", 123, true, Position.WAIST, TopEdge.DOWN, Attachment.FIXED),
            report.settings)
        assertTrue(report.standardSize!!.bytes >= file.length())
        assertEquals(0, report.travelSize!!.count)
        assertEquals(original, file.readText())
        assertFalse(File(dir, "end.json").exists())
    }

    @Test fun oldAndInvalidSettingsStayUnknownWithoutOverridingTheSummary() {
        val dir = record(0L to 0L, 10_000_000L to 10_000_000L)
        val file = File(dir, "metadata.json")
        val meta = JSONObject(file.readText())
        val unknown = RecordedSettings(null, null, null, null, null, null)
        val initial = SessionQuality.read(dir).settings
        assertEquals(RecordedSettings(BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE, false,
            Position.UNKNOWN, TopEdge.UNKNOWN, Attachment.UNKNOWN), initial)
        for (key in listOf("app_version", "app_build", "screen_off_enabled", "placement")) meta.remove(key)
        file.writeText(meta.toString())
        val older = SessionQuality.read(dir)
        assertTrue(older.consistent)
        assertEquals(unknown, older.settings)
        meta.put("app_version", "1.00.1").put("app_build", 0).put("screen_off_enabled", "false")
        meta.put("placement", JSONObject().put("source", "other").put("position", "chest"))
        file.writeText(meta.toString())
        assertEquals(unknown, SessionQuality.read(dir).settings)
        meta.put("session_id", "mismatch").put("app_version", "1.2.3").put("app_build", 7)
        file.writeText(meta.toString())
        assertEquals(unknown, SessionQuality.read(dir).settings)
    }

    @Test fun lowSpaceKeepsAnInterruptionReasonAndPreviousRows() {
        val dir = record(0L to 0L, 10_000_000L to 10_000_000L, reason = "low_storage")
        val saved = SavedSession.read(dir)
        assertEquals("interrupted", saved.reason)
        assertEquals("low_storage", saved.displayReason)
        assertEquals(2L, saved.samples)
        assertFalse(saved.editable)
        assertEquals(3, File(dir, "gravity.csv").readLines().size)
        val other = SavedSession.read(record(0L to 0L, reason = "interrupted"))
        assertEquals("interrupted", other.displayReason)
        assertFalse(other.lowStorage)
        val normal = SavedSession.read(record(0L to 0L))
        assertEquals("stopped", normal.copy(lowStorage = true).displayReason)
    }

    @Test fun historySeparatesInitialFromFinalRateAndKeepsOlderSessionsReadable() {
        val dir = record(0L to 0L, 10_000_000L to 10_000_000L)
        val file = File(dir, "end.json")
        val end = JSONObject(file.readText()).put("pause_count", 1).put("paused_ns", "500000000")
        end.put("rate_changes", 1).put("final_requested_hz", 25)
        file.writeText(end.toString())
        val report = SessionQuality.read(dir)
        assertTrue(report.consistent)
        assertEquals(100, report.requestedHz)
        assertEquals(1, report.rateChanges)
        assertEquals(25, report.finalRequestedHz)
        for ((changes, hz) in listOf(0 to 25, 1 to 100, 1 to 33, 2 to 50, -1 to 25)) {
            file.writeText(end.put("rate_changes", changes).put("final_requested_hz", hz).toString())
            val invalid = SessionQuality.read(dir)
            assertFalse(invalid.consistent)
            assertNull(invalid.finalRequestedHz)
        }
        end.remove("rate_changes")
        file.writeText(end.toString())
        assertFalse(SessionQuality.read(dir).consistent)
        end.remove("final_requested_hz")
        file.writeText(end.toString())
        assertTrue(SessionQuality.read(dir).consistent)
        assertNull(SessionQuality.read(dir).rateChanges)
    }

    @Test fun pauseSummaryRequiresBothFieldsWithinTheSessionAndKeepsLegacyLogsReadable() {
        val dir = record(0L to 0L, 100_000_000L to 100_000_000L)
        val file = File(dir, "end.json")
        val end = JSONObject(file.readText())
        end.remove("pause_count")
        end.remove("paused_ns")
        file.writeText(end.toString())
        assertTrue(SessionQuality.read(dir).consistent)
        assertNull(SessionQuality.read(dir).pauses)
        end.put("pause_count", 1)
        file.writeText(end.toString())
        assertFalse(SessionQuality.read(dir).consistent)
        for (invalid in listOf("0", "-10", "2000000001", "unknown")) {
            end.put("paused_ns", invalid)
            file.writeText(end.toString())
            assertFalse(SessionQuality.read(dir).consistent)
        }
        end.put("paused_ns", "900000000")
        file.writeText(end.toString())
        val quality = File(dir, "recording-quality.json")
        val series = JSONObject(quality.readText())
        series.getJSONObject("gravity").put("pause_coverage_warning", true)
        quality.writeText(series.toString())
        val report = SessionQuality.read(dir)
        assertTrue(report.consistent)
        assertEquals(1L, report.pauses)
        assertEquals(900_000_000L, report.pausedNs)
        assertTrue(report.row().pauseWarning)
        assertTrue(report.row().needsReview)
    }

    @Test fun distinguishesUnsupportedFailedSilentAndMeasuredStreams() {
        val report = SessionQuality.read(record(0L to 9L, 10_000_000L to 11_000_000L))
        assertTrue(report.consistent)
        assertEquals(100, report.requestedHz)
        assertEquals("unsupported", report.row(MotionSensors.PRESSURE).registration)
        assertEquals("failed", report.row(MotionSensors.ACCELERATION).registration)
        assertTrue(report.row(MotionSensors.ACCELERATION).needsReview)
        val silent = report.row(MotionSensors.GYROSCOPE)
        assertEquals(0L, silent.count)
        assertNull(silent.measuredHz)
        assertTrue(silent.needsReview)
        assertEquals(100.0, report.row().measuredHz)
        assertFalse(report.row().needsReview)
        assertFalse(report.needsClockReview)
        assertNull(report.row().maxEarlyNs)
    }

    @Test fun unselectedStreamsRequireAnExplicitMatchingSelection() {
        val dir = record(0L to 3L, 100_000_000L to 100_000_002L)
        val sensor = MotionSensors.LINEAR
        assertEquals("unselected", SessionQuality.read(dir).row(sensor).registration)
        val file = File(dir, "metadata.json")
        val metadata = JSONObject(file.readText())
        metadata.remove("requested_streams")
        file.writeText(metadata.toString())
        val legacy = SessionQuality.read(dir)
        assertNull(legacy.row(sensor).registration)
        assertTrue(legacy.consistent)
        for (invalid in listOf("[]", "[\"gravity\"]", "[\"gravity\",\"gravity\"]", "[\"other\"]")) {
            metadata.put("requested_streams", org.json.JSONArray(invalid))
            file.writeText(metadata.toString())
            val damaged = SessionQuality.read(dir)
            assertFalse(damaged.consistent)
            assertNull(damaged.row(sensor).registration)
        }
    }

    @Test fun invalidRegisteredStateCannotBecomeAnUnselectedSensor() {
        val dir = record(0L to 0L, 2L to 3L)
        val file = File(dir, "sensor-capabilities.json")
        val caps = JSONObject(file.readText())
        for (unexpected in listOf("unselected", "unknown", 12, JSONObject.NULL)) {
            file.writeText(caps.put("pressure", unexpected).toString())
            val report = SessionQuality.read(dir)
            assertFalse(report.consistent)
            assertNull(report.row(MotionSensors.PRESSURE).registration)
            assertNull(report.row(MotionSensors.LINEAR).registration)
            assertEquals(2L, report.row().count)
        }
    }

    @Test fun separatesReversalsDuplicatesAndGapsFromDelivery() {
        val dir = record(0L to 1L, 250_000_000L to 260_000_000L, 250_000_000L to 270_000_000L,
            240_000_000L to 281_000_000L, 510_000_000L to 510_000_000L)
        val row = SessionQuality.read(dir).row()
        assertEquals(1L, row.reversals)
        assertEquals(1L, row.duplicates)
        assertEquals(1L, row.gaps)
        assertEquals(270_000_000L, row.maxIntervalNs)
        assertEquals(41_000_000L, row.maxDelayNs)
        assertEquals(3L, row.anomalies)
        assertNull(row.measuredHz)
        assertTrue(row.needsReview)
    }

    @Test fun onlyOutOfBoundsRowsSuppressOtherwiseComputableRates() {
        for ((measured, received) in listOf(-1L to 2L, 1L to -1L, 2_000_000_001L to 30_000_000L,
            20_000_000L to 2_000_000_001L)) {
            val dir = record(0L to 0L, measured to received)
            val report = SessionQuality.read(dir)
            assertTrue(report.consistent && report.needsClockReview && report.hasOutsideTimes)
            assertEquals(2L, report.row().count)
            assertEquals(true, report.row().outsideSession)
            assertNull(report.row().measuredHz)
            val raw = JSONObject(File(dir, "recording-quality.json").readText()).getJSONObject("gravity")
            assertTrue(raw.has("measured_hz") && raw.isNull("measured_hz"))
        }
        val valid = SessionQuality.read(record(0L to 0L, 2_000_000_000L to 2_000_000_000L))
        assertEquals(false, valid.row().outsideSession)
        assertEquals(0.5, valid.row().measuredHz)
    }

    @Test fun invalidBoundsFlagsCannotConfirmAStoredFrequency() {
        val dir = record(0L to 0L, 20_000_000L to 20_000_000L)
        val file = File(dir, "recording-quality.json")
        val summary = JSONObject(file.readText())
        for (invalid in listOf("false", "true", 0, JSONObject.NULL)) {
            summary.getJSONObject("gravity").put("outside_session", invalid)
            file.writeText(summary.toString())
            val report = SessionQuality.read(dir)
            assertFalse(report.consistent)
            assertEquals(2L, report.row().count)
            assertNull(report.row().measuredHz)
        }
    }

    @Test fun onlyEarlyReceiptsHaveNoPositiveDelay() {
        val dir = record(12_040_000L to 0L, 22_040_000L to 11_000_000L)
        val report = SessionQuality.read(dir)
        assertTrue(report.consistent && report.needsClockReview)
        assertEquals(2L, report.row().earlyReceipts)
        assertEquals(12_040_000L, report.row().maxEarlyNs)
        assertNull(report.row().maxDelayNs)
        assertTrue(report.row().needsReview)
        val raw = JSONObject(File(dir, "recording-quality.json").readText()).getJSONObject("gravity")
        assertEquals(-11_040_000L, raw.getLong("max_delay_ns"))
    }

    @Test fun mixedReceiptsRetainBothExtremesAndInterruptions() {
        val dir = record(500L to 400L, 800L to 900L, reason = "interrupted")
        val report = SessionQuality.read(dir)
        assertTrue(report.consistent && report.hasEarlyReceipts)
        assertEquals("interrupted", report.session.reason)
        assertEquals(100L, report.row().maxDelayNs)
        assertEquals(100L, report.row().maxEarlyNs)
        assertEquals(1L, report.row().earlyReceipts)
    }

    @Test fun legacyFieldsStayUnknownAndReadingDoesNotTouchCsv() {
        val dir = record(100L to 0L, 20_000_100L to 20_000_000L)
        val file = File(dir, "recording-quality.json")
        val old = JSONObject(file.readText())
        val row = old.getJSONObject("gravity")
        listOf("max_early_ns", "reversals", "duplicates", "outside_session").forEach { row.remove(it) }
        file.writeText(old.toString())
        val csv = File(dir, "gravity.csv")
        val original = csv.readBytes()
        val report = SessionQuality.read(dir)
        assertTrue(report.consistent && report.needsClockReview)
        assertNull(report.row().outsideSession)
        assertEquals(50.0, report.row().measuredHz)
        assertNull(report.row().reversals)
        assertNull(report.row().duplicates)
        assertNull(report.row().maxEarlyNs)
        assertArrayEquals(original, csv.readBytes())
    }

    @Test fun inconsistentCountsOrMissingEndCannotConfirmSummary() {
        val dir = record(100L to 400L)
        val end = File(dir, "end.json")
        val original = end.readText()
        end.writeText(JSONObject(original).put("samples", 2).toString())
        assertFalse(SessionQuality.read(dir).consistent)
        assertTrue(end.delete())
        assertFalse(SessionQuality.read(dir).consistent)
        end.writeText(original)
        val file = File(dir, "recording-quality.json")
        file.writeText("{")
        val damaged = SessionQuality.read(dir)
        assertFalse(damaged.consistent)
        assertNull(damaged.row().count)
        assertTrue(file.delete())
        assertFalse(SessionQuality.read(dir).consistent)
    }

    @Test fun suggestsPcInspectionOnlyIfTheEndFileIsMissing() {
        val dir = record(100L to 400L)
        val end = File(dir, "end.json")
        val stream = File(dir, "gravity.csv")
        val original = stream.readBytes()
        assertFalse(SessionQuality.read(dir).suggestRecovery)
        for (reason in listOf("interrupted", "time_limit", "error")) {
            assertFalse(SessionQuality.read(record(100L to 400L, reason = reason)).suggestRecovery)
        }
        for (text in listOf("", "{", "{}", """{"reason":"unclean"}""")) {
            end.writeText(text)
            assertFalse(SessionQuality.read(dir).suggestRecovery)
        }
        assertTrue(end.delete())
        assertTrue(File(dir, "recording-quality.json").delete())
        val report = SessionQuality.read(dir)
        assertFalse(report.consistent)
        assertFalse(report.session.editable)
        assertTrue(report.suggestRecovery)
        assertArrayEquals(original, stream.readBytes())
        assertFalse(end.exists())
        Files.createSymbolicLink(end.toPath(), dir.toPath().resolve("absent"))
        assertFalse(SessionQuality.read(dir).suggestRecovery)
    }

    @Test fun recoveryHintNeedsKnownSensorsAndAStandardExportSource() {
        val dir = record(100L to 400L)
        assertTrue(File(dir, "end.json").delete())
        val caps = File(dir, "sensor-capabilities.json")
        val original = caps.readText()
        assertTrue(caps.delete())
        assertFalse(SessionQuality.read(dir).suggestRecovery)
        caps.writeText(original)
        assertTrue(SessionQuality.read(dir).suggestRecovery)
        File(dir, "gravity.csv").writeText("")
        assertTrue(File(dir, "gyroscope.csv").delete())
        assertFalse(SessionQuality.read(dir).suggestRecovery)
        val other = record(100L to 400L)
        assertTrue(File(other, "end.json").delete())
        assertTrue(File(other, "metadata.json").delete())
        assertFalse(SessionQuality.read(other).suggestRecovery)
    }
}
