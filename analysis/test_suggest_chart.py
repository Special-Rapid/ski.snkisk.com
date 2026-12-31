"""Derive reusable tempo settings from synthetic, independently marked windows."""
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import unittest

import ski_chart
import suggest_chart as suggest


MS = 1_000_000
S = 1000 * MS


class Suggestions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ref = root / "secret-value.csv"
        self.windows = root / "windows.csv"
        self.windows.write_text("start_ns,end_ns,kind\n"
                                "0,5000000000,turns\n"
                                "5000000000,6000000000,safety\n"
                                "6000000000,10000000000,turns\n"
                                "10000000000,13000000000,unknown\n"
                                "13000000000,16000000000,turns\n")
        self.marks(1000, 2000, 2990, 4010, 6000, 6500, 7000, 7500, 13000, 14000, 15000)

    def marks(self, *values):
        self.ref.write_text("time_ns,direction\n" + "".join(f"{m * MS},left\n" for m in values))

    def run_cli(self, *args, bad=False):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                code = suggest.main([str(self.windows), str(self.ref), *args])
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, 2 if bad else 0, errors.getvalue())
        for word in ("secret-value", str(self.ref.parent)):
            self.assertNotIn(word, output.getvalue() + errors.getvalue())
        if bad:
            self.assertEqual("", output.getvalue())
            self.assertTrue(errors.getvalue())
            return
        self.assertEqual("", errors.getvalue())
        return output.getvalue() if "--text" in args else json.loads(output.getvalue())

    def test_never_cross_a_break_and_keep_dispersion_separate_from_fit(self):
        one, two, three = self.run_cli()["candidates"]
        self.assertEqual(one["intervals"], 3)
        self.assertEqual(one["median_ns"], S)
        self.assertEqual(one["mad_ns"], 10 * MS)
        self.assertEqual(one["max_deviation_ns"], 20 * MS)
        self.assertEqual(one["difference_ns"], 0)
        self.assertEqual((one["bpm"], one["beats"]), (120, 2))
        self.assertEqual((two["bpm"], two["beats"]), (120, 1))
        self.assertEqual(three["status"], "insufficient_intervals")
        self.assertNotIn("bpm", three)
        self.assertIn("120 BPM", self.run_cli("--text"))

    def test_choosing_only_exports_reusable_settings(self):
        chart = self.run_cli("--select", "2", "1", "--targets", "6", "--rest-ms", "1750")
        self.assertEqual(chart, {
            "format": "ski-chart-v1",
            "sections": [{"bpm": 120, "beats": 1, "targets": 6}, {"rest_ms": 1750},
                         {"bpm": 120, "beats": 2, "targets": 6}],
        })
        self.assertEqual(ski_chart.preview(ski_chart.validate(chart))["targets"], 12)
        self.assertEqual(self.run_cli("--select", "1", "1", "--rest-ms", "0")["sections"],
                         [{"bpm": 120, "beats": 2, "targets": 8}] * 2)

    def test_unchanged_chart_after_translation_or_changing_direction_or_sample_count(self):
        original = self.run_cli("--select", "1")
        self.marks(111, 1111, 2111, 3111, 4111)
        self.ref.write_text(self.ref.read_text().replace(",left", ",right"))
        self.assertEqual(original, self.run_cli("--select", "1"))

    def test_only_confirmed_transitions_are_accepted(self):
        for bad in [(5000,), (11000,), (200, 200), (3000, 2000), (16000,)]:
            self.marks(*bad)
            self.run_cli(bad=True)
            self.run_cli("--select", "1", bad=True)
        self.ref.unlink()
        self.run_cli("--text", bad=True)

    def test_no_candidate_on_empty_or_out_of_range_data(self):
        self.marks()
        self.assertTrue(all(c["status"] == "insufficient_intervals" for c in self.run_cli()["candidates"]))
        self.marks(100, 349, 598, 847)
        self.assertEqual(self.run_cli()["candidates"][0]["status"], "out_of_range")
        self.run_cli("--select", "1", bad=True)
        self.windows.write_text("start_ns,end_ns,kind\n0,20000000000,unknown\n")
        self.marks()
        self.assertEqual(self.run_cli()["candidates"], [])
        self.assertIn("確認済み", self.run_cli("--text"))

    def test_invalid_csv_in_either_input_does_not_echo_paths_or_rows(self):
        for source in (self.windows, self.ref):
            original = source.read_bytes()
            source.write_bytes(original + b'1,"secret-value\n')
            self.run_cli(bad=True)
            self.run_cli("--select", "1", bad=True)
            source.write_bytes(original)

    def test_repeated_options_do_not_silently_replace_the_first_value(self):
        for args in (("--select", "3", "--select", "1"), ("--select=1", "--select=2"),
                     ("--select", "1", "--targets", "0", "--targets=8"),
                     ("--select", "2", "--rest-ms=0", "--rest-ms", "1")):
            with self.subTest(options=args):
                self.run_cli(*args, bad=True)
        self.assertEqual(2, len(self.run_cli("--select", "1", "1", "--rest-ms", "0")["sections"]))

    def test_invalid_selection_never_emits_a_partial_chart(self):
        for args in (("--select",), ("--select", "0"), ("--select", "2", "3"),
                     ("--select", "1", "4"), ("--select", "-1"), ("--select", "1", "--text"),
                     ("--targets", "3"), ("--select", "1", "--targets", "121"),
                     ("--select", "2", "--rest-ms", "-1"), ("--select", "1", "--rest-ms", "600001"),
                     ("--select", "1", "--targets", "0"), ("--select", *(["2"] * 33)),
                     ("--sel", "1"), ("--select", "secret-value")):
            self.run_cli(*args, bad=True)

    def test_minimum_and_maximum_are_exact_even_for_half_nanoseconds(self):
        self.assertIsNone(suggest.closest(250 * MS - .5))
        self.assertEqual(suggest.closest(250 * MS), (240, 1))
        self.assertEqual(suggest.closest(12 * S), (40, 8))
        self.assertIsNone(suggest.closest(12 * S + .5))
        for sample in (250 * MS + .5, 333333333, 600000001.5, 2053500000, 5519000000, 11 * S):
            ideal = Fraction(sample)
            error, _, beats, bpm = min(
                (abs(Fraction(b * 60 * S, t) - ideal), abs(t - 120), b, t)
                for t in range(40, 241) for b in range(1, 9)
            )
            self.assertEqual((bpm, beats), suggest.closest(sample))
