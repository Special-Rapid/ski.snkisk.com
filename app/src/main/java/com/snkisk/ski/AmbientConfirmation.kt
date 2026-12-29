package com.snkisk.ski

import android.content.Context
import android.text.format.DateFormat
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale
import kotlin.math.roundToInt

/** The pairing choice belongs only to this confirmation, including screen rotations. */
internal fun ambientConfirmation(context: Context, job: MotionSave): ScrollView {
    val plan = requireNotNull(job.ambientPlan)
    val session = requireNotNull(job.session)
    fun dp(n: Int) = (n * context.resources.displayMetrics.density).roundToInt()
    val content = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(24), dp(12), dp(24), dp(4))
    }
    fun note(copy: String, warning: Boolean = false) {
        content.addView(TextView(context).apply {
            text = copy
            textSize = 16f
            setTextColor(if (warning) 0xffa52c19.toInt() else 0xff102e43.toInt())
            setPadding(0, 0, 0, dp(10))
        })
    }
    note(DateFormat.format("yyyy/MM/dd HH:mm:ss", session.startMs).toString())
    for ((kind, part) in plan.files) {
        val status = when (part.state) {
            "stopped" -> if (part.samples == 0) "受信なし" else "記録終了"
            "limit" -> "上限に到達"
            "partial" -> "確認できた部分のみ"
            "unsupported" -> "端末で未対応"
            "registration_failed" -> "登録できず"
            "overloaded" -> "処理が追いつかず終了"
            else -> "異常終了"
        }
        note(String.format(Locale.JAPAN, "%s　%,d 件（%s）", kind.label, part.samples, status),
            part.state != "stopped" || part.samples == 0)
    }
    if (plan.partial) note("途中で読み取れなくなった項目は、それ以降の行を含めません。", true)
    note("測定値、精度、経過時間と一時停止などの状態を保存します。")
    note("動き、GPS、記録日時、元のID、端末情報、目印、区間、メモや滑走条件は含めません。")
    if (job.canPair) {
        content.addView(CheckBox(context).apply {
            setText(R.string.ambient_pair)
            textSize = 16f
            setTextColor(0xff00665f.toInt())
            minHeight = dp(48)
            isChecked = job.paired
            setOnCheckedChangeListener { _, checked -> job.pair(checked) }
        })
        note("オンにすると、元の記録のIDを知っている人が、同じ記録かどうかを確かめられます。")
    } else {
        note("元の記録のIDまたは終了状態を確認できないため、標準ZIPとの照合はできません。")
    }
    note("測定値の変化から行動が分かる場合があります。保存先には作成日時が残ることがあります。")
    return ScrollView(context).apply { addView(content) }
}
