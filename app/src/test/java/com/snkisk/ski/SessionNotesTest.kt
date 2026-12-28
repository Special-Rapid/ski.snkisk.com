package com.snkisk.ski

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.zip.ZipInputStream

class SessionNotesTest {
    @get:Rule val folder = TemporaryFolder()
    private val root by lazy { folder.newFolder("files") }
    private val privateRoot by lazy { folder.newFolder("noBackup") }
    private val notes by lazy { SessionNotes(privateRoot) }

    private fun record(reason: String = "stopped", samples: Boolean = true): SavedSession {
        val log = Session(root.toPath(), 0L, Instant.EPOCH, false)
        log.configure(mapOf("gravity" to "active"))
        if (samples) log.sample("gravity", 0L, 0L, Instant.EPOCH, 3, floatArrayOf(1f))
        log.finish(reason, 2_000_000_000L, Instant.EPOCH.plusSeconds(2))
        return SavedSession.read(log.dir.toFile())
    }

    private fun file(session: SavedSession) = File(privateRoot, "session-notes/${session.sessionId}.json")

    @Test fun saveReloadEditAndEraseKeepSensorDataAndRejectStaleForms() {
        val session = record("time_limit")
        val original = notes.read(session)
        assertTrue(original.empty)
        val first = notes.save(session, original, " 午前 ⛷ ", " 雪質\n\"圧雪\" ")
        assertEquals(SessionNote(1, "午前 ⛷", "雪質\n\"圧雪\""), first)
        assertEquals(first, SessionNotes(privateRoot).read(session))
        assertEquals("午前 ⛷", SessionHistory.entries(root, privateRoot).single().title)
        val edited = notes.save(session, first, "", "変更")
        assertEquals(2, edited.revision)
        assertTrue(SessionHistory.entries(root, privateRoot).single().hasNote)
        assertNull(SessionHistory.entries(root, privateRoot).single().title)
        val erased = notes.save(session, edited, "", "")
        assertEquals(SessionNote(3), notes.read(session))
        assertTrue(erased.empty)
        assertFalse(file(session).readText().contains("変更"))
        for (stale in listOf(original, first, edited)) {
            assertThrows(IllegalStateException::class.java) { notes.save(session, stale, "old", "old") }
        }
        assertEquals(erased, notes.read(session))
        assertEquals(session, SavedSession.read(session.dir))
        assertFalse(SessionHistory.entries(root, privateRoot).single().hasNote)
        assertFalse(SessionHistory.entries(root, privateRoot).single().unreadable)
    }

    @Test fun aFailedWritePreservesTheLastCommittedNote() {
        val session = record()
        val first = notes.save(session, notes.read(session), "keep", "same")
        val temp = File(file(session).path + ".tmp")
        assertTrue(temp.mkdir())
        assertThrows(IOException::class.java) { notes.save(session, first, "new", "") }
        assertEquals(first, notes.read(session))
        assertTrue(temp.delete())
        temp.writeText("unfinished")
        assertEquals(first, notes.read(session))
        assertTrue(notes.save(session, first, "", "").empty)
        assertFalse(temp.exists())
    }

    @Test fun uneditableOrChangedSessionsCannotReceiveNotes() {
        for (session in listOf(record("interrupted"), record("error"), record(samples = false))) {
            assertThrows(IllegalArgumentException::class.java) { notes.save(session, SessionNote(), "x", "") }
            assertFalse(file(session).exists())
        }
        val session = record()
        File(session.dir, "end.json").delete()
        assertThrows(IllegalStateException::class.java) { notes.save(session, SessionNote(), "", "x") }
        assertFalse(file(session).exists())
    }

    @Test fun unreadableNotesAreNotTreatedAsNewOrMixedBetweenSessions() {
        val one = record()
        val two = record()
        val first = notes.save(one, SessionNote(), "", "first")
        notes.save(two, SessionNote(), "second", "")
        file(two).copyTo(file(one), overwrite = true)
        assertThrows(IllegalArgumentException::class.java) { notes.read(one) }
        file(one).writeText("{")
        val history = SessionHistory.entries(root, privateRoot)
        assertTrue(history.single { it.session == one }.unreadable)
        assertEquals("second", history.single { it.session == two }.title)
        assertThrows(Exception::class.java) { notes.save(one, first, "x", "") }
        assertEquals("{", file(one).readText())
        assertEquals(2, SessionHistory.list(root).size)
        assertTrue(archive(one, false).containsKey("end.json"))
    }

    @Test fun lengthAndTextConstraintsAreCheckedBeforeReplacingARecord() {
        val session = record()
        val initial = notes.save(session, SessionNote(), "a".repeat(60), "⛄".repeat(1500))
        for ((title, memo) in listOf("a".repeat(61) to "", "a\nb" to "", "" to "b".repeat(1501),
            "" to "\uD800")) {
            assertThrows(IllegalArgumentException::class.java) { notes.save(session, initial, title, memo) }
        }
        assertEquals(initial, notes.read(session))
    }

