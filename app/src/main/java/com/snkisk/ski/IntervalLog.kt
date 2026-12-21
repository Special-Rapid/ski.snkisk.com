package com.snkisk.ski

import java.math.BigDecimal
import java.time.Instant

enum class IntervalKind(private val oldPosition: Int? = null) {
    STOPPED(0), WALKING(1), PREPARATION(2), SKIING(3), LONG_TURNS(4), MEDIUM_TURNS, SHORT_TURNS(5),
    LIFT(6), TRANSIT(7), HANDLING(8), UNKNOWN(9);

    companion object {
        // Older editor drafts used the spinner position. Saved interval logs have always used names.
        fun fromDraft(name: String?, position: Int): IntervalKind? =
            if (name != null) entries.find { it.name == name } else entries.find { it.oldPosition == position }
    }
}

enum class Confidence { UNKNOWN, LOW, MEDIUM, HIGH }

/** A self-reported span, independent of any ground-truth turn or inferred event. */
data class Interval(
    val startNs: Long, val endNs: Long, val kind: IntervalKind, val confidence: Confidence
) {
    init { require(startNs >= 0 && startNs < endNs) }

    companion object {
        private val seconds = Regex("[0-9]{1,10}([.,][0-9]{1,9})?")

        fun parseNs(value: String): Long? {
            val text = value.trim()
            if (!seconds.matches(text)) return null
            return try {
                BigDecimal(text.replace(',', '.')).movePointRight(9).longValueExact()
            } catch (_: ArithmeticException) {
                null
            }
        }

        fun seconds(ns: Long): String = BigDecimal.valueOf(ns, 9).stripTrailingZeros().toPlainString()
    }
}

data class IntervalChange(
    val revision: Int, val id: Int, val at: Instant, val value: Interval?
) {
    val action: String get() = when {
        value == null -> "delete"
        revision == id -> "create"
        else -> "update"
    }
}

/** IDs are the revision of creation. Deleted IDs never return to circulation. */
class IntervalLog(val durationNs: Long, history: List<IntervalChange> = emptyList()) {
    val history = history.toList()
    val revision get() = history.size
    val current: Map<Int, IntervalChange>

    init {
        require(durationNs > 0)
        val entries = linkedMapOf<Int, IntervalChange>()
        this.history.forEachIndexed { index, change ->
            require(change.revision == index + 1)
            if (change.action != "create") require(change.id in entries)
            if (change.value == null) {
                entries.remove(change.id)
            } else {
                require(change.value.endNs <= durationNs)
                entries[change.id] = change
            }
        }
        current = entries.toMap()
    }

    fun change(id: Int?, value: Interval?, at: Instant = Instant.now()): IntervalLog {
        require(if (id == null) value != null else id in current)
        val next = revision + 1
        return IntervalLog(durationNs, history + IntervalChange(next, id ?: next, at, value))
    }
}
