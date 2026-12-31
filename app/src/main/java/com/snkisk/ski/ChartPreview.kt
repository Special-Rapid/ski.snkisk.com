package com.snkisk.ski

import java.math.BigDecimal
import java.math.RoundingMode

/** Same nearest-even display in seconds as the PC preview. Never feeds the scoring clock. */
internal fun previewMillis(ns: Long): Long =
    BigDecimal(ns / 1_000_000_000.0).movePointRight(3).setScale(0, RoundingMode.HALF_EVEN).longValueExact()

/** A request belongs to one selection. Completion and cancellation run on the UI thread. */
internal interface ChartRequest {
    fun start(complete: (ChartRead) -> Unit)
    fun cancel()
}

internal sealed interface ChartRead {
    data class Loaded(val chart: SkiChart) : ChartRead
    enum class Problem : ChartRead { INVALID, OPEN, TIMEOUT, BUSY, CANCELLED, LOST }
}

/** No URI or file bytes in saved state. Keep the previous plan until a new one is valid. */
internal class ChartPreview(private val example: SkiChart) {
    private var pending: ChartRequest? = null
    val loading get() = pending != null
    var chart = example
        private set
    val isExample get() = chart === example
    var problem: ChartRead.Problem? = null
        private set
    var expanded: Int? = null
    var changed: (() -> Unit)? = null

    fun choose(request: ChartRequest) {
        discard()
        pending = request
        problem = null
        changed?.invoke()
        request.start { value ->
            if (pending !== request) return@start
            pending = null
            when (value) {
                is ChartRead.Loaded -> {
                    chart = value.chart
                    expanded = null
                }
                is ChartRead.Problem -> problem = value
            }
            changed?.invoke()
        }
    }

    fun useExample() {
        discard()
        chart = example
        expanded = null
        problem = null
        changed?.invoke()
    }

    fun failed(reason: ChartRead.Problem) {
        discard()
        problem = reason
        changed?.invoke()
    }

    fun discard() {
        val old = pending
        pending = null
        old?.cancel()
    }
}
