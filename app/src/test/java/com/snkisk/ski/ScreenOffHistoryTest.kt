package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.nio.file.Files
import java.time.Instant

class ScreenOffHistoryTest {
    @get:Rule val folder = TemporaryFolder()
    private val second = 1_000_000_000L

    private fun report(reason: String = "stopped", duration: Long = 12 * second,
                       background: Boolean = true, write: Session.() -> Unit): SessionQuality {
        val selected = MotionSelection.from(listOf(MotionSensors.GRAVITY))
        val log = Session(folder.root.toPath(), 0, Instant.EPOCH, background,
            CaptureProfile(selection = selected))
        log.configure(mapOf("gravity" to "active"))
        log.event(1, "start")
        log.sample("gravity", 2, 2, Instant.EPOCH.plusNanos(2), 3, floatArrayOf(0f, 0f, 9.8f))
        log.write()
        log.event(duration, reason)
        log.finish(reason, duration, Instant.EPOCH.plusNanos(duration))
        return SessionQuality.read(log.dir.toFile()).also { assertTrue(it.consistent) }
    }

    @Test fun pauseSplitsADarkIntervalAndNewRateDoesNotJoinIt() {
        val report = report("time_limit") {
            event(10, "screen_on")
            event(second, "screen_off")
            pause(3 * second)
            resume(6 * second, Rate.HIGH) { true }
        }
        assertEquals(ScreenOffHistory(2, 6 * second, false), ScreenOffHistory.read(report))
    }

    @Test fun screenEventsCanSharePauseAndResumeTimestamps() {
        val report = report {
            event(10, "screen_on")
            pause(second)
            event(second, "screen_off")
            event(4 * second, "screen_on")
            resume(4 * second, Rate.STANDARD) { true }
            event(7 * second, "screen_off")
            pause(8 * second)
        }
        assertEquals(ScreenOffHistory(1, second, false), ScreenOffHistory.read(report))
    }

    @Test fun unknownPeriodsNeverExtendKnownOnes() {
        val report = report {
            event(second, "screen_off")
            event(3 * second, "screen_unknown")
            event(8 * second, "screen_off")
            event(9 * second, "screen_on")
        }
        assertEquals(ScreenOffHistory(2, 2 * second, true), ScreenOffHistory.read(report))
        assertNull(ScreenOffHistory.read(report { event(10, "screen_unknown") }))
        assertNull(ScreenOffHistory.read(report { event(12 * second, "screen_on") }))
        assertNull(ScreenOffHistory.read(report {}))
        assertEquals(ScreenOffHistory(0, 0, false),
            ScreenOffHistory.read(report(background = false) { event(10, "screen_on") }))
    }

    @Test fun observationIsIndependentOfTheBackgroundSettingAndDoesNotSumTiedWindows() {
        val report = report(background = false) {
            event(second, "screen_off")
            event(4 * second, "screen_on")
            event(9 * second, "screen_off")
            event(12 * second, "screen_on")
        }
        assertEquals(false, report.settings.screenOff)
        assertEquals(ScreenOffHistory(2, 3 * second, false), ScreenOffHistory.read(report))
    }

    @Test fun elapsedSecondsNeverRoundUpToThirtyMinutes() {
        for (span in listOf(1L, 1800 * second - 1, 1800 * second)) {
            val report = report(duration = span + 15) { event(15, "screen_off") }
            val history = requireNotNull(ScreenOffHistory.read(report))
            assertEquals(span, history.longestNs)
            assertEquals(span / second, history.wholeSeconds)
        }
    }

    @Test fun missingOrDamagedEvidenceDoesNotChangeTheOriginalQualityReport() {
        val report = report {
            event(10, "screen_on")
            event(second, "screen_off")
        }
        val events = File(report.session.dir, "events.csv")
        val original = events.readText()
        for (body in listOf(original.dropLast(1), original.replace("stopped", "time_limit"),
            original.replace("screen_on", "screen_off"), original.replace("start", "extra"),
            original.replace("10,screen_on", "12000000001,screen_on"),
            original.replace("1000000000,screen_off", "9,screen_off"),
            original.replace("screen_off", "pause"), original + "12000000000,screen_on\n",
            "x".repeat(1024 * 1024 + 1))) {
            events.writeText(body)
            assertNull(ScreenOffHistory.read(report))
            assertEquals(body, events.readText())
            assertTrue(SessionQuality.read(events.parentFile!!).consistent)
        }
        assertTrue(events.delete())
        assertNull(ScreenOffHistory.read(report))
        val other = folder.newFile().apply { writeText(original) }
        Files.createSymbolicLink(events.toPath(), other.toPath())
        assertNull(ScreenOffHistory.read(report))
    }

    @Test fun partialOrUnconfirmedSessionsDoNotReportDuration() {
        val partial = report("interrupted") { event(2, "screen_off") }
        assertNull(ScreenOffHistory.read(partial))
        val clean = report { event(2, "screen_off") }
        assertNull(ScreenOffHistory.read(clean.copy(consistent = false)))
        assertNull(ScreenOffHistory.read(clean.copy(pauses = 1, pausedNs = 1)))
    }

    @Test fun conflictingResumeEventsCannotConfirmDuration() {
        val report = report {
            event(10, "screen_off")
            pause(second)
            resume(2 * second, Rate.HIGH) { true }
        }
        val file = File(report.session.dir, "events.csv")
        val saved = file.readText()
        for (change in listOf("", "2000000000,rate_1000hz\n", "2000000000,rate_25hz\n",
            "2000000000,rate_100hz\n2000000000,rate_100hz\n",
            "2000000000,resume_failed_gravity\n2000000000,rate_100hz\n")) {
            file.writeText(saved.replace("2000000000,rate_100hz\n", change))
            assertNull(ScreenOffHistory.read(report))
        }
    }
}
