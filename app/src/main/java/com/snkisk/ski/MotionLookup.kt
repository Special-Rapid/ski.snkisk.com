package com.snkisk.ski

import android.hardware.SensorManager

/** A missing sensor and a failed query need different recovery steps. */
internal enum class MotionSupport(val label: String) {
    AVAILABLE("利用可"), UNSUPPORTED("非搭載"), DENIED("許可なし"), FAILED("確認失敗");

    val unknown get() = this == DENIED || this == FAILED
}

internal class MotionLookup<T : Any> private constructor(val support: MotionSupport, val sensor: T?) {
    companion object {
        fun <T : Any> read(query: () -> T?): MotionLookup<T> = try {
            val value = query()
            MotionLookup(if (value == null) MotionSupport.UNSUPPORTED else MotionSupport.AVAILABLE, value)
        } catch (_: SecurityException) {
            MotionLookup(MotionSupport.DENIED, null)
        } catch (_: RuntimeException) {
            MotionLookup(MotionSupport.FAILED, null)
        }
    }

    fun registration(register: (T) -> Boolean) = when {
        support == MotionSupport.UNSUPPORTED -> "unsupported"
        sensor != null && register(sensor) -> "active"
        else -> "failed"
    }
}

internal fun SensorManager.lookup(motion: MotionSensors) = MotionLookup.read { getDefaultSensor(motion.type) }

/** Use the same snapshot for the start control, labels and size estimate. */
class MotionInventory internal constructor(query: (MotionSensors) -> MotionSupport) {
    private val states = MotionSensors.entries.associateWith(query)
    internal val equipped = states.filterValues { it == MotionSupport.AVAILABLE }.keys
    internal val uncertain = states.filterValues { it.unknown }.keys

    internal fun support(sensor: MotionSensors) = states.getValue(sensor)
    fun label(sensor: MotionSensors) = support(sensor).label
    internal fun check(selected: Collection<MotionSensors>) = MotionAvailability.check(selected, equipped, uncertain)

    fun notice(profile: CaptureProfile) = check(profile.selection.sensors).notice
}
