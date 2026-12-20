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
        notes.save(session, SessionNote(), "private-title", "private-memo")
        assertEquals(standard, archive(session, false))
        assertEquals(extended, archive(session, true))
        assertFalse(session.dir.walk().any { it.name.contains("private-") })
    }
}
