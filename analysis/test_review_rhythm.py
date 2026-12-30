"""Deterministic reviewed timing examples independent of the motion detector."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import prepare_review
import review_rhythm as rhythm
from test_prepare_review import session


MS = 1_000_000
SECOND = 1000 * MS


class RhythmTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.windows = self.root / "windows.csv"
        self.reference = self.root / "reference.csv"
        self.anchors = self.root / "origins.csv"
        self.windows.write_text("start_ns,end_ns,kind\n0,10000000000,turns\n")
        self.marks([])
        self.origin("0,0\n")

    def marks(self, times):
        self.reference.write_text("time_ns,direction\n" + "".join(f"{t},unknown\n" for t in times))

    def origin(self, rows):
        self.anchors.write_text("window_start_s,beat_s\n" + rows)

    def run_cli(self, *args, expected=0):
        output = io.StringIO()
        error = io.StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            code = rhythm.main(list(map(str, [self.windows, self.reference, *args])))
        self.assertEqual(code, expected)
        if code:
            self.assertEqual(output.getvalue(), "")
            self.assertNotIn(str(self.root), error.getvalue())
            self.assertNotIn("PrivateValue", error.getvalue())
        else:
            self.assertEqual(error.getvalue(), "")
            return output.getvalue() if "--text" in args else json.loads(output.getvalue())

    def beat(self):
        return self.run_cli("--bpm", "120", "--beats", "2", "--anchors", self.anchors)["windows"][0]

    def test_summary_separates_steady_lag_from_skipped_beats(self):
        args = ("--bpm", "120", "--beats", "2", "--anchors", self.anchors, "--text")
        self.marks([i * SECOND + 125 * MS for i in range(5)])
        text = self.run_cli(*args)
        self.assertIn("120 BPMで2拍ごと（間隔 1,000 ms）", text)
        self.assertIn("目標間隔との差　平均 0 ms　最大 0 ms", text)
        self.assertIn("拍からのずれ　平均 125 ms　最大 125 ms", text)
        self.marks([i * SECOND * 2 for i in range(5)])
        text = self.run_cli(*args)
        self.assertIn("目標間隔との差　平均 1,000 ms　最大 1,000 ms", text)
        self.assertIn("拍からのずれ　平均 0 ms　最大 0 ms", text)

    def test_summary_without_target_shows_an_isolated_long_gap_and_small_nonzero_values(self):
        self.marks([0, SECOND, 2 * SECOND, 3 * SECOND, 6 * SECOND])
        text = self.run_cli("--text")
        self.assertIn("間隔の中央値　1,000 ms", text)
        self.assertIn("中央値からのずれ　中央値 0 ms　最大 2,000 ms", text)
        self.assertNotIn("目標", text)
        self.assertNotIn("拍", text)
        self.marks([0, 1, 3, 6, 11])
        self.assertEqual(self.run_cli("--text").count("0.1 ms未満"), 3)

    def test_summary_of_many_marks_stays_short_and_omits_identifiers(self):
        self.windows.write_text("start_ns,end_ns,kind\n0,7200000000000,turns\n")
        self.marks([i * SECOND + 123456789 for i in range(7200)])
        text = self.run_cli("--text", "--bpm", "120", "--beats", "2", "--anchors", self.anchors)
        self.assertIn("切り替え 7,200回　間隔 7,199件", text)
        self.assertIn("拍からのずれ　平均 123.5 ms　最大 123.5 ms", text)
        self.assertLess(len(text), 400)
        for value in [str(self.root), "123456789", "7200000000000", ".csv", "signed_ns"]:
            self.assertNotIn(value, text)

    def test_natural_includes_uncertain_direction_and_exposes_outlier_when_mad_is_zero(self):
        self.marks([0, SECOND, 2 * SECOND, 3 * SECOND, 6 * SECOND])
        report = self.run_cli()
        self.assertIsNone(report["target"])
        w = report["windows"][0]
        self.assertEqual((w["status"], w["intervals"]), ("observed", 4))
        self.assertEqual(w["natural"], {"median_ns": SECOND, "median_absolute_deviation_ns": 0,
                                       "relative_mad": 0, "max_absolute_deviation_ns": 2 * SECOND})
        self.assertIsNone(w["interval_error"])
        self.assertIsNone(w["phase_error"])

    def test_even_median_including_fractional_nanoseconds(self):
        self.marks([0, 1, 3, 6, 11])
        values = self.run_cli()["windows"][0]["natural"]
        self.assertEqual(values["median_ns"], 2.5)
        self.assertEqual(values["median_absolute_deviation_ns"], 1)
        self.assertEqual(values["relative_mad"], 0.4)
        self.assertEqual(values["max_absolute_deviation_ns"], 2.5)

    def test_fixed_phase_offset_and_events_before_independent_origin(self):
        self.marks([i * SECOND + 125 * MS for i in range(5)])
        self.origin("0,2\n")
        w = self.beat()
        self.assertEqual(w["interval_error"]["signed_ns"], [0] * 4)
        self.assertEqual(w["phase_error"]["signed_ns"], [125 * MS] * 5)
        self.assertEqual(w["phase_error"]["mean_absolute_ns"], 125 * MS)
        self.assertIsNone(self.run_cli("--bpm", "120", "--beats", "2")["windows"][0]["phase_error"])

    def test_doubled_period_is_not_treated_as_a_perfect_tempo(self):
        self.marks([i * SECOND * 2 for i in range(5)])
        w = self.beat()
        self.assertEqual(w["interval_error"]["signed_ns"], [SECOND] * 4)
        self.assertEqual(w["phase_error"]["max_absolute_ns"], 0)

    def test_drift_early_late_and_half_period_ties(self):
        self.marks([t * MS for t in (0, 1100, 2200, 3300, 4400, 5500, 6600, 7500)])
        w = self.beat()
        self.assertEqual(w["interval_error"]["signed_ns"], [100 * MS] * 6 + [-100 * MS])
        self.assertEqual(w["phase_error"]["signed_ns"],
                         [t * MS for t in (0, 100, 200, 300, 400, -500, -400, -500)])

    def test_window_edges_use_only_beats_in_the_same_window(self):
        self.windows.write_text("start_ns,end_ns,kind\n0,1000000000,turns\n1000000000,2000000000,turns\n")
        self.marks([100 * MS, 400 * MS, 1000 * MS, 1500 * MS, 1900 * MS])
        self.origin("0,0.9\n1,1\n")
        a, b = self.run_cli("--bpm", "120", "--beats", "2", "--anchors", self.anchors)["windows"]
        self.assertEqual(a["phase_error"]["signed_ns"], [-800 * MS, -500 * MS])
        self.assertEqual(b["phase_error"]["signed_ns"], [0, 500 * MS, 900 * MS])

    def test_no_accumulated_rounding_over_three_hours(self):
        self.windows.write_text("start_ns,end_ns,kind\n0,10800000000000,turns\n")
        self.marks([0, 9600 * SECOND, 9600 * SECOND + 439_560_440])
        w = self.run_cli("--bpm", "136.5", "--beats", "1", "--anchors", self.anchors)["windows"][0]
        self.assertEqual(w["phase_error"]["signed_ns"][:2], [0, 0])
        self.assertAlmostEqual(w["phase_error"]["signed_ns"][2], 40 / 91)
        self.assertAlmostEqual(w["interval_error"]["signed_ns"][1], 40 / 91)

    def test_review_worksheet_boundaries_pause_and_resume_never_bridge(self):
        source = session(events="500000000,pause\n600000000,resume\n")
        draft = self.root / "draft"
        ready = self.root / "ready"
        prepare_review.prepare(source, draft)
        with (draft / "intervals.csv").open("a") as f:
            f.write("0,0.5,turns,2\n0.6,0.9,turns,1\n0.9,1,turns,0\n1,1.1,safety,\n"
                    "1.1,1.4,walking,\n1.4,1.9,turns,3\n")
        with (draft / "marks.csv").open("a") as f:
            f.write("0,left\n0.2,right\n0.6,unknown\n1.4,left\n1.6,unknown\n1.8,right\n")
        prepare_review.prepare(source, ready, draft)
        self.windows, self.reference = ready / "windows.csv", ready / "reference.csv"
        self.origin("0.6,0.7\n1.4,1.4\n")
        report = self.run_cli("--bpm", "300", "--beats", "1", "--anchors", self.anchors)
        windows = report["windows"]
        self.assertEqual(report["turns_ns"], 1400 * MS)
        self.assertEqual(report["excluded_ns"], {"pause": 100 * MS, "safety": 100 * MS, "walking": 300 * MS,
                                               "unknown": 100 * MS, "lift": 0, "stationary": 0, "handling": 0})
        self.assertEqual(report["intervals"], 3)
        self.assertEqual([w["intervals"] for w in windows], [1, 0, 0, 2])
        self.assertEqual([w["transitions"] for w in windows], [2, 1, 0, 3])
        self.assertTrue(all(w["status"] == "insufficient_intervals" for w in windows))
        self.assertIsNone(windows[0]["natural"]["relative_mad"])
        self.assertIsNone(windows[0]["phase_error"])
        self.assertIsNone(windows[1]["natural"])
        self.assertEqual(windows[1]["phase_error"]["signed_ns"], [-100 * MS])
        self.assertIsNone(windows[2]["interval_error"])
        self.assertEqual(windows[3]["interval_error"]["signed_ns"], [0, 0])
        text = self.run_cli("--text", "--bpm", "300", "--beats", "1", "--anchors", self.anchors)
        head, first, second, third, last = text.split("\n\n")
        self.assertIn("4区間", head)
        self.assertIn("間隔の中央値（参考）　200 ms", first)
        self.assertIn("基準の拍が未指定", first)
        self.assertIn("間隔を測るには切り替えが2回以上必要", second)
        self.assertIn("拍からのずれ　平均 100 ms", second)
        self.assertNotIn("目標間隔との差", second)
        self.assertIn("切り替えの記録がありません", third)
        self.assertNotIn("ms", third)
        self.assertIn("切り替え 3回　間隔 2件", last)
        self.assertIn("ばらつきを見るには間隔が3件以上必要", last)
        self.assertIn("拍からのずれ　平均 0 ms", last)
        self.assertNotIn("中央値からのずれ", text)

    def test_no_observed_window_and_no_marks_are_distinct(self):
        w = self.beat()
        self.assertEqual(w["status"], "insufficient_intervals")
        self.assertIsNone(w["phase_error"])
        self.windows.write_text("start_ns,end_ns,kind\n0,10000000000,safety\n")
        self.assertEqual(self.run_cli()["windows"], [])
        self.assertEqual(self.run_cli("--text"), "確認済みのターン区間がありません。\n")
        self.marks([0])
        self.run_cli(expected=2)
        self.run_cli("--text", expected=2)
        self.windows.write_text("start_ns,end_ns,kind\n0,1000000000,turns\n1000000000,2000000000,safety\n")
        self.marks([0, SECOND])
        self.run_cli("--text", expected=2)

    def test_argument_parse_errors_never_echo_paths_or_unexpected_values(self):
        for args in [("--origins", self.anchors), ("PrivateValue",), ("--anc", self.anchors),
                     ("--te",), ("--beats",)]:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as failure:
                rhythm.main(list(map(str, [self.windows, self.reference, *args])))
            self.assertEqual(failure.exception.code, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(err.getvalue(), "Invalid arguments. Use --help to check the command format.\n")

    def test_reject_misalignment_and_invalid_values(self):
        self.windows.write_text("start_ns,end_ns,kind\n0,1000000000,turns\n1000000000,2000000000,lift\n")
        for times in [[SECOND], [2 * SECOND], [1, 1], [1, 0]]:
            self.marks(times)
            self.run_cli(expected=2)
        self.marks([1])
        for invalid in ["0,0\n0.0,0.2", "0,1", "0.1,0.5", "1,1", "0,-1", "0,PrivateValue", "0,0.0000000001"]:
            self.origin(invalid)
            self.run_cli("--bpm", "120", "--beats", "2", "--anchors", self.anchors, expected=2)
        self.run_cli("--anchors", self.anchors, expected=2)
        self.run_cli("--bpm", "120", expected=2)
        self.run_cli("--beats", "1", expected=2)
        for bpm, beats in [("0", "1"), ("400.001", "1"), ("120", "65"), ("120", "0"), ("NaN", "1"),
                           ("120", "1.5"), ("1.0001", "1"), ("1e2", "1")]:
            self.run_cli("--bpm", bpm, "--beats", beats, expected=2)


if __name__ == "__main__":
    unittest.main()
