package com.snkisk.ski

import java.io.IOException
import java.util.UUID
import java.util.concurrent.CyclicBarrier
import java.util.concurrent.Executor
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class PracticeHistoryTest {
    @get:Rule val temp = TemporaryFolder()
    private fun store() = PracticeHistory(temp.root)
    private val file get() = temp.root.resolve("rhythm/history.bin")

    private fun attempt(id: UUID = UUID.randomUUID()): PracticeAttempt {
        val plan = BeatPlan(90, 1)
        val round = RhythmRound(plan, 55_000)
        for (elapsed in listOf(2700, 3367, 4134, 4800, 6666, 7466)) round.tap(55_000L + elapsed)
        return PracticeAttempt(id, plan, round.result())
    }

    @Test fun persistenceIsExplicitAndRestoresTheOriginalJudgements() {
        val one = attempt()
        assertEquals(PracticeShelf(), store().read())
        assertFalse(file.exists())
        val added = store().save(0, one)
        val reloaded = store().read()
        assertEquals(added, reloaded)
        assertEquals(one, reloaded.items.single())
        assertEquals(Grade.PERFECT, reloaded.items.single().result.hits[0].grade)
        assertEquals(Grade.GREAT, reloaded.items.single().result.hits[1].grade)
        assertEquals(listOf("rhythm"), temp.root.list()!!.toList())
        assertEquals(listOf("history.bin"), file.parentFile!!.list()!!.toList())
    }

    @Test fun duplicateDeliveryAfterACommitReturnsTheStoredResultWithoutAppending() {
        val a = attempt()
        val saved = store().save(0, a)
        val bytes = file.readBytes()
        assertEquals(saved, store().save(0, a))
        assertArrayEquals(bytes, file.readBytes())
        val b = a.copy(result = a.result.copy(unmatched = 44))
        assertThrows(HistoryChanged::class.java) { store().save(saved.revision, b) }
        assertThrows(HistoryChanged::class.java) { store().remove(saved.revision, b) }
        assertArrayEquals(bytes, file.readBytes())
    }

    @Test fun displayRoundingAtNinetyBpmDoesNotChangeGradesOnReload() {
        val plan = BeatPlan(90, 1)
        val units = listOf(3000, 3030, -3000, -3030, 6000, -6030, 12000, null)
        val result = PracticeResult(units.map { BeatHit.evaluate(plan, it) }, 2)
        store().save(0, PracticeAttempt(UUID.randomUUID(), plan, result))
        val copy = store().read().items.single().result
        assertEquals(result, copy)
        assertEquals(listOf(33, 34, -33, -34, 67, -67, 133, null), copy.hits.map { it.errorMs })
        assertEquals(listOf(Grade.PERFECT, Grade.GREAT, Grade.PERFECT, Grade.GREAT,
            Grade.GREAT, Grade.GOOD, Grade.GOOD, Grade.MISS), copy.hits.map { it.grade })
        assertEquals(7, copy.maxCombo)
    }

    private class Tasks : Executor {
        private val queue = ArrayDeque<Runnable>()
        override fun execute(command: Runnable) { queue.addLast(command) }
        fun runOne() {
            assertEquals(1, queue.size)
            queue.removeFirst().run()
        }
        fun checkEmpty() = assertTrue(queue.isEmpty())
    }

    @Test fun rotatingAfterSubmissionDeliversOneSaveAndDeletionToTheCurrentScreen() {
        val io = Tasks()
        val ui = Tasks()
        val entry = attempt()
        fun submitOnce(update: PracticeUpdate) {
            val events = mutableListOf<PracticeUpdate.State>()
            update.observer = { events.add(it) }
            update.submit(temp.root)
            update.submit(temp.root)
            update.observer = null
            io.runOne()
            ui.runOne()
            assertEquals(listOf(PracticeUpdate.State.NEW, PracticeUpdate.State.RUNNING), events)
            update.observer = { events.add(it) }
            assertEquals(PracticeUpdate.State.DONE, events.last())
            update.submit(temp.root)
            io.checkEmpty()
            ui.checkEmpty()
        }
        submitOnce(PracticeUpdate(entry, io = io, ui = ui))
        assertEquals(PracticeShelf(1, listOf(entry)), store().read())
        submitOnce(PracticeUpdate(entry, 1, io, ui))
        assertEquals(PracticeShelf(2), store().read())
    }

    @Test fun failedCommitCannotRestoreAnEntryOrOverwriteInterveningChanges() {
        val io = Tasks()
        val ui = Tasks()
        val update = PracticeUpdate(attempt(), io = io, ui = ui)
        val events = mutableListOf<PracticeUpdate.State>()
        update.observer = { events.add(it) }
        val original = store().save(0, attempt())
        val blocker = file.parentFile!!.resolve("history.tmp")
        assertTrue(blocker.mkdir())
        update.submit(temp.root)
        io.runOne()
        ui.runOne()
        assertEquals(PracticeUpdate.State.ERROR, events.last())
        assertTrue(blocker.delete())
        val remaining = store().remove(original.revision, original.items.single())
        update.submit(temp.root)
        io.runOne()
        ui.runOne()
        assertEquals(PracticeUpdate.State.CHANGED, events.last())
        update.submit(temp.root)
        io.checkEmpty()
        assertEquals(remaining, store().read())
    }

    @Test fun unavailablePrivateStorageLeavesTheAttemptReadyForRetry() {
        val direct = Executor { it.run() }
        val entry = attempt()
        val update = PracticeUpdate(entry, io = direct, ui = direct)
        val events = mutableListOf<PracticeUpdate.State>()
        update.observer = { events.add(it) }
        update.submit(null)
        assertEquals(PracticeUpdate.State.ERROR, events.last())
        assertFalse(file.exists())
        update.submit(temp.root)
        assertEquals(PracticeUpdate.State.DONE, events.last())
        assertEquals(entry, store().read().items.single())
    }

    @Test fun deletingOneLeavesOthersInOrderAndAnOldSaveCannotUndoIt() {
        val a = attempt()
        val b = attempt()
        val c = attempt()
        val first = store().save(0, a)
        val second = store().save(first.revision, b)
        val third = store().save(second.revision, c)
        assertEquals(listOf(c, b, a), third.items)
        assertThrows(HistoryChanged::class.java) { store().remove(second.revision, b) }
        val next = store().remove(third.revision, b)
        assertEquals(listOf(c, a), next.items)
        assertThrows(HistoryChanged::class.java) { store().save(first.revision, b) }
        assertThrows(HistoryChanged::class.java) { store().remove(third.revision, c) }
        assertEquals(next, store().read())
    }

    @Test fun theLastDeletionRetainsARevisionEvenWhenNoItemsRemain() {
        val a = attempt()
        val inserted = store().save(0, a)
        val cleared = store().remove(inserted.revision, a)
        assertEquals(emptyList<PracticeAttempt>(), cleared.items)
        assertEquals(2L, store().read().revision)
        assertThrows(HistoryChanged::class.java) { store().save(0, a) }
        assertEquals(cleared, store().read())
    }

    @Test fun failedStagingLeavesThePriorFileAndAllowsRetry() {
        val saved = store().save(0, attempt())
        val more = attempt()
        val bytes = file.readBytes()
        val blocker = file.parentFile!!.resolve("history.tmp")
        assertTrue(blocker.mkdir())
        assertThrows(IOException::class.java) { store().save(saved.revision, more) }
        assertThrows(IOException::class.java) { store().remove(saved.revision, saved.items.first()) }
        assertArrayEquals(bytes, file.readBytes())
        assertTrue(blocker.delete())
        blocker.writeText("incomplete write")
        assertEquals(saved, store().read())
        assertEquals(listOf(more, saved.items.first()), store().save(saved.revision, more).items)
        assertFalse(blocker.exists())
    }

    @Test fun corruptOrUnsupportedHistoryIsNeverTreatedAsEmpty() {
        val original = store().save(0, attempt())
        val bytes = file.readBytes()
        for (bad in listOf(byteArrayOf(), bytes.copyOf(8), bytes.copyOf(bytes.size - 1),
                           bytes + 0.toByte(), ByteArray(8193),
                           bytes.clone().apply { this[15] = (this[15].toInt() xor 1).toByte() })) {
            file.writeBytes(bad)
            assertTrue(runCatching { store().read() }.isFailure)
            assertTrue(runCatching { store().save(0, attempt()) }.isFailure)
            assertTrue(runCatching { store().remove(original.revision, original.items.single()) }.isFailure)
            assertArrayEquals(bad, file.readBytes())
        }
    }

    @Test fun capacityNeverEvictsExistingAttempts() {
        var state = store().read()
        repeat(PracticeHistory.LIMIT) { state = store().save(state.revision, attempt()) }
        val extra = attempt()
        assertThrows(HistoryFull::class.java) { store().save(state.revision, extra) }
        assertEquals(state, store().read())
        val direct = Executor { it.run() }
        val update = PracticeUpdate(extra, io = direct, ui = direct)
        val events = mutableListOf<PracticeUpdate.State>()
        update.observer = { events.add(it) }
        update.submit(temp.root)
        assertEquals(PracticeUpdate.State.FULL, events.last())
        assertEquals(state, store().read())
        val smaller = store().remove(state.revision, state.items.first())
        update.submit(temp.root)
        assertEquals(PracticeUpdate.State.DONE, events.last())
        assertEquals(listOf(extra) + smaller.items, store().read().items)
    }

    @Test fun concurrentSavesUsingOneSnapshotDoNotOverwriteEachOther() {
        val pool = Executors.newFixedThreadPool(2)
        try {
            val start = CyclicBarrier(2)
            val writers = List(2) {
                pool.submit<Boolean> {
                    val entry = attempt()
                    start.await(10, TimeUnit.SECONDS)
                    try {
                        store().save(0, entry)
                        true
                    } catch (_: HistoryChanged) {
                        false
                    }
                }
            }
            assertEquals(1, writers.count { it.get(10, TimeUnit.SECONDS) })
            assertEquals(1, store().read().items.size)
        } finally {
            pool.shutdownNow()
        }
    }
}
