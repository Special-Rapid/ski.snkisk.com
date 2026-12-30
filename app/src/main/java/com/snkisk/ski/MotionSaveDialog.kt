package com.snkisk.ski

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Process
import android.provider.DocumentsContract
import android.text.format.DateFormat
import android.widget.Button
import com.snkisk.ski.MotionSave.Stage
import java.io.IOException
import java.io.OutputStream
import java.util.Locale
import java.util.UUID

internal class MotionSaveDialog(private val activity: QualityActivity, private val job: MotionSave) {
    private var dialog: AlertDialog? = null
    private var shown: Stage? = null

    fun action(saved: SavedSession, ambient: Boolean = false) = Button(activity).apply {
        setText(if (ambient) R.string.ambient_export else R.string.motion_export)
        setTextColor(0xff00665f.toInt())
        setBackgroundColor(0xffd9eeec.toInt())
        minHeight = (48 * resources.displayMetrics.density).toInt()
        setOnClickListener { job.inspect(saved, ambient) }
    }

    fun start() { job.observe(::render) }

    fun detach() {
        job.observe(null)
        dialog?.dismiss()
        dialog = null
        shown = null
    }

    private fun details(plan: MotionOnlyPlan): String {
        val stamp = DateFormat.format("yyyy/MM/dd HH:mm:ss", plan.session.startMs)
        val duration = plan.session.durationNs / 1_000_000_000
        val length = when {
            duration == 0L -> "1秒未満"
            duration < 60 -> duration.toString() + "秒"
            duration < 3600 -> String.format(Locale.JAPAN, "%d分%02d秒", duration / 60, duration % 60)
            else -> String.format(Locale.JAPAN, "%d時間%02d分%02d秒", duration / 3600, duration / 60 % 60, duration % 60)
        }
        val sensors = plan.counts.entries.joinToString("\n") { (sensor, count) ->
            sensor.label + String.format(Locale.JAPAN, "　%,d 件", count)
        }
        val exclusion = if (plan.excludedRotationRows == 0L) "" else
            String.format(Locale.JAPAN, "相対回転 %,d 件をすべて除きます。\n" +
                "姿勢を読み取れない値があります。元の値は標準のZIPで保存できます。\n\n", plan.excludedRotationRows)
        val included = if (exclusion.isEmpty()) sensors else "保存する測定\n$sensors"
        return "${exclusion}$stamp\n記録時間　$length\n\n$included\n\n" +
            "測定値と経過時間、精度、一時停止や頻度の変更を保存します。\n\n" +
            "記録日時、元のID、GPS、磁場、気圧、端末情報、区間、目印、タイトル、メモ、滑走条件は含めません。\n\n" +
            "動きから行動が分かることがあります。保存先には作成日時が残る場合があります。"
    }

    private fun progress(): String {
        val total = job.ambientPlan?.totalRows?.toLong() ?: requireNotNull(job.plan).samples
        if (job.completed == total) return "保存先への書き込みを終えています。"
        val unit = if (job.ambient) "行" else "件"
        return String.format(Locale.JAPAN, "変換済み　%,d / %,d $unit\n\n中止すると、保存先に不完全なファイルが残ることがあります。",
            job.completed, total)
    }

