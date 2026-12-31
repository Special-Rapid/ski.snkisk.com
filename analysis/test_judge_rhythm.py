"""Reference cases for the offline rhythm prototype, with no detector input."""
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import judge_rhythm as rhythm


MS = 1_000_000
S = 1000 * MS


class JudgementTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.windows = root / "windows.csv"
        self.reference = root / "reference.csv"
        self.chart = root / "chart.csv"
        self.periods((6, "turns"))
        self.marks()
        self.grid("0,1,120,2")

    def periods(self, *parts):
        lines = ["start_ns,end_ns,kind"]
        start = 0
        for end_s, kind in parts:
            lines.append(f"{start},{end_s * S},{kind}")
            start = end_s * S
        self.windows.write_text("\n".join(lines) + "\n")

    def marks(self, *times):
        self.reference.write_text("time_ns,direction\n" + "".join(f"{t},unknown\n" for t in times))

    def grid(self, *spec):
        self.chart.write_text("window_start_s,beat_s,bpm,beats\n" + "".join(row + "\n" for row in spec))

    def run_cli(self, *args, code=0, text=False):
        out, err = io.StringIO(), io.StringIO()
        argv = [str(a) for a in (self.windows, self.reference, *args)]
        with redirect_stderr(err), redirect_stdout(out):
            try:
                result = rhythm.main(argv + (["--text"] if text else []))
            except SystemExit as exit_status:  # PrivateParser rejects invalid command line arguments.
                result = exit_status.code
        self.assertEqual(result, code, err.getvalue())
        self.assertNotIn(str(self.windows.parent), out.getvalue() + err.getvalue())
        self.assertNotIn("secret-value", out.getvalue() + err.getvalue())
        if code:
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue())
        else:
            self.assertEqual(err.getvalue(), "")
            return out.getvalue() if text else json.loads(out.getvalue())

    def fixed(self, **kwargs):
        return self.run_cli("--chart", self.chart, **kwargs)

    def test_one_transition_per_target_and_earlier_tie(self):
        self.marks(0, S - MS, S + MS, 2 * S - MS, 2 * S, 3 * S, 5 * S)
        result = self.fixed()
        window = result["windows"][0]
        self.assertEqual(result["mode"], "beat")
        self.assertTrue(result["provisional"])
        self.assertEqual(result["algorithm"], "rhythm-v1")
        self.assertEqual(result["scored"], 5)
        self.assertEqual(result["max_combo"], 3)
        self.assertEqual(result["score_percent"], 80)
        self.assertEqual(window["unmatched_transitions"], 3)
        self.assertEqual([x["time_ns"] for x in window["judgements"]],
                         [None, S - MS, 2 * S, 3 * S, None, 5 * S])
        self.assertEqual([x["grade"] for x in window["judgements"]],
                         ["UNKNOWN", "PERFECT", "PERFECT", "PERFECT", "MISS", "PERFECT"])
        self.assertEqual(window["judgements"][1]["error_ns"], -MS)
        self.assertEqual(result["counts"]["UNKNOWN"], 1)
        self.assertEqual(result["counts"]["MISS"], 1)

    def test_inclusive_thresholds_and_one_ns_over(self):
        for offset, grade, points in [(0, "PERFECT", 100), (50 * MS, "PERFECT", 100),
                                      (50 * MS + 1, "GREAT", 80), (100 * MS, "GREAT", 80),
                                      (100 * MS + 1, "GOOD", 50), (200 * MS, "GOOD", 50),
                                      (200 * MS + 1, "MISS", 0)]:
            for sign in (-1, 1):
                with self.subTest(offset=offset, sign=sign):
                    self.periods((2, "turns"))
                    self.marks(S + sign * offset)
                    result = self.fixed()
                    self.assertEqual(result["counts"][grade], 1)
                    self.assertEqual(result["score_percent"], points)
                    self.assertEqual(result["scored"], 1)

    def test_incomplete_tolerance_is_unknown_even_with_a_mark(self):
        self.periods((1, "turns"))
        for anchor, scored in [(199999999, 0), (200000000, 1), (799999999, 1), (800000000, 0)]:
            self.grid(f"0,0.{anchor:09d},60,1")
            self.marks(anchor)
            result = self.fixed()
            self.assertEqual(result["scored"], scored)
            self.assertEqual(result["counts"]["UNKNOWN"], 1 - scored)
            self.assertEqual(result["score_percent"], 100 if scored else None)

    def test_breaks_and_tempo_changes_never_join_combos(self):
        self.periods((3, "turns"), (4, "safety"), (5, "pause"), (6, "unknown"),
                     (8, "turns"), (10, "turns"), (12, "turns"))
        self.grid("0,1,60,1", "6,6.5,120,1", "8,9,60,1")
        self.marks(S, 2 * S, 6500 * MS, 7 * S, 7500 * MS, 9 * S, 11 * S)
        result = self.fixed()
        self.assertEqual(result["scored"], 6)
        self.assertEqual(result["score_percent"], 100)
        self.assertEqual(result["max_combo"], 3)
        self.assertEqual(result["counts"]["MISS"], 0)
        self.assertEqual(result["duration_ns"], 12 * S)
        self.assertEqual(result["excluded_ns"]["safety"], S)
        self.assertEqual(result["excluded_ns"]["missing_grid"], 2 * S)
        self.assertEqual([w["status"] for w in result["windows"]],
                         ["observed", "SKIP", "SKIP", "UNKNOWN", "observed", "observed", "UNKNOWN"])
        self.assertEqual(result["windows"][4]["period_ns"], S // 2)
        self.assertEqual(result["windows"][-1]["reason"], "missing_grid")
        self.assertEqual(result["windows"][-1]["transitions"], 1)
        self.assertIn("SKIP", self.fixed(text=True))
        self.assertIn("UNKNOWN", self.fixed(text=True))

    def test_empty_and_all_excluded_are_not_zero_scores(self):
        self.assertEqual(self.fixed()["score_percent"], 0)  # Fully observed targets, no transitions.
        self.assertIsNone(self.run_cli()["score_percent"])
        self.periods((1, "safety"), (2, "stationary"), (3, "handling"), (4, "walking"), (5, "lift"))
        self.grid()
        result = self.fixed()
        self.assertEqual(result["scored"], 0)
        self.assertIsNone(result["score_percent"])
        self.assertEqual(result["max_combo"], 0)
        self.assertEqual(sum(result["excluded_ns"].values()), 5 * S)
        self.assertNotIn("0点", self.fixed(text=True))

    def test_even_median_is_exact_and_does_not_use_direction(self):
        self.marks(0, S, 2 * S, 3 * S + 1, 4 * S + 2)
        result = self.run_cli()
        self.assertEqual(result["mode"], "self")
        self.assertEqual(result["scored"], 4)
        self.assertEqual(result["windows"][0]["period_ns"], S + 0.5)
        self.assertEqual(result["windows"][0]["judgements"][0]["error_ns"], -0.5)
        self.assertEqual(result["max_combo"], 4)
        self.assertEqual(result["score_percent"], 100)
        self.assertIn("自己", self.run_cli(text=True))

    def test_median_needs_three_intervals_even_across_adjacent_windows(self):
        self.periods((3, "turns"), (6, "turns"))
        self.marks(0, S, 2 * S, 3 * S, 4 * S, 5 * S)
        report = self.run_cli()
        self.assertIsNone(report["score_percent"])
        self.assertEqual(report["excluded_ns"]["insufficient_intervals"], 6 * S)
        self.assertEqual(report["counts"]["MISS"], 0)
        self.assertTrue(all(w["status"] == "UNKNOWN" for w in report["windows"]))

    def test_uneven_intervals_and_constant_double_time(self):
        self.periods((10, "turns"))
        self.marks(0, S, 2 * S, 4 * S, 5 * S, 6 * S)
        result = self.run_cli()
        self.assertEqual((result["counts"]["MISS"], result["max_combo"], result["score_percent"]),
                         (1, 2, 80))
        self.marks(0, 2 * S, 4 * S, 6 * S, 8 * S)
        self.assertEqual(self.run_cli()["score_percent"], 100)
        self.assertEqual(self.fixed()["counts"]["MISS"], 5)
        self.assertEqual(self.fixed()["score_percent"], 44.44)

    def test_fractional_tempo_and_long_range(self):
        # The marked beat is near the end. Rounding each successive interval would drift.
        self.periods((10800, "turns"))
        self.grid("0,10799,123.456,2")
        period = Fraction(120 * S * 1000, 123456)
        first = 10799 * S - int(10799 * S / period) * period
        self.marks(round(first + period * 9), 10799 * S)
        result = self.fixed()
        self.assertEqual(result["counts"]["PERFECT"], 2)
        self.assertEqual(len(result["windows"][0]["judgements"]), int(10799 * S / period) + 2)
        self.assertAlmostEqual(result["windows"][0]["judgements"][9]["error_ns"],
                               float(round(first + period * 9) - first - period * 9))

    def test_aggregate_weights_judgements_not_windows_and_never_rewards_density(self):
        self.periods((2, "turns"), (7, "turns"))
        self.grid("0,1,60,1", "2,3,60,1")
        self.marks(S, 3 * S, 4 * S, 5 * S + 100 * MS)
        result = self.fixed()
        self.assertEqual([w["score_percent"] for w in result["windows"]], [100, 70])
        self.assertEqual(result["score_percent"], 76)
        self.assertEqual(result["max_combo"], 3)
        self.assertEqual(result["threshold_percent"], {"PERFECT": 5, "GREAT": 10, "GOOD": 20})
        self.assertEqual(result["points"], {"PERFECT": 100, "GREAT": 80, "GOOD": 50, "MISS": 0})
        self.marks(S, S + MS, 3 * S, 4 * S, 5 * S + 100 * MS, 5 * S + 150 * MS)
        self.assertEqual(self.fixed()["score_percent"], 76)

    def test_skipped_confidence_and_coverage_are_distinct(self):
        self.periods((2, "unknown"), (3, "safety"), (5, "turns"))
        self.grid("3,4,60,1")
        self.marks(4 * S)
        report = self.fixed()
        self.assertEqual(report["excluded_ns"], {"unknown": 2 * S, "safety": S})
        self.assertEqual(report["score_percent"], 100)
        self.assertEqual(report["scored"], 1)
        self.assertEqual([p["status"] for p in report["windows"]], ["UNKNOWN", "SKIP", "observed"])
        self.assertEqual(report["windows"][-1]["counts"]["UNKNOWN"], 1)
        self.assertNotIn(str(4 * S), self.fixed(text=True))

    def test_invalid_files_and_parameters_fail_privately(self):
        for lines in [("0,6,60,1",), ("0,1,0,1",), ("0,1,400.001,2",), ("0,1,60,65",),
                      ("0,1,1.0001,1",), ("1,2,120,1",), ("0,1,60,2", "0.0,1,60,1"),
                      ("0,secret-value,60,2",), ("0,1,60,0",), ("0,1,60,2,3",)]:
            self.grid(*lines)
            self.fixed(code=2)
        self.run_cli("--secret-value", code=2)
        self.run_cli("--chart", self.windows.parent / "secret-value", code=2)
        self.periods((1, "turns"), (2, "pause"))
        self.grid("1,1.1,60,1")
        self.fixed(code=2)
        self.marks(S)
        self.run_cli(code=2)
        self.marks(0, 0)
        self.run_cli(code=2)
        self.reference.write_bytes(b"time_ns,direction\n\xff\n")
        self.run_cli(code=2)
        self.marks()
        self.windows.write_text("start_ns,end_ns,kind\n0,100,turns\n101,200,turns\n")
        self.run_cli(code=2)
