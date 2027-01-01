package com.snkisk.ski

import android.content.ActivityNotFoundException
import android.content.ContentResolver
import android.content.Intent
import android.os.Bundle
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.widget.Button
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

class ChartActivity : PracticeScreen() {
    private class State(val preview: ChartPreview, val score: ChartResult?, val notice: Int)

    private lateinit var preview: ChartPreview
    private var score: ChartResult? = null
    private var notice = 0
    private var player: ChartPlayer? = null
    private var practiceId: String? = null
    private var resumed = false

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        val previous = lastNonConfigurationInstance as? State
        score = previous?.score
        notice = previous?.notice ?: if (saved?.getBoolean("interrupted") == true) R.string.rhythm_cancelled else 0
        preview = previous?.preview ?: ChartPreview(resources.openRawResource(R.raw.practice_chart).use(ChartReader::read))
        if (previous == null && saved?.getBoolean("reselect") == true) {
            notice = 0
            preview.failed(ChartRead.Problem.LOST)
        }
        preview.changed = {
            if (player == null) {
                notice = 0
                show()
            }
        }
        show(restorePosition = previous != null)
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putBoolean("reselect", !preview.isExample || preview.loading)
        out.putBoolean("interrupted", player != null || notice == R.string.rhythm_cancelled)
        super.onSaveInstanceState(out)
    }

    override fun onRetainNonConfigurationInstance(): Any = State(preview, score, notice)

    override fun onDestroy() {
        endPlay()
        preview.changed = null
        if (!isChangingConfigurations) preview.discard()
        super.onDestroy()
    }

    @Suppress("DEPRECATION")
    private fun pick() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "*/*"
            putExtra(Intent.EXTRA_LOCAL_ONLY, true)
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf(
                "application/json", "text/json", "text/plain", "application/octet-stream"
            ))
        }
        try {
            startActivityForResult(intent, 1)
        } catch (_: ActivityNotFoundException) {
            preview.failed(ChartRead.Problem.OPEN)
        } catch (_: SecurityException) {
            preview.failed(ChartRead.Problem.OPEN)
        }
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 1 || resultCode == RESULT_CANCELED || player != null || score != null) return
        val uri = data?.data
        if (resultCode != RESULT_OK || uri == null || uri.scheme != ContentResolver.SCHEME_CONTENT ||
            uri.authority.isNullOrBlank() || (data.clipData?.itemCount ?: 0) > 1) {
            preview.failed(ChartRead.Problem.OPEN)
            return
        }
        preview.choose(ChartDocument(applicationContext.contentResolver, uri))
    }

    private fun duration(ns: Long): String {
        val ms = previewMillis(ns)
        val seconds = String.format(Locale.ROOT, "%.3f", ms % 60_000 / 1000.0).trimEnd('0').trimEnd('.')
        return if (ms < 60_000) getString(R.string.chart_seconds, seconds)
        else getString(R.string.chart_minutes, ms / 60_000, seconds)
    }

    private fun time(ns: Long): String {
        val ms = previewMillis(ns)
        return String.format(Locale.ROOT, "%d:%02d.%03d", ms / 60_000, ms / 1000 % 60, ms % 1000)
    }

    private fun message(problem: ChartRead.Problem) = when (problem) {
        ChartRead.Problem.INVALID -> R.string.chart_invalid
        ChartRead.Problem.TIMEOUT -> R.string.chart_timeout
        ChartRead.Problem.BUSY -> R.string.chart_busy
        ChartRead.Problem.CANCELLED -> R.string.chart_cancelled
        ChartRead.Problem.OPEN -> R.string.chart_unavailable
        ChartRead.Problem.LOST -> R.string.chart_lost
    }

    override fun onResume() {
        super.onResume()
        resumed = true
    }

    override fun onPause() {
        resumed = false
        interrupt()
        super.onPause()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) interrupt()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val active = player
        if (active != null && event.keyCode == KeyEvent.KEYCODE_SPACE) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) active.pad.press(event.eventTime)
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun endPlay() {
        val key = practiceId ?: return
        practiceId = null
        player?.stop()
        player = null
        RecordingService.control.endPractice(key)
    }

    private fun interrupt() {
        if (player == null) return
        endPlay()
        notice = R.string.rhythm_cancelled
        if (!isFinishing) show()
    }

    private fun startPlay() {
        if (!resumed || !hasWindowFocus() || isFinishing || preview.loading || player != null) return
        val key = RecordingService.control.beginPractice()
        if (key == null) {
            notice = R.string.rhythm_busy
            show()
            return
        }
        practiceId = key
        notice = 0
        score = null
        preview.expanded = null
        page()
        body.setPadding(dp(12), dp(4), dp(12), dp(6))
        val compact = resources.configuration.screenHeightDp < 420
        val header = label(getString(R.string.chart_starting), if (compact) 16 else 20, bold = true)
        header.minLines = 2
        header.gravity = Gravity.CENTER
        val pad = BeatPad(this).apply {
            if (compact) {
                textSize = 16f
                setPadding(0, dp(66), 0, dp(4))
            }
            standby(getString(R.string.chart_starting))
        }
        insert(pad)
        button(R.string.rhythm_stop) { interrupt() }
        player = ChartPlayer(preview.chart, pad, header) { value ->
            if (key == practiceId) {
                endPlay()
                if (value == null) notice = R.string.rhythm_late
                score = value
                show()
            }
        }
        player?.start()
    }

    private fun show(restorePosition: Boolean = false) {
        val result = score
        page(if (result == null) R.string.chart_title else R.string.chart_result)
        if (notice != 0) {
            label(getString(notice), 16, if (notice == R.string.rhythm_cancelled) teal else warning, true)
        } else if (result == null) {
            preview.problem?.let { error ->
                label(getString(message(error)), 16, if (error == ChartRead.Problem.CANCELLED) teal else warning)
                    .accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }
        }
        val chart = preview.chart
        label(getString(if (preview.isExample) R.string.chart_sample else R.string.chart_selected), 17, teal, true)
        if (result == null) {
            label(getString(R.string.chart_summary, duration(chart.durationNs), chart.targetCount), 24, ink, true)
            insert(ChartOverview(this, chart))
            label(getString(R.string.chart_map), 14)
            if (preview.loading) {
                label(getString(R.string.chart_loading), 16, teal)
                    .accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
                button(R.string.chart_cancel) { preview.failed(ChartRead.Problem.CANCELLED) }
            } else {
                label(getString(R.string.chart_safe), 16, ink, true)
                label(getString(R.string.chart_tap_hint), 15)
                button(R.string.chart_begin, true) { startPlay() }
                button(R.string.chart_pick) { pick() }
                if (!preview.isExample) button(R.string.chart_reset) { preview.useExample() }
            }
            label(getString(R.string.chart_info), 14)
            label(getString(R.string.chart_sections), 20, bold = true).setPadding(0, dp(16), 0, dp(4))
            label(getString(R.string.chart_guide), 15)
        } else {
            label(getString(R.string.rhythm_score, number(result.score)), 40, teal, true)
            label(getString(R.string.rhythm_combo, result.maxCombo), 18, bold = true)
            label(getString(R.string.chart_extra, result.unmatched, result.outside), 15)
            label(getString(R.string.chart_result_note), 14)
            button(R.string.chart_retry, true) { startPlay() }
            button(R.string.chart_review) {
                score = null
                preview.expanded = null
                notice = 0
                show()
            }
            label(getString(R.string.chart_grades), 20, bold = true).setPadding(0, dp(16), 0, dp(4))
            label(getString(R.string.chart_result_help), 15)
        }
        sections(chart, restorePosition)
        if (result != null) label(getString(R.string.chart_rules), 14)
        button(R.string.chart_close) { finish() }
    }

    private fun sections(chart: SkiChart, restorePosition: Boolean) {
        var expanded: (() -> Unit)? = null
        chart.parts.forEachIndexed { index, part ->
            val spec = part.spec
            if (spec is ChartSpec.Rest) {
                label(getString(R.string.chart_rest, index + 1, time(part.startNs), duration(part.endNs - part.startNs)),
                    16, ink, true).setPadding(dp(12), dp(14), dp(12), dp(6))
                return@forEachIndexed
            }
            spec as ChartSpec.Practice
            val result = score?.parts?.get(index)
            val heading = getString(R.string.chart_section, index + 1, time(part.startNs), spec.bpm, spec.beats, spec.targets)
            val title = if (result == null) heading
                else getString(R.string.chart_part_score, heading, number(result.score), result.maxCombo)
            val expand = if (result == null) R.string.chart_show_times else R.string.chart_show_grades
            val collapse = if (result == null) R.string.chart_hide_times else R.string.chart_hide_grades
            lateinit var row: Button
            lateinit var bodyText: TextView
            fun setOpen(open: Boolean) {
                val action = if (open) collapse else expand
                row.text = getString(R.string.chart_row, title, getString(action))
                bodyText.visibility = if (open) View.VISIBLE else View.GONE
                bodyText.text = if (open) details(part, spec, result) else ""
                expanded = if (open) ({ setOpen(false) }) else null
            }
            fun reveal() {
                row.post {
                    if (row.isAttachedToWindow) (row.parent.parent as ScrollView).scrollTo(0, row.top - dp(8))
                }
            }
            row = button(title) {
                val opening = preview.expanded != index
                expanded?.invoke()
                preview.expanded = if (opening) index else null
                if (opening) {
                    setOpen(true)
                    reveal()
                }
            }.apply { setPadding(dp(8), dp(10), dp(8), dp(10)) }
            bodyText = label("", 16)
            if (preview.expanded == index) {
                setOpen(true)
                if (restorePosition) reveal()
            } else {
                row.text = getString(R.string.chart_row, title, getString(expand))
                bodyText.visibility = View.GONE
            }
        }
    }

    private fun details(part: ChartPart, spec: ChartSpec.Practice, result: PartScore?) = buildString {
        val turn = when (spec.turn) {
            ChartTurn.ANY -> R.string.chart_any
            ChartTurn.LONG -> R.string.chart_long
            ChartTurn.MIDDLE -> R.string.chart_middle
            ChartTurn.SHORT -> R.string.chart_short
        }
        append(getString(R.string.chart_turn, getString(turn)))
        if (result != null) {
            append('\n')
            append(getString(R.string.chart_skipped_inputs, result.unmatched))
        }
        val large = with(resources.configuration) { fontScale * 280f > screenWidthDp }
        val format = if (large) R.string.chart_time_large else R.string.chart_time
        part.targets.forEachIndexed { index, target ->
            val side = when (target.direction) {
                ChartSide.ANY -> R.string.chart_any
                ChartSide.LEFT -> R.string.chart_left
                ChartSide.RIGHT -> R.string.chart_right
            }
            append('\n')
            append(getString(format, index + 1, time(target.timeNs), getString(side)))
            result?.let {
                val hit = it.hits[index]
                val ms = hit.errorMs?.roundToInt()
                val timing = when {
                    ms == null -> getString(R.string.rhythm_no_hit)
                    ms < 0 -> getString(R.string.rhythm_early, abs(ms))
                    ms > 0 -> getString(R.string.rhythm_after, ms)
                    else -> getString(R.string.rhythm_on_time)
                }
                append('\n')
                append(getString(R.string.chart_grade, hit.grade.name, timing))
                if (index < part.targets.lastIndex) append('\n')
            }
        }
    }
}
