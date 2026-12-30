"""Independent marks and synthetic sensor values only."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import candidate_motion as motion
import compare_detectors
import prepare_review
from replay import G
from test_android_motion import motion_zip
from test_check_quarter_turn import rewrite
from test_gravity_turns import rows, signed
from test_replay import make, MS, PRIVATE
from test_turn_candidates import STREAM, data, relative_ios


TIMES = range(0, 2000, 20)
CONFIRMED = 840
LINEAR = "linear-acceleration"


def vector(t):
    return (3, 4, 0) if t % 40 else (0, 0, -5)


def android(extra, *, pause=False):
    channels = {STREAM: data(TIMES)}
    if extra is not None:
        channels[LINEAR] = extra
    if pause:
        for key in channels:
            channels[key] = [row for row in channels[key] if not 900 * MS <= row[0] < 1100 * MS]
    source = make(channels)
    if pause:
        with ZipFile(source, "a") as archive:
            archive.writestr("events.csv", "session_elapsed_ns,event\n900000000,pause\n1100000000,resume\n")
        source.seek(0)
    return source


def iphone():
    return relative_ios(data(TIMES), "unknown", {
        "gravity": [(0, 0, -1)] * len(TIMES),
        "rotation-rate": [(0, 0, signed(t)) for t in TIMES],
        LINEAR: [tuple(-v / G for v in vector(t)) for t in TIMES],
    })


class CandidateMotionTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "private.zip"
        self.review = self.root / "worksheet"

    def write(self, source, periods="0,1,turns,2\n1,2,walking,\n", marks="0.3,left\n0.6,right\n"):
        self.source.write_bytes(source.getvalue())
        prepare_review.prepare(source, self.review)
        for name, text in [("intervals.csv", periods), ("marks.csv", marks)]:
            with (self.review / name).open("a") as target:
                target.write(text)

    def run_tool(self, expected=0, stream=STREAM, timing="threshold", *, long_android=False):
        args = [str(self.source), "--review", str(self.review), "--stream", stream,
                "--timing", timing, "--tolerance-ms", "150"]
        if long_android:
            args.append("--long-android")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(motion.main(args), expected, err.getvalue())
        for token in (str(self.root), "private.zip", "worksheet", PRIVATE, "840000000", "values_native"):
            self.assertNotIn(token, out.getvalue())
        self.assertNotIn(str(self.root), err.getvalue())
        if expected == 2:
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue())
            return
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def test_same_matches_and_misses_as_existing_scorer(self):
        self.write(android(rows(TIMES, vector)))
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        for timing in ("threshold", "zero-crossing"):
            result = self.run_tool(timing=timing)
            with compare_detectors.verified_review(self.source, self.review,
                                                   long_android=False, deadline=float("inf")) as inputs:
                source, work, verified, _ = inputs
                score = compare_detectors.score(source, STREAM, timing, verified, work / "trial", 150)
            self.assertEqual(result["score"], score["score"])
            groups = result["acceleration"]["by_activity"]
            for kind, label in (("turns", "tp"), ("walking", "fp"), ("turns", "fn")):
                row = groups[kind][label]
                self.assertEqual(row["count"], 1)
                self.assertEqual(row["states"]["varying"], 1)
                self.assertAlmostEqual(row["mean_event_rms_m_s2"], 5)
            self.assertNotIn("safety", groups)
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)

    def test_ios_rate_can_run_without_resolving_attitude(self):
        self.write(iphone())
        groups = self.run_tool(stream="rotation-rate")["acceleration"]["by_activity"]
        self.assertAlmostEqual(groups["turns"]["tp"]["mean_event_rms_m_s2"], 5)
        self.run_tool(2, "attitude")

    def test_absence_is_not_a_zero_acceleration(self):
        self.write(android(None))
        report = self.run_tool(1)
        self.assertEqual(report["score"]["detection"]["fp"], 1)
        self.assertEqual(report["acceleration"]["by_activity"]["walking"]["fp"]["states"]["not_recorded"], 1)

    def test_fixed_zero_and_constant_nonzero_are_separate(self):
        self.write(android(rows(TIMES, lambda t: (0, 0, int(t >= 1000)))))
        groups = self.run_tool(1)["acceleration"]["by_activity"]
        self.assertEqual(groups["turns"]["tp"]["states"]["zero"], 1)
        self.assertEqual(groups["walking"]["fp"]["states"]["constant"], 1)
        self.assertIsNone(groups["turns"]["tp"]["mean_event_rms_m_s2"])

    def test_confirmation_across_safety_and_unreviewed_periods(self):
        self.write(android(rows(TIMES, vector)), "0,0.8,handling,\n0.8,1.6,safety,\n", "")
        result = self.run_tool(1)
        self.assertEqual(result["score"]["detection"]["fp"], 1)
        self.assertEqual(result["score"]["by_activity"]["safety"]["predictions"], 1)
        self.assertEqual(result["acceleration"]["by_activity"]["handling"]["fp"]["states"]["boundary"], 1)

    def test_miss_near_resume_cannot_use_the_previous_recording(self):
        self.write(android(rows(TIMES, vector), pause=True), "1.1,1.2,turns,1\n", "1.15,left\n")
        row = self.run_tool(1)["acceleration"]["by_activity"]["turns"]["fn"]
        self.assertEqual(row["states"]["boundary"], 1)

    def test_zip_binding_and_timeline_and_work_limits(self):
        self.write(android(rows(TIMES, vector)))
        with patch.object(motion, "MAX_VISITS", 1):
            self.run_tool(2)
        self.source.write_bytes(android(None).getvalue())
        self.run_tool(2)

    def test_read_past_last_event_and_reject_bad_tail(self):
        self.write(android(rows(TIMES, vector) + rows([1960], vector)))
        self.run_tool(2)

    def test_values_after_the_decision_are_invisible_even_in_the_same_activity(self):
        # The last on-time sample reaches the detector at exactly 840 ms. Later rows
        # include one measured before the decision but received immediately after it.
        extra = rows(range(0, 741, 20), vector)
        extra[-1] = (740 * MS, CONFIRMED * MS, vector(740))
        extra += [(830 * MS, CONFIRMED * MS + 1, (999, 0, 0)), (841 * MS, 842 * MS, (999, 0, 0))]
        extra += rows(range(1000, 2000, 20), vector)
        self.write(android(extra))
        groups = self.run_tool()["acceleration"]["by_activity"]
        self.assertEqual(groups["turns"]["tp"]["mean_event_rms_m_s2"], 5)

    def test_insufficient_coverage_when_receipts_are_late(self):
        self.write(android([(t, t + 101 * MS, v) for t, _, v in rows(range(0, 1800, 20), vector)]))
        groups = self.run_tool(1)["acceleration"]["by_activity"]
        self.assertEqual(groups["turns"]["tp"]["states"]["late"], 1)
        self.assertEqual(groups["turns"]["fn"]["states"]["late"], 1)
        self.assertIsNone(groups["walking"]["fp"]["mean_event_rms_m_s2"])

    def test_decision_received_at_activity_end_and_lookback_at_activity_start(self):
        points = [(t, t + 20 * MS, q) for t, _, q in data(TIMES)]
        self.write(make({STREAM: points, LINEAR: rows(TIMES, vector)}),
                   "0.59,0.86,turns,1\n1.19,1.461,walking,\n", "0.6,right\n")
        groups = self.run_tool(1)["acceleration"]["by_activity"]
        self.assertEqual(groups["turns"]["tp"]["states"]["boundary"], 1)
        self.assertEqual(groups["walking"]["fp"]["states"]["varying"], 1)

    def test_mismatched_iphone_frame_fails_before_any_summary(self):
        def skew(files):
            key = LINEAR + ".csv"
            files[key] = files[key].replace(",800000000,800000000,", ",800000000,800000001,")

        self.write(rewrite(iphone(), skew))
        self.run_tool(2, "rotation-rate")

    def test_unobserved_interior_and_edge_with_a_single_sample(self):
        extra = [(t, t, vector(t // MS)) for t in [700 * MS, 1200 * MS, 1350 * MS, 1430 * MS]]
        self.write(android(extra))
        groups = self.run_tool(1)["acceleration"]["by_activity"]
        for kind, label in (("turns", "tp"), ("turns", "fn"), ("walking", "fp")):
            self.assertEqual(groups[kind][label]["states"]["gap"], 1)

    def test_early_receipt_or_missing_sequence_only_affects_its_window(self):
        extra = []
        for n, (t, r, values) in enumerate(rows(TIMES, vector), 1):
            extra.append((t, r - (t == 800 * MS), values, n + (t >= 1300 * MS)))
        self.write(android(extra))
        groups = self.run_tool(1)["acceleration"]["by_activity"]
        self.assertEqual(groups["turns"]["tp"]["states"]["clock"], 1)
        self.assertEqual(groups["walking"]["fp"]["states"]["gap"], 1)
        self.assertEqual(groups["turns"]["fn"]["states"]["varying"], 1)

    def test_registered_without_rows_is_a_gap(self):
        self.write(android([]))
        result = self.run_tool(1)["acceleration"]
        self.assertTrue(result["recorded"])
        self.assertEqual(result["by_activity"]["walking"]["fp"]["states"]["gap"], 1)

    def test_motion_only_and_rate_change(self):
        times = list(range(0, 1600, 20)) + list(range(1800, 2000, 40))
        streams = {STREAM: data(times), LINEAR: rows(times, vector)}
        samples = {k: [(t // MS, r // MS, " ".join(map(str, v))) for t, r, v in points]
                   for k, points in streams.items()}
        events = "session_elapsed_ns,event\n1600000000,pause\n1800000000,resume\n1800000000,rate_25hz\n"
        self.write(motion_zip(samples=samples, events=events, end={"elapsed_ns": "2000000000"}),
                   "0,1,turns,1\n1,1.6,walking,\n", "0.6,right\n")
        self.assertEqual(self.run_tool()["acceleration"]["by_activity"]["walking"]["fp"]["states"]["varying"], 1)

    def test_long_android_count_is_checked_after_the_last_probe(self):
        def counts(files):
            files["events.csv"] = "session_elapsed_ns,event\n"
            files["end.json"] = json.dumps(dict(json.loads(files["end.json"]), samples=201))
            files["recording-quality.json"] = json.dumps({STREAM: {"count": 100}, LINEAR: {"count": 101}})

        self.write(rewrite(android(rows(TIMES, vector)), counts))
        self.run_tool(2, long_android=True)

    def test_mutated_worksheet_yields_no_partial_result(self):
        self.write(android(rows(TIMES, vector)))
        original = motion.measure

        def change(*args):
            with (self.review / "marks.csv").open("a") as output:
                output.write("1.5,right\n")
            return original(*args)

        with patch.object(motion, "measure", change):
            self.run_tool(2)

    def test_no_marks_and_no_predictions_does_not_validate_the_signal(self):
        self.write(android(rows(TIMES, vector)), "1.8,2,stationary,\n", "")
        result = self.run_tool(1)
        self.assertEqual(result["score"]["detection"]["fp"], 0)
        self.assertTrue(result["review"])


if __name__ == "__main__":
    unittest.main()
