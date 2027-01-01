package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files
import java.time.Instant
import java.util.concurrent.CancellationException
import kotlin.math.cos
import kotlin.math.sin

class RotationReaderTest {
    @get:Rule val sessions = TemporaryFolder()
    private val rotation = MotionSensors.RELATIVE
    private val gyro = MotionSensors.GYROSCOPE
    private val base = 9_900_000_000_000_001L
    private val utc = Instant.parse("2026-12-31T11:20:00Z")
    private val ms = 1_000_000L
    private val identity = floatArrayOf(0f, 0f, 0f, 1f)

    private fun record(vararg sensors: MotionSensors): Session {
        val profile = CaptureProfile(selection = MotionSelection.from(sensors.asList()))
        return Session(sessions.root.toPath(), base, utc, false, profile).apply {
            configure(sensors.associate { it.stream to "active" })
        }
    }

    private fun Session.append(t: Long, values: FloatArray = identity, sensor: MotionSensors = rotation) {
        sample(sensor.stream, base + t * ms, base + t * ms, utc.plusMillis(t), 3, values)
    }

    private fun Session.stop(t: Long = 2000, reason: String = "stopped"): File {
        finish(reason, base + t * ms, utc.plusMillis(t), StopSource.APP)
        return dir.toFile()
    }

    private fun File.csv() = resolve(rotation.stream + ".csv")
    private fun capture() = record(rotation).apply {
        for (t in 0L..2000L step 20) {
            val angle = 3.0 + (if (t < 600) t else if (t < 1200) 1200 - t else t - 1200) / 1000.0
            append(t, floatArrayOf(0f, 0f, sin(angle / 2).toFloat(), cos(angle / 2).toFloat()))
        }
    }.stop()

    @Test fun readSavedSessionInMeasurementOrderWithoutEditingIt() {
        val dir = capture()
        assertEquals(RotationEntry.AVAILABLE, SessionQuality.read(dir).rotationEntry())
        val before = dir.listFiles()!!.associate { it.name to it.readBytes().toList() }
        val updates = mutableListOf<Pair<Long, Long>>()
        val report = RotationReader.read(dir) { done, total -> updates += done to total }
        assertEquals(listOf(101L to 101L), updates)
        assertEquals(listOf(640 * ms, 1240 * ms), report.changes.map { it.timeNs })
        assertEquals(listOf(false, true), report.changes.map { it.left })
        assertEquals(listOf(840 * ms, 1440 * ms), report.changes.map { it.confirmedNs })
        assertEquals(before, dir.listFiles()!!.associate { it.name to it.readBytes().toList() })
        assertFalse(report.review)
    }

    @Test fun onlyOutsideRelativeRotationExplainsWhyTheEntryCannotOpen() {
        val outside = record(rotation).apply {
            append(5)
            sample(rotation.stream, base + 32 * ms, base + 27 * ms, utc.plusMillis(27), 3, identity)
        }.stop(30)
        assertEquals(RotationEntry.OUTSIDE_SESSION, SessionQuality.read(outside).rotationEntry())
        assertThrows(IllegalArgumentException::class.java) { RotationReader.read(outside) }
        val other = record(rotation, gyro).apply {
            append(5)
            sample(rotation.stream, base + 20 * ms, base + 15 * ms, utc.plusMillis(15), 3, identity)
            append(32, floatArrayOf(0f, 0f, 0f), gyro)
        }.stop(30)
        val quality = SessionQuality.read(other)
        assertTrue(quality.hasOutsideTimes)
        assertEquals(RotationEntry.AVAILABLE, quality.rotationEntry())
        assertTrue(RotationReader.read(other).review)
    }

    @Test fun unknownBoundsStillRequireReadingTheSelectedSeries() {
        val dir = record(rotation).apply { append(5); append(20) }.stop(30)
        val summary = dir.resolve("recording-quality.json")
        val json = org.json.JSONObject(summary.readText())
        json.getJSONObject(rotation.stream).remove("outside_session")
        summary.writeText(json.toString())
        assertEquals(RotationEntry.AVAILABLE, SessionQuality.read(dir).rotationEntry())
        assertEquals(2, RotationReader.read(dir).samples)
        json.getJSONObject(rotation.stream).put("outside_session", "invalid")
        summary.writeText(json.toString())
        assertEquals(RotationEntry.HIDDEN, SessionQuality.read(dir).rotationEntry())
    }

    @Test fun aDefectInAnotherCsvDoesNotRelaxZipRulesOrBlockThePreview() {
        val dir = record(rotation, gyro).apply {
            append(10, floatArrayOf(0f, 0f, 0f), gyro)
            append(20, floatArrayOf(0f, 0f, 0f))
            append(30, identity + -1f)
            append(30, floatArrayOf(0f, 0f, 0f), gyro)
        }.stop(40)
        val other = dir.resolve(gyro.stream + ".csv")
        other.writeText("broken\n")
        assertEquals(2, RotationReader.read(dir).samples)
        assertTrue(other.delete())
        assertEquals(2, RotationReader.read(dir).samples)
        assertThrows(java.nio.file.NoSuchFileException::class.java) { MotionOnlyPlan.inspect(dir) }
    }

