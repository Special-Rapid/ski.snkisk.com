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
import java.util.concurrent.CountDownLatch
import java.util.concurrent.FutureTask
import java.util.zip.ZipInputStream

class IntervalStoreTest {
    @get:Rule val folder = TemporaryFolder()
    private val duration = 21_234_567_891L
    private val first = Interval(0, 12_000_000_000L, IntervalKind.WALKING, Confidence.MEDIUM)
    private val second = Interval(10_000_000_000L, duration, IntervalKind.HANDLING, Confidence.UNKNOWN)

    private fun session(reason: String = "stopped", timestamp: Instant = Instant.EPOCH,
                        hasSamples: Boolean = true): SavedSession {
        val log = Session(folder.root.toPath(), 0, timestamp, true, CaptureProfile())
        log.configure(mapOf("gravity" to "active"))
        if (hasSamples) log.sample("gravity", 0, 0, timestamp, 3, floatArrayOf(1f))
        log.finish(reason, duration, timestamp.plusNanos(duration))
        return SavedSession.read(log.dir.toFile())
    }

    @Test fun decimalSecondsAreExactAtTheEdges() {
        assertEquals(1L, Interval.parseNs("0.000000001"))
        assertEquals(duration, Interval.parseNs("21,234567891"))
        assertEquals("120", Interval.seconds(120_000_000_000L))
        assertEquals(duration, Interval.parseNs(Interval.seconds(duration)))
        for (value in listOf("", "-2", "1e9", "1.0000000001", "3,4.5", "9999999999"))
            assertNull(Interval.parseNs(value))
        for ((from, to) in listOf(-1L to 2L, 1L to 1L, 2L to 1L, 0L to duration + 1L)) {
            assertThrows(IllegalArgumentException::class.java) {
                IntervalLog(duration).change(null, first.copy(startNs = from, endNs = to))
            }
        }
    }

    @Test fun onlyCompletedSessionsWithSamplesCanBeEdited() {
        assertTrue(session("time_limit").editable)
        for (reason in listOf("interrupted", "unclean", "error", "overloaded"))
            assertFalse(session(reason).editable)
        assertFalse(session(hasSamples = false).editable)
        val saved = session()
        File(saved.dir, "end.json").delete()
        assertFalse(SavedSession.read(saved.dir).editable)
        val old = session()
        File(old.dir, "metadata.json").writeText("{}")
        assertFalse(SavedSession.read(old.dir).editable)
        assertEquals(8, SessionHistory.list(folder.root).size)
    }

    @Test fun draftsKeepLegacyPositionsAndNewNamesAcrossKindChanges() {
        val original = listOf("STOPPED", "WALKING", "PREPARATION", "SKIING", "LONG_TURNS",
            "SHORT_TURNS", "LIFT", "TRANSIT", "HANDLING", "UNKNOWN")
        original.forEachIndexed { index, name -> assertEquals(name, IntervalKind.fromDraft(null, index)?.name) }
        IntervalKind.entries.forEach { assertEquals(it, IntervalKind.fromDraft(it.name, 5)) }
        assertNull(IntervalKind.fromDraft(null, -1))
        assertNull(IntervalKind.fromDraft(null, 10))
        assertNull(IntervalKind.fromDraft("unsupported", 0))
    }

    @Test fun mediumTurnsRoundTripAlongsideExistingKindsWithoutReplacingShortTurns() {
        val saved = session()
        fun revise(id: Int?, value: Interval?) =
            IntervalStore.save(saved, IntervalStore.read(saved), id, value)
        IntervalKind.entries.forEach { revise(null, first.copy(kind = it)) }
        val log = IntervalStore.read(saved)
        assertEquals(IntervalKind.entries, log.current.values.map { it.value!!.kind })
        val medium = IntervalKind.MEDIUM_TURNS
        val file = JSONObject(File(saved.dir, "annotations.json").readText())
        assertEquals("medium_turns", file.getJSONArray("current").getJSONObject(medium.ordinal).getString("kind"))
        val shortId = IntervalKind.SHORT_TURNS.ordinal + 1
        revise(shortId, first.copy(kind = medium))
        revise(medium.ordinal + 1, null)
        val latest = IntervalStore.read(saved)
        assertEquals(medium, latest.current.getValue(shortId).value!!.kind)
        assertFalse(latest.current.containsKey(medium.ordinal + 1))
        assertEquals(IntervalKind.SHORT_TURNS, latest.history[shortId - 1].value!!.kind)
    }

