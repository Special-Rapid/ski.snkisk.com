package com.snkisk.ski

import android.app.Activity
import android.content.res.ColorStateList
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import java.util.concurrent.Executors
import kotlin.math.roundToInt

/** One instance per dialog. Late reads must not affect a replacement editor. */
internal class PresetOptions(
    private val owner: Activity, column: LinearLayout, private val restored: Bundle?
) {
    private companion object {
        // Don't wait behind a long ZIP export or race the next dialog's read.
        val io = Executors.newSingleThreadExecutor()
        val main = Handler(Looper.getMainLooper())
    }

    private val teal = 0xff00665f.toInt()
    private val ink = 0xff102e43.toInt()
    private fun dp(n: Int) = (owner.resources.displayMetrics.density * n).roundToInt()
    private val panel = LinearLayout(owner).apply {
        orientation = LinearLayout.VERTICAL
        column.addView(this, LinearLayout.LayoutParams(-1, -2))
    }
    private val recall = Button(owner).apply {
        visibility = View.GONE
        isAllCaps = false
        setTextColor(teal)
        setBackgroundColor(0xffd9eeec.toInt())
        minHeight = dp(48)
        setPadding(dp(8), dp(6), dp(8), dp(6))
        panel.addView(this, LinearLayout.LayoutParams(-1, -2))
    }
    private val status = TextView(owner).apply {
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        textSize = 14f
        setPadding(dp(4), dp(4), dp(4), 0)
        setTextColor(ink)
        setText(R.string.preset_loading)
        panel.addView(this)
    }
    private fun choice(title: Int) = CheckBox(owner).apply {
        setText(title)
        minHeight = dp(48)
        textSize = 15f
        setTextColor(ink)
        buttonTintList = ColorStateList.valueOf(teal)
        visibility = View.GONE
        panel.addView(this, LinearLayout.LayoutParams(-1, -2))
    }
    private val save = choice(R.string.preset_save)
    private val remove = choice(R.string.preset_remove)
    private var state: PresetState? = null
    private var loading = true
    private var recalled = false

    private fun key(value: PresetState) = when (value) {
        PresetState.Empty -> "empty"
        PresetState.Damaged -> "damaged"
        is CapturePreset -> value.encode()
    }

    fun draft(): Bundle? {
        if (loading) return restored
        val loaded = state ?: return null
        if (!save.isChecked && !remove.isChecked) return null
        return Bundle().apply {
            putString("expected", key(loaded))
            putBoolean("save", save.isChecked)
        }
    }

    fun ready() = !loading || restored == null

    fun edited() {
        if (recalled) {
            status.visibility = View.GONE
            recalled = false
        }
    }

    fun load(current: () -> Boolean, refresh: () -> Unit, choose: (CapturePreset) -> MotionAvailability) {
        val context = owner.applicationContext
        io.execute {
            val result = runCatching { PresetStore(checkNotNull(context.noBackupFilesDir)).read() }
            main.post {
                if (!current()) return@post
                loading = false
                val loaded = result.getOrNull()
                state = loaded
                if (loaded == null) {
                    status.setText(R.string.preset_read_failed)
                    refresh()
                    return@post
                }
                if (loaded is CapturePreset) {
                    recall.visibility = View.VISIBLE
                    recall.text = owner.getString(R.string.preset_use, loaded.rate.hz, loaded.selection.sensors.size)
                    recall.setOnClickListener {
                        if (!current()) return@setOnClickListener
                        val availability = choose(loaded)
                        inform(if (availability == MotionAvailability.READY) R.string.preset_chosen else availability.notice)
                        recalled = true
                    }
                }
                save.visibility = View.VISIBLE
                if (loaded != PresetState.Empty) {
                    save.setText(R.string.preset_replace)
                    remove.visibility = View.VISIBLE
                }
                save.setOnCheckedChangeListener { _, checked -> if (checked) remove.isChecked = false }
                remove.setOnCheckedChangeListener { _, checked -> if (checked) save.isChecked = false }
                status.visibility = View.GONE
                if (loaded == PresetState.Damaged) inform(R.string.preset_damaged)
                if (restored != null) {
                    if (restored.getString("expected") != key(loaded)) inform(R.string.preset_changed)
                    else if (restored.getBoolean("save")) save.isChecked = true
                    else if (loaded != PresetState.Empty) remove.isChecked = true
                }
                refresh()
            }
        }
    }

    private fun inform(message: Int) {
        status.setText(message)
        status.visibility = View.VISIBLE
    }

    fun confirm(profile: CaptureProfile) {
        val expected = state ?: return
        if (!save.isChecked && !remove.isChecked) return
        val next = if (save.isChecked) CapturePreset(profile) else null
        val context = owner.applicationContext
        io.execute {
            val result = runCatching {
                PresetStore(checkNotNull(context.noBackupFilesDir)).change(expected, next)
            }
            val message = when {
                result.isFailure -> R.string.preset_write_failed
                next == null -> R.string.preset_removed
                else -> R.string.preset_saved
            }
            main.post { Toast.makeText(context, message, Toast.LENGTH_LONG).show() }
        }
    }
}