    @Test fun sequenceGapIsAnAbstentionButStillInvalidForMotionExport() {
        val dir = record(rotation).apply { append(10); append(20); append(30) }.stop(30)
        val csv = dir.csv()
        csv.writeText(csv.readText().replace(",${rotation.stream},3,", ",${rotation.stream},6,"))
        val report = RotationReader.read(dir)
        assertEquals(3L, report.missingSequences)
        assertEquals(listOf(TimeSpan(0, 10 * ms), TimeSpan(20 * ms, 30 * ms)), report.unavailable)
        assertThrows(IllegalArgumentException::class.java) { MotionOnlyPlan.inspect(dir) }
    }

    @Test fun observeAResumeAndAStopWhilePaused() {
        val dir = record(rotation).apply {
            append(0)
            append(20)
            pause(base + 40 * ms)
            resume(base + 600 * ms, Rate.ECONOMY) { true }
            append(600)
            append(640)
            pause(base + 650 * ms)
        }.stop(1500)
        val result = RotationReader.read(dir)
        assertEquals(listOf(TimeSpan(20 * ms, 600 * ms), TimeSpan(640 * ms, 1500 * ms)), result.unavailable)
        assertEquals(0, result.gaps)
    }

    @Test fun doNotAcceptMeasurementsFromAFailedResume() {
        val dir = record(rotation, gyro).apply {
            append(10)
            append(20)
            pause(base + 40 * ms)
            resume(base + 60 * ms, Rate.STANDARD) { it != rotation.stream }
            append(80, floatArrayOf(0f, 0f, 0f), gyro)
        }.stop(100)
        assertEquals(2, RotationReader.read(dir).samples)
        val csv = dir.csv()
        val lines = csv.readLines().toMutableList()
        val row = lines.last().split(',').toMutableList()
        row[3] = (base + 70 * ms).toString()
        row[4] = (70 * ms).toString()
        row[5] = row[4]
        lines[2] = row.joinToString(",")
        csv.writeText(lines.joinToString("\n", postfix = "\n"))
        assertThrows(IllegalArgumentException::class.java) { RotationReader.read(dir) }
    }

    @Test fun zeroQuaternionAndInterruptedOrMissingSeriesGiveNoResult() {
        val invalid = record(rotation).apply { append(0, FloatArray(4)); append(20) }.stop(30)
        assertThrows(IllegalArgumentException::class.java) { RotationReader.read(invalid) }
        assertEquals(2L, MotionOnlyPlan.inspect(invalid).excludedRotationRows)
        val interrupted = record(rotation).apply { append(0) }.stop(30, "interrupted")
        val other = record(gyro).apply { append(0, floatArrayOf(0f, 0f, 0f), gyro) }.stop(30)
        for (dir in listOf(interrupted, other)) {
            assertEquals(RotationEntry.HIDDEN, SessionQuality.read(dir).rotationEntry())
            assertThrows(IllegalArgumentException::class.java) { RotationReader.read(dir) }
        }
    }

    @Test fun rejectDamageAtEitherEndOfTheFileAndAtRowBoundaries() {
        val dir = capture()
        val csv = dir.csv()
        val good = csv.readText()
        val lines = csv.readLines()
        val last = lines.last().split(',')
        fun change(field: Int, value: String): String {
            val row = last.toMutableList()
            row[field] = value
            return lines.dropLast(1).joinToString("\n", postfix = "\n") + row.joinToString(",") + "\n"
        }
        for (bad in listOf(good.drop(1), good.dropLast(1), good.substringBeforeLast(lines.last()),
                good + lines.last() + "\n", change(0, "other"), change(1, gyro.stream), change(2, "100"),
                change(3, base.toString()), change(5, "1"), change(7, "4"), change(8, "unknown"),
                change(9, "0 0 0 0"), change(9, "0 0 0 1 NaN"), change(9, "0.0 0 0 1.0 0 1"))) {
            csv.writeText(bad)
            assertThrows(IllegalArgumentException::class.java) { RotationReader.read(dir) }
        }
        csv.writeText(good)
        assertEquals(101, RotationReader.read(dir).samples)
    }

    @Test fun doNotPublishAResultIfTheSourceChangesDuringTheRead() {
        val dir = capture()
        val csv = dir.csv()
        assertThrows(IllegalArgumentException::class.java) {
            RotationReader.read(dir) { _, _ ->
                val other = dir.resolve("replacement")
                csv.copyTo(other)
                Files.move(other.toPath(), csv.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING)
            }
        }
        assertEquals(101, RotationReader.read(dir).samples)
        assertThrows(IllegalArgumentException::class.java) {
            RotationReader.read(dir) { _, _ -> csv.appendText("more\n") }
        }
    }

    @Test fun interruptedAndTimedOutReadsDoNotReturnPartialResults() {
        val dir = capture()
        try {
            assertThrows(CancellationException::class.java) {
                RotationReader.read(dir) { _, _ -> Thread.currentThread().interrupt() }
            }
        } finally {
            Thread.interrupted()
        }
        var clock = 1L
        assertThrows(RotationLimit::class.java) {
            RotationReader.read(dir, { clock }) { _, _ -> clock += 121_000_000_000L }
        }
        assertEquals(2, RotationReader.read(dir).changes.size)
    }
}
