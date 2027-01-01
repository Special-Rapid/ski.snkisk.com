package com.snkisk.ski

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.os.SystemClock
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.widget.Button
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.roundToInt

/** A stationary sight and a travelling row of targets. The entire surface accepts input. */
internal class BeatPad @JvmOverloads constructor(context: Context, private val preview: Boolean = false) :
    Button(context) {
    private val density = resources.displayMetrics.density
    private val ink = 0xff102e43.toInt()
    private val mint = 0xff68f4d6.toInt()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val trail = Path()
    private var beat = BeatPlan.COUNT_IN.toDouble()
    private var step = 2
    private var targets = BeatPlan.TARGETS
    private var standby = false
    private var laneTop = 0
    private var laneBottom = 0
    private val visible = Rect()
    var onTargetDrawn: ((Int, Long) -> Unit)? = null
    private var downTime: Long? = null
    private var lastPress: Long? = null
    private val moving = ValueAnimator.areAnimatorsEnabled()

    init {
        setBackgroundColor(ink)
        setTextColor(Color.WHITE)
        textSize = 20f
        gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
        isAllCaps = false
        isSoundEffectsEnabled = false
        val heightDp = resources.configuration.screenHeightDp
        val lane = if (heightDp < 480) 84 else if (preview) 110 else (heightDp / 3).coerceIn(156, 310)
        setPadding(0, (lane * density).roundToInt(), 0, (12 * density).roundToInt())
        if (preview) {
            isClickable = false
            isFocusable = false
        } else {
            // Keep focus when a touch precedes a navigation key (including Space).
            isFocusableInTouchMode = true
            setText(R.string.rhythm_tap)
        }
    }

    val inputTime get() = downTime ?: SystemClock.uptimeMillis()

    fun standby(caption: String) {
        if (standby && text == caption) return
        if (!standby) {
            // Keep the stop button in place when the rest caption replaces the lane.
            laneTop = paddingTop
            laneBottom = paddingBottom
            val half = (laneTop + laneBottom) / 2
            setPadding(0, half, 0, laneTop + laneBottom - half)
        }
        standby = true
        text = caption
        isClickable = false
        invalidate()
    }

    fun show(now: Double, beats: Int, count: Int = BeatPlan.TARGETS) {
        if (standby) {
            standby = false
            setPadding(0, laneTop, 0, laneBottom)
            isClickable = true
            setText(R.string.rhythm_tap)
        }
        targets = count
        beat = now
        step = beats
        invalidate()
    }

    fun press(eventTime: Long) {
        if (!isEnabled || preview) return
        downTime = eventTime
        performClick()
    }

    override fun performClick(): Boolean {
        if (!isEnabled || preview) return false
        lastPress = inputTime
        val handled = super.performClick()
        downTime = null
        return handled
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (preview || !isEnabled) return false
        // Ignore further pointers, motion and release. Holding down cannot repeat a hit.
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            requestFocus()
            downTime = event.eventTime
            performClick()
        }
        return true
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_ENTER || keyCode == KeyEvent.KEYCODE_DPAD_CENTER ||
            keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER) {
            if (event.repeatCount == 0) press(event.eventTime)
            return true
        }
        return super.onKeyDown(keyCode, event)
    }

    override fun onKeyUp(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_ENTER || keyCode == KeyEvent.KEYCODE_DPAD_CENTER ||
            keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER) return true
        return super.onKeyUp(keyCode, event)
    }

    override fun onDraw(canvas: Canvas) {
        if (standby) {
            super.onDraw(canvas)
            return
        }
        val x = width / 2f
        val y = paddingTop / 2f
        val interval = width / 3.6f
        val pressed = lastPress?.let { SystemClock.uptimeMillis() - it < 115 } == true
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 1.5f * density
        paint.color = 0xff53839b.toInt()
        trail.rewind()
        trail.moveTo(x - 2 * interval, y)
        val lift = y * 0.39f
        for (part in -2..1) {
            val bend = if (part % 2 == 0) -lift else lift
            trail.quadTo(x + (part + .5f) * interval, y + 2 * bend, x + (part + 1) * interval, y)
        }
        canvas.drawPath(trail, paint)
        paint.color = if (pressed) mint else Color.WHITE
        paint.strokeWidth = (if (pressed) 4f else 2f) * density
        canvas.drawCircle(x, y, 19 * density, paint)
        paint.style = Paint.Style.FILL
        val position = (beat - BeatPlan.COUNT_IN) / step
        // Small divisions mark the intervening beats. Only large dots are targets.
        val start = if (preview) -2 * step else -BeatPlan.COUNT_IN
        for (i in start..(targets - 1) * step) {
            val target = (preview || i >= 0) && i % step == 0
            val delta = i.toDouble() / step - position
            if (abs(delta) > 2) continue
            val here = abs(delta) <= 0.1
            if (!preview && !moving && (!target || !here)) continue
            val distance = if (preview || moving) delta.toFloat() else 0f
            val part = floor(distance).toInt()
            val fraction = distance - part
            val bend = if (part % 2 == 0) -lift else lift
            val cy = y + 4 * bend * fraction * (1 - fraction)
            val cx = x + interval * distance
            if (target) {
                paint.color = if (here) mint else Color.WHITE
                canvas.drawCircle(cx, cy, (if (here) 12 else 8) * density, paint)
                if (here && onTargetDrawn != null && getLocalVisibleRect(visible) &&
                    visible.contains(cx.toInt(), cy.toInt())) {
                    onTargetDrawn?.invoke(i / step, SystemClock.uptimeMillis())
                }
            } else {
                paint.color = 0xff92b9cb.toInt()
                canvas.drawRect(cx - density, cy - 4 * density, cx + density, cy + 4 * density, paint)
            }
        }
        if (!preview) {
            val cell = width.toFloat() / targets
            val edge = minOf(density, cell / 4)
            for (i in 0 until targets) {
                paint.color = if (position >= i) mint else 0xff53839b.toInt()
                canvas.drawRect(cell * i + edge, 0f, cell * (i + 1) - edge, 4 * density, paint)
            }
            if (pressed) {
                paint.color = mint
                canvas.drawRect(0f, height - 4 * density, width.toFloat(), height.toFloat(), paint)
            }
            if (isFocused && !isInTouchMode) {
                paint.style = Paint.Style.STROKE
                paint.color = mint
                paint.strokeWidth = 3 * density
                canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)
            }
        }
        super.onDraw(canvas)
    }
}
