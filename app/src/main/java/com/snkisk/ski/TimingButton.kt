package com.snkisk.ski

import android.content.Context
import android.os.SystemClock
import android.view.KeyEvent
import android.view.MotionEvent
import android.widget.Button

/** A single event clock for tempo, chart and self-paced practice. */
internal abstract class TimingButton(context: Context, private val preview: Boolean = false) : Button(context) {
    private var downTime: Long? = null
    protected var lastPress: Long? = null
        private set
    val inputTime get() = downTime ?: SystemClock.uptimeMillis()

    init {
        isSoundEffectsEnabled = false
        if (preview) {
            isClickable = false
            isFocusable = false
        } else {
            // Keep focus when a touch precedes a navigation key (including Space).
            isFocusableInTouchMode = true
        }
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
}
