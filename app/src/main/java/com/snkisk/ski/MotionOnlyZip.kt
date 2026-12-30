package com.snkisk.ski

import org.json.JSONObject
import java.io.BufferedOutputStream
import java.io.File
import java.io.OutputStream
import java.util.Calendar
import java.util.GregorianCalendar
import java.util.UUID
import java.util.concurrent.CancellationException
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.math.abs
import kotlin.math.sqrt

/** Schema 4 is a new recording with a relative clock. Never copy a source member verbatim. */
internal object MotionOnlyZip {
    private const val HEADER = "session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns," +
        "accuracy,status,values_native\n"

    // Read to the end even after an invalid quaternion. A damaged timeline must still fail.
    fun checkRotations(plan: MotionOnlyPlan, cancelled: () -> Boolean): Boolean {
        var valid = true
        readRows(plan, MotionSensors.RELATIVE, "", cancelled) { _, row ->
            if (row == null) valid = false
        }
        return valid
    }

    private fun readRows(plan: MotionOnlyPlan, sensor: MotionSensors, id: String,
                         cancelled: () -> Boolean, accept: (Long, String?) -> Unit) {
        val rows = Rows(plan, sensor, id)
        val name = sensor.stream + ".csv"
        val expected = plan.counts.getValue(sensor)
        readRecordingLines(File(plan.session.dir, name), 0, plan.length(name)) { offset, line ->
            if (offset == 0L) {
                require(line == RECORDING_HEADER)
            } else {
                if (rows.count % 256L == 0L) {
                    checkReaderRunning()
                    if (cancelled()) throw CancellationException()
                }
                require(rows.count < expected)
                val row = rows.convert(line)
                accept(rows.count, row)
            }
        }
        require(rows.count == expected)
    }

    fun write(confirmed: MotionOnlyPlan, destination: OutputStream,
              progress: (Long) -> Unit = {}, cancelled: () -> Boolean = { false }) {
        fun checkActive() {
            checkReaderRunning()
            if (cancelled()) throw CancellationException()
        }
        checkActive()
        val session = confirmed.session
        val plan = confirmed
        require(plan.counts.isNotEmpty())
        plan.requireCurrent()
        val id = UUID.randomUUID().toString()
        val metadata = JSONObject().put("schema", 4).put("source", "Android SensorEvent")
            .put("clock", "sessionElapsed").put("start_ns", "0").put("session_id", id)
            .put("requested_hz", plan.requestedHz)
        val capabilities = JSONObject()
        val counts = JSONObject()
        for ((sensor, count) in plan.counts) {
            capabilities.put(sensor.stream, "active")
            counts.put(sensor.stream, count)
        }
        val end = JSONObject().put("reason", session.reason).put("elapsed_ns", session.durationNs.toString())
            .put("samples", plan.samples).put("stream_counts", counts).put("pause_count", plan.pauseCount)
            .put("paused_ns", plan.pausedNs.toString()).put("rate_changes", plan.rateChanges)
            .put("final_requested_hz", plan.finalHz)

        // ZIP stores a local DOS date. Pick a representable year so no extended timestamp is needed.
        val stamp = GregorianCalendar().apply {
            clear()
            set(2000, Calendar.JANUARY, 1, 12, 0, 0)
        }.timeInMillis
        ZipOutputStream(BufferedOutputStream(destination, 65536)).use { zip ->
            val writer = zip.bufferedWriter()
            fun member(name: String, emit: () -> Unit) {
                checkActive()
                zip.putNextEntry(ZipEntry(name).apply { time = stamp })
                emit()
                writer.flush()
                zip.closeEntry()
            }
            member("metadata.json") { writer.write(metadata.toString()) }
            member("sensor-capabilities.json") { writer.write(capabilities.toString()) }
            member("events.csv") { writer.write(plan.events) }
            var processed = 0L
            for ((sensor, expected) in plan.counts) {
                val name = sensor.stream + ".csv"
                member(name) {
                    writer.write(HEADER)
                    readRows(plan, sensor, id, cancelled) { index, row ->
                        writer.write(requireNotNull(row))
                        if (index % 4096L == 0L) progress(processed + index)
                    }
                }
                processed += expected
                progress(processed)
            }
            plan.requireCurrent()
            member("end.json") { writer.write(end.toString()) }
        }
        checkActive()
    }

    private class Rows(val plan: MotionOnlyPlan, val sensor: MotionSensors, val id: String) {
        var count = 0L
            private set
        private var lastTime = -1L
        private var lastReceipt = 0L
        private var period = 0

        fun convert(line: String): String? {
            val fields = line.split(',', limit = 11)
            val name = sensor.stream
            require(fields.size == 10 && fields[0] == plan.session.sessionId && fields[1] == name)
            require(fields[2].toLong() == count + 1)
            val native = fields[3].toLong()
            val t = fields[4].toLong()
            val received = fields[5].toLong()
            require(native >= plan.start && native - plan.start == t)
            require(t > lastTime && received >= lastReceipt)
            while (period < plan.periods.size && t >= plan.periods[period].until) period++
            val window = requireNotNull(plan.periods.getOrNull(period))
            require(t >= window.start && received >= window.start && received < window.until &&
                name !in window.failed)
            val accuracy = fields[7].toInt()
            require(accuracy in -1..3)
            val status = fields[8]
            val expected = if (t - received > 1_000_000_000L) "clock_mismatch" else "ok"
            require(status == "gap" || status == expected)
            val values = values(fields[9])
            lastTime = t
            lastReceipt = received
            count++
            if (values == null) return null
            return "$id,$name,$count,$t,$received,$accuracy,$status,$values\n"
        }

        private fun values(text: String): String? {
            val parts = text.split(' ', limit = 6)
            val rotation = sensor == MotionSensors.RELATIVE
            require(if (rotation) parts.size in 3..5 else parts.size == 3)
            var squares = 0.0
            val output = StringBuilder()
            for ((i, part) in parts.withIndex()) {
                require(part.length in 1..32 && part.all { it in '0'..'9' || it in "-+.Ee" })
                val value = part.toFloat().toString()
                val number = value.toDouble()
                require(abs(number) <= 1e12)
                if (i < 4 && rotation) squares += number * number
                if (i > 0) output.append(' ')
                output.append(value)
            }
            if (rotation) {
                if (parts.size == 3) squares = maxOf(1.0, squares)
                if (abs(sqrt(squares) - 1.0) > 0.001) return null
            }
            return output.toString()
        }
    }
}
