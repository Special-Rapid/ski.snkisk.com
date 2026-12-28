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
import android.view.inputmethod.EditorInfo
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import java.util.function.Consumer
import kotlin.math.roundToInt

class NoteActivity : Activity() {
    private data class Draft(
        val revision: Int, val title: String, val memo: String, val conditions: SkiConditions, val expanded: Boolean
    )
    private val ink = 0xff102e43.toInt()
    private val teal = 0xff00665f.toInt()
    private val red = 0xffa52c19.toInt()
    private val leave = Consumer<RecordingState> { if (it.active) finish() }
    private lateinit var page: LinearLayout
    private var draft: (() -> Draft)? = null
    private var confirmation: AlertDialog? = null

    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()

    private fun label(copy: String, size: Float = 16f, color: Int = ink) =
        TextView(this).apply {
            text = copy
            textSize = size
            setTextColor(color)
            setPadding(0, dp(8), 0, dp(4))
            page.addView(this)
        }

    private fun edit(name: String, initial: String, limit: Int, multiline: Boolean): EditText {
        val heading = label(name).apply { setTypeface(null, Typeface.BOLD) }
        return EditText(this).apply {
            id = View.generateViewId()
            heading.labelFor = id
            setTextColor(ink)
            setHintTextColor(0xff446273.toInt())
            textSize = 17f
            minHeight = dp(52)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or
                (if (multiline) InputType.TYPE_TEXT_FLAG_MULTI_LINE else 0)
            if (multiline) {
                minLines = 4
                gravity = android.view.Gravity.TOP or android.view.Gravity.START
            } else {
                setSingleLine()
            }
            filters = arrayOf(InputFilter.LengthFilter(limit))
            // Rotation uses the in-memory draft. Keep free text out of saved state.
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            imeOptions = imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            setText(initial)
            page.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
    }

    private fun action(copy: String, primary: Boolean = false, color: Int = teal, run: () -> Unit) {
        page.addView(Button(this).apply {
            text = copy
            textSize = 16f
            setTextColor(if (primary) Color.WHITE else color)
            setBackgroundColor(if (primary) teal else 0xffd9eeec.toInt())
            minHeight = dp(50)
            setOnClickListener { run() }
        }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
    }

    private class ConditionFields(val read: () -> SkiConditions, val expanded: () -> Boolean)

    private fun conditions(initial: SkiConditions, wasExpanded: Boolean): ConditionFields {
        var expanded = wasExpanded
        val toggle = Button(this).apply {
            textSize = 16f
            setTextColor(teal)
            setBackgroundColor(0xffd9eeec.toInt())
            minHeight = dp(50)
            page.addView(this, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        }
        val first = page.childCount
        label("すべて任意です。記録全体の主な条件を選び、途中で変わったことはメモに残せます。", 15f)
        val area = edit("スキー場", initial.area, SkiConditions.LIMIT, false)
        val course = edit("コース", initial.course, SkiConditions.LIMIT, false)

        fun <T> choice(name: String, values: List<T>, selected: T, display: (T) -> String): Spinner {
            val heading = label(name).apply { setTypeface(null, Typeface.BOLD) }
            return Spinner(this).apply {
                id = View.generateViewId()
                heading.labelFor = id
                isSaveEnabled = false
                importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
                minimumHeight = dp(48)
                adapter = ArrayAdapter(context, android.R.layout.simple_spinner_item, values.map(display)).apply {
                    setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
                }
                setSelection(values.indexOf(selected))
                page.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
        }
        val grade = choice("斜面の難易度", SlopeGrade.entries, initial.grade) { it.label }
        val surface = choice("雪質", SnowSurface.entries, initial.surface) { it.label }
        val weather = choice("天候", SkiWeather.entries, initial.weather) { it.label }
        val crowding = choice("混雑", Crowding.entries, initial.crowding) { it.label }
        val skis = edit("スキー板", initial.skis, SkiConditions.LIMIT, false)
        fun read() = SkiConditions(
            area.text.toString(), course.text.toString(), skis.text.toString(),
            SlopeGrade.entries[grade.selectedItemPosition], SnowSurface.entries[surface.selectedItemPosition],
            SkiWeather.entries[weather.selectedItemPosition], Crowding.entries[crowding.selectedItemPosition]
        )
        action("滑走条件の入力を消す", color = red) {
            confirmation = AlertDialog.Builder(this)
                .setTitle("滑走条件の入力を消しますか？")
                .setMessage("タイトルとメモは残ります。保存するまで記録には反映されません。")
                .setNegativeButton("キャンセル", null)
                .setPositiveButton("入力を消す") { _, _ ->
                    listOf(area, course, skis).forEach { it.text.clear() }
                    listOf(grade, surface, weather, crowding).forEach { it.setSelection(0) }
                }.show()
        }
        val end = page.childCount
        fun update() {
            toggle.text = when {
                expanded -> "滑走条件を閉じる"
                read().empty -> "滑走条件を追加"
                else -> "滑走条件を編集"
            }
            for (i in first until end) page.getChildAt(i).visibility = if (expanded) View.VISIBLE else View.GONE
        }
        update()
        toggle.setOnClickListener {
            expanded = !expanded
            update()
        }
        return ConditionFields(::read) { expanded }
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(12), dp(24), dp(24))
        }
        setContentView(ScreenLayout.scroll(window, page))
        label("メモと滑走条件を読み込んでいます")
        val name = intent.getStringExtra("session")
        val restored = lastNonConfigurationInstance as? Draft
        if (restored != null) draft = { restored }
        SessionHistory.io.execute {
            val result = runCatching {
                val session = SessionHistory.list(filesDir).first { it.dir.name == name }
                session to SessionNotes(noBackupFilesDir).read(session)
            }
            runOnUiThread {
                if (isDestroyed || isFinishing) return@runOnUiThread
                page.removeAllViews()
                val data = result.getOrNull()
                if (data == null) {
                    label("メモと滑走条件を読み込めません。記録は変更していません。", color = red)
                    action("履歴に戻る") { finish() }
                    return@runOnUiThread
                }
                show(data.first, data.second, restored)
            }
        }
    }

    private fun show(session: SavedSession, saved: SessionNote, restored: Draft?) {
        val current = restored?.takeIf { it.revision == saved.revision }
        label("メモと滑走条件", 26f).setTypeface(null, Typeface.BOLD)
        label(DateFormat.format("MM/dd HH:mm:ss", session.startMs).toString(), color = teal)
        label("端末内に保存し、ZIPには含めません。")
        val title = edit("タイトル（60文字まで）", current?.title ?: saved.title, SessionNote.TITLE_LIMIT, false)
        title.hint = "例　午前の練習"
        val memo = edit("メモ（1,500文字まで）", current?.memo ?: saved.memo, SessionNote.MEMO_LIMIT, true)
        memo.hint = "例　雪質や端末の固定方法"
        val fields = conditions(current?.conditions ?: saved.conditions, current?.expanded ?: false)
        draft = {
            Draft(saved.revision, title.text.toString(), memo.text.toString(), fields.read(), fields.expanded())
        }
        val status = label("", 15f, red).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = View.GONE
        }
        if (restored != null && current == null) {
            status.setTextColor(teal)
            status.text = "新しく保存された内容を表示しています。"
            status.visibility = View.VISIBLE
        }

        fun persist(nextTitle: String, nextMemo: String, conditions: SkiConditions) {
            for (i in 0 until page.childCount) page.getChildAt(i).isEnabled = false
            SessionHistory.io.execute {
                val result = runCatching {
                    SessionNotes(noBackupFilesDir).save(session, saved, nextTitle, nextMemo, conditions)
                }
                runOnUiThread {
                    if (isDestroyed || isFinishing) return@runOnUiThread
                    if (result.isSuccess) {
                        finish()
                    } else {
                        for (i in 0 until page.childCount) page.getChildAt(i).isEnabled = true
                        status.setTextColor(red)
                        status.text = "保存できませんでした。履歴からもう一度開き、内容を確認してください。"
                        status.visibility = View.VISIBLE
                    }
                }
            }
        }

        fun confirmRemoval() {
            confirmation = AlertDialog.Builder(this)
                .setTitle("タイトル、メモ、滑走条件をすべて削除しますか？")
                .setMessage("センサー記録と区間は残ります。")
                .setNegativeButton("キャンセル", null)
                .setPositiveButton("削除") { _, _ -> persist("", "", SkiConditions()) }
                .show()
        }

        action("保存して履歴に戻る", primary = true) {
            val value = checkNotNull(draft).invoke()
            if (value.title.isBlank() && value.memo.isBlank() && value.conditions.empty) {
                if (saved.empty) finish() else confirmRemoval()
            } else persist(value.title, value.memo, value.conditions)
        }
        action("キャンセル") { finish() }
        if (!saved.empty) action("メモと滑走条件をすべて削除", color = red) { confirmRemoval() }
    }

    override fun onRetainNonConfigurationInstance(): Any? = draft?.invoke()

    override fun onStart() {
        super.onStart()
        RecordingService.control.observe(leave)
    }

    override fun onStop() {
        RecordingService.control.remove(leave)
        super.onStop()
    }

    override fun onDestroy() {
        confirmation?.dismiss()
        super.onDestroy()
    }
}
