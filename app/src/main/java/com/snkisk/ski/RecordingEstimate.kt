package com.snkisk.ski

/** Planning only. The writer checks the actual free bytes independently. */
internal class RecordingEstimate private constructor(bytesPerSecond: Long, extra: Long) {
    enum class Notice { BLOCKED, HALF_HOUR, TWO_HOURS }

    val halfHourMiB = estimate(bytesPerSecond, 1800, extra)
    val twoHoursMiB = estimate(bytesPerSecond, 7200, extra)

    fun notice(freeMiB: Long?): Notice? = when {
        freeMiB == null || freeMiB < 0 -> null
        freeMiB < RecordingSpace.START_MIB -> Notice.BLOCKED
        freeMiB < halfHourMiB + RecordingSpace.STOP_MIB -> Notice.HALF_HOUR
        freeMiB < twoHoursMiB + RecordingSpace.STOP_MIB -> Notice.TWO_HOURS
        else -> null
    }

    companion object {
        private const val MIB = 1_048_576L

        private fun estimate(bytes: Long, seconds: Int, extra: Long) = (bytes * seconds + extra + MIB - 1) / MIB

        private fun components(sensor: MotionSensors) = when (sensor) {
            MotionSensors.PRESSURE -> 1
            MotionSensors.ACCELERATION, MotionSensors.GYROSCOPE, MotionSensors.GRAVITY,
            MotionSensors.LINEAR, MotionSensors.MAGNETIC -> 3
            MotionSensors.RELATIVE -> 4
            MotionSensors.ROTATION, MotionSensors.GEOMAGNETIC -> 5
            MotionSensors.RAW_ACCELERATION, MotionSensors.RAW_GYROSCOPE, MotionSensors.RAW_MAGNETIC -> 6
        }

        fun forProfile(profile: CaptureProfile, ambient: AmbientSelection = AmbientSelection(),
                       available: (MotionSensors) -> Boolean): RecordingEstimate? {
            val selected = profile.selection.sensors.filter(available)
            if (selected.isEmpty()) return null
            // UUID, sequence, clocks, UTC, accuracy, status and separators, plus the ASCII
            // stream name and a typical decimal value with separator per component.
            val bytesPerTick = selected.sumOf { 128L + it.stream.length + 12L * components(it) }
            return RecordingEstimate(bytesPerTick * profile.rate.hz, ambient.plannedBytes)
        }
    }
}
