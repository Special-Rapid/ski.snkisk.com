"""Synthetic tests of the portable section list and independent review alignment."""
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import unittest
import xml.etree.ElementTree as ET

import ski_chart


S = 1_000_000_000
MS = 1_000_000
FOUR = {"bpm": 120, "beats": 2, "targets": 4, "first": "left", "turn": "middle"}
PAUSE = {"rest_ms": 2500}
FAST = {"bpm": 90, "beats": 1, "targets": 3}


class ChartTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "private-place.json"
        self.ref = root / "reference.csv"
        self.windows = root / "windows.csv"
        self.anchors = root / "anchors.csv"
        self.write(FOUR, PAUSE, FAST)
        self.timeline((20, "turns"))
        self.marks()
        self.align("1,2", "3,11.5")

    def write(self, *parts):
        self.path.write_text(json.dumps({"format": "ski-chart-v1", "sections": parts}))

    def timeline(self, *windows):
        start = 0
        lines = ["start_ns,end_ns,kind"]
        for end, kind in windows:
            lines.append(f"{start},{end * S},{kind}")
            start = end * S
        self.windows.write_text("\n".join(lines) + "\n")

    def marks(self, *times_ms):
        self.ref.write_text("time_ns,direction\n" + "".join(f"{t * MS},unknown\n" for t in times_ms))

    def align(self, *anchors):
        self.anchors.write_text("section,first_target_s\n" + "".join(row + "\n" for row in anchors))

    def command(self, *args, valid=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = ski_chart.main(list(map(str, args)))
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(0 if valid else 2, code, err.getvalue())
        for word in ("secret-value", "private-place", str(self.path.parent)):
            self.assertNotIn(word, out.getvalue() + err.getvalue())
        if valid:
            self.assertEqual("", err.getvalue())
            return out.getvalue() if "--text" in args or "--svg" in args else json.loads(out.getvalue())
        self.assertEqual("", out.getvalue())
        self.assertTrue(err.getvalue())

    def score(self, *args, valid=True):
        return self.command("score", self.path, self.windows, self.ref, self.anchors, *args, valid=valid)

    def diagram(self, section, page=1):
        root = ET.fromstring(self.score("--svg", section, page))
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        labels = [x.text for x in root.findall(".//{*}text")]
        dots = [float(x.attrib["cx"]) for x in root.findall(".//{*}circle")]
        return labels, dots

    def test_svg_measures_the_actual_period_and_reuses_the_same_grade(self):
        self.marks(1800, 2950, 4000, 5100, 11600)
        labels, dots = self.diagram(1)
        self.assertEqual(dots, [175, 415, 495, 655])
        self.assertEqual([k for k in labels if k in ski_chart.POINTS], ["GOOD", "PERFECT", "PERFECT", "GREAT"])
        for item in ("200 ms 早い", "ずれなし", "100 ms 遅い", "82.5 点", "4 回"):
            self.assertIn(item, labels)
        faster, shifted = self.diagram(3)
        self.assertEqual(shifted, [735])  # 100 ms here is 15%, not 10%.
        self.assertIn("GOOD", faster)
        self.assertEqual(faster.count("MISS"), 2)
        self.assertIn("100 ms 遅い", faster)
        self.assertIn("100 ms 遅い", self.score("--text"))
        self.assertEqual("GOOD", self.score()["sections"][2]["judgements"][0]["grade"])

    def test_svg_explains_missing_measurements_without_putting_points_at_zero(self):
        self.timeline((3, "turns"), (4, "safety"), (5, "unknown"), (20, "turns"))
        self.align("1,2.5")
        labels, dots = self.diagram(1)
        self.assertEqual(dots, [])
        for word in ("MISS", "SKIP", "UNKNOWN", "安全のための中断", "未確認", "0 点", "2 / 4 回"):
            self.assertIn(word, labels)
        labels, dots = self.diagram(3)
        self.assertEqual(dots, [])
        self.assertIn("採点対象なし", labels)
        self.assertNotIn("0 点", labels)
        self.assertEqual(labels.count("最初の目標時刻が未指定"), 3)
        rest, dots = self.diagram(2)
        self.assertEqual(dots, [])
        self.assertIn("休止時間　2,500 ms", rest)
        self.assertNotIn("区間の得点", rest)

    def test_svg_uses_the_window_combo_even_when_all_targets_are_aligned(self):
        self.timeline((4, "turns"), (20, "turns"))
        self.align("1,2.5")
        self.marks(2500, 3500, 4500, 5500)
        labels, dots = self.diagram(1)
        self.assertEqual(dots, [495] * 4)
        self.assertIn("2 回", labels)
        self.assertIn("100 点", labels)
        self.assertEqual(labels.count("PERFECT"), 4)

    def test_svg_paginates_the_whole_section_without_recomputing_totals(self):
        self.write(dict(FOUR, targets=120))
        self.timeline((130, "turns"))
        self.align("1,2")
        self.marks(*range(2000, 122000, 1000))
        for page in range(1, 11):
            labels, dots = self.diagram(1, page)
            self.assertEqual(dots, [495] * 12)
            self.assertIn("120 / 120 回", labels)
            self.assertIn("120 回", labels)
            self.assertIn(f"ページ {page} / 10　目標 {page * 12 - 11}〜{page * 12} 回目", labels)
            self.assertEqual([word for word in labels if word.isdigit()],
                             [f"{i:02}" for i in range(page * 12 - 11, page * 12 + 1)])
        self.score("--svg", 1, 11, valid=False)
        self.write(dict(FOUR, targets=13))
        labels, dots = self.diagram(1, 2)
        self.assertEqual(dots, [495])
        self.assertIn("13 / 13 回", labels)
        self.assertIn("13", labels)
        self.assertNotIn("14", labels)

    def test_invalid_svg_arguments_are_private_and_never_print_a_partial_result(self):
        for args in ((0, 1), (1, "0"), (4, 1), (1, 2), (2, 2), ("01", 1),
                     ("secret-value", 1), (1,), (1, 1, "--text"), (1, 1, "--svg", 2, 1)):
            self.score("--svg", *args, valid=False)
        self.command("preview", self.path, "--svg", 1, 1, valid=False)
        self.align("2,2")
        self.score("--svg", 1, 1, valid=False)

    def test_first_target_is_after_count_and_last_has_one_interval_to_settle(self):
        result = self.command("preview", self.path)
        first, pause, last = result["sections"]
        self.assertEqual(result["targets"], 7)
        self.assertEqual([t["time_ns"] for t in first["targets"]], [i * S for i in (2, 3, 4, 5)])
        self.assertEqual([t["direction"] for t in first["targets"]], ["left", "right"] * 2)
        self.assertEqual(first["turn"], "middle")
        self.assertEqual(pause, {"section": 2, "start_ns": 6 * S, "end_ns": 8500 * MS, "rest_ms": 2500})
        self.assertEqual(last["start_ns"], pause["end_ns"])
        self.assertEqual(last["targets"][0], {"time_ns": 11_166_666_667, "direction": "any"})
        self.assertEqual(result["duration_ns"], round((Fraction(17, 2) + Fraction(14, 3)) * S))
        for word in ("2.5秒", "休止", "左", "中回り", "90 BPM", "4拍"):
            self.assertIn(word, self.command("preview", self.path, "--text"))

    def test_example_and_edit_commands_are_valid_immutable_recipes(self):
        original = self.path.read_bytes()
        example = self.command("example")
        self.assertEqual(example["format"], "ski-chart-v1")
        for args, expected in [
            (("move", 3, 1), [FAST, FOUR, PAUSE]),
            (("duplicate", 1), [FOUR, FOUR, PAUSE, FAST]),
            (("remove", 2), [FOUR, FAST]),
            (("insert", 4, json.dumps(PAUSE)), [FOUR, PAUSE, FAST, PAUSE]),
            (("replace", 2, json.dumps(FOUR)), [FOUR, FOUR, FAST]),
        ]:
            self.assertEqual(self.command("edit", self.path, *args)["sections"], expected)
        self.assertEqual(self.path.read_bytes(), original)
        self.path.write_text(json.dumps(example))
        self.assertGreater(self.command("preview", self.path)["targets"], 0)

    def test_bad_edits_do_not_emit_partial_output(self):
        for args in [("move", 1, 4), ("duplicate", 0), ("remove", 1, "extra"), ("move", 3),
                     ("insert", 5, "{}"), ("replace", 0, "[]"), ("replace", 1, "secret-value")]:
            self.command("edit", self.path, *args, valid=False)
        self.write(FOUR, PAUSE)
        self.command("edit", self.path, "remove", 1, valid=False)

    def test_length_and_fields_are_bounded_before_rendering(self):
        for sections in [[], [PAUSE], [FOUR] * 65, [dict(FOUR, targets=120)] * 9,
                         [dict(FOUR, targets=120, bpm=40, beats=8)] * 3, [FOUR, {"rest_ms": 0}],
                         [None], [5], [[]], [{"bpm": 60}], [dict(FOUR, rest_ms=200)]]:
            self.write(*sections)
            self.command("preview", self.path, valid=False)
        for key, value in [("bpm", False), ("bpm", 39), ("bpm", 241), ("bpm", 120.0), ("beats", True),
                           ("beats", 9), ("targets", 121), ("targets", 0), ("first", ["left"]),
                           ("turn", "secret-value"), ("author", "secret-value"), ("gps", None)]:
            self.write(dict(FOUR, **{key: value}))
            self.command("preview", self.path, valid=False)

    def test_private_or_malformed_json_and_arguments_are_not_echoed(self):
        doc = self.path.read_text()
        for raw in [doc.replace("v1", "v2"), doc.replace('"bpm":', '"bpm": 32, "bpm":'),
                    doc.replace('"sections":', '"date":"secret-value","sections":'),
                    "null", "[]", '{"secret-value": NaN}', "[" * 2000, "1" * 5000, doc + " " * 65536]:
            self.path.write_text(raw)
            self.command("preview", self.path, valid=False)
        self.path.write_bytes(b"\xff")
        self.command("preview", self.path, valid=False)
        self.command("preview", self.path, "--secret-value", valid=False)

    def test_actual_pause_can_be_longer_and_combos_are_independent(self):
        self.timeline((6, "turns"), (15, "pause"), (20, "turns"))
        self.align("1,2", "3,16.5")
        self.marks(500, 2000, 3000, 4000, 5000, 16500, 17167, 17833, 19000)
        result = self.score()
        self.assertEqual((result["scored"], result["score_percent"], result["max_combo"]), (7, 100, 4))
        self.assertEqual(result["counts"]["PERFECT"], 7)
        self.assertEqual(result["outside_sections"], 2)
        self.assertEqual(result["unmatched_transitions"], 0)
        self.assertEqual(result["sections"][1]["status"], "rest")
        self.assertIn("100点", self.score("--text"))

    def test_safety_break_unknown_and_missing_alignment_are_not_misses(self):
        self.timeline((3, "turns"), (4, "safety"), (5, "unknown"), (6, "turns"))
        self.align("1,2.5")
        self.marks(2500, 5500)
        report = self.score()
        self.assertEqual((report["scored"], report["score_percent"], report["max_combo"]), (2, 100, 1))
        self.assertEqual(report["counts"]["SKIP"], 1)
        self.assertEqual(report["counts"]["UNKNOWN"], 4)
        self.assertEqual(report["sections"][2]["reason"], "missing_anchor")
        self.align()
        self.assertIsNone(self.score()["score_percent"])
        self.assertIn("採点対象なし", self.score("--text"))

    def test_complete_window_end_is_strict_and_neighbouring_windows_break_combo(self):
        self.write(FOUR)
        self.timeline((2, "turns"), (4, "turns"))
        self.align("1,0.8")
        self.marks(800, 1800, 2800, 3800)
        report = self.score()
        self.assertEqual([h["grade"] for h in report["sections"][0]["judgements"]],
                         ["PERFECT", "UNKNOWN", "PERFECT", "UNKNOWN"])
        self.assertEqual(report["unmatched_transitions"], 2)
        self.assertEqual(report["max_combo"], 1)
        self.align("1,0.5")
        self.marks(500, 1500, 2500, 3500)
        self.assertEqual(self.score()["max_combo"], 2)

    def test_no_phantom_beats_and_earlier_tie_wins(self):
        self.write(FOUR)
        self.align("1,2")
        self.marks(1000, 1800, 1940, 2060, 2900, 4200, 5201, 6000)
        report = self.score()
        hits = report["sections"][0]["judgements"]
        self.assertEqual([h["grade"] for h in hits], ["GREAT", "GREAT", "GOOD", "MISS"])
        self.assertEqual(hits[0]["error_ns"], -60 * MS)
        self.assertEqual((report["unmatched_transitions"], report["outside_sections"]), (2, 3))
        self.assertEqual(report["score_percent"], 52.5)
        text = self.score("--text")
        self.assertIn("60 ms 早い", text)
        self.assertIn("200 ms 遅い", text)
        self.assertIn("範囲内の切り替えなし", text)

    def test_overlapping_bands_and_invalid_section_anchors_are_rejected(self):
        for rows in [("1,2", "1,3"), ("1,2", "3,5.3"), ("1,10", "3,2"), ("1,20",),
                     ("2,4",), ("4,4",), ("0,4",), ("1,secret-value",)]:
            self.align(*rows)
            self.score(valid=False)
        self.timeline((10, "pause"), (20, "turns"))
        self.marks(1000)
        self.align("3,11")
        self.score(valid=False)

    def test_limits_are_inclusive_across_the_entire_chart(self):
        slow = {"bpm": 40, "beats": 8, "targets": 120}
        self.write(slow, slow, {"rest_ms": 600_000}, {"rest_ms": 108_000})
        self.assertEqual(self.command("preview", self.path)["duration_ns"], 3600 * S)
        self.write(slow, slow, {"rest_ms": 600_000}, {"rest_ms": 108_001})
        self.command("preview", self.path, valid=False)
        self.write(*[dict(FOUR, targets=16)] * 64)
        self.assertEqual(self.command("preview", self.path)["targets"], 1024)
        self.command("edit", self.path, "duplicate", 64, valid=False)

    def test_fractional_target_and_two_exact_band_edges(self):
        self.write(FAST)
        self.align("1,1")
        self.marks(1000, 1800, 2200)
        result = self.score()
        self.assertEqual([h["grade"] for h in result["sections"][0]["judgements"]],
                         ["PERFECT", "GOOD", "GOOD"])
        self.marks(1000, 1801, 2199)
        self.assertEqual(self.score()["counts"]["MISS"], 2)

    def test_first_and_last_bands_do_not_extend_a_short_recording(self):
        self.timeline((1, "turns"), (2, "stationary"), (3, "turns"))
        self.write(FOUR)
        self.align("1,0")
        self.marks(0, 2001)
        result = self.score()
        self.assertEqual(result["counts"]["UNKNOWN"], 3)
        self.assertEqual(result["counts"]["SKIP"], 1)
        self.assertEqual(result["outside_sections"], 0)
        self.assertEqual(result["unmatched_transitions"], 2)
        self.assertIsNone(result["score_percent"])
        self.assertIn("記録の範囲外", self.score("--text"))

    def test_json_is_not_accepted_as_a_recording_or_as_an_anchor(self):
        self.command("score", self.path, self.path, self.ref, self.anchors, valid=False)
        self.command("score", self.path, self.windows, self.ref, self.path, valid=False)
        self.command("score", self.path, self.windows, self.path, self.anchors, valid=False)
        self.path.unlink()
        self.command("preview", self.path, valid=False)

    def test_unclosed_csv_fields_are_private_input_errors_in_every_source(self):
        for source in (self.windows, self.ref, self.anchors):
            original = source.read_bytes()
            source.write_bytes(original + b'1,"secret-value\n')
            self.score(valid=False)
            self.score("--text", valid=False)
            source.write_bytes(original)
