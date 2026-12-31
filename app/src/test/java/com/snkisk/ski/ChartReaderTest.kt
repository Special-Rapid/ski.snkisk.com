package com.snkisk.ski

import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.InputStream
import org.junit.Assert.*
import org.junit.Test

class ChartReaderTest {
    private val one = """{"bpm":120,"beats":2,"targets":8}"""
    private fun doc(parts: String) = """{"format":"ski-chart-v1","sections":[$parts]}"""
    private fun read(text: String) = ChartReader.read(text.byteInputStream())
    private fun reject(text: String) {
        assertThrows(IllegalArgumentException::class.java) { read(text) }
    }

    @Test fun pcExamplePreservesOffsetsAcrossRestsAndFractionalBeats() {
        val chart = read(doc("""
            {"bpm":120, "beats":2, "targets":8, "turn":"middle", "first":"left"},
            {"rest_ms":2500},
            {"targets":4, "bpm":90, "first":"right", "beats":1, "turn":"short"}
        """))
        assertEquals(12, chart.targetCount)
        val (a, rest, b) = chart.parts
        assertEquals(ChartSpec.Practice(120, 2, 8, ChartTurn.MIDDLE, ChartSide.LEFT), a.spec)
        assertEquals(0L, a.startNs)
        assertEquals(2_000_000_000L, a.targets.first().timeNs)
        assertEquals(9_000_000_000L, a.targets.last().timeNs)
        assertEquals(10_000_000_000L, a.endNs)
        assertEquals(ChartSpec.Rest(2500), rest.spec)
        assertTrue(rest.targets.isEmpty())
        assertEquals(10_000_000_000L, rest.startNs)
        assertEquals(12_500_000_000L, b.startNs)
        assertEquals(listOf(15_166_666_667L, 15_833_333_333L, 16_500_000_000L, 17_166_666_667L),
            b.targets.map { it.timeNs })
        assertEquals(listOf(ChartSide.RIGHT, ChartSide.LEFT, ChartSide.RIGHT, ChartSide.LEFT),
            b.targets.map { it.direction })
        assertEquals(17_833_333_333L, chart.durationNs)
        assertEquals(listOf(-1, 0, 0, 1, 1, 2, 2, -1),
            listOf(-1L, 0, 9999, 10000, 12499, 12500, 17833, 17834).map(chart::partAt))
    }

    @Test fun manyDifferentTemposMatchPcPreviewBeyondLongDenominators() {
        val specs = List(64) { ChartSpec.Practice(177 - it, 1, 1) }
        val chart = SkiChart(specs)
        // Independent Fraction results from analysis/ski_chart.py preview.
        assertEquals(listOf(1_355_932_203L, 29_830_240_600L, 61_293_335_403L, 96_447_034_834L, 133_623_442_239L),
            listOf(0, 16, 32, 48, 63).map { chart.parts[it].targets.single().timeNs })
        assertEquals(134_149_758_028L, chart.durationNs)
        assertEquals(63, chart.partAt(134_149))
        assertEquals(-1, chart.partAt(134_150))
    }

    @Test fun fieldOrderWhitespaceAndEscapesDoNotChangeTheChart() {
        val chart = read("""  {"sections": [ {"be\u0061ts":2, "targets":8, "bpm":120} ],
            "for\u006Dat": "ski-chart-v\u0031"} """)
        assertEquals(ChartSpec.Practice(120, 2, 8), chart.parts.single().spec)
        assertTrue(chart.parts.single().targets.all { it.direction == ChartSide.ANY })
    }

    @Test fun strictGrammarRejectsAmbiguousInputsAndPrivateFields() {
        for (part in listOf("", "null", "[]", "{}", "1", "$one,", "$one $one", "/*x*/$one",
                "{'bpm':120,'beats':2,'targets':8}", """{"bpm":120,"beats":2}""",
                """{"rest_ms":0}""", """{"rest_ms":600001}""", """{"rest_ms":2,"turn":"any"}""",
                """{"rest_ms":1,"first":"left"}""", """{"rest_ms":2,"rest_ms":3}""",
                """{"bpm":120,"beats":2,"targets":8,}""",
                "[".repeat(20_000) + "]".repeat(20_000))) {
            reject(doc(part))
        }
        for (tag in listOf("\"turn\":\"wide\"", "\"turn\":\"LONG\"", "\"first\":\"Left\"",
                "\"first\":42", "\"first\":null", "\"turn\":{}", "\"author\":\"\"",
                "\"bpm\":120", "\"b\\u0070m\":60", "\"rest_ms\":10")) {
            reject(doc(one.dropLast(1) + "," + tag + "}"))
        }
        for (n in listOf("0", "01", "0120", "-1", "39", "241", "1234567", "120.0", "12e1",
                "+120", "true", "null", "NaN", "Infinity", "１２0", "\"120\"")) {
            reject(doc(one.replace("120", n)))
        }
        for (s in listOf(doc(one) + "x", doc(one) + doc(one), "\uFEFF" + doc(one), "\u00A0" + doc(one),
                doc(one).replace("ski-chart-v1", "ski-chart-v2"), doc(one).replace("format", "title"),
                doc(one).replace("format", """for\u00+dt"""),
                """{"format":"ski-chart-v1","format":"ski-chart-v1","sections":[$one]}""",
                """{"format":"ski-chart-v1","sections":[$one],"sections":[$one]}""",
                """{"format":"ski-chart-v1"}""", """{"sections":[$one]}""",
                doc(one.replace("\"beats\":2", "\"beats\":9")),
                doc(one.replace("\"targets\":8", "\"targets\":121")))) reject(s)
    }

    @Test fun inputLimitUsesActualBytesEvenWhenTheStreamReportsNone() {
        val valid = doc(one).padEnd(ChartReader.MAX_BYTES)
        val bytes = valid.encodeToByteArray()
        val chunked = object : ByteArrayInputStream(bytes) {
            override fun available() = 0
            override fun read(b: ByteArray, off: Int, len: Int) = super.read(b, off, minOf(len, 7))
        }
        assertEquals(8, ChartReader.read(chunked).targetCount)
        val longer = (valid + " xy").byteInputStream()
        assertThrows(IllegalArgumentException::class.java) { ChartReader.read(longer) }
        assertEquals(2, longer.available())
        val broken = doc(one).encodeToByteArray() + byteArrayOf(0xc0.toByte(), 0x80.toByte())
        assertThrows(IOException::class.java) { ChartReader.read(broken.inputStream()) }
        assertThrows(IOException::class.java) {
            ChartReader.read(object : InputStream() {
                override fun read(): Int = throw IOException()
            })
        }
    }

    @Test fun chartBoundsIncludeAllCountsRestsAndTheLastInterval() {
        val rest = """{"rest_ms":1}"""
        assertEquals(64, read(doc(List(63) { rest }.joinToString(",") + "," + one)).parts.size)
        reject(doc(List(64) { rest }.joinToString(",") + "," + one))
        reject(doc(rest))
        val group = """{"bpm":240,"beats":1,"targets":120}"""
        val groups = List(8) { group }.joinToString(",")
        assertEquals(1024, read(doc(groups + "," + group.replace("120", "64"))).targetCount)
        reject(doc(groups + "," + group.replace("120", "65")))
        val longest = """{"beats":8,"bpm":40,"targets":120}"""
        val complete = """$longest,$longest,{"rest_ms":600000},{"rest_ms":108000}"""
        assertEquals(3_600_000_000_000L, read(doc(complete)).durationNs)
        reject(doc("$complete,$rest"))
    }
}
