package com.snkisk.ski

import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/** No placement, permission, screen-off or GPS state crosses this boundary. */
internal sealed interface PresetState {
    data object Empty : PresetState
    data object Damaged : PresetState
}

internal data class CapturePreset(val rate: Rate, val selection: MotionSelection) : PresetState {
    constructor(profile: CaptureProfile) : this(profile.rate, profile.selection)

    fun encode() = "1|${rate.hz}|" + selection.sensors.joinToString(",") { it.stream } + "\n"

    companion object {
        fun decode(text: String): CapturePreset? {
            // The terminator prevents a truncated list from becoming a shorter valid preset.
            if (!text.endsWith('\n')) return null
            val fields = text.dropLast(1).split('|')
            if (fields.size != 3 || fields[0] != "1") return null
            val rate = Rate.entries.singleOrNull { it.hz.toString() == fields[1] } ?: return null
            val selection = MotionSelection.decode(fields[2].split(',')) ?: return null
            return CapturePreset(rate, selection)
        }
    }
}

/** The profile editor serializes reads and changes on its own I/O queue. */
internal class PresetStore(private val root: File) {
    private val target = File(root, "capture-preset")

    fun read(): PresetState {
        check(root.isDirectory)
        if (Files.notExists(target.toPath())) return PresetState.Empty
        check(target.isFile)
        if (target.length() !in 1..1024L) return PresetState.Damaged
        return CapturePreset.decode(target.readText()) ?: PresetState.Damaged
    }

    fun change(expected: PresetState, next: CapturePreset?) {
        check(read() == expected)
        if (next == null) {
            Files.delete(target.toPath())
            return
        }
        val temp = File(root, "capture-preset.tmp")
        try {
            FileOutputStream(temp).use {
                it.write(next.encode().toByteArray())
                it.fd.sync()
            }
            Files.move(temp.toPath(), target.toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            if (temp.isFile) temp.delete()
        }
    }
}
