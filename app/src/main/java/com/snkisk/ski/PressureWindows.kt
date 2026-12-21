package com.snkisk.ski

import kotlin.math.pow
import kotlin.math.roundToInt

/** An in-memory estimate from recorded pressure. No absolute elevation or accumulated climb. */
data class HeightChange(val meters: Double, val referenceNs: Long, val measuredNs: Long) {
    val roundedMeters: Int get() = meters.roundToInt()
}

/** pressure-change-v1. The same elapsed-time windows are used by the offline analysis. */
internal class PressureWindows {
    private companion object {
        const val SECOND = 1_000_000_000L
        const val WINDOW = 2 * SECOND
        const val MAX_GAP = 2 * SECOND
        const val MAX_REFERENCE = 300 * SECOND
    }

    private val readings = DoubleArray(1024)
    private var count = 0
    private var last = -1L
    private var delivery = -1L
    private var start = 0L
    private var windowStart = 0L
    private var reference: Double? = null
    private var latest: HeightChange? = null
    private var exceeded = false

    fun reset() {
        count = 0
        last = -1
        delivery = -1
        reference = null
        latest = null
    }

    fun add(measured: Long, received: Long, status: String, accuracy: Int, values: FloatArray) {
        if (exceeded) return
        if (values.size != 1 || values[0] !in 300f..1100f || accuracy !in 1..3 ||
            (status != "ok" && status != "gap") || measured < 0 || received < measured ||
            received - measured > MAX_GAP || measured <= last || received < delivery) {
            reset()
            return
        }
        if (last >= 0 && (measured - last > MAX_GAP || received - delivery > MAX_GAP ||
                measured - start >= MAX_REFERENCE)) reset()
        if (last < 0) start = measured
        last = measured
        delivery = received
        if (count == 0) windowStart = measured
        if (count >= readings.size) {
            // Keep recording the raw sensor even when its cadence exceeds our analysis budget.
            exceeded = true
            reset()
            return
        }
        // Match the decimal value in the native CSV rather than widening the binary float.
        readings[count++] = values[0].toString().toDouble()
        if (measured - windowStart < WINDOW || count < 3) return
        readings.sort(0, count)
        val pressure = (readings[(count - 1) / 2] + readings[count / 2]) / 2
        count = 0
        val initial = reference
        if (initial == null) {
            reference = pressure
            return
        }
        val delta = 44330.0 * ((initial / 1013.25).pow(1 / 5.255) - (pressure / 1013.25).pow(1 / 5.255))
        latest = HeightChange(delta, start, measured)
    }

    fun current(now: Long): HeightChange? {
        if (last < 0 || now < delivery || now - last > MAX_GAP || now - start >= MAX_REFERENCE) return null
        return latest?.takeIf { now - it.measuredNs <= 3 * MAX_GAP }
    }

    fun available(): Boolean = !exceeded
}
