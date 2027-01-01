package com.snkisk.ski

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.util.concurrent.RejectedExecutionException
import org.junit.Assert.*
import org.junit.Test

class StandardExportTest {
    private val io = ArrayDeque<Runnable>()
    private val main = ArrayDeque<Runnable>()
    private val control = RecordingControl(io::addLast)
    private val exports = control.standardExport
    private val results = mutableListOf<Boolean>()

    private fun save(request: StandardExport.Request, action: StandardExport.Write) {
        exports.write(request, main::addLast, action) { results.add(it) }
    }

    @Test fun oneChoiceSurvivesRecreationAndASecondScreenCannotReplaceIt() {
        val picker = exports.choose("first", true)!!
        assertNull(exports.choose("other", false))
        assertNull(exports.restore(picker.code, "other", true))
        assertNull(exports.restore(picker.code, "first", false))
        assertSame(picker, exports.restore(picker.code, "first", true))
        exports.cancel(picker)
        assertNull(exports.restore(picker.code, "first", true))
        val retry = exports.choose("first", false)!!
        assertNotEquals(picker.code, retry.code)
        assertFalse(retry.includeTravel)
        exports.cancel(picker)
        save(picker) { fail("Stale result") }
        assertSame(retry, exports.current)
        assertFalse(exports.writing)
        assertTrue(io.isEmpty())
    }

    @Test fun recreatePickerAfterProcessExitDoesNotScheduleOrRestoreAWrite() {
        val fresh = RecordingControl(io::addLast).standardExport
        assertNull(fresh.restore(0, "first", true))
        assertNull(fresh.restore(65536, "first", true))
        val request = fresh.restore(42, "first", true)!!
        assertTrue(request.includeTravel)
        assertTrue(io.isEmpty())
        assertFalse(fresh.writing)
        fresh.cancel(request)
        assertNull(fresh.restore(42, "first", true))
        assertNotEquals(request.code, fresh.choose("second", false)!!.code)
    }

    @Test fun writerOwnsTheSlotUntilCloseAndMainThreadCompletion() {
        val events = mutableListOf<String>()
        val screen = Runnable { events.add("first:" + (exports.current?.source ?: "-")) }
        exports.observe(screen)
        val choice = exports.choose("one", false)!!
        var closed = false
        save(choice) {
            assertTrue(results.isEmpty())
            assertTrue(exports.writing)
            closed = true
        }
        exports.remove(screen)
        val next = Runnable { events.add("next:" + exports.writing) }
        exports.observe(next)
        assertNull(exports.restore(choice.code, choice.source, false))
        save(choice) { fail("Duplicate write") }
        exports.cancel(choice)
        assertNull(exports.choose("two", true))
        assertEquals(1, io.size)
        assertFalse(closed)
        io.removeFirst().run()
        assertTrue(closed)
        assertTrue(results.isEmpty())
        assertNull(exports.choose("one", false))
        main.removeFirst().run()
        assertEquals(listOf(true), results)
        assertEquals(listOf("first:-", "first:one", "first:one", "next:true", "next:false"), events)
        assertFalse(exports.writing)
        assertNull(exports.current)
        assertNotNull(exports.choose("two", true))
    }

    @Test fun providerOrCloseFailureReleasesTheSelectionForAnExplicitRetry() {
        for (error in listOf(SecurityException(), IOException(), IllegalStateException())) {
            val choice = exports.choose("one", true)!!
            save(choice) {
                object : ByteArrayOutputStream() {
                    override fun close() { throw error }
                }.use { it.write(1) }
            }
            io.removeFirst().run()
            assertTrue(exports.writing)
            main.removeFirst().run()
            assertFalse(results.last())
            assertNull(exports.current)
            assertFalse(exports.writing)
        }
        val retry = exports.choose("one", false)!!
        save(retry) { assertFalse(retry.includeTravel) }
        io.removeFirst().run()
        main.removeFirst().run()
        assertEquals(listOf(false, false, false, true), results)
    }

    @Test fun exportAndPracticeExcludeOneAnotherDuringPickingAndWriting() {
        for (gps in listOf(false, true)) {
            val request = exports.choose("first", gps)!!
            assertNull(control.beginPractice())
            exports.cancel(request)
            val token = control.beginPractice()!!
            assertNull(exports.choose("second", gps))
            control.endPractice(token)

            for (success in listOf(true, false)) {
                val retry = exports.choose("second", gps)!!
                save(retry) { if (!success) throw IOException() }
                exports.cancel(retry)
                assertNull(control.beginPractice())
                io.removeFirst().run()
                assertNull(control.beginPractice())
                main.removeFirst().run()
                assertEquals(success, results.last())
                control.endPractice(control.beginPractice()!!)
            }
        }
    }

    @Test fun restoringAChoiceRespectsPracticeButDoesNotBlockRecording() {
        val token = control.beginPractice()!!
        assertNull(exports.restore(42, "first", true))
        control.endPractice(token)
        val restored = exports.restore(42, "first", true)!!
        assertNull(control.beginPractice())
        assertNotNull(control.begin(false))
        exports.cancel(restored)
        assertNull(control.beginPractice())
    }

    @Test fun rejectedQueueCannotLeaveHistoryDisabled() {
        val offline = RecordingControl { throw RejectedExecutionException() }
        val unavailable = offline.standardExport
        val choice = unavailable.choose("one", false)!!
        unavailable.write(choice, main::addLast, { fail("Queue rejected the operation") }) { results.add(it) }
        assertEquals(listOf(false), results)
        assertTrue(main.isEmpty())
        assertNull(unavailable.current)
        assertFalse(unavailable.writing)
        assertNotNull(offline.beginPractice())
    }
}
