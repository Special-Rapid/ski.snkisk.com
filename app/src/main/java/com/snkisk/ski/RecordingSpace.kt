package com.snkisk.ski

/** Writer-thread checks, independent of the visible screen and its slower status refresh. */
internal class RecordingSpace(private val availableBytes: () -> Long) {
    private var lastCheckNs: Long? = null

    fun deferStart(nowNs: Long): Boolean = below(nowNs, START_MIB * MIB)

    fun shouldStop(nowNs: Long, force: Boolean = false): Boolean {
        if (!force && lastCheckNs?.let { nowNs - it < INTERVAL_NS } == true) return false
        return below(nowNs, STOP_MIB * MIB)
    }

    private fun below(nowNs: Long, threshold: Long): Boolean {
        lastCheckNs = nowNs
        // Unknown space is not an empty volume. A real write error still ends recording.
        val bytes = try { availableBytes() } catch (_: RuntimeException) { return false }
        return bytes in 0L until threshold
    }

    companion object {
        const val START_MIB = 128
        const val STOP_MIB = 64
        private const val MIB = 1_048_576L
        private const val INTERVAL_NS = 5_000_000_000L
    }
}
