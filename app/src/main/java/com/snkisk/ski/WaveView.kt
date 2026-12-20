package com.snkisk.ski

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.view.View
import kotlin.math.max

/** One axis in a shared symmetric vertical scale. Sparse runs remain separate, even in one pixel. */
internal class WaveView(context: Context) : View(context) {
    private val density = resources.displayMetrics.density
    private val grid = Paint().apply { strokeWidth = density }
    private val ink = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        strokeWidth = 1.6f * density
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        style = Paint.Style.STROKE
    }
    private val path = Path()
    private var left = 0L
    private var span = 1.0
    private var sections = emptyList<WaveRun>()
    private var pauses = emptyList<TimeSpan>()
    private var range = 1f
    private var dots = FloatArray(0)

    fun bind(wave: Wave, trace: AxisTrace, color: Int, bound: Float) {
        ink.color = color
        left = wave.start
        span = (wave.end - left).toDouble()
        sections = trace.columns
        pauses = wave.pauses
        range = bound
        rebuild()
        invalidate()
    }

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    private fun x(t: Long) = density * 2 + ((t - left) / span * (width - density * 4)).toFloat()
    private fun y(point: WavePoint) = height * (0.5f - 0.45f * point.value / range)

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        rebuild()
    }

    private fun rebuild() {
        path.rewind()
        if (width <= 0 || height <= 0) return
        val singletons = ArrayList<Float>()
        var single: WavePoint? = null
        fun addDot() {
            single?.let { point ->
                singletons.add(x(point.ns))
                singletons.add(y(point))
            }
        }
        for (column in sections) {
            for ((index, point) in column.points.withIndex()) {
                if (column.startsRun && index == 0) {
                    addDot()
                    single = point
                    path.moveTo(x(point.ns), y(point))
                } else {
                    single = null
                    path.lineTo(x(point.ns), y(point))
                }
            }
        }
        addDot()
        dots = singletons.toFloatArray()
    }

    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(0xffffffff.toInt())
        grid.color = 0xffdce9ed.toInt()
        for (n in 1..3) {
            val x = 2 * density + (width - 4 * density) * n / 4f
            canvas.drawLine(x, 0f, x, height.toFloat(), grid)
        }
        grid.color = 0xffabbfc8.toInt()
        canvas.drawLine(0f, height * .5f, width.toFloat(), height * .5f, grid)
        grid.color = 0xffdbe3e7.toInt()
        for (pause in pauses) {
            val from = x(max(left, pause.start))
            canvas.drawRect(from, 0f, max(from + 1, x(pause.end).coerceAtMost(width.toFloat())),
                height.toFloat(), grid)
        }
        canvas.drawPath(path, ink)
        if (dots.isNotEmpty()) canvas.drawPoints(dots, ink)
    }
}
