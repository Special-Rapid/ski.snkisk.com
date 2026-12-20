package com.snkisk.ski

enum class Rate(val hz: Int) {
    ECONOMY(25), STANDARD(50), HIGH(100);
    val periodUs: Int get() = 1_000_000 / hz
}

enum class Position { UNKNOWN, CHEST, WAIST, THIGH, BACKPACK }
enum class TopEdge { UNKNOWN, UP, DOWN, LEFT, RIGHT }
enum class Attachment { UNKNOWN, FIXED, LOOSE }

/** Immutable in memory. Only stable stream names cross a persistence boundary. */
data class MotionSelection(private val bits: Int = DEFAULT) {
    init { require(bits in 1..ALL) }
    fun includes(sensor: MotionSensors) = bits and (1 shl sensor.ordinal) != 0
    val sensors get() = MotionSensors.entries.filter(::includes)
    fun anyAvailable(available: (MotionSensors) -> Boolean) = sensors.any(available)

    companion object {
        private val ALL = (1 shl MotionSensors.entries.size) - 1

        private fun mask(sensors: Iterable<MotionSensors>) =
            sensors.fold(0) { bits, sensor -> bits or (1 shl sensor.ordinal) }
        private val DEFAULT = mask(MotionSensors.defaults)

        fun from(sensors: Iterable<MotionSensors>) = MotionSelection(mask(sensors))

        fun decode(names: List<String>): MotionSelection? {
            if (names.isEmpty() || names.size > MotionSensors.entries.size || names.distinct() != names) return null
            val selected = MotionSensors.entries.filter { it.stream in names }
            return if (selected.size == names.size) from(selected) else null
        }
    }
}

/** One immutable selection is shared by registration, display and metadata. */
data class CaptureProfile(
    val rate: Rate = Rate.STANDARD,
    val position: Position = Position.UNKNOWN,
    val topEdge: TopEdge = TopEdge.UNKNOWN,
    val attachment: Attachment = Attachment.UNKNOWN,
    val selection: MotionSelection = MotionSelection()
) {
    fun encode() = listOf(rate, position, topEdge, attachment).joinToString("|") { it.name } +
        "|" + selection.sensors.joinToString(",") { it.stream }

    fun metadataFields(): String =
        "\"requested_hz\":${rate.hz},\"profile\":\"${rate.name.lowercase()}\"," +
        "\"requested_streams\":[" + selection.sensors.joinToString(",") { "\"${it.stream}\"" } + "]," +
        "\"placement\":{\"source\":\"self_reported\",\"position\":\"${position.name.lowercase()}\"," +
        "\"top_edge\":\"${topEdge.name.lowercase()}\",\"attachment\":\"${attachment.name.lowercase()}\"}"

    companion object {
        @JvmStatic fun decode(encoded: String?): CaptureProfile? {
            val parts = encoded?.split('|') ?: return null
            val selection = when (parts.size) {
                4 -> MotionSelection() // Legacy profiles requested only the original eight sensors.
                5 -> MotionSelection.decode(parts[4].split(',')) ?: return null
                else -> return null
            }
            return try {
                CaptureProfile(Rate.valueOf(parts[0]), Position.valueOf(parts[1]),
                    TopEdge.valueOf(parts[2]), Attachment.valueOf(parts[3]), selection)
            } catch (_: IllegalArgumentException) {
                null // Never start a pending run using substituted settings.
            }
        }
    }
}
