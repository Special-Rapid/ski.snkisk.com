package com.snkisk.ski

import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.expm1
import kotlin.math.sqrt

/** A device direction change, not a classification of the skier's movement. */
internal data class RotationChange(
    val timeNs: Long,
    val left: Boolean,
    val confirmedNs: Long,
    val rotationRad: Double,
    val lastReceiptNs: Long
)

/** Android xyzw, mapping device axes to the reference frame. */
internal class ReferenceRotation(values: DoubleArray) {
    private val x: Double
    private val y: Double
    private val z: Double
    private val w: Double

    init {
        require(values.size in 3..5 && values.all { abs(it) <= 1e12 })
        val squares = values[0] * values[0] + values[1] * values[1] + values[2] * values[2]
        // Component 5, if supplied, is heading accuracy.
        val scalar = values.getOrElse(3) { sqrt(maxOf(0.0, 1.0 - squares)) }
        val norm = sqrt(squares + scalar * scalar)
        require(abs(norm - 1.0) <= 0.001)
        x = values[0] / norm
        y = values[1] / norm
        z = values[2] / norm
        w = scalar / norm
    }

    fun stepFrom(previous: ReferenceRotation, seconds: Double): Double? {
        // after * conjugate(before). Reversing the order would use the tilted device axis.
        val dx = -w * previous.x + x * previous.w - y * previous.z + z * previous.y
        val dy = -w * previous.y + x * previous.z + y * previous.w - z * previous.x
        val dz = -w * previous.z - x * previous.y + y * previous.x + z * previous.w
        val dw = w * previous.w + x * previous.x + y * previous.y + z * previous.z
        val sine = sqrt(dx * dx + dy * dy + dz * dz)
        if (sine == 0.0) return 0.0
        val angle = 2.0 * atan2(sine, abs(dw))
        if (angle > 1.2 || angle > 8.0 * seconds) return null
        return angle * (if (dw < 0.0) -dz else dz) / sine
    }
}

/** The threshold clock in analysis/turn_candidates.py, for one continuous run. */
internal class RotationDirection {
    private var rate = 0.0
    private var direction = 0
    private var pending = 0
    private var started = 0L
    private var lastMotion = 0L
    private var rotation = 0.0

    fun add(before: Long, now: Long, seconds: Double, step: Double, receipt: Long): RotationChange? {
        rate += -expm1(-seconds / 0.055) * (step / seconds - rate)
        if (abs(rate) < 0.15) {
            pending = 0
            if (now - lastMotion >= 500_000_000L) direction = 0
            return null
        }
        val sign = if (rate > 0.0) 1 else -1
        lastMotion = now
        if (pending != sign) {
            pending = sign
            started = before
            rotation = 0.0
        }
        rotation += rate * seconds
        if (now - started < 200_000_000L || abs(rotation) < 0.12) return null
        val previous = direction
        direction = sign
        if (previous == 0 || previous == sign) return null
        return RotationChange(started, sign > 0, now, rotation, receipt)
    }
}
