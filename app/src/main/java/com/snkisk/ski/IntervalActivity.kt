package com.snkisk.ski

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.text.format.DateFormat
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import java.util.Locale
import java.util.function.Consumer
import kotlin.math.roundToInt

class IntervalActivity : Activity() {
    private val teal = 0xff00665f.toInt()
    private val ink = 0xff102e43.toInt()
    private val red = 0xffa52c19.toInt()
    private val kinds by lazy { resources.getStringArray(R.array.interval_kind) }
    private val confidence by lazy { resources.getStringArray(R.array.interval_confidence) }
    private val stopEditing = Consumer<RecordingState> { if (it.active) finish() }
    private lateinit var page: LinearLayout
    private lateinit var session: SavedSession
    private lateinit var log: IntervalLog
    private var markers: List<Long>? = emptyList()
    private var markerChoices: AlertDialog? = null
    private var form: AlertDialog? = null
    private var confirmation: AlertDialog? = null
    private var draft: (() -> Bundle)? = null
    private var loading: Bundle? = null
    private var saving = false

    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()

    private fun column() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(24), dp(12), dp(24), dp(20))
    }

    private fun LinearLayout.label(copy: String, size: Float = 16f, color: Int = ink) =
        TextView(context).also {
            it.text = copy
            it.textSize = size
            it.setTextColor(color)
            it.setPadding(0, dp(8), 0, dp(6))
            addView(it)
        }

    private fun LinearLayout.action(copy: String, primary: Boolean = false, run: () -> Unit) =
        Button(context).also {
            it.text = copy
            it.isAllCaps = false
            it.setSingleLine(false)
            it.textSize = 16f
            it.setTextColor(if (primary) Color.WHITE else teal)
            it.setBackgroundColor(if (primary) teal else 0xffd9eeec.toInt())
            it.minHeight = dp(50)
            it.setPadding(dp(8), dp(8), dp(8), dp(8))
            it.setOnClickListener { run() }
            addView(it, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
        }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        page = column()
        @Suppress("DEPRECATION")
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
        setContentView(ScrollView(this).apply {
            setBackgroundColor(0xfff1f7fa.toInt())
            @Suppress("DEPRECATION")
            setOnApplyWindowInsetsListener { v, insets ->
                v.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                insets
            }
            addView(page)
        })
        page.label("区間を読み込んでいます")
        val name = intent.getStringExtra("session")
        loading = state?.getBundle("draft")
        SessionHistory.io.execute {
            val result = runCatching {
                val saved = SessionHistory.list(filesDir).first { it.dir.name == name }
                val times = runCatching { SessionMarkers(noBackupFilesDir).read(saved) }.getOrNull()
                Triple(saved, IntervalStore.read(saved), times)
            }
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                val data = result.getOrNull()
                if (data == null) {
                    page.removeAllViews()
                    page.label("区間を読み込めません。記録は変更していません。", color = red)
                    page.action("履歴に戻る") { finish() }
                    return@runOnUiThread
                }
                session = data.first
                log = data.second
                markers = data.third
                val restored = loading
                loading = null
                val changed = restored != null && restored.getInt("revision") != log.revision
                display(if (changed) "最新の区間を読み込みました。" else "")
                if (restored != null && !changed) {
                    edit(restored.getInt("id").takeIf { it > 0 }, restored)
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        RecordingService.control.observe(stopEditing)
    }

    override fun onStop() {
        RecordingService.control.remove(stopEditing)
        super.onStop()
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putBundle("draft", draft?.invoke() ?: loading)
        super.onSaveInstanceState(out)
    }

    override fun onDestroy() {
        markerChoices?.dismiss()
        confirmation?.dismiss()
        form?.dismiss()
        super.onDestroy()
    }

    private fun duration() = String.format(Locale.ROOT, "%.2f", log.durationNs / 1e9)

    private fun display(note: String) {
        page.removeAllViews()
        val stamp = DateFormat.format("MM/dd HH:mm:ss", session.startMs)
        page.label("記録開始　$stamp", 15f, teal)
        page.label("区間を編集", 28f).setTypeface(null, Typeface.BOLD)
        page.label("記録時間　約 ${duration()} 秒", 17f)
        page.label("安全な場所で停止してから、行動や滑り方を入力してください。区間は重ねて指定できます。")
        page.label("本人の申告として保存します。削除した区間も変更履歴に残り、ZIPに含まれます。", 15f)
        val times = markers
        if (times == null) page.label(getString(R.string.mark_unavailable), color = red)
        else if (times.isNotEmpty()) page.label(getString(R.string.mark_history, times.size), color = teal)
        if (note.isNotEmpty()) page.label(note, color = teal).announceForAccessibility(note)
        page.action("区間を追加", true) { edit(null) }
        val entries = log.current.values.sortedBy { it.value!!.startNs }
        page.label("登録済み　${entries.size} 件", 19f).setTypeface(null, Typeface.BOLD)
        for (entry in entries) {
            val span = entry.value!!
            val end = if (span.endNs == log.durationNs) "末尾" else "${Interval.seconds(span.endNs)} 秒"
            val range = "${Interval.seconds(span.startNs)} 秒 〜 $end"
            val kind = kinds[span.kind.ordinal]
            page.action("$range\n$kind　確信度　${confidence[span.confidence.ordinal]}") { edit(entry.id) }
                .contentDescription = "$range　$kind　確信度 ${confidence[span.confidence.ordinal]}　編集"
        }
        page.action("履歴に戻る") { finish() }
    }

    private fun LinearLayout.offerMarkers(title: Int, field: EditText) {
        val times = markers?.takeIf { it.isNotEmpty() } ?: return
        action(getString(title)) {
            if (markerChoices != null || saving) return@action
            val labels = times.mapIndexed { index, t ->
                getString(R.string.mark_choice, index + 1, Interval.seconds(t))
            }.toTypedArray()
            markerChoices = AlertDialog.Builder(this@IntervalActivity)
                .setTitle(title)
                .setItems(labels) { _, index ->
                    field.setText(Interval.seconds(times[index]))
                    field.setSelection(field.length())
                }
                .setNegativeButton("キャンセル", null)
                .setOnDismissListener { markerChoices = null }
                .show()
        }
    }

    private fun edit(id: Int?, restored: Bundle? = null) {
        if (form != null || saving || RecordingService.control.state.active) return
        val original = id?.let { log.current.getValue(it).value }
        val fields = column()
        fun time(title: String, initial: String): EditText {
            val label = fields.label(title)
            return EditText(this).apply {
                this.id = View.generateViewId()
                label.labelFor = this.id
                inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
                setSingleLine()
                filters = arrayOf(InputFilter.LengthFilter(20))
                setText(initial)
                setSelectAllOnFocus(true)
                fields.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
        }
        fun picker(title: String, values: Array<String>, index: Int): Spinner {
            val label = fields.label(title)
            return Spinner(this).apply {
                this.id = View.generateViewId()
                label.labelFor = this.id
                minimumHeight = dp(48)
                adapter = ArrayAdapter(context, android.R.layout.simple_spinner_item, values).apply {
                    setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
                }
                setSelection(index)
                fields.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
        }
        val last = Interval.seconds(log.durationNs)
        val start = time("開始（記録開始からの秒数）",
            restored?.getString("start") ?: Interval.seconds(original?.startNs ?: 0))
        fields.offerMarkers(R.string.mark_start, start)
        val initialEnd = original?.endNs?.takeIf { it != log.durationNs }?.let { Interval.seconds(it) }
        val end = time("終了（秒・空欄なら記録の末尾）",
            restored?.getString("end") ?: initialEnd.orEmpty())
        end.hint = "末尾まで（約 ${duration()} 秒）"
        fields.offerMarkers(R.string.mark_end, end)
        val kind = picker("行動・滑り方", kinds,
            restored?.getInt("kind") ?: (original?.kind ?: IntervalKind.UNKNOWN).ordinal)
        val certainty = picker("確信度", confidence,
            restored?.getInt("confidence") ?: (original?.confidence ?: Confidence.UNKNOWN).ordinal)
        val error = fields.label("", 15f, red).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = View.GONE
        }
        draft = {
            Bundle().apply {
                putInt("revision", log.revision)
                putInt("id", id ?: 0)
                putString("start", start.text.toString())
                putString("end", end.text.toString())
                putInt("kind", kind.selectedItemPosition)
                putInt("confidence", certainty.selectedItemPosition)
            }
        }
        val builder = AlertDialog.Builder(this)
            .setTitle(if (id == null) "区間を追加" else "区間を編集")
            .setView(ScrollView(this).apply { addView(fields) })
            .setNegativeButton("キャンセル", null)
            .setPositiveButton("保存", null)
            .setOnDismissListener {
                draft = null
                form = null
            }
        if (id != null) builder.setNeutralButton("削除", null)
        val dialog = builder.show()
        form = dialog
        val save = dialog.getButton(AlertDialog.BUTTON_POSITIVE)
        val delete = dialog.getButton(AlertDialog.BUTTON_NEUTRAL)
        fun commit(value: Interval?) {
            if (saving || RecordingService.control.state.active) return
            saving = true
            save.isEnabled = false
            delete.isEnabled = false
            delete.setTextColor(save.textColors)
            dialog.getButton(AlertDialog.BUTTON_NEGATIVE).isEnabled = false
            dialog.setCanceledOnTouchOutside(false)
            dialog.setCancelable(false)
            val expected = log
            SessionHistory.io.execute {
                val result = runCatching { IntervalStore.save(session, expected, id, value) }
                runOnUiThread {
                    if (isDestroyed || isFinishing) return@runOnUiThread
                    saving = false
                    val saved = result.getOrNull()
                    if (saved == null) {
                        error.text = "保存できませんでした。履歴から開き直して確認してください。"
                        error.visibility = View.VISIBLE
                        dialog.setCancelable(true)
                        dialog.getButton(AlertDialog.BUTTON_NEGATIVE).isEnabled = true
                        error.post {
                            error.requestRectangleOnScreen(android.graphics.Rect(0, 0, error.width, error.height))
                        }
                    } else {
                        draft = null
                        dialog.dismiss()
                        log = saved
                        display(if (value == null) "区間を削除しました。" else "区間を保存しました。")
                    }
                }
            }
        }
        save.setOnClickListener {
            val from = Interval.parseNs(start.text.toString())
            val to = if (end.text.isBlank()) log.durationNs else Interval.parseNs(end.text.toString())
            start.error = null
            end.error = null
            fun invalid(field: EditText, copy: String) {
                field.requestFocus()
                field.error = copy
            }
            when {
                from == null || from >= log.durationNs -> invalid(start, "0以上、$last 秒未満で入力してください。")
                to == null || to > log.durationNs -> invalid(end, "$last 秒以内で入力してください。")
                from >= to -> invalid(end, "開始より後の時刻を入力してください。")
                else -> commit(Interval(from, to, IntervalKind.entries[kind.selectedItemPosition],
                    Confidence.entries[certainty.selectedItemPosition]))
            }
        }
        if (id != null) {
            delete.setTextColor(red)
            delete.setOnClickListener {
                confirmation = AlertDialog.Builder(this)
                    .setTitle("この区間を削除しますか？")
                    .setMessage("元の記録は残ります。削除した区間もZIPの変更履歴に含まれます。")
                    .setNegativeButton("キャンセル", null)
                    .setPositiveButton("削除") { _, _ -> commit(null) }.show()
            }
        }
    }
}
