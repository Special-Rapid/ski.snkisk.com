package com.snkisk.ski

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.view.View
import kotlin.math.roundToInt

/** Non-interactive overview. The section list below exposes the same times as text. */
internal class ChartOverview @JvmOverloads constructor(context: Context, private val plan: SkiChart? = null) : View(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        setBackgroundColor(0xff102e43.toInt())
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        setMeasuredDimension(resolveSize(suggestedMinimumWidth, widthMeasureSpec),
            resolveSize((64 * density).roundToInt(), heightMeasureSpec))
    }

    override fun onDraw(canvas: Canvas) {
        val chart = plan ?: return
        val inset = 12 * density
        val y = height / 2f
        fun x(ns: Long) = inset + (ns.toDouble() / chart.durationNs).toFloat() * (width - 2 * inset)
        paint.color = 0xff618598.toInt()
        paint.strokeWidth = density
        canvas.drawLine(inset, y, width - inset, y, paint)
        var index = 0
        while (index < chart.parts.size) {
            val part = chart.parts[index++]
            val left = x(part.startNs)
            if (part.targets.isEmpty()) {
                while (index < chart.parts.size && chart.parts[index].targets.isEmpty()) index++
                val right = x(chart.parts[index - 1].endNs)
                paint.color = 0xff564b30.toInt()
                canvas.drawRect(left, y - 14 * density, right, y + 14 * density, paint)
                paint.color = 0xffecce83.toInt()
                paint.strokeWidth = 2 * density
                canvas.save()
                canvas.clipRect(left, y - 14 * density, right, y + 14 * density)
                var from = left - 16 * density
                while (from < right) {
                    canvas.drawLine(from, y + 14 * density, from + 16 * density, y - 14 * density, paint)
                    from += 7 * density
                }
                canvas.restore()
                continue
            }
            val first = x(part.targets.first().timeNs)
            paint.color = 0xffbed8e1.toInt()
            paint.strokeWidth = 1.5f * density
            for (i in 0 until SkiChart.COUNT_IN) {
                val cue = left + i * (first - left) / SkiChart.COUNT_IN
                canvas.drawLine(cue, y - 6 * density, cue, y + 6 * density, paint)
            }
            val step = (x(part.endNs) - first) / part.targets.size
            paint.color = 0xff68f4d6.toInt()
            if (step < 5 * density && part.targets.size > 1) {
                canvas.drawRect(first, y - 3 * density, x(part.targets.last().timeNs), y + 3 * density, paint)
            } else {
                val radius = (step * .32f).coerceIn(1.5f * density, 5 * density)
                for (target in part.targets) canvas.drawCircle(x(target.timeNs), y, radius, paint)
            }
        }
    }
}
