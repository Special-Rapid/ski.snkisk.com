package com.snkisk.ski

internal data class RotationReport(
    val durationNs: Long,
    val samples: Int,
    val changes: List<RotationChange>,
    val unavailable: List<TimeSpan>,
    val earlyReceipts: Int,
    val missingSequences: Long,
    val gaps: Int,
    val jumps: Int
) {
    val abstainedNs: Long get() = unavailable.sumOf { it.end - it.start }
    val review: Boolean get() = samples < 2 || earlyReceipts > 0 || missingSequences > 0L || gaps > 0 || jumps > 0
}

internal class RotationLimit : Exception()

/** One pass from the beginning of a session. Keep only the preceding attitude and bounded output. */
internal class RotationSeries(private val durationNs: Long, pauses: List<TimeSpan>) {
    companion object {
        const val MAX_DURATION = 10_800_000_000_000L
        const val MAX_SAMPLES = 5_000_000
        private const val MAX_RESULTS = 50_000
    }

    private val stops: List<TimeSpan>
    private val changes = ArrayList<RotationChange>()
    private val unavailable = ArrayList<TimeSpan>()
    private var nextStop = 0
    private var direction = RotationDirection()
    private var previous: ReferenceRotation? = null
    private var measuredNs = 0L
    private var receivedNs = 0L
    private var sequence = 0L
    private var samples = 0
    private var gaps = 0
    private var jumps = 0
    private var early = 0
    private var usable = true

    init {
        require(durationNs > 0)
        if (durationNs > MAX_DURATION || pauses.size > 2048) throw RotationLimit()
        stops = pauses.toList()
        var end = 0L
        for (stop in stops) {
            require(stop.start > end && stop.start <= stop.end && stop.end <= durationNs)
            require(if (stop.resumed) stop.end > stop.start else stop.end == durationNs)
            end = stop.end
        }
    }

    fun add(seq: Long, measured: Long, received: Long, values: DoubleArray) {
        check(usable)
        // An invalid row aborts the session. A caller cannot accidentally finish just its valid prefix.
        usable = false
        if (samples >= MAX_SAMPLES) throw RotationLimit()
        require(seq > sequence && measured in 0..durationNs && received in receivedNs..durationNs)
        val prior = previous
        require(prior == null || measured > measuredNs)
        val current = ReferenceRotation(values)
        val segment = nextStop
        val gap = advance(measured)
        if (nextStop > 0) require(received >= stops[nextStop - 1].end)
        if (nextStop < stops.size) require(received < stops[nextStop].start)
        if (received < measured) early++

        if (prior == null || gap || nextStop != segment || seq - sequence != 1L) {
            skipTo(measured)
        } else {
            val seconds = (measured - measuredNs) / 1e9
            val step = current.stepFrom(prior, seconds)
            if (step == null) {
                jumps++
                skipTo(measured)
            } else {
                direction.add(measuredNs, measured, seconds, step, received)?.let {
                    if (changes.size >= MAX_RESULTS) throw RotationLimit()
                    changes.add(it)
                }
            }
        }
        samples++
        sequence = seq
        receivedNs = received
        measuredNs = measured
        previous = current
        usable = true
    }

    /** Count a gap once if any uninterrupted active portion is longer than 250 ms. */
    private fun advance(now: Long, ending: Boolean = false): Boolean {
        var start = measuredNs
        var gap = false
        while (nextStop < stops.size && stops[nextStop].start <= now) {
            val stop = stops[nextStop++]
            require(ending || (stop.resumed && now >= stop.end))
            if (stop.start - start > GAP_NS) gap = true
            start = stop.end
        }
        if (now - start > GAP_NS) gap = true
        if (gap) gaps++
        return gap
    }

    private fun skipTo(now: Long) {
        direction = RotationDirection()
        if (measuredNs == now) return
        val last = unavailable.lastOrNull()
        if (last?.end == measuredNs) {
            unavailable[unavailable.lastIndex] = TimeSpan(last.start, now)
        } else {
            if (unavailable.size >= MAX_RESULTS) throw RotationLimit()
            unavailable.add(TimeSpan(measuredNs, now))
        }
    }

    fun finish(): RotationReport {
        check(usable)
        usable = false
        require(samples > 0)
        advance(durationNs, ending = true)
        skipTo(durationNs)
        return RotationReport(durationNs, samples, changes, unavailable, early, sequence - samples, gaps, jumps)
    }
}
