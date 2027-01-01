package com.snkisk.ski

/** A missed drawing opportunity must not turn into a missed tap. */
internal class ChartCues(private val chart: SkiChart) {
    private var section = chart.parts.indexOfFirst { it.targets.isNotEmpty() }
    private var target = 0

    /** Count down to the next practice count-in, even if a rest was split into parts. */
    fun remainingRestSeconds(index: Int, elapsedMs: Long): Int {
        require(chart.parts[index].spec is ChartSpec.Rest)
        var last = index
        while (chart.parts.getOrNull(last + 1)?.spec is ChartSpec.Rest) last++
        return ((chart.parts[last].endExclusiveMs - elapsedMs + 999) / 1000).toInt()
    }

    fun drawn(part: Int, slot: Int, elapsedMs: Long) {
        if (section !in chart.parts.indices || section != part || target != slot) return
        val expected = chart.parts[section].targets[slot]
        if (elapsedMs !in expected.openMs..expected.closeMs) return
        target++
        if (target == chart.parts[section].targets.size) {
            target = 0
            do { section++ } while (section < chart.parts.size && chart.parts[section].targets.isEmpty())
        }
    }

    fun missed(elapsedMs: Long) = section in chart.parts.indices &&
        elapsedMs > chart.parts[section].targets[target].closeMs
}
