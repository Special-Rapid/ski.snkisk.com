package com.snkisk.ski

import android.app.Activity
import android.graphics.Typeface
import android.os.Bundle
import android.text.format.DateFormat
import android.widget.Button
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import java.io.File
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.function.Consumer
import kotlin.math.abs
import kotlin.math.roundToInt

class WaveActivity : Activity() {
    private val ink = 0xff102e43.toInt()
    private val teal = 0xff00665f.toInt()
    private val pale = 0xffd9eeec.toInt()
    private val warning = 0xffa52c19.toInt()
    private val colors = intArrayOf(teal, 0xff1f5491.toInt(), 0xffa33f1a.toInt())
    private lateinit var body: LinearLayout
    private lateinit var top: LinearLayout
    private lateinit var graph: LinearLayout
    private var sensor: MotionSensors? = null
    private var section = -1
    private val reader = Executors.newSingleThreadExecutor()
    private var work: Future<*>? = null
    private var generation = 0
    private val leave = Consumer<RecordingState> {
        if (it.active) {
            cancel()
            finish()
        }
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()
    private fun seconds(t: Long) = String.format(Locale.ROOT, "%.3f", t / 1e9).trimEnd('0').trimEnd('.')
    private fun number(x: Float) = String.format(Locale.ROOT, "%.3f", x)

    private fun LinearLayout.label(copy: String, sp: Int = 15, color: Int = ink, bold: Boolean = false) =
        TextView(this@WaveActivity).also {
            it.text = copy
            it.setTextColor(color)
            it.textSize = sp.toFloat()
            if (bold) it.typeface = Typeface.DEFAULT_BOLD
            it.setPadding(0, dp(5), 0, dp(4))
            addView(it)
        }

    private fun LinearLayout.range(sp: Int, color: Int, bold: Boolean, vararg choices: String) {
        val label = WaveRange(this@WaveActivity).apply {
            bind(choices.toList())
            textSize = sp.toFloat()
            setTextColor(color)
            if (bold) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(5), 0, dp(4))
        }
        addView(label, LinearLayout.LayoutParams(-1, -2))
    }

