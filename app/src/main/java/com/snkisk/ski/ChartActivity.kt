package com.snkisk.ski

import android.content.ActivityNotFoundException
import android.content.ContentResolver
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale

class ChartActivity : PracticeScreen() {
    private lateinit var preview: ChartPreview

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        val previous = lastNonConfigurationInstance as? ChartPreview
        preview = previous ?: ChartPreview(resources.openRawResource(R.raw.practice_chart).use(ChartReader::read))
        if (previous == null && saved?.getBoolean("reselect") == true) {
            preview.failed(ChartRead.Problem.LOST)
        }
        preview.changed = { show() }
        show(restorePosition = previous != null)
    }

    override fun onSaveInstanceState(out: Bundle) {
        out.putBoolean("reselect", !preview.isExample || preview.loading)
        super.onSaveInstanceState(out)
    }

    override fun onRetainNonConfigurationInstance(): Any = preview

    override fun onDestroy() {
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
        if (requestCode != 1 || resultCode == RESULT_CANCELED) return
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

    private fun show(restorePosition: Boolean = false) {
        page(R.string.chart_title)
        preview.problem?.let { error ->
            label(getString(message(error)), 16, if (error == ChartRead.Problem.CANCELLED) teal else warning)
                .accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val chart = preview.chart
        label(getString(if (preview.isExample) R.string.chart_sample else R.string.chart_selected), 17, teal, true)
        label(getString(R.string.chart_summary, duration(chart.durationNs), chart.targetCount), 24, ink, true)
        insert(ChartOverview(this, chart))
        label(getString(R.string.chart_map), 14)
        if (preview.loading) {
            label(getString(R.string.chart_loading), 16, teal)
                .accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            button(R.string.chart_cancel) { preview.failed(ChartRead.Problem.CANCELLED) }
        } else {
            button(R.string.chart_pick, true) { pick() }
            if (!preview.isExample) button(R.string.chart_reset) { preview.useExample() }
        }
        label(getString(R.string.chart_info), 14)
        label(getString(R.string.chart_sections), 20, bold = true).setPadding(0, dp(16), 0, dp(4))
        label(getString(R.string.chart_guide), 15)
        sections(chart, restorePosition)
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
            val title = getString(R.string.chart_section, index + 1, time(part.startNs), spec.bpm, spec.beats, spec.targets)
            lateinit var row: Button
            lateinit var bodyText: TextView
            fun setOpen(open: Boolean) {
                val action = if (open) R.string.chart_hide_times else R.string.chart_show_times
                row.text = getString(R.string.chart_row, title, getString(action))
                bodyText.visibility = if (open) View.VISIBLE else View.GONE
                bodyText.text = if (open) details(part, spec) else ""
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
                row.text = getString(R.string.chart_row, title, getString(R.string.chart_show_times))
                bodyText.visibility = View.GONE
            }
        }
    }

    private fun details(part: ChartPart, spec: ChartSpec.Practice) = buildString {
        val turn = when (spec.turn) {
            ChartTurn.ANY -> R.string.chart_any
            ChartTurn.LONG -> R.string.chart_long
            ChartTurn.MIDDLE -> R.string.chart_middle
            ChartTurn.SHORT -> R.string.chart_short
        }
        append(getString(R.string.chart_turn, getString(turn)))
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
        }
    }
}
