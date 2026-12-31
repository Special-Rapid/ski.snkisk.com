package com.snkisk.ski

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Color
import android.graphics.Typeface
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.function.Consumer
import kotlin.math.roundToInt

/** Only an explicit choice opens the document picker. Nothing is preselected on the next export. */
internal object StandardExportDialog {
    @JvmStatic
    fun show(activity: Activity, session: SavedSession, record: String, choose: Consumer<Boolean>): AlertDialog {
        fun dp(value: Int) = (value * activity.resources.displayMetrics.density).roundToInt()
        val ink = 0xff102e43.toInt()
        val teal = 0xff00665f.toInt()
        val content = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(12), dp(22), dp(8))
        }
        val dialog = AlertDialog.Builder(activity)
            .setTitle("ZIPの保存")
            .setView(ScrollView(activity).apply { addView(content) })
            .setNegativeButton("キャンセル", null)
            .create()

        fun note(copy: String, heading: Boolean = false) {
            content.addView(TextView(activity).apply {
                text = copy
                textSize = if (heading) 16f else 15f
                setTextColor(ink)
                if (heading) typeface = Typeface.DEFAULT_BOLD
                setPadding(0, dp(4), 0, dp(6))
            })
        }

        // Stack both choices inside the scroll area, even with a large system font.
        fun action(title: String, gps: Boolean) {
            content.addView(Button(activity).apply {
                text = title
                isAllCaps = false
                textSize = 16f
                minHeight = dp(48)
                setTextColor(if (gps) teal else Color.WHITE)
                setBackgroundColor(if (gps) 0xffd9eeec.toInt() else teal)
                setOnClickListener {
                    if (dialog.isShowing) {
                        dialog.dismiss()
                        choose.accept(gps)
                    }
                }
            }, LinearLayout.LayoutParams(-1, -2).apply {
                topMargin = dp(6)
                bottomMargin = dp(8)
            })
        }

        note(record, heading = true)
        if (session.hasTravel) {
            note("GPSは下の「GPSも追加」を選んだときだけ保存します。")
        }
        note("標準のZIPには測定値、記録日時とID、端末の収納方法や状態、終了操作が入ります。記録にない項目は省きます。区間を編集した場合は、変更前や削除した区間も含みます。")
        val excluded = if (session.hasTravel) "照度、近接" else "GPS、照度、近接"
        note("タイトル、メモ、滑走条件、目印、${excluded}は含みません。")
        if (session.editable) {
            note("動きだけを保存するには、キャンセルして履歴の「記録品質を見る」を開いてください。")
        }
        note("保存先によってはクラウドに同期されます。")
        action("標準で保存", gps = false)
        if (session.hasTravel) {
            note("GPSを追加すると、記録された速度・移動方向・精度・経過時間と測位状態も入ります。緯度と経度は含みません。")
            action("GPSも追加", gps = true)
        }
        dialog.show()
        return dialog
    }
}
