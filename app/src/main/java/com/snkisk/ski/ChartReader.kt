package com.snkisk.ski

import java.io.InputStream

/** A bounded grammar for ski-chart-v1. No JSON coercion, duplicate fields or recursive values. */
internal object ChartReader {
    const val MAX_BYTES = 65_536

    /** The caller owns the stream. Its advertised length is not used. */
    fun read(input: InputStream): SkiChart {
        val buffer = ByteArray(MAX_BYTES + 1)
        var size = 0
        while (true) {
            val count = input.read(buffer, size, buffer.size - size)
            if (count == -1) break
            require(count > 0 && count <= MAX_BYTES - size)
            size += count
        }
        val json = buffer.decodeToString(0, size, throwOnInvalidSequence = true)
        return Parser(json).parse()
    }

    private class Parser(private val text: String) {
        private var cursor = 0

        private fun space() {
            while (cursor < text.length && text[cursor] in " \t\n\r") cursor++
        }

        private fun take(token: Char): Boolean {
            space()
            if (text.getOrNull(cursor) != token) return false
            cursor++
            return true
        }

        // Every key and string value in v1 consists solely of these ASCII characters.
        // Decode Unicode escapes before comparing names, including for duplicate detection.
        private fun word(): String {
            require(take('"'))
            val value = StringBuilder()
            while (cursor < text.length) {
                var c = text[cursor++]
                if (c == '"') return value.toString()
                if (c == '\\') {
                    require(text.getOrNull(cursor) == 'u' && cursor + 5 <= text.length)
                    cursor++
                    var code = 0
                    repeat(4) {
                        val h = text[cursor++]
                        require(h in '0'..'9' || h in 'a'..'f' || h in 'A'..'F')
                        code = code * 16 + h.digitToInt(16)
                    }
                    c = code.toChar()
                }
                require(value.length < 12 && (c in 'a'..'z' || c in '0'..'9' || c == '-' || c == '_'))
                value.append(c)
            }
            throw IllegalArgumentException()
        }

        private fun positive(): Int {
            space()
            require(cursor < text.length && text[cursor] in '1'..'9')
            val start = cursor
            while (cursor < text.length && text[cursor] in '0'..'9') {
                require(cursor - start < 6)
                cursor++
            }
            return text.substring(start, cursor).toInt()
        }

        private inline fun fields(consume: (String) -> Unit) {
            require(take('{'))
            val seen = mutableSetOf<String>()
            do {
                val key = word()
                require(seen.add(key) && take(':'))
                consume(key)
            } while (take(','))
            require(take('}'))
        }

        private fun section(): ChartSpec {
            var bpm = 0
            var beats = 0
            var targets = 0
            var rest = 0
            var turn = ChartTurn.ANY
            var first = ChartSide.ANY
            var count = 0
            fields { key ->
                count++
                when (key) {
                    "rest_ms" -> rest = positive()
                    "bpm" -> bpm = positive()
                    "beats" -> beats = positive()
                    "targets" -> targets = positive()
                    "turn" -> {
                        val hint = word()
                        turn = requireNotNull(ChartTurn.entries.find { it.name.lowercase() == hint })
                    }
                    "first" -> {
                        val side = word()
                        first = requireNotNull(ChartSide.entries.find { it.name.lowercase() == side })
                    }
                    else -> throw IllegalArgumentException()
                }
            }
            if (rest == 0) return ChartSpec.Practice(bpm, beats, targets, turn, first)
            require(count == 1)
            return ChartSpec.Rest(rest)
        }

        fun parse(): SkiChart {
            val sections = mutableListOf<ChartSpec>()
            var version = false
            fields { key ->
                when (key) {
                    "format" -> {
                        require(word() == "ski-chart-v1")
                        version = true
                    }
                    "sections" -> {
                        require(take('['))
                        do {
                            require(sections.size < SkiChart.MAX_SECTIONS)
                            sections.add(section())
                        } while (take(','))
                        require(take(']'))
                    }
                    else -> throw IllegalArgumentException()
                }
            }
            space()
            require(cursor == text.length && version)
            return SkiChart(sections)
        }
    }
}
