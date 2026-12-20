package com.snkisk.ski

enum class Rate(val hz: Int) {
    ECONOMY(25), STANDARD(50), HIGH(100);
    val periodUs: Int get() = 1_000_000 / hz
}

enum class Position { UNKNOWN, CHEST, WAIST, THIGH, BACKPACK }
enum class TopEdge { UNKNOWN, UP, DOWN, LEFT, RIGHT }
enum class Attachment { UNKNOWN, FIXED, LOOSE }

/** One immutable selection is shared by registration, display and metadata. */
data class CaptureProfile(
    val rate: Rate = Rate.STANDARD,
    val position: Position = Position.UNKNOWN,
    val topEdge: TopEdge = TopEdge.UNKNOWN,
    val attachment: Attachment = Attachment.UNKNOWN
) {
    fun encode() = listOf(rate, position, topEdge, attachment).joinToString("|") { it.name }

    fun metadataFields(): String =
        "\"requested_hz\":${rate.hz},\"profile\":\"${rate.name.lowercase()}\"," +
        "\"placement\":{\"source\":\"self_reported\",\"position\":\"${position.name.lowercase()}\"," +
        "\"top_edge\":\"${topEdge.name.lowercase()}\",\"attachment\":\"${attachment.name.lowercase()}\"}"

    companion object {
        @JvmStatic fun decode(encoded: String?): CaptureProfile? {
            val parts = encoded?.split('|') ?: return null
            if (parts.size != 4) return null
            return try {
                CaptureProfile(Rate.valueOf(parts[0]), Position.valueOf(parts[1]),
                    TopEdge.valueOf(parts[2]), Attachment.valueOf(parts[3]))
            } catch (_: IllegalArgumentException) {
                null // Never start a pending run using substituted settings.
            }
        }
    }
}
