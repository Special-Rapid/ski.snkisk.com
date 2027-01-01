package com.snkisk.ski

import java.io.File

internal enum class RotationEntry { HIDDEN, OUTSIDE_SESSION, AVAILABLE }

internal fun SessionQuality.rotationEntry(): RotationEntry {
    if (!consistent || !session.editable) return RotationEntry.HIDDEN
    val rotation = streams.firstOrNull { it.sensor == MotionSensors.RELATIVE }
    if (rotation?.registration != "active" || (rotation.count ?: 0L) == 0L) return RotationEntry.HIDDEN
    // An early receipt alone does not put either timestamp outside the recording.
    return if (rotation.outsideSession == true) RotationEntry.OUTSIDE_SESSION else RotationEntry.AVAILABLE
}

/** Read the selected recording once, under the same exclusion as a waveform page. */
internal object RotationReader {
    private const val MAX_RUNTIME_NS = 120_000_000_000L
    private val sensor = MotionSensors.RELATIVE

    fun read(directory: File, clock: () -> Long = System::nanoTime,
             progress: (Long, Long) -> Unit = { _, _ -> }): RotationReport {
        val start = clock()
        fun checkActive() {
            checkReaderRunning()
            if (clock() - start > MAX_RUNTIME_NS) throw RotationLimit()
        }
        checkActive()
        return SessionRemoval.readWave {
            checkActive()
            val result = MotionOnlyPlan.withRelativeRotation(directory) { plan ->
                checkActive()
                val count = plan.counts.getValue(sensor)
                val name = sensor.stream + ".csv"
                val reader = Rows(plan)
                readRecordingLines(File(directory, name), 0, plan.length(name)) { offset, line ->
                    if (offset == 0L) {
                        require(line == RECORDING_HEADER)
                    } else {
                        if (reader.count % 256L == 0L) checkActive()
                        require(reader.count < count)
                        reader.read(line)
                        if (reader.count % 4096L == 0L || reader.count == count) {
                            progress(reader.count, count)
                            checkActive()
                        }
                    }
                }
                require(reader.count == count)
                reader.series.finish()
            }
            checkActive()
            result
        }
    }

    private class Rows(private val plan: MotionOnlyPlan) {
        private val duration = plan.session.durationNs
        private val pauses = plan.periods.mapIndexedNotNull { index, active ->
            if (active.until > duration) return@mapIndexedNotNull null
            val next = plan.periods.getOrNull(index + 1)
            TimeSpan(active.until, next?.start ?: duration, next != null)
        }
        val series = RotationSeries(duration, pauses)
        private var period = 0
        var count = 0L
            private set

        fun read(line: String) {
            val fields = line.split(',', limit = 11)
            require(fields.size == 10 && fields[0] == plan.session.sessionId && fields[1] == sensor.stream)
            val sequence = fields[2].toLong()
            val native = fields[3].toLong()
            val measured = fields[4].toLong()
            val received = fields[5].toLong()
            require(native >= plan.start && native - plan.start == measured)
            require(measured in 0..duration && received in 0..duration)
            while (period < plan.periods.size && measured >= plan.periods[period].until) period++
            val active = requireNotNull(plan.periods.getOrNull(period))
            require(measured >= active.start && sensor.stream !in active.failed)
            require(fields[7].toInt() in -1..3)
            val expected = if (measured - received > 1_000_000_000L) "clock_mismatch" else "ok"
            require(fields[8] == "gap" || fields[8] == expected)
            val parts = fields[9].split(' ', limit = 6)
            require(parts.size in 3..5)
            val values = DoubleArray(parts.size) { i ->
                val part = parts[i]
                require(part.length in 1..32 && part.all { it in '0'..'9' || it in "-+.Ee" })
                part.toDouble()
            }
            series.add(sequence, measured, received, values)
            count++
        }
    }
}