    private fun render() {
        if (activity.isFinishing || activity.isDestroyed) return
        val stage = job.stage
        if (shown == stage) {
            if (stage == Stage.WRITING) dialog?.setMessage(progress())
            return
        }
        shown = stage
        dialog?.dismiss()
        dialog = null
        val builder = AlertDialog.Builder(activity)
        val sensors = job.ambientPlan?.files?.keys?.joinToString("・") { it.label } ?: "照度・近接"
        val name = if (job.ambient) "${sensors}のZIP" else "動きのZIP"
        val excludeRotation = (job.plan?.excludedRotationRows ?: 0L) > 0
        val partial = "元の記録は端末に残っています。保存先に不完全なファイルが残っていないか確認してください。"
        when (stage) {
            Stage.IDLE, Stage.PICKING -> return
            Stage.CHECKING -> builder.setTitle("記録を確認中")
                .setNegativeButton("キャンセル") { _, _ -> job.dismiss() }
            Stage.CONFIRM -> {
                if (job.ambient) builder.setTitle("保存する${sensors}のデータ")
                    .setView(ambientConfirmation(activity, job))
                else builder.setTitle(if (excludeRotation) "相対回転を除きますか？" else "保存する動きのデータ")
                    .setMessage(details(requireNotNull(job.plan)))
                builder.setNegativeButton(if (job.ambient) "キャンセル" else "戻る") { _, _ -> job.dismiss() }
                    .setPositiveButton(if (excludeRotation) "除いて進む" else "保存先を選ぶ") { _, _ -> choose() }
            }
            Stage.WRITING -> builder.setTitle("${name}を保存中").setMessage(progress())
                .setCancelable(false).setNegativeButton("保存を中止") { _, _ -> job.stop() }
            Stage.STOPPING -> builder.setTitle("保存を中止しています").setCancelable(false)
            Stage.SAVED -> {
                val partialData = job.ambientPlan?.partial == true
                builder.setTitle(if (partialData) "確認できた部分を保存しました" else "${name}を保存しました")
                val details = when {
                    excludeRotation -> "相対回転は含めていません。元の値は履歴から標準のZIPで保存できます。"
                    !job.ambient -> "記録日時や区間も保管するには、履歴から標準のZIPを保存してください。"
                    job.paired -> "同じ記録の標準ZIPとPCで照合できます。"
                    else -> "標準ZIPとの照合情報は含めていません。"
                }
                builder.setMessage("元の記録は端末に残っています。$details")
            }
            Stage.CANCELLED -> builder.setTitle("保存を中止しました").setMessage(partial)
            Stage.UNAVAILABLE -> builder.setTitle("${name}を作れません").setMessage(when {
                job.ambient -> "保存できる照度・近接のデータが見つかりません。履歴から記録を選び直してください。"
                job.plan?.counts?.isEmpty() == true -> "相対回転に姿勢を読み取れない値があり、ほかに保存できる動きがありません。履歴から標準のZIPを保存してください。"
                else -> "記録の終了状態、件数、時刻を確認できませんでした。履歴で記録を確認し、必要なら標準のZIPを保存してください。"
            })
            Stage.CHANGED -> builder.setTitle("記録を再確認できませんでした")
                .setMessage("書き込みを始める前に中止しました。保存先に空のファイルが残っていないか確認し、履歴から記録を選び直してください。")
            Stage.FAILED -> builder.setTitle("${name}を保存できませんでした")
                .setMessage("記録の内容と保存先の空き容量を確認してください。\n\n$partial")
            Stage.INTERRUPTED -> builder.setTitle("保存結果を確認できません").setMessage(partial)
        }
        if (stage !in setOf(Stage.CHECKING, Stage.CONFIRM, Stage.WRITING, Stage.STOPPING)) {
            builder.setPositiveButton("閉じる") { _, _ -> job.dismiss() }
        }
        builder.setOnCancelListener { job.dismiss() }
        dialog = builder.show()
    }

    @Suppress("DEPRECATION")
    private fun choose() {
        if (!job.pick()) return
        try {
            val prefix = if (job.ambient) "ski-ambient-" else "ski-motion-"
            val filename = prefix + UUID.randomUUID() + ".zip"
            activity.startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE).setType("application/zip")
                .putExtra(Intent.EXTRA_TITLE, filename), REQUEST)
        } catch (_: RuntimeException) {
            job.pickerFailed()
        }
    }

    fun result(result: Int, data: Intent?) {
        if (job.stage != Stage.PICKING) return
        if (result != Activity.RESULT_OK) return job.dismiss()
        val target = data?.data ?: return job.pickerFailed()
        val app = activity.applicationContext
        job.write { open(app, target) }
    }

    companion object {
        const val REQUEST = 41
        private fun open(app: Context, target: Uri): OutputStream {
            val granted = app.checkUriPermission(target, Process.myPid(), Process.myUid(),
                Intent.FLAG_GRANT_WRITE_URI_PERMISSION) == PackageManager.PERMISSION_GRANTED
            require(ExportTarget.accepts(target.scheme, target.authority,
                DocumentsContract.isDocumentUri(app, target), granted))
            return app.contentResolver.openOutputStream(target, "wt") ?: throw IOException()
        }
    }
}
