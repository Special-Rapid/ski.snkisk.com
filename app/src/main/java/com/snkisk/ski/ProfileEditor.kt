package com.snkisk.ski

import android.app.Activity
import android.app.AlertDialog
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.hardware.SensorManager
import android.os.Bundle
import android.text.Layout
import android.view.View
import android.widget.ArrayAdapter
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import java.util.function.BiPredicate
import kotlin.math.roundToInt

/** Activity-owned dialog. A draft survives rotation without applying edits on cancel. */
class ProfileEditor(private val owner: Activity) {
    private val teal = 0xff00665f.toInt()
    private val ink = 0xff102e43.toInt()
    private val positions = owner.resources.getStringArray(R.array.positions)
    private val edges = owner.resources.getStringArray(R.array.top_edges)
    private val attachments = owner.resources.getStringArray(R.array.attachments)
    private val manager = owner.getSystemService(SensorManager::class.java)
    private var dialog: AlertDialog? = null
    private var extra: (() -> AmbientSelection)? = null
    private var selection: (() -> CaptureProfile)? = null

    private fun dp(n: Int) = (n * owner.resources.displayMetrics.density).roundToInt()

    fun inventory() = manager.motionInventory()

    fun startNotice(profile: CaptureProfile) = inventory().notice(profile)

    fun summary(profile: CaptureProfile, phase: Phase?, rate: Rate, button: TextView): String {
        val width = button.width - button.compoundPaddingLeft - button.compoundPaddingRight
        fun fits(text: String) = button.width == 0 || Layout.getDesiredWidth(text, button.paint) <= width
        val placement = listOfNotNull(
            positions[profile.position.ordinal].takeIf { profile.position != Position.UNKNOWN },
            edges[profile.topEdge.ordinal].takeIf { profile.topEdge != TopEdge.UNKNOWN },
            attachments[profile.attachment.ordinal].takeIf { profile.attachment != Attachment.UNKNOWN }
        ).joinToString("・")
        val prefix = owner.getString(when (phase) {
            null -> R.string.profile_edit
            Phase.PAUSED, Phase.RESUMING -> if (fits(owner.getString(R.string.profile_before_pause)))
                R.string.profile_before_pause else R.string.profile_before_pause_split
            else -> R.string.profile_active
        })
        val selection = if (profile.selection == MotionSelection()) null
            else owner.getString(R.string.sensors_selected, profile.selection.sensors.size)
        val request = profileRequest(prefix, "${rate.hz} Hz", selection, ::fits)
        return if (placement.isEmpty()) request else "$request\n$placement"
    }

    private fun rateOptions(column: LinearLayout, initial: Rate): RadioGroup {
        val frequencies = RadioGroup(owner).apply {
            orientation = if (owner.resources.configuration.fontScale > 1.2f ||
                owner.resources.configuration.screenWidthDp < 360) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
        }
        Rate.entries.forEach { rate ->
            val item = RadioButton(owner).apply {
                id = View.generateViewId()
                text = owner.getString(R.string.profile_hz, rate.hz)
                textSize = 14f
                minHeight = dp(48)
                buttonTintList = ColorStateList.valueOf(teal)
                setTextColor(ink)
            }
            val params = if (frequencies.orientation == LinearLayout.HORIZONTAL)
                RadioGroup.LayoutParams(0, -2, 1f) else RadioGroup.LayoutParams(-1, -2)
            frequencies.addView(item, params)
            if (initial == rate) frequencies.check(item.id)
        }
        return frequencies
    }

    private var resumeGroup: RadioGroup? = null

    fun addResumeOptions(column: LinearLayout, control: RecordingControl) {
        val layout = LinearLayout(owner).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            column.addView(this, LinearLayout.LayoutParams(-1, -2))
            addView(TextView(owner).apply {
                setText(R.string.resume_frequency)
                setTextColor(ink)
                textSize = 16f
                setTypeface(null, Typeface.BOLD)
                setPadding(0, dp(8), 0, 0)
                if (android.os.Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
            })
        }
        resumeGroup = rateOptions(layout, control.state.nextRate).apply {
            setOnCheckedChangeListener { group, checked ->
                val index = group.indexOfChild(group.findViewById<RadioButton>(checked))
                val rate = Rate.entries.getOrNull(index) ?: return@setOnCheckedChangeListener
                control.chooseRate(control.state.id, rate)
            }
        }
    }

    fun showResumeOptions(state: RecordingState) {
        val group = resumeGroup ?: return
        val paused = state.phase == Phase.PAUSED
        (group.parent as View).visibility = if (paused) View.VISIBLE else View.GONE
        if (paused) group.check(group.getChildAt(state.nextRate.ordinal).id)
    }

    private var options: PresetOptions? = null
    fun ambientDraft(): AmbientSelection? = extra?.invoke()
    fun presetDraft(): Bundle? = options?.draft()
    fun draft(): CaptureProfile? = selection?.invoke()
    fun dismiss() { dialog?.dismiss() }

