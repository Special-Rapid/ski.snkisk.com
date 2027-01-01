package com.snkisk.ski

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.view.Gravity
import android.view.View
import kotlin.math.max
import kotlin.math.roundToInt

/** No pulse or count-in. Only completed presses change the display. */
internal class SelfPad(context: Context) : TimingButton(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private var count = 0

    init {
        setBackgroundColor(0xff102e43.toInt())
        setTextColor(Color.WHITE)
        isAllCaps = false
        gravity = Gravity.CENTER
        val small = resources.configuration.screenHeightDp < 420
        val edge = (20 * density).roundToInt()
        setPadding(0, edge, 0, edge)
        textSize = if (small) 20f else 28f
        minHeight = ((if (small) 120 else 240) * density).roundToInt()
        display(0)
    }

    fun display(completed: Int) {
        count = completed
        text = context.getString(R.string.self_taps, count)
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val cell = width.toFloat() / SelfRound.TAPS
        paint.style = Paint.Style.FILL
        for (i in 0 until SelfRound.TAPS) {
            paint.color = if (i < count) 0xff68f4d6.toInt() else 0xff53839b.toInt()
            canvas.drawRect(cell * i + density, 0f, cell * (i + 1) - density, 8 * density, paint)
        }
        if (isFocused && !isInTouchMode) {
            paint.color = 0xff68f4d6.toInt()
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = 3 * density
            canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)
        }
        super.onDraw(canvas)
    }
}

/** The text list provides the same values in order, including differences from the median. */
internal class IntervalPlot @JvmOverloads constructor(context: Context, private val result: SelfResult? = null) :
    View(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)


    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        setBackgroundColor(0xff102e43.toInt())
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        setMeasuredDimension(resolveSize((280 * density).roundToInt(), widthMeasureSpec),
            resolveSize((144 * density).roundToInt(), heightMeasureSpec))
    }

    override fun onDraw(canvas: Canvas) {
        val stats = result ?: return
        val edge = 14 * density
        val cell = (width - 2 * edge) / stats.intervals.size
        val scale = (height - 2 * edge) / stats.intervals.max()
        val baseline = height - edge
        paint.color = 0xff68f4d6.toInt()
        stats.intervals.forEachIndexed { i, ms ->
            val left = edge + i * cell
            canvas.drawRect(left + cell * .16f, baseline - max(density, ms * scale),
                left + cell * .84f, baseline, paint)
        }
        val y = baseline - max(density, stats.median * scale)
        // Draw separate segments even on older hardware canvases that ignore dash effects.
        // Gaps keep very short bars visible when a single long pause dominates the plot.
        var x = edge
        while (x < width - edge) {
            val end = minOf(width - edge, x + 7 * density)
            paint.color = 0xff102e43.toInt()
            paint.strokeWidth = 5 * density
            canvas.drawLine(x, y, end, y, paint)
            paint.color = Color.WHITE
            paint.strokeWidth = 2 * density
            canvas.drawLine(x, y, end, y, paint)
            x += 12 * density
        }
    }
}