    @Test fun oldNotesGainConditionsAndReturnToTheOldFormatAfterClearing() {
        val session = record()
        val original = notes.save(session, SessionNote(), "title", "memo")
        fun json() = JSONObject(file(session).readText())
        assertEquals(1, json().get("schema"))
        assertFalse(json().has("conditions"))
        val selected = SkiConditions(" Hill ", " North ", " 170 ", SlopeGrade.INTERMEDIATE,
            SnowSurface.GROOMED, SkiWeather.CLEAR, Crowding.QUIET)
        val second = notes.save(session, original, "title", "memo", selected)
        assertEquals(2, json().get("schema"))
        assertEquals("GROOMED", json().getJSONObject("conditions").get("snow"))
        assertEquals(selected.trimmed(), second.conditions)
        assertEquals(second, SessionNotes(privateRoot).read(session))
        val third = notes.save(session, second, "title", "new")
        assertEquals(second.conditions, third.conditions)
        assertThrows(IllegalStateException::class.java) {
            notes.save(session, second, "", "", SkiConditions())
        }
        val edited = notes.save(session, third, "title", "new", third.conditions.copy(area = "Other"))
        val entry = SessionHistory.entries(root, privateRoot).single()
        assertTrue(entry.hasConditions && entry.hasNote)
        assertFalse(entry.toString().contains("Other"))
        notes.save(session, edited, "title", "new", SkiConditions(course = "  "))
        assertEquals(SessionNote(5, "title", "new"), notes.read(session))
        assertEquals(1, json().get("schema"))
        assertFalse(json().has("conditions"))
        assertFalse(SessionHistory.entries(root, privateRoot).single().hasConditions)
    }

    @Test fun conditionsAloneCanBeSavedClearedAndRemovedWithTheirRecording() {
        val session = record("time_limit")
        val removal = SessionRemoval(root, privateRoot)
        val initial = notes.save(session, SessionNote(), "", "", SkiConditions(weather = SkiWeather.FOG))
        assertFalse(initial.empty)
        assertEquals(initial, notes.read(session))
        val first = removal.preview(session)
        assertTrue(first.hasConditions && !first.hasNote)
        assertNull(first.title)
        val empty = notes.save(session, initial, "", "", SkiConditions())
        assertTrue(empty.empty)
        assertEquals(SessionNote(2), notes.read(session))
        assertEquals(SessionRemoval.Result.UNCHANGED, removal.remove(first))
        val readded = notes.save(session, empty, "", "", SkiConditions(course = "A"))
        assertThrows(IllegalStateException::class.java) {
            notes.save(session, initial, "", "", SkiConditions())
        }
        assertEquals(readded, notes.read(session))
        assertEquals(SessionRemoval.Result.REMOVED, removal.remove(removal.preview(session)))
        assertFalse(file(session).exists())
    }

    @Test fun escapedLimitsAndInvalidConditionsCannotReplaceCommittedContent() {
        val session = record()
        val field = "\u0001".repeat(60)
        val limits = SkiConditions(field, field, field)
        val saved = notes.save(session, SessionNote(), field, "\u0002".repeat(1500), limits)
        assertEquals(saved, notes.read(session))
        assertTrue(file(session).length() in 10_000L..16_384L)
        for (bad in listOf(limits.copy(area = field + "x"), limits.copy(course = "line\nbreak"),
            limits.copy(skis = "\uD800"))) {
            assertThrows(IllegalArgumentException::class.java) { notes.save(session, saved, "", "", bad) }
            assertEquals(saved, notes.read(session))
        }
    }

    @Test fun damagedOrUnknownConditionsAreNotOpenedAsBlankAndCannotBeOverwritten() {
        val session = record()
        val saved = notes.save(session, SessionNote(), "", "", SkiConditions(area = "kept"))
        val original = file(session).readText()
        val variants = listOf(
            JSONObject(original).put("schema", 1),
            JSONObject(original).put("schema", 9),
            JSONObject(original).apply { remove("conditions") },
            JSONObject(original).put("conditions", SkiConditions().json()),
            JSONObject(original).apply { getJSONObject("conditions").remove("snow") },
            JSONObject(original).apply { getJSONObject("conditions").put("weather", "future") },
            JSONObject(original).apply { getJSONObject("conditions").put("area", 1) },
            JSONObject(original).apply { getJSONObject("conditions").put("extra", true) }
        )
        for (bad in variants) {
            file(session).writeText(bad.toString())
            assertTrue(SessionHistory.entries(root, privateRoot).single().unreadable)
            assertThrows(Exception::class.java) { notes.save(session, saved, "new", "") }
            assertEquals(bad.toString(), file(session).readText())
        }
        file(session).writeText("x".repeat(16385))
        assertThrows(IllegalArgumentException::class.java) { notes.read(session) }
        assertTrue(archive(session, false).containsKey("end.json"))
    }

    private fun archive(session: SavedSession, travel: Boolean): Map<String, String> {
        val out = ByteArrayOutputStream()
        MotionArchive.write(session.dir.toPath(), out, travel)
        val result = mutableMapOf<String, String>()
        ZipInputStream(out.toByteArray().inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                result[entry.name] = zip.readBytes().decodeToString()
            }
        }
        return result
    }

    @Test fun bothZipVariantsRemainIdenticalWithAndWithoutPrivateNotes() {
        val dir = record().dir
        val travel = File(dir, TravelLog.SUBDIRECTORY).apply { mkdir() }
        File(travel, "travel.csv").writeText("sample")
        File(travel, "travel-events.csv").writeText("status")
        val session = SavedSession.read(dir)
        val standard = archive(session, false)
        val extended = archive(session, true)
        assertFalse(standard.containsKey("travel.csv"))
        assertTrue(extended.containsKey("travel.csv"))
        notes.save(session, SessionNote(), "private-title", "private-memo",
            SkiConditions("private-area", "private-course", "private-skis", weather = SkiWeather.FOG))
        assertEquals(standard, archive(session, false))
        assertEquals(extended, archive(session, true))
        assertFalse(session.dir.walk().any { it.name.contains("private-") })
    }
}