    fun show(initial: CaptureProfile, restored: Bundle?, ambient: AmbientSelection,
             apply: BiPredicate<CaptureProfile, AmbientSelection>) {
        if (dialog != null) return
        val column = LinearLayout(owner).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(8), dp(20), dp(4))
        }
        fun heading(title: Int): TextView = TextView(owner).also {
            it.setText(title)
            it.setTextColor(ink)
            it.textSize = 15f
            it.setTypeface(null, Typeface.BOLD)
            it.setPadding(dp(4), dp(10), 0, 0)
            column.addView(it)
        }
        fun picker(label: Int, entries: Array<String>, selected: Int): Spinner {
            val title = heading(label)
            return Spinner(owner).apply {
                id = View.generateViewId()
                title.labelFor = id
                minimumHeight = dp(48)
                adapter = ArrayAdapter(owner, android.R.layout.simple_spinner_item, entries).apply {
                    setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
                }
                setSelection(selected)
                column.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
        }

        val preset = PresetOptions(owner, column, restored)
        options = preset
        heading(R.string.profile_frequency)
        val frequencies = rateOptions(column, initial.rate)
        column.addView(TextView(owner).apply {
            setText(R.string.frequency_hint)
            textSize = 14f
            setTextColor(ink)
            setPadding(dp(4), 0, dp(4), dp(6))
        })
        val position = picker(R.string.profile_position, positions, initial.position.ordinal)
        val top = picker(R.string.profile_top_edge, edges, initial.topEdge.ordinal)
        val hold = picker(R.string.profile_attachment, attachments, initial.attachment.ordinal)
        heading(R.string.sensors_heading)
        val hint = TextView(owner).apply {
            setText(R.string.sensors_hint)
            textSize = 14f
            setTextColor(ink)
            setPadding(dp(4), dp(4), dp(4), dp(4))
            column.addView(this)
        }
        val inventory = inventory()
        val equipped = inventory.equipped
        val checks = MotionSensors.entries.associateWith { sensor ->
            if (sensor == MotionSensors.RAW_ACCELERATION) {
                heading(R.string.sensors_extra)
                column.addView(TextView(owner).apply {
                    setText(R.string.sensors_extra_hint)
                    textSize = 14f
                    setTextColor(ink)
                    setPadding(dp(4), dp(4), dp(4), dp(6))
                })
            }
            CheckBox(owner).apply {
                text = if (sensor in equipped) sensor.label else
                    owner.getString(R.string.sensors_status, sensor.label, inventory.label(sensor))
                textSize = 16f
                minHeight = dp(48)
                setTextColor(ink)
                buttonTintList = ColorStateList.valueOf(teal)
                isChecked = initial.selection.includes(sensor)
                column.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
        }
        heading(R.string.ambient_heading)
        column.addView(TextView(owner).apply {
            setText(R.string.ambient_hint)
            textSize = 14f
            setTextColor(ink)
            setPadding(dp(4), dp(4), dp(4), dp(6))
        })
        fun ambientOption(kind: AmbientKind, enabled: Boolean): CheckBox {
            val supported = try { manager.getDefaultSensor(kind.type) != null } catch (_: RuntimeException) { false }
            return CheckBox(owner).apply {
                text = if (supported) kind.label else owner.getString(R.string.ambient_unavailable, kind.label)
                textSize = 16f
                minHeight = dp(48)
                setTextColor(ink)
                buttonTintList = ColorStateList.valueOf(teal)
                isEnabled = supported
                isChecked = supported && enabled
                column.addView(this, LinearLayout.LayoutParams(-1, -2))
            }
        }
        val light = ambientOption(AmbientKind.LIGHT, ambient.light)
        val proximity = ambientOption(AmbientKind.PROXIMITY, ambient.proximity)
        fun chosenAmbient() = AmbientSelection(light.isChecked, proximity.isChecked)
        extra = ::chosenAmbient
        fun selectedSensors() = checks.filterValues { it.isChecked }.keys
        fun refreshChecks() {
            val chosen = selectedSensors()
            val usable = chosen.intersect(equipped)
            // Keep one available sensor checked. If availability changed, allow recovery.
            val required = usable.singleOrNull() ?: chosen.singleOrNull()
            checks.forEach { (sensor, box) -> box.isEnabled = sensor != required }
            dialog?.getButton(AlertDialog.BUTTON_POSITIVE)?.isEnabled = usable.isNotEmpty() && preset.ready()
            hint.text = when {
                usable.isEmpty() -> owner.getString(inventory.check(chosen).notice)
                equipped.size == 1 && inventory.uncertain.isEmpty() ->
                    owner.getString(R.string.sensors_only_one, usable.single().label)
                usable.size == 1 -> owner.getString(R.string.sensors_last, usable.single().label)
                else -> owner.getString(R.string.sensors_hint)
            }
        }
        frequencies.setOnCheckedChangeListener { _, _ -> preset.edited() }
        checks.values.forEach { it.setOnCheckedChangeListener { _, _ -> preset.edited(); refreshChecks() } }
        fun current(): CaptureProfile {
            val selected = frequencies.findViewById<RadioButton>(frequencies.checkedRadioButtonId)
            return CaptureProfile(Rate.entries[frequencies.indexOfChild(selected)],
                Position.entries[position.selectedItemPosition], TopEdge.entries[top.selectedItemPosition],
                Attachment.entries[hold.selectedItemPosition], MotionSelection.from(selectedSensors()))
        }
        selection = ::current
        dialog = AlertDialog.Builder(owner)
            .setTitle(R.string.profile_title)
            .setView(ScrollView(owner).apply { addView(column) })
            .setPositiveButton(R.string.profile_confirm) { _, _ ->
                val profile = current()
                val notice = startNotice(profile)
                if (notice != 0) Toast.makeText(owner, notice, Toast.LENGTH_LONG).show()
                else if (apply.test(profile, chosenAmbient())) preset.confirm(profile)
            }
            .setNegativeButton(R.string.profile_cancel, null)
            .setOnDismissListener {
                options = null
                selection = null
                extra = null
                dialog = null
            }.show()
        refreshChecks()
        preset.load({ options === preset && dialog?.isShowing == true }, ::refreshChecks) { saved ->
            frequencies.check(frequencies.getChildAt(saved.rate.ordinal).id)
            checks.forEach { (sensor, box) -> box.isChecked = saved.selection.includes(sensor) }
            refreshChecks()
            inventory.check(saved.selection.sensors)
        }
    }
}
