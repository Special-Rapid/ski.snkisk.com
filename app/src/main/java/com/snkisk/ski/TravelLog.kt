package com.snkisk.ski

import java.io.File
import java.util.Locale

/** The private projection contains no coordinates, absolute dates or provider payloads. */
internal data class TravelSample(
    val measuredNs: Long,
    val receivedNs: Long,
    val speed: Float?,
    val speedAccuracy: Float?,
    val bearing: Float?,
    val bearingAccuracy: Float?
) {
    private fun Float?.nonnegative() = this?.takeIf { it.isFinite() && it >= 0 }
    val speedMps = speed.nonnegative()
    val bearingDeg = bearing.nonnegative()?.takeIf { it < 360 }
    private val speedError = speedAccuracy.nonnegative()?.takeIf { speedMps != null }
    private val bearingError = bearingAccuracy.nonnegative()?.takeIf { bearingDeg != null }

    fun values() = listOf(speedMps, speedError, bearingDeg, bearingError)
        .joinToString(",") { it?.toString().orEmpty() }

    fun description(): String {
        val speedLabel = speedMps?.let { String.format(Locale.ROOT, "%.1f m/s", it) } ?: "不明"
        val error = speedError?.let { String.format(Locale.ROOT, " ± %.1f m/s", it) }.orEmpty()
        val direction = bearingDeg?.let { String.format(Locale.ROOT, "%.1f°", it) } ?: "不明"
        return "速度 $speedLabel$error　移動方向 $direction"
    }
}

internal enum class TravelState(val message: String) {
    WAITING("GPSの受信待ち"),
    RECEIVING("GPSを受信中"),
    SILENT("GPSの受信なし"),
    DENIED("位置情報の許可なし"),
    APPROXIMATE("概算位置のみ許可"),
    DISABLED("位置情報がオフになったため、測位を停止しました"),
    UNAVAILABLE("GPSに非対応"),
    FAILED("測位を停止しました"),
    PAUSED("GPSを一時停止中"),
    STOPPED("測位終了")
}

/** Owned by the single recording writer. Optional measurements never change motion counts. */
internal class TravelLog(directory: File, private val start: Long) {
    // Older app versions export top-level CSVs, so keep optional data below a separate directory.
    private val source = File(directory, SUBDIRECTORY)
    private val samples = File(source, "travel.csv")
    private val events = File(source, "travel-events.csv")
    private var previous: TravelSample? = null
    private var activeSince = start
    var count = 0L
        private set
    var state = TravelState.WAITING
        private set
    val active get() = state == TravelState.WAITING || state == TravelState.RECEIVING ||
        state == TravelState.SILENT
    val message get() = if (state == TravelState.RECEIVING) {
        previous?.description() ?: state.message
    } else state.message

    init {
        if (!source.mkdir()) throw java.io.IOException("Travel storage unavailable")
        samples.writeText("sequence,measured_elapsed_ns,received_elapsed_ns,status," +
            "speed_mps,speed_accuracy_mps,bearing_deg,bearing_accuracy_deg\n")
        events.writeText("session_elapsed_ns,state,requested_interval_ms\n0,waiting,$INTERVAL_MS\n")
    }

    fun update(next: TravelState, now: Long) {
        if (state == next || (!active && state != TravelState.PAUSED)) return
        if (state == TravelState.PAUSED) {
            if (next == TravelState.RECEIVING || next == TravelState.SILENT) return
            if (next == TravelState.WAITING) {
                previous = null
                activeSince = now
            }
        }
        events.appendText("${now - start},${next.name.lowercase()},$INTERVAL_MS\n")
        state = next
    }

    fun tick(now: Long) {
        if (active && now - (previous?.receivedNs ?: activeSince) >= 5_000_000_000L) update(TravelState.SILENT, now)
    }

    fun record(sample: TravelSample) {
        if (!active || sample.measuredNs < activeSince || sample.receivedNs < activeSince) return
        val last = previous
        val status = when {
            sample.measuredNs > sample.receivedNs -> "early_receipt"
            last != null && sample.measuredNs < last.measuredNs -> "reversed"
            last != null && sample.measuredNs == last.measuredNs -> "duplicate"
            else -> "ok"
        }
        samples.appendText("${count + 1},${sample.measuredNs - start},${sample.receivedNs - start}," +
            "$status,${sample.values()}\n")
        count++
        previous = sample
        update(TravelState.RECEIVING, sample.receivedNs)
    }

    companion object {
        const val SUBDIRECTORY = "travel"
        const val INTERVAL_MS = 1000L
    }
}
