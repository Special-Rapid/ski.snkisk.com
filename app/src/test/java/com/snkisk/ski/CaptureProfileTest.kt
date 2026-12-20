package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.time.Instant

class CaptureProfileTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun standardSettingsAndRegistrationIntervals() {
        assertEquals(Rate.STANDARD, CaptureProfile().rate)
        assertEquals(listOf(25, 50, 100), Rate.entries.map { it.hz })
        assertEquals(listOf(40_000, 20_000, 10_000), Rate.entries.map { it.periodUs })
    }

    @Test fun pendingSelectionsRoundTripWithoutGuessingUnknownFields() {
        for (rate in Rate.entries) for (position in Position.entries)
            for (edge in TopEdge.entries) for (attachment in Attachment.entries) {
                val original = CaptureProfile(rate, position, edge, attachment)
                assertEquals(original, CaptureProfile.decode(original.encode()))
            }
        assertNull(CaptureProfile.decode(null))
        assertNull(CaptureProfile.decode("UNKNOWN|UNKNOWN"))
        assertNull(CaptureProfile.decode("STANDARD|CHEST|UP|UNKNOWN|UNKNOWN"))
        assertNull(CaptureProfile.decode("STANDARD|CHEST|WRONG|UNKNOWN"))
    }

    @Test fun defaultsAndLegacySelectionsNeverRequestAdditionalChannels() {
        val names = listOf("accelerometer", "gyroscope", "rotation-vector", "game-rotation-vector",
            "gravity", "linear-acceleration", "magnetometer", "pressure")
        val legacy = "STANDARD|CHEST|UP|UNKNOWN"
        for (profile in listOf(CaptureProfile(), CaptureProfile.decode(legacy)!!,
            CaptureProfile.decode("$legacy|${names.joinToString(",")}")!!)) {
            assertEquals(names, profile.selection.sensors.map { it.stream })
        }
        assertEquals(12, MotionSensors.entries.size)
        assertEquals(MotionSensors.entries.size, MotionSensors.byType.size)
        assertEquals(MotionSensors.entries.size, MotionSensors.entries.map { it.stream }.distinct().size)
    }

    @Test fun eachNonemptySelectionSurvivesRotationAndRecordsOnlyStableNames() {
        val sensors = MotionSensors.entries
        for (bits in 1 until (1 shl sensors.size)) {
            val selected = sensors.filter { bits and (1 shl it.ordinal) != 0 }
            val profile = CaptureProfile(rate = Rate.ECONOMY,
                selection = MotionSelection.from(selected.reversed()))
            assertEquals(selected, profile.selection.sensors)
            assertEquals(profile, CaptureProfile.decode(profile.encode()))
            val fields = org.json.JSONObject("{${profile.metadataFields()}}").getJSONArray("requested_streams")
            assertEquals(selected.map { it.stream }, List(fields.length()) { fields.getString(it) })
        }
        val legacy = "STANDARD|CHEST|UP|UNKNOWN"
        assertEquals(MotionSensors.defaults, CaptureProfile.decode(legacy)!!.selection.sensors)
        listOf("", "bad", "gravity,gravity", "pressure,", ",accelerometer", "gravity|gyroscope").forEach {
            assertNull(CaptureProfile.decode("$legacy|$it"))
        }
        assertThrows(IllegalArgumentException::class.java) { MotionSelection.from(emptyList()) }
    }

    @Test fun aPendingRequestKeepsItsSelectionEvenIfTheSourceListChanges() {
        val input = mutableListOf(MotionSensors.GRAVITY, MotionSensors.PRESSURE)
        val control = RecordingControl()
        val selection = MotionSelection.from(input)
        val profile = CaptureProfile(selection = selection)
        val id = checkNotNull(control.begin(true, profile))
        input.clear()
        assertTrue(selection.anyAvailable { it == MotionSensors.GRAVITY })
        assertFalse(selection.anyAvailable { it == MotionSensors.GYROSCOPE })
        assertNull(control.begin(true, CaptureProfile()))
        assertEquals(listOf(MotionSensors.GRAVITY, MotionSensors.PRESSURE), control.state.profile.selection.sensors)
        control.finish(id, "stopped")
        assertNotNull(control.begin(false))
        assertEquals(MotionSensors.defaults, control.state.profile.selection.sensors)
    }

    @Test fun returningAndStoppingCannotOverwriteActiveSettings() {
        val control = RecordingControl()
        val run = CaptureProfile(Rate.HIGH, Position.CHEST, TopEdge.UP, Attachment.FIXED)
        val id = checkNotNull(control.begin(true, run))
        val next = run.copy(rate = Rate.ECONOMY)
        assertNull(control.begin(false, next))
        control.update(id, Progress(seconds = 12))
        control.observe { assertEquals(run, it.profile) }
        control.stop(id, "stopped")
        control.finish(id, "stopped")
        assertEquals(run, control.state.profile)
    }

    @Test fun requestedRateIsSeparateFromAchievedRate() {
        for (rate in Rate.entries) {
            val profile = CaptureProfile(rate, Position.WAIST, TopEdge.DOWN, Attachment.LOOSE)
            val session = Session(folder.root.toPath(), 0, Instant.EPOCH, true, profile)
            session.configure(mapOf("gravity" to "active"))
            for (n in 0L..4L) {
                val ns = n * 50_000_000L
                session.sample("gravity", ns, ns, Instant.EPOCH.plusNanos(ns), 3, floatArrayOf(1f))
            }
            assertTrue(session.state("gravity", 200_000_000L).contains("20.0 Hz"))
            session.finish("stopped", 200_000_000L, Instant.EPOCH.plusMillis(200))
            val metadata = session.dir.resolve("metadata.json").toFile().readText()
            assertTrue(metadata.contains("\"requested_hz\":${rate.hz},"))
            assertTrue(metadata.contains("\"position\":\"waist\""))
            assertTrue(metadata.contains("\"top_edge\":\"down\""))
            assertTrue(metadata.contains("\"attachment\":\"loose\""))
            val quality = session.dir.resolve("recording-quality.json").toFile().readText()
            assertTrue(quality.contains("\"measured_hz\":20.0"))
        }
    }
}