    @Test fun editsKeepSourceAndOrderingAndExportOnlyTheCommittedDocument() {
        val later = session(timestamp = Instant.EPOCH.plusSeconds(60))
        val saved = session()
        val files = saved.dir.listFiles()!!.associate { it.name to it.readText() }
        fun revise(id: Int?, change: Interval?) =
            IntervalStore.save(saved, IntervalStore.read(saved), id, change)
        revise(null, first)
        assertEquals(2, revise(null, second).current.size) // Overlapping activities are possible.
        val update = first.copy(kind = IntervalKind.STOPPED)
        revise(1, update)
        val log = revise(2, null)
        assertEquals(listOf(later, saved), SessionHistory.list(folder.root))
        assertEquals(log.history, IntervalStore.read(saved).history)
        assertEquals(listOf("create", "create", "update", "delete"), log.history.map { it.action })
        assertEquals(update, log.current.getValue(1).value)
        assertFalse(log.current.containsKey(2))
        assertThrows(IllegalArgumentException::class.java) { revise(2, first) }

        File(saved.dir, "annotations.tmp").writeText("interrupted replacement")
        val output = ByteArrayOutputStream()
        Session.export(saved.dir.toPath(), output)
        val contents = mutableMapOf<String, String>()
        ZipInputStream(output.toByteArray().inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                contents[entry.name] = zip.readBytes().decodeToString()
            }
        }
        assertEquals(files, contents - "annotations.json")
        val exported = JSONObject(contents.getValue("annotations.json"))
        assertEquals("manual_after_session", exported.getString("method"))
        assertEquals(4, exported.getJSONArray("history").length())
        assertEquals(1, exported.getJSONArray("current").length())
        assertEquals("stopped", exported.getJSONArray("current").getJSONObject(0).getString("kind"))
    }

    @Test fun simultaneousSavesFromOneRevisionCannotDuplicateAnEdit() {
        val saved = session()
        val original = IntervalStore.read(saved)
        val latch = CountDownLatch(1)
        val writers = List(2) {
            FutureTask {
                latch.await()
                runCatching { IntervalStore.save(saved, original, null, first) }.isSuccess
            }.also { Thread(it).start() }
        }
        latch.countDown()
        assertEquals(1, writers.count { it.get() })
        assertEquals(1, IntervalStore.read(saved).revision)
        assertThrows(IllegalStateException::class.java) {
            IntervalStore.save(saved, original, null, first)
        }
    }

    @Test fun failedReplacementLeavesThePreviousRevisionReadable() {
        val saved = session()
        val current = IntervalStore.save(saved, IntervalStore.read(saved), null, first)
        val temp = File(saved.dir, "annotations.tmp")
        assertTrue(temp.mkdir())
        assertThrows(IOException::class.java) { IntervalStore.save(saved, current, 1, second) }
        assertEquals(current.history, IntervalStore.read(saved).history)
        assertTrue(temp.delete())
        assertEquals(second, IntervalStore.save(saved, current, 1, second).current[1]?.value)
    }

    @Test fun rejectChangedSessionAndUntrustedHistoryInsteadOfReplacingIt() {
        val saved = session()
        val current = IntervalStore.save(saved, IntervalStore.read(saved), null, first)
        val file = File(saved.dir, "annotations.json")
        val original = file.readText()
        for (bad in listOf("broken", original.replace("walking", "other"),
            original.replaceFirst("walking", "handling"),
            original.replace(saved.sessionId!!, "different"))) {
            file.writeText(bad)
            assertThrows(Exception::class.java) { IntervalStore.save(saved, current, 1, second) }
            assertEquals(bad, file.readText())
        }
        file.writeText(original)
        File(saved.dir, "end.json").delete()
        assertThrows(IllegalStateException::class.java) { IntervalStore.save(saved, current, 1, second) }
        assertEquals(original, file.readText())
    }
}
