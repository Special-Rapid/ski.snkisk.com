package com.snkisk.ski

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.StateListDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

/** Shared typography, safe scrolling region and timing details for practice results. */
abstract class PracticeScreen : Activity() {
    protected val ink = 0xff102e43.toInt()
    protected val teal = 0xff00665f.toInt()
    protected val pale = 0xffd9eeec.toInt()
    protected val warning = 0xffa52c19.toInt()
    protected lateinit var body: LinearLayout
    protected fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()
    protected fun number(n: Double) = String.format(Locale.ROOT, "%.2f", n).trimEnd('0').trimEnd('.')

    protected fun page(title: Int? = null) {
        val edge = dp(if (resources.configuration.screenWidthDp < 360) 16 else 24)
        val top = dp(if (title == null) 8 else 18)
        body = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(edge, top, edge, dp(16))
        }
        val screen = ScreenLayout.scroll(window, body)
        if (title == null) {
            screen.isFillViewport = true
            body.gravity = Gravity.CENTER_VERTICAL
        }
        setContentView(screen)
        if (title != null) {
            label(getString(R.string.rhythm_kicker), 14, teal).letterSpacing = .07f
            label(getString(title), 28, bold = true)
        }
    }

    protected fun label(copy: String, size: Int = 16, color: Int = ink, bold: Boolean = false) =
        TextView(this).apply {
            text = copy
            textSize = size.toFloat()
            setTextColor(color)
            if (bold) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(5), 0, dp(5))
            body.addView(this, -1, -2)
        }

    protected fun insert(view: View) {
        body.addView(view, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
    }

    protected fun button(copy: Int, primary: Boolean = false, action: () -> Unit): Button =
        button(getString(copy), primary, action)

    protected fun button(copy: String, primary: Boolean = false, action: () -> Unit): Button =
        Button(this).apply {
            text = copy
            isAllCaps = false
            textSize = 16f
            minHeight = dp(50)
            setTextColor(if (primary) Color.WHITE else teal)
            background = StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), ColorDrawable(if (primary) ink else 0xffb5dfd9.toInt()))
                addState(intArrayOf(android.R.attr.state_focused), ColorDrawable(if (primary) ink else 0xffb5dfd9.toInt()))
                addState(intArrayOf(), ColorDrawable(if (primary) teal else pale))
            }
            setOnClickListener { if (isAttachedToWindow) action() }
        }.also { insert(it) }

    internal fun timing(value: PracticeResult) {
        label(getString(R.string.rhythm_timing), 20, bold = true).setPadding(0, dp(18), 0, dp(6))
        value.hits.forEachIndexed { i, hit ->
            val error = hit.errorMs
            val offset = when {
                error == null -> getString(R.string.rhythm_no_hit)
                error < 0 -> getString(R.string.rhythm_early, abs(error))
                error > 0 -> getString(R.string.rhythm_after, error)
                else -> getString(R.string.rhythm_on_time)
            }
            val copy = getString(R.string.rhythm_detail, i + 1, hit.grade.name, offset)
            label(copy, 16, if (error == null) warning else ink)
        }
        label(getString(R.string.rhythm_note), 14)
        label(getString(R.string.rhythm_rules), 14)
    }
}
