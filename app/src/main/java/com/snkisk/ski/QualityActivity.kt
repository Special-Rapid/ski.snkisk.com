package com.snkisk.ski

import android.app.Activity
import android.content.Intent
import android.graphics.Typeface
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.format.DateFormat
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.File
import java.util.Locale
import java.util.function.Consumer
import kotlin.math.roundToInt

class QualityActivity : Activity() {
    private val teal = 0xff00665f.toInt()
    private val ink = 0xff102e43.toInt()
    private val red = 0xffa52c19.toInt()
    private val leave = Consumer<RecordingState> { if (it.active) finish() }
    private lateinit var page: LinearLayout
    private var removal: ConfirmRemoval? = null
    private lateinit var transfer: MotionSave
    private lateinit var save: MotionSaveDialog

    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()

    private fun label(copy: String, size: Float = 15f, color: Int = ink, title: Boolean = false) {
        page.addView(TextView(this).apply {
            text = copy
            textSize = size
            setTextColor(color)
            if (title) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(if (title) 12 else 4), 0, dp(4))
        })
    }

    @Suppress("DEPRECATION")
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val retained = lastNonConfigurationInstance as? MotionSave
        val main = Handler(Looper.getMainLooper())
        transfer = retained ?: MotionSave(RecordingService.control, SessionHistory.io) { main.post(it) }
        if (retained == null && state?.getBoolean("externalPending") == true) transfer.lostRequest()
        save = MotionSaveDialog(this, transfer)
        page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(10), dp(22), dp(28))
        }
        val scroll = ScreenLayout.scroll(window, page)
        setContentView(scroll)
        label("記録品質を読み込んでいます")
        val name = intent.getStringExtra("session")
        SessionHistory.io.execute {
            val report = runCatching {
                require(name != null && name.startsWith("ski-session-") && File(name).name == name)
                val dir = File(filesDir, name)
                require(dir.isDirectory && dir.canonicalFile.parentFile == filesDir.canonicalFile)
                SessionQuality.read(dir)
            }.getOrNull()
            val screen = report?.let { ScreenOffHistory.read(it) }
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                page.removeAllViews()
                page.addView(Button(this).apply {
                    text = "履歴に戻る"
                    setTextColor(teal)
                    setBackgroundColor(0xffd9eeec.toInt())
                    minHeight = dp(48)
                    setOnClickListener { finish() }
                }, LinearLayout.LayoutParams(-1, -2))
                if (report == null) label("記録品質を読み込めません。", color = red)
                else showReport(report, screen)
                scroll.post { scroll.scrollTo(0, state?.getInt("scroll") ?: 0) }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        RecordingService.control.observe(leave)
    }

    override fun onResume() {
        super.onResume()
        save.start()
    }

    override fun onPause() {
        save.detach()
        super.onPause()
    }

    override fun onRetainNonConfigurationInstance(): Any = transfer

    override fun onDestroy() {
        if (!isChangingConfigurations) {
            if (transfer.stage == MotionSave.Stage.CHECKING) transfer.dismiss()
            else transfer.stop()
        }
        super.onDestroy()
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == MotionSaveDialog.REQUEST) save.result(resultCode, data)
    }

    override fun onStop() {
        removal?.dismiss()
        RecordingService.control.remove(leave)
        super.onStop()
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putBoolean("externalPending", transfer.externalPending)
        out.putInt("scroll", (page.parent as ScrollView).scrollY)
        super.onSaveInstanceState(out)
    }

    private fun showReport(report: SessionQuality, screen: ScreenOffHistory?) {
        val config = resources.configuration
        val separator = if (config.fontScale > 1.25f || config.screenWidthDp < 340) "\n" else "　"
        val saved = report.session
        label("記録品質", 28f, title = true)
        val stamp = DateFormat.format("MM/dd HH:mm:ss", saved.startMs)
        val reason = if (saved.reason.isEmpty()) "未完了" else MainActivity.resultLabel(saved.displayReason)
        label("$stamp$separator$reason")
        val rate = report.requestedHz?.let { "$it Hz" } ?: "不明"
        val total = if (report.consistent) "${saved.samples} 件" else "未確定"
        label("開始時の設定 $rate${separator}合計 $total", 17f, teal)
        if (report.rateChanges != null && report.rateChanges > 0) {
            label("頻度変更 ${report.rateChanges} 回${separator}最後の設定 ${report.finalRequestedHz} Hz", 16f, teal)
            label("実測頻度は全区間を合わせた平均です。")
        }
        if (report.pauses != null && report.pauses > 0 && report.pausedNs != null) {
            val seconds = String.format(Locale.ROOT, "%.1f", report.pausedNs / 1e9)
            label("一時停止 ${report.pauses} 回${separator}休止時間 $seconds 秒", 16f, teal)
            label("実測頻度と最大間隔から休止時間を除いています。")
        }
        if (!report.consistent) {
            label("終了情報と記録内容を照合できないため、集計は未確定です。", color = red)
            if (report.suggestRecovery) label(getString(R.string.recovery_hint))
        }
        if (report.needsClockReview) {
            if (report.hasOutsideTimes) {
                label("記録時間の範囲外に測定・受信時刻があります。該当するセンサーの頻度は表示しません。", color = red)
            }
            if (report.clockMismatch == true) {
                label("測定時刻が受信より1秒を超えて先のデータがあります。", color = red)
            } else if (report.hasEarlyReceipts) {
                label("受信が測定時刻より早いデータがあります。時刻の整合性は判定保留です。", color = red)
            }
            if ((report.clockShifts ?: 0) > 0) {
                label("端末の時計に1秒を超えるずれが ${report.clockShifts} 回ありました。", color = red)
            }
        }
        if (report.waveChoices().isNotEmpty()) {
            page.addView(Button(this).apply {
                text = "動きの波形を見る"
                setTextColor(0xffffffff.toInt())
                setBackgroundColor(teal)
                minHeight = dp(48)
                setOnClickListener {
                    startActivity(Intent(this@QualityActivity, WaveActivity::class.java)
                        .putExtra("session", saved.dir.name))
                }
            }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
        }
        if (saved.editable) {
            page.addView(save.action(saved), LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
        }
        screenHistory(screen, separator)
        recordingDetails(report, separator)
        if (saved.sessionId != null) {
            val confirmation = ConfirmRemoval(this, saved)
            removal = confirmation
            page.addView(confirmation.action, LinearLayout.LayoutParams(-1, -2).apply {
                topMargin = dp(14)
                bottomMargin = dp(10)
            })
        }
        label("センサー別の品質", 18f, title = true)
        label("測定間隔が250 msを超えた回数を表示します。実際に抜けた件数は分かりません。")
        for (row in report.streams) {
            page.addView(View(this).apply { setBackgroundColor(0xffc8dadd.toInt()) },
                LinearLayout.LayoutParams(-1, dp(1)).apply { topMargin = dp(14) })
            val state = when (row.registration) {
                "unselected" -> "未選択"
                "unsupported" -> "非搭載"
                "failed" -> "取得・登録失敗"
                "active" -> when (row.count) {
                    null -> "集計なし"
                    0L -> "受信なし"
                    else -> "${row.count} 件"
                }
                else -> "登録状態不明"
            }
            label("${row.sensor.label}　$state", 18f, if (row.needsReview) red else ink, true)
            if ((row.resumeFailures ?: 0) > 0) {
                label("再開時にセンサーを登録できませんでした（${row.resumeFailures} 回）。", color = red)
            } else if (row.pauseWarning) {
                label("一時停止の前後に受信の空きや時刻のずれがあります。", color = red)
            }
            if (row.count == null || row.count == 0L) continue
            val hz = row.measuredHz?.let { String.format(Locale.ROOT, "%.1f Hz", it) } ?: "算出不可"
            val frequency = when {
                row.outsideSession == true -> "記録範囲外の時刻あり"
                (row.earlyReceipts ?: 0) > 0 && row.measuredHz != null -> "参考値 $hz"
                else -> "実測 $hz"
            }
            label("$frequency${separator}最大間隔 ${milliseconds(row.maxIntervalNs)}")
            label("250 ms超 ${times(row.gaps)}${separator}逆転 ${times(row.reversals)}${separator}重複 ${times(row.duplicates)}")
            val delay = if (row.earlyReceipts == row.count) "該当なし" else milliseconds(row.maxDelayNs)
            label("最大受信遅延 $delay${separator}受信先行 ${times(row.earlyReceipts)}")
            if ((row.earlyReceipts ?: 0) > 0) {
                label("最大先行時間 ${milliseconds(row.maxEarlyNs)}", color = red)
            }
            if ((row.anomalies ?: 0) > 0) {
                label("記録時に注意を付けたデータ ${row.anomalies} 件", color = red)
            }
        }
    }

    private fun screenHistory(history: ScreenOffHistory?, separator: String) {
        label(getString(R.string.screen_history), 18f, title = true)
        if (history == null) {
            label(getString(R.string.screen_unverified))
            return
        }
        if (history.count == 0) {
            label(getString(R.string.screen_none))
        } else {
            val seconds = history.wholeSeconds
            val elapsed = when {
                seconds == 0L -> getString(R.string.screen_below_second)
                seconds < 60 -> getString(R.string.screen_seconds, seconds)
                else -> getString(R.string.screen_minutes, seconds / 60, seconds % 60)
            }
            label(getString(R.string.screen_longest, history.count, separator, elapsed), 17f, teal)
            label(getString(R.string.screen_source))
        }
        if (history.incomplete) label(getString(R.string.screen_partial), color = red)
    }

    private fun recordingDetails(report: SessionQuality, separator: String) {
        val gps = report.travelSize
        label("保存データ（圧縮前）", 18f, title = true)
        val standard = report.standardSize?.takeIf { it.count > 0 }
        label("標準 ${amount(standard)}${separator}GPS ${if (gps?.count == 0) "なし" else amount(gps)}")
        if (gps != null && gps.count > 0) {
            label("標準のZIPにGPSは含まれません。")
        }
        if (report.ambientSize?.count != 0) {
            label("照度・近接 ${amount(report.ambientSize)}（標準のZIPには含まれません）")
            if (report.ambientSize != null) {
                page.addView(save.action(report.session, ambient = true), LinearLayout.LayoutParams(-1, -2).apply {
                    topMargin = dp(6)
                    bottomMargin = dp(6)
                })
            }
        }
        label("タイトル、メモ、滑走条件は端末内にだけ残ります。")

        val settings = report.settings
        label("記録時の設定", 18f, title = true)
        label("アプリ版 ${settings.version ?: "不明"}${separator}ビルド ${settings.build ?: "不明"}")
        val display = when (settings.screenOff) {
            true -> "オン"
            false -> "オフ"
            null -> "不明"
        }
        label("画面を消しても記録　$display")
        val position = settings.position?.let { resources.getStringArray(R.array.positions)[it.ordinal] }
        val edge = settings.topEdge?.let { resources.getStringArray(R.array.top_edges)[it.ordinal] }
        val attachment = settings.attachment?.let { resources.getStringArray(R.array.attachments)[it.ordinal] }
        if (position == null && edge == null && attachment == null) {
            label("端末の収納　不明")
        } else if (settings.position == Position.UNKNOWN && settings.topEdge == TopEdge.UNKNOWN &&
            settings.attachment == Attachment.UNKNOWN) {
            label("端末の収納　未設定")
        } else {
            label("収納位置 ${position ?: "不明"}${separator}上端 ${edge ?: "不明"}${separator}固定状態 ${attachment ?: "不明"}")
        }
    }

    private fun amount(value: MotionArchive.StoredFiles?): String {
        val bytes = value?.bytes ?: return "不明"
        return when {
            bytes < 1024 -> "$bytes B"
            bytes < 1024 * 1024 -> String.format(Locale.ROOT, "%.1f KiB", bytes / 1024.0)
            else -> String.format(Locale.ROOT, "%.1f MiB", bytes / (1024.0 * 1024))
        }
    }

    private fun times(value: Long?) = value?.let { "$it 回" } ?: "不明"

    private fun milliseconds(ns: Long?) = when {
        ns == null -> "不明"
        ns in 1L..9999L -> "0.01 ms未満"
        else -> String.format(Locale.ROOT, "%.2f ms", ns / 1e6)
    }
}
