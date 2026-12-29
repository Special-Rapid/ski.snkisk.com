package com.snkisk.ski

import android.content.Context
import android.text.Layout
import android.view.ViewGroup
import android.widget.TextView
import kotlin.math.ceil
import kotlin.math.roundToInt

/** Horizontal positions follow the chart, even if the device uses a right-to-left locale. */
internal fun tickRows(width: Int, gap: Int, start: Int, middle: Int, end: Int): IntArray {
    val centerLeft = (width - middle) / 2
    return when {
        start + gap <= centerLeft && centerLeft + middle + gap <= width - end -> intArrayOf(0, 0, 0)
        start + gap + end <= width -> intArrayOf(0, 1, 0)
        else -> intArrayOf(0, 1, 2)
    }
}

internal class WaveTicks(context: Context) : ViewGroup(context) {
    private val gap = (8 * resources.displayMetrics.density).roundToInt()
    private val roles = listOf("開始", "中央", "終了")
    private var labels = List(roles.size) { "" }
    private val ticks = roles.map {
        TextView(context).apply {
            textSize = 12f
            setTextColor(0xff405964.toInt())
            this@WaveTicks.addView(this)
        }
    }
    private lateinit var rows: IntArray
    private var rowHeight = 0

    fun bind(times: List<String>) {
        require(times.size == ticks.size)
        labels = times
        ticks.forEachIndexed { i, view -> view.contentDescription = "${roles[i]} ${times[i]}" }
        requestLayout()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec)
        val natural = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED)
        val available = MeasureSpec.makeMeasureSpec(width, MeasureSpec.AT_MOST)
        // Always measure the plain labels, even after a narrow layout added a role.
        fun length(i: Int) = ceil(Layout.getDesiredWidth(labels[i], ticks[i].paint)).toInt()
        rows = tickRows(width, gap, length(0), length(1), length(2))
        ticks.forEachIndexed { i, tick ->
            val copy = if (rows[i] > 0) tick.contentDescription else labels[i]
            if (tick.text != copy) tick.text = copy
            tick.measure(available, natural)
        }
        rowHeight = ticks.maxOf { it.measuredHeight }
        setMeasuredDimension(width, resolveSize((rows.max() + 1) * rowHeight + gap, heightMeasureSpec))
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        ticks.forEachIndexed { index, tick ->
            val space = width - tick.measuredWidth
            val x = when (index) {
                0 -> 0
                1 -> space / 2
                else -> space
            }
            val y = gap / 2 + rows[index] * rowHeight
            tick.layout(x, y, x + tick.measuredWidth, y + tick.measuredHeight)
        }
    }
}

/** Prefer one line. When it would wrap, keep the units and each number together. */
internal class WaveRange(context: Context) : TextView(context) {
    private var options = listOf("")

    fun bind(lines: List<String>) {
        require(lines.isNotEmpty())
        options = lines
        requestLayout()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec) - compoundPaddingLeft - compoundPaddingRight
        val copy = options.firstOrNull { Layout.getDesiredWidth(it, paint) <= width } ?: options.last()
        if (text.toString() != copy) text = copy
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}