    private fun LinearLayout.row() = LinearLayout(this@WaveActivity).also {
        addView(it, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
    }

    private fun LinearLayout.choice(copy: String, selected: Boolean = false, action: () -> Unit) {
        val button = Button(this@WaveActivity).apply {
            text = copy
            minHeight = dp(48)
            isSelected = selected
            setTextColor(if (selected) 0xffffffff.toInt() else teal)
            setBackgroundColor(if (selected) teal else pale)
            setOnClickListener { action() }
        }
        val gap = if (childCount > 0) dp(5) else 0
        addView(button, LinearLayout.LayoutParams(0, -2, 1f).apply { marginStart = gap })
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        sensor = waveSensors.find { it.stream == state?.getString("sensor") }
        section = state?.getInt("section", -1) ?: -1
        body = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(6), dp(20), dp(28))
        }
        top = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        graph = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        body.row().choice("記録品質に戻る") { finish() }
        body.label("動きの波形", 26, bold = true)
        body.addView(top, LinearLayout.LayoutParams(-1, -2))
        body.addView(graph, LinearLayout.LayoutParams(-1, -2))
        setContentView(ScreenLayout.scroll(window, body))
    }

    private fun cancel() {
        generation++
        work?.cancel(true)
        work = null
    }

    override fun onStart() {
        super.onStart()
        RecordingService.control.observe(leave)
        if (isFinishing) return
        val name = intent.getStringExtra("session")
        read({
            require(name != null && name.startsWith("ski-session-") && File(name).name == name)
            val dir = File(filesDir, name)
            require(dir.isDirectory && dir.canonicalFile.parentFile == filesDir.canonicalFile)
            SessionQuality.read(dir).also { require(it.waveChoices().isNotEmpty()) }
        }) { report -> select(report, sensor?.takeIf { it in report.waveChoices() } ?: report.waveChoices().first()) }
    }

    override fun onStop() {
        cancel()
        RecordingService.control.remove(leave)
        top.removeAllViews()
        graph.removeAllViews()
        super.onStop()
    }

    override fun onDestroy() {
        reader.shutdownNow()
        super.onDestroy()
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putString("sensor", sensor?.stream)
        out.putInt("section", section)
        super.onSaveInstanceState(out)
    }

    private fun <T> read(load: () -> T, publish: (T) -> Unit) {
        cancel()
        val ticket = generation
        graph.removeAllViews()
        graph.label("波形を読み込んでいます…")
        work = reader.submit {
            val result = runCatching { SessionRemoval.readWave(load) }
            runOnUiThread {
                if (isFinishing || isDestroyed || ticket != generation) return@runOnUiThread
                graph.removeAllViews()
                result.fold(publish) { error ->
                    val reason = when (error) {
                        is WaveTiming -> "測定・受信時刻のずれや休止との重なりがあり、波形を表示できません。"
                        is WaveLimit -> "記録の大きさや途切れの回数が表示できる範囲を超えています。"
                        else -> "記録と集計を照合できません。記録品質を確認してください。"
                    }
                    graph.label(reason, color = warning)
                }
            }
        }
    }

    private fun select(report: SessionQuality, selected: MotionSensors) {
        sensor = selected
        top.removeAllViews()
        top.label(DateFormat.format("MM/dd HH:mm:ss", report.session.startMs).toString() +
            "　記録 " + seconds(report.session.durationNs) + "\u00a0秒")
        val choices = top.row()
        for (item in report.waveChoices()) {
            choices.choice(item.label, item == selected) {
                if (sensor != item) select(report, item)
            }
        }
        val width = (resources.displayMetrics.widthPixels - dp(44)).coerceIn(1, 2048)
        read({ WaveIndex.open(report, selected, width) }) { index ->
            if (section !in 0 until index.pageCount || index.pageCount == 1) section = -1
            show(index, selected, section)
        }
    }

    private fun show(index: WaveIndex, selected: MotionSensors, page: Int) {
        section = page
        if (page == -1) {
            cancel()
            graph.removeAllViews()
            render(index, selected, index.overview)
        } else read({ index.page(page) }) { render(index, selected, it) }
    }

    private fun controls(index: WaveIndex, selected: MotionSensors) {
        if (index.pageCount <= 1) return
        val row = graph.row()
        row.choice("全体", section == -1) { show(index, selected, -1) }
        row.choice("10秒ずつ", section >= 0) { show(index, selected, maxOf(0, section)) }
        if (section < 0) return
        val position = graph.label("")
        fun update(n: Int) {
            val (start, end) = index.bounds(n)
            position.text = getString(R.string.wave_section, n + 1, index.pageCount, seconds(start), seconds(end))
        }
        update(section)
        val bar = SeekBar(this).apply {
            max = index.pageCount - 1
            progress = section
            contentDescription = "表示する区間"
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                private var dragging = false
                override fun onStartTrackingTouch(bar: SeekBar) { dragging = true }
                override fun onStopTrackingTouch(bar: SeekBar) {
                    dragging = false
                    if (bar.progress != section) show(index, selected, bar.progress)
                }
                override fun onProgressChanged(bar: SeekBar, value: Int, fromUser: Boolean) {
                    if (!fromUser) return
                    update(value)
                    if (!dragging && value != section) show(index, selected, value)
                }
            })
        }
        graph.addView(bar, LinearLayout.LayoutParams(-1, dp(48)))
        val step = graph.row()
        if (section > 0) step.choice("前の区間") { show(index, selected, section - 1) }
        if (section < index.pageCount - 1) step.choice("次の区間") { show(index, selected, section + 1) }
    }

    private fun render(index: WaveIndex, selected: MotionSensors, wave: Wave) {
        controls(index, selected)
        val acceleration = selected == MotionSensors.ACCELERATION
        val unit = if (acceleration) "m/s²" else "rad/s"
        val scope = if (section < 0) "開始から ${seconds(wave.start)}〜${seconds(wave.end)}\u00a0秒" else "この区間"
        graph.label("$scope　${wave.samples}\u00a0件", 16, ink, true)
        if (section == index.pageCount - 1 && index.emptyTailNs > 0) {
            val tail = java.math.BigDecimal.valueOf(index.emptyTailNs, 6).stripTrailingZeros().toPlainString()
            graph.label(getString(R.string.wave_empty_tail, tail), 14)
        }
        if (wave.axes.isEmpty()) {
            graph.label(when (wave.pausedNs) {
                wave.end - wave.start -> "この区間はすべて一時停止中です。"
                0L -> "この区間に測定値はありません。"
                else -> "一時停止を除いた時間にも測定値がありません。"
            })
            return
        }
        val magnitude = wave.axes.maxOf { maxOf(abs(it.minimum), abs(it.maximum)) }
        val bound = maxOf(if (acceleration) 1f else 0.05f, magnitude)
        val scale = "±${number(bound)} $unit"
        graph.range(14, ink, false, "全軸共通　$scale　中央は 0", "全軸共通　$scale\n中央は 0",
            "全軸共通　中央は 0\n$scale")
        if (wave.pauses.isNotEmpty()) graph.label("灰色は一時停止中です。", 14)
        if (wave.breaks > 0 || wave.missing > 0 || wave.gaps > 0) {
            val scopeLabel = if (wave.leading == null) "" else "区間内の"
            val breaks = "${scopeLabel}線の切れ目 ${wave.breaks}\u00a0か所"
            val missing = "欠番 ${wave.missing}\u00a0件"
            val gaps = "250\u00a0ms超 ${wave.gaps}\u00a0回"
            graph.range(14, ink, false, "$breaks　$missing　$gaps", "$breaks　$missing\n$gaps",
                "$breaks\n$missing\n$gaps")
        }
        wave.leading?.let { boundary ->
            val label = if (boundary.firstInRecording) "最初の測定まで" else "区間をまたぐ分"
            val counts = buildList {
                if (boundary.gap) add("250\u00a0ms超 1\u00a0回")
                if (boundary.missing > 0) add("欠番 ${boundary.missing}\u00a0件")
            }
            val line = counts.joinToString("　")
            graph.range(14, warning, false, "$label　$line", "$label\n$line", "$label\n${counts.joinToString("\n")}")
        }
        if (wave.early > 0) graph.label("測定より受信が早いデータが ${wave.early}\u00a0件あります。", 14, warning)
        for ((i, axis) in wave.axes.withIndex()) {
            val name = "${"XYZ"[i]} 軸"
            val low = number(axis.minimum)
            val high = number(axis.maximum)
            graph.range(15, colors[i], true, "$name　$low 〜 $high $unit", "$name　$unit\n$low 〜 $high",
                "$name　$unit\n最小 $low\n最大 $high")
            val chart = WaveView(this).apply { bind(wave, axis, colors[i], bound) }
            graph.addView(chart, LinearLayout.LayoutParams(-1, dp(94)))
            val times = listOf(wave.start, (wave.start + wave.end) / 2, wave.end)
            val ticks = WaveTicks(this).apply { bind(times.map { "${seconds(it)} 秒" }) }
            graph.addView(ticks, LinearLayout.LayoutParams(-1, -2))
        }
        graph.label("各軸の数値は最小値と最大値です。" + if (acceleration) "加速度には重力が含まれます。" else
            "端末の各軸まわりの角速度です。", 14)
    }
}
