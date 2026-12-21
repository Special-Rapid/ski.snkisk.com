package com.snkisk.ski

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException

class CapturePresetTest {
    @get:Rule val folder = TemporaryFolder()

    private val first = CapturePreset(Rate.HIGH, MotionSelection.from(listOf(MotionSensors.GYROSCOPE)))
    private val second = CapturePreset(Rate.ECONOMY, MotionSelection.from(listOf(MotionSensors.MAGNETIC)))

    @Test fun onlyStableNamesAndRateAreSavedRegardlessOfPlacement() {
        val session = CaptureProfile(first.rate, Position.THIGH, TopEdge.LEFT, Attachment.LOOSE, first.selection)
        assertEquals("1|100|gyroscope\n", CapturePreset(session).encode())
        assertEquals(first, CapturePreset(session))
        val saved = PresetStore(folder.root)
        assertEquals(PresetState.Empty, saved.read())
        saved.change(PresetState.Empty, first)
        assertEquals(first, PresetStore(folder.root).read())
        assertEquals("1|100|gyroscope\n", folder.root.listFiles()!!.single().readText())
        assertEquals(Rate.STANDARD, CaptureProfile().rate)
        assertEquals(MotionSensors.defaults, CaptureProfile().selection.sensors)
    }

    @Test fun allSelectionsRoundTripAtAllRates() {
        for (rate in Rate.entries) {
            for (bits in 1 until (1 shl MotionSensors.entries.size)) {
                val preset = CapturePreset(rate, MotionSelection(bits))
                assertEquals(preset, CapturePreset.decode(preset.encode()))
            }
        }
    }

    @Test fun neverGuessASelectionOrFrequencyFromCorruptOrTruncatedInput() {
        val text = CapturePreset(CaptureProfile()).encode()
        for (length in 0 until text.length) assertNull(CapturePreset.decode(text.take(length)))
        for (invalid in listOf("0|25|gravity", "1|050|gravity", "1|200|pressure", "1|25|",
            "1|50|gravity,gravity", "1|25|unknown", "1|25|gyroscope,location", "1|50|pressure|waist",
            "1|25|gyroscope,", text, "1|100|2", "1|25|gravity\n1|50|pressure")) {
            assertNull(CapturePreset.decode(invalid + "\n"))
        }
    }

    @Test fun aDamagedPresetCanBeReplacedOrDeletedWithoutApplyingIt() {
        val saved = PresetStore(folder.root)
        saved.change(PresetState.Empty, first)
        val target = folder.root.listFiles()!!.single()
        target.writeText("1|100|unknown\n")
        assertEquals(PresetState.Damaged, saved.read())
        saved.change(PresetState.Damaged, second)
        assertEquals(second, saved.read())
        target.writeText("x".repeat(1025))
        assertEquals(PresetState.Damaged, saved.read())
        saved.change(PresetState.Damaged, null)
        assertEquals(PresetState.Empty, PresetStore(folder.root).read())
        assertTrue(folder.root.listFiles()!!.isEmpty())
    }

    @Test fun staleRemovalAndOverwritesLeaveTheNewerPresetAlone() {
        val saved = PresetStore(folder.root)
        saved.change(PresetState.Empty, first)
        saved.change(first, second)
        assertThrows(IllegalStateException::class.java) { saved.change(first, null) }
        assertThrows(IllegalStateException::class.java) { saved.change(PresetState.Empty, first) }
        assertEquals(second, saved.read())
        saved.change(second, null)
        assertEquals(PresetState.Empty, saved.read())
    }

    @Test fun anUnavailableSensorIsNotReplacedWithAnother() {
        val saved = PresetStore(folder.root)
        saved.change(PresetState.Empty, first)
        val selection = (saved.read() as CapturePreset).selection
        assertFalse(selection.anyAvailable { it != MotionSensors.GYROSCOPE })
        assertTrue(selection.anyAvailable { it == MotionSensors.GYROSCOPE })
    }

    @Test fun failedWriteKeepsTheOldSelectionAndReadErrorsAreNotEmpty() {
        val store = PresetStore(folder.root)
        store.change(PresetState.Empty, first)
        val blocked = File(folder.root, "capture-preset.tmp")
        assertTrue(blocked.mkdir())
        assertThrows(IOException::class.java) { store.change(first, second) }
        assertEquals(first, store.read())
        assertTrue(blocked.isDirectory)
        assertThrows(IllegalStateException::class.java) { PresetStore(folder.newFile()).read() }
    }
}
