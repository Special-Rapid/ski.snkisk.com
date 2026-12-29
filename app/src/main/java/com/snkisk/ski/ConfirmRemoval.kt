package com.snkisk.ski

import android.app.AlertDialog
import android.content.DialogInterface
import android.text.format.DateFormat
import android.widget.Button
import android.widget.Toast
import java.util.Locale

/** Preview first and bind the destructive action to the snapshot that was displayed. */
internal class ConfirmRemoval(private val activity: QualityActivity, private val saved: SavedSession) {
    private val control = RecordingService.control
    private var dialog: AlertDialog? = null
    private var generation = 0
    private val warning = 0xffa52c19.toInt()

    val action = Button(activity).apply {
        text = "この記録を端末から削除"
        setTextColor(warning)
        setBackgroundColor(0xffffe7df.toInt())
        minHeight = (48 * resources.displayMetrics.density).toInt()
        setOnClickListener { load() }
    }

    fun dismiss() {
        generation++
        dialog?.dismiss()
        dialog = null
        action.isEnabled = true
    }

    private fun message(text: String) {
        Toast.makeText(activity.applicationContext, text, Toast.LENGTH_LONG).show()
    }

    private fun load() {
        if (control.state.active || control.state.removing || dialog != null) return
        action.isEnabled = false
        val ticket = ++generation
        SessionHistory.io.execute {
            val preview = runCatching {
                SessionRemoval(activity.filesDir, activity.noBackupFilesDir).preview(saved)
            }.getOrNull()
            activity.runOnUiThread {
                if (ticket != generation || activity.isFinishing || activity.isDestroyed) return@runOnUiThread
                action.isEnabled = true
                if (control.state.active || control.state.removing || !activity.hasWindowFocus()) return@runOnUiThread
                if (preview == null) message("記録の内容を確認できません。履歴から開き直してください。")
                else confirm(preview)
            }
        }
    }

    private fun confirm(preview: SessionRemoval.Preview) {
        val stamp = DateFormat.format("yyyy/MM/dd HH:mm:ss", saved.startMs)
        val included = buildList {
            add("センサー記録")
            if (saved.hasTravel) add("GPSの記録")
            if (preview.hasAmbient) add("照度・近接の記録")
            if (preview.hasIntervals) add("区間と変更履歴")
            if (preview.hasNote) add(if (preview.note == null) "読み込めないメモ・滑走条件" else "タイトルとメモ")
            if (preview.hasConditions) add("滑走条件")
            if (preview.hasMarkers) add("目印")
        }
        val size = if (preview.bytes < 1024 * 1024) "1 MiB未満"
            else String.format(Locale.ROOT, "約%.1f MiB", preview.bytes / 1048576.0)
        val detail = buildString {
            preview.title?.let { appendLine(it) }
            appendLine("$stamp　$size")
            appendLine()
            appendLine(included.joinToString("、") + "を端末から削除します。元に戻せません。")
            appendLine()
            append("保存先に書き出したZIPは残ります。必要なデータを退避したか確認してください。")
        }
        dialog = AlertDialog.Builder(activity)
            .setTitle("この記録を削除しますか？")
            .setMessage(detail)
            .setNegativeButton("キャンセル", null)
            .setPositiveButton("削除する") { _, _ -> remove(preview) }
            .setOnDismissListener { dialog = null }
            .show().apply { getButton(DialogInterface.BUTTON_POSITIVE).setTextColor(warning) }
    }

    private fun remove(preview: SessionRemoval.Preview) {
        if (activity.isFinishing || activity.isDestroyed || !control.beginRemoval()) return
        action.isEnabled = false
        action.text = "削除中"
        SessionHistory.io.execute {
            val result = runCatching {
                SessionRemoval(activity.filesDir, activity.noBackupFilesDir).remove(preview)
            }.getOrDefault(SessionRemoval.Result.UNCHANGED)
            activity.runOnUiThread {
                control.finishRemoval(saved.dir.name.takeUnless { result == SessionRemoval.Result.UNCHANGED })
                message(when (result) {
                    SessionRemoval.Result.UNCHANGED -> "削除できませんでした。履歴で記録を確認してください。"
                    SessionRemoval.Result.PENDING_CLEANUP -> "削除が未完了です。履歴を開くと再試行します。"
                    SessionRemoval.Result.REMOVED -> "端末から記録を1件削除しました。"
                })
                if (!activity.isDestroyed) activity.finish()
            }
        }
    }
}
