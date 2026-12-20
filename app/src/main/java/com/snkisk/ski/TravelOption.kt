package com.snkisk.ski

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.pm.PackageManager
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import kotlin.math.roundToInt

/** Permission alone never arms the next recording. */
internal class TravelOption(private val activity: Activity) {
    private val off = activity.getString(R.string.travel_off)
    private val ink = 0xff102e43.toInt()
    private val red = 0xffa52c19.toInt()
    private val toggle = Switch(activity).apply {
        text = "速度と移動方向も記録"
        textSize = 17f
        minHeight = (48 * resources.displayMetrics.density).roundToInt()
        setTextColor(ink)
    }
    private val hint = TextView(activity).apply {
        textSize = 14f
        setTextColor(ink)
        text = off
    }
    val view = LinearLayout(activity).apply {
        orientation = LinearLayout.VERTICAL
        addView(toggle, LinearLayout.LayoutParams(-1, -2))
        addView(hint)
    }
    private var waiting = false
    private var prompt: AlertDialog? = null
    val awaitingDecision get() = waiting || prompt?.isShowing == true
    private var busy = false
    private var selected = false

    private var updating = false

    init {
        // A thumb drag changes the checked state without triggering a click.
        toggle.setOnCheckedChangeListener { _, enabled ->
            if (updating || busy || waiting) return@setOnCheckedChangeListener
            clear()
            if (enabled) explain()
        }
    }

    private fun showChecked(value: Boolean) {
        updating = true
        try { toggle.isChecked = value } finally { updating = false }
    }

    private fun explain() {
        prompt = AlertDialog.Builder(activity)
            .setTitle("この記録でGPSを使いますか？")
            .setMessage("正確な位置情報を使い、速度・移動方向・精度・経過時間を端末内に保存します。" +
                "緯度と経度は保存しません。画面を消しても記録する設定では消灯中も測位し、電池の消費が増えます。" +
                "ZIPには保存のたびに選んだ場合だけ含めます。")
            .setNegativeButton("キャンセル", null)
            .setPositiveButton("同意して許可を確認") { _, _ ->
                if (!busy) request()
            }.show()
    }

    private fun request() {
        if (activity.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED) {
            selectIfAvailable()
            return
        }
        waiting = true
        toggle.isEnabled = false
        try {
            activity.requestPermissions(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.ACCESS_COARSE_LOCATION), REQUEST)
        } catch (_: RuntimeException) {
            waiting = false
            clear("許可を確認できませんでした。モーションだけを記録します。")
        }
    }

    fun permissionResult() {
        if (!waiting || busy) return
        waiting = false
        selectIfAvailable()
    }

    private fun selectIfAvailable() {
        val reason = TravelCapture.unavailable(activity)
        if (reason != null) {
            val cause = if (reason == TravelState.DISABLED) "位置情報がオフです" else reason.message
            clear("$cause。モーションだけを記録します。")
            return
        }
        selected = true
        showChecked(true)
        toggle.isEnabled = true
        hint.setText(R.string.travel_selected)
        hint.setTextColor(ink)
    }

    private fun clear(problem: String? = null) {
        selected = false
        showChecked(false)
        toggle.isEnabled = !busy && !waiting
        hint.text = problem ?: off
        hint.setTextColor(if (problem == null) ink else red)
    }

    fun consume(): Boolean {
        val requested = selected && toggle.isChecked && !busy && !waiting
        clear()
        return requested
    }

    fun render(state: RecordingState) {
        val wasBusy = busy
        busy = state.active
        toggle.isEnabled = !busy && !waiting
        if (busy) {
            selected = false
            val pending = state.phase == Phase.STARTING
            showChecked(state.travelRequested && (pending || state.progress.usingGps))
            hint.setTextColor(if (state.travelRequested && !toggle.isChecked && !state.progress.resumableGps) red else ink)
            val text = if (state.travelRequested) state.progress.travel ?: "GPSを確認中" else off
            if (text != hint.text) hint.text = text
        } else if (wasBusy) {
            clear()
        }
    }

    fun leave() {
        dismiss()
        if (!busy && selected) clear()
    }

    fun dismiss() { prompt?.dismiss() }

    companion object { const val REQUEST = 3 }
}
