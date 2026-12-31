package com.snkisk.ski

import android.content.Context
import android.os.Build
import android.text.BoringLayout
import android.text.Layout
import android.text.StaticLayout
import android.text.TextDirectionHeuristics
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.ceil
import kotlin.math.roundToInt

internal fun profileRequest(prefix: String, rate: String, selection: String?, fits: (String) -> Boolean): String {
    val details = if (selection == null) rate else "$rate　$selection"
    val line = "$prefix　$details"
    return when {
        '\n' !in prefix && fits(line) -> line
        selection == null || fits(details) -> "$prefix\n$details"
        else -> "$prefix\n$rate\n$selection"
    }
}

/** Reserve the tallest active labels once per width, so pause and resume keep their position. */
internal class RecordingHeader(private val title: TextView, private val button: Button) {
    private val defaultHeight = button.minHeight
    private var reservedWidth = 0

    private fun TextView.heightFor(vararg labels: String): Int {
        val available = (width - compoundPaddingLeft - compoundPaddingRight).coerceAtLeast(1)
        return labels.maxOf { text ->
            val layout = StaticLayout.Builder.obtain(text, 0, text.length, paint, available)
                .setIncludePad(includeFontPadding)
                .setBreakStrategy(breakStrategy)
                .setLineSpacing(lineSpacingExtra, lineSpacingMultiplier)
            if (Build.VERSION.SDK_INT >= 28) layout.setUseLineSpacingFromFallbacks(isFallbackLineSpacing)
            // TextView can use different fallback font metrics for a single line.
            val single = if (Build.VERSION.SDK_INT >= 33)
                BoringLayout.isBoring(text, paint, TextDirectionHeuristics.FIRSTSTRONG_LTR,
                    isFallbackLineSpacing, null)
            else BoringLayout.isBoring(text, paint)
            val lineHeight = when {
                single == null || single.width > available -> 0
                includeFontPadding -> single.bottom - single.top
                else -> single.descent - single.ascent
            }
            maxOf(lineHeight, layout.build().height)
        } + compoundPaddingTop + compoundPaddingBottom
    }

    fun show(editor: ProfileEditor, profile: CaptureProfile, state: RecordingState, extra: String) {
        val active = state.takeIf { it.active }
        val suffix = if (extra.isEmpty()) "" else "\n今回のみ　$extra"
        val copy = editor.summary(profile, active?.phase, active?.currentRate ?: profile.rate, button) + suffix
        if (button.text.toString() != copy) button.text = copy

        val width = if (active == null) 0 else button.width
        if (reservedWidth == width) return
        reservedWidth = width
        if (width == 0) {
            title.minHeight = 0
            button.minHeight = defaultHeight
            return
        }
        title.minHeight = title.heightFor("00:00:00",
            title.resources.getString(R.string.recording_pausing),
            title.resources.getString(R.string.recording_paused))
        val longest = editor.summary(profile, Phase.PAUSED, Rate.HIGH, button) + suffix
        button.minHeight = maxOf(defaultHeight, button.heightFor(longest))
    }
}

// Reserve the same two equal columns for both phases so the stop button stays in place.
internal fun recordingRowWidth(gap: Int, pause: Int, resume: Int, finish: Int) =
    gap + 2 * maxOf(pause, resume, finish)

internal class RecordingActions(context: Context) : LinearLayout(context) {
    val pause = Button(context)
    val action = Button(context)

    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()

    private fun Button.requiredWidth(label: Int): Int {
        val text = ceil(Layout.getDesiredWidth(resources.getString(label), paint)).toInt()
        return maxOf(minWidth, minimumWidth, compoundPaddingLeft + text + compoundPaddingRight)
    }

    private val gap = dp(12)
    // The activity applies its button styles before the first measurement.
    private val rowWidth by lazy(LazyThreadSafetyMode.NONE) {
        recordingRowWidth(gap, pause.requiredWidth(R.string.pause_recording),
            pause.requiredWidth(R.string.resume_recording), action.requiredWidth(R.string.finish_recording))
    }

    init {
        orientation = VERTICAL
        for (button in listOf(pause, action)) {
            button.minHeight = dp(60)
            addView(button, LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(10) })
        }
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val available = MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight
        val stacked = available < rowWidth
        val direction = if (stacked) VERTICAL else HORIZONTAL
        if (orientation != direction) {
            orientation = direction
            for (button in listOf(pause, action)) {
                val params = button.layoutParams as LayoutParams
                params.width = if (stacked) MATCH_PARENT else 0
                params.weight = if (stacked) 0f else 1f
                params.marginEnd = if (button === pause && !stacked) gap else 0
                button.layoutParams = params
            }
        }
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}
