package com.snkisk.ski

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Typeface
import android.os.Build
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.roundToInt

/** Read-only help stays in the recorder so viewing it cannot trigger a screen-only stop. */
internal class DataGuide(private val activity: Activity) {
    private var dialog: AlertDialog? = null
    private var reading: () -> Int = { -1 }

    fun section(): Int = if (dialog?.isShowing == true) reading() else -1

    fun dismiss() {
        dialog?.dismiss()
        dialog = null
        reading = { -1 }
    }

    fun show(section: Int) {
        if (dialog?.isShowing == true) return
        fun dp(n: Int) = (n * activity.resources.displayMetrics.density).roundToInt()
        val page = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(8), dp(22), dp(8))
        }
        val scroll = ScrollView(activity).apply { addView(page) }
        val anchors = ArrayList<TextView>()

        fun line(id: Int, title: Boolean = false): TextView {
            val view = TextView(activity).apply {
                setText(id)
                textSize = if (title) 18f else 16f
                setTextColor(if (title) 0xff00665f.toInt() else 0xff102e43.toInt())
                setPadding(0, dp(if (title) 14 else 4), 0, dp(6))
                if (title) {
                    typeface = Typeface.DEFAULT_BOLD
                    if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
                }
            }
            page.addView(view)
            anchors.add(view)
            return view
        }

        line(R.string.data_local)
        line(R.string.data_measure, true)
        line(R.string.data_motion)
        line(R.string.data_extra, true)
        line(R.string.data_gps)
        line(R.string.data_ambient)
        line(R.string.data_export, true)
        line(R.string.data_standard)
        line(R.string.data_options)
        line(R.string.data_motion_only)
        line(R.string.data_note)
        line(R.string.data_practice, true)
        line(R.string.data_rhythm)
        line(R.string.data_remove, true)
        line(R.string.data_session)
        line(R.string.data_preset)
        line(R.string.data_history)
        line(R.string.data_copies)
        line(R.string.data_contact, true)
        line(R.string.data_address).setTextIsSelectable(true)
        line(R.string.data_hint)

        // Restore the first visible paragraph, even if the new width changes line breaks.
        reading = { anchors.indexOfFirst { it.bottom > scroll.scrollY }.coerceAtLeast(0) }
        val config = activity.resources.configuration
        val wide = config.screenWidthDp >= 480 && config.screenHeightDp < 480
        val builder = AlertDialog.Builder(activity).setView(scroll)
        if (wide) {
            // On a short display, keep the close action next to the title to free up reading space.
            builder.setCustomTitle(LinearLayout(activity).apply {
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(22), 0, dp(8), 0)
                addView(TextView(activity).apply {
                    setText(R.string.data_title)
                    textSize = 18f
                    setTextColor(0xff102e43.toInt())
                    typeface = Typeface.DEFAULT_BOLD
                    if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
                }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
                addView(Button(activity, null, android.R.attr.borderlessButtonStyle).apply {
                    setText(R.string.data_close)
                    setTextColor(0xff00665f.toInt())
                    minHeight = dp(48)
                    setOnClickListener { dismiss() }
                })
            })
        } else {
            builder.setTitle(R.string.data_title).setNegativeButton(R.string.data_close, null)
        }
        dialog = builder.show()
        if (wide) dialog?.window?.setLayout(MATCH_PARENT, WRAP_CONTENT)
        if (section in 1..anchors.lastIndex) {
            scroll.post { scroll.scrollTo(0, anchors[section].top) }
        }
    }
}
