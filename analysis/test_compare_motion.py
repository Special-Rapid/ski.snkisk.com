"""Synthetic Android and relative Core Motion exports with independent clocks."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare_motion as pair
from replay import ANDROID, G, TimelineError, replay
from test_replay import make, MS, PRIVATE
from test_session_quality import session
from test_turn_candidates import relative_ios


RATE = "gyroscope"
WINDOW = pair.Window(500 * MS, 800 * MS, 100 * MS, 100 * MS, 5 * MS)
AXIS = (1, 2, -1)


def android(times, vectors=None, name=RATE):
    vectors = vectors or [AXIS] * len(times)
    return make({name: [(t * MS, t * MS, v) for t, v in zip(times, vectors)]})


def iphone(times, vectors=None, name="rotation-rate"):
    return relative_ios([(t * MS, t * MS, (0, 0, 0, 1)) for t in times],
                        "unknown", {name: vectors or [AXIS] * len(times)})


class ComparisonTests(unittest.TestCase):
    def test_manual_offset_and_inclusive_edges(self):
        report = pair.compare(android([399, 400, 500, 600, 601]), iphone([700, 805, 900]), RATE, WINDOW)
        self.assertEqual(report["matched"], 3)
        self.assertEqual(report["android"]["measurements"], 3)
        self.assertEqual(report["iphone"]["stream"], "rotation-rate")
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["unit"], "rad/s")
        self.assertEqual(report["p95_absolute_offset_ns"], 5 * MS)
        self.assertEqual(report["median_absolute_offset_ns"], 0)
        self.assertEqual(report["android_minus_iphone"]["x"]["rmse"], 0)

    def test_25_hz_against_100_hz_without_reuse_or_interpolation(self):
        slow = list(range(400, 601, 40))
        fast = list(range(700, 901, 10))
        report = pair.compare(android(slow), iphone(fast), RATE, WINDOW)
        self.assertEqual(report["matched"], len(slow))
        self.assertEqual(report["android"]["unmatched"], 0)
        self.assertEqual(report["iphone"]["unmatched_fraction"], 15 / 21)
        self.assertEqual(report["issues"], ["iphone_unmatched"])
        self.assertEqual(report["max_absolute_offset_ns"], 0)

    def test_nearest_only_if_it_preserves_the_number_of_matches(self):
        report = pair.compare(android([500, 504]), iphone([796, 801, 890]), RATE, WINDOW)
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["max_absolute_offset_ns"], 4 * MS)
        self.assertEqual(report["median_absolute_offset_ns"], 3.5 * MS)
        subset = pair.compare(android([500, 509, 550]), iphone([804, 808, 854, 855]), RATE, WINDOW)
        self.assertEqual(subset["matched"], 3)
        self.assertEqual(subset["max_absolute_offset_ns"], 4 * MS)

    def test_axis_reversal_and_common_units(self):
        for name in ["gravity", "linear-acceleration"]:
            a = android([500, 550], [(0, 0, G), (0, 0, G)], name)
            b = iphone([800, 850], [(0, 0, -1), (0, 0, 1)], name)
            report = pair.compare(a, b, name, WINDOW)
            self.assertEqual(report["issues"], [])
            self.assertEqual(report["unit"], "m/s^2")
            delta = report["android_minus_iphone"]
            self.assertEqual(delta["z"]["mean"], G)
            self.assertAlmostEqual(delta["z"]["rmse"], G * 2**0.5)
            self.assertEqual(delta["x"]["rmse"], 0)
            with self.assertRaises(TimelineError):
                list(replay(b, ["attitude"]))

    def test_clock_drift_unmatched_and_insufficient_coverage(self):
        a = android([410, 450, 490, 530, 570])
        b = iphone([710, 752, 794, 836, 878])
        report = pair.compare(a, b, RATE, WINDOW)
        self.assertEqual(report["matched"], 3)
        self.assertEqual(report["p95_absolute_offset_ns"], 4 * MS)
        self.assertEqual(report["issues"], ["android_unmatched", "iphone_unmatched"])
        for times, issue in [([830], "no_matches"), ([800], "single_match"), ([950], "no_matches")]:
            r = pair.compare(android([500]), iphone(times), RATE, WINDOW)
            self.assertIn(issue, r["issues"])
            self.assertIsNone(r["android_minus_iphone"])
        self.assertIsNone(r["iphone"]["unmatched_fraction"])
        self.assertIsNone(r["max_absolute_offset_ns"])

    def test_timing_faults_gaps_and_limits(self):
        wide = pair.Window(500 * MS, 800 * MS, 500 * MS, 500 * MS, 0)
        a = make({RATE: [(0, 0, AXIS), (1000 * MS, 999 * MS, AXIS, 3)]})
        report = pair.compare(a, iphone([300, 1300]), RATE, wide)
        self.assertEqual(report["issues"], ["android_timing", "iphone_timing"])
        self.assertEqual(report["android"]["missing_sequences_before_samples"], 1)
        self.assertEqual(report["android"]["early_receipts"], 1)
        self.assertEqual(report["iphone"]["longest_interval_ns"], 1000 * MS)
        for values in [(0, 0, 0, 0, 0), (10, 0, 1, 1, 0), (0, 0, 0, 61 * pair.SECOND, 0),
                       (1, 1, 0, 1, 21 * MS)]:
            with self.assertRaises(ValueError):
                pair.Window(*values)
        for key in ["MAX_SAMPLES", "MAX_ROWS"]:
            with patch.object(pair, key, 1), self.assertRaises(ValueError):
                pair.compare(android([410, 520]), iphone([710, 820]), RATE, WINDOW)

    def test_pause_crossing_is_rejected_but_resumed_segment_is_valid(self):
        def source():
            def metadata(rows, files):
                files["metadata.json"]["source"] = ANDROID
            return session(times=(400, 449, 550, 570, 600), duration=800, stream=RATE,
                           events=((450, "pause"), (550, "resume")), change=metadata)
        with self.assertRaises(ValueError):
            pair.compare(source(), iphone([700, 800, 900]), RATE, WINDOW)
        active = pair.Window(550 * MS, 700 * MS, 0, 50 * MS, 0)
        report = pair.compare(source(), iphone([700, 720, 750]), RATE, active)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["matched"], 3)

    def test_invalid_channels_reversal_and_broken_tail_outside_window(self):
        for a, b in [(iphone([810]), android([510])), (android([510]), iphone([810, 810])),
                     (android([510, 970, 940]), iphone([810])),
                     (android([510], name="gravity"), iphone([810])),
                     (android([510]), make({"rotation-rate": [(810 * MS, 810 * MS, AXIS)]}, ios=True)),
                     (android([510]), iphone([810, 2100]))]:
            with self.assertRaises(ValueError):
                pair.compare(a, b, RATE, WINDOW)
        with self.assertRaises(ValueError):
            pair.compare(android([500]), iphone([800]), "attitude", WINDOW)

    def test_local_cli_prints_only_a_complete_aggregate(self):
        with TemporaryDirectory() as temp:
            a, b = Path(temp) / "trip-a.zip", Path(temp) / "trip-b.zip"
            first, second = android([450, 550]).getvalue(), iphone([750, 850]).getvalue()
            a.write_bytes(first)
            b.write_bytes(second)
            args = [str(a), str(b), "--stream", RATE, "--android-at", "0.5", "--iphone-at", "0.800000000",
                    "--before", "0.1", "--after", "0.1", "--tolerance-ms", "0", "--aligned-axes"]

            def invoke(expected):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(pair.main(args), expected)
                for token in [temp, PRIVATE, "trip-a", "trip-b", "values_native"]:
                    self.assertNotIn(token, out.getvalue() + err.getvalue())
                if expected == 2:
                    self.assertEqual(out.getvalue(), "")
                    self.assertTrue(err.getvalue())
                    return
                self.assertFalse(err.getvalue())
                return json.loads(out.getvalue())
            self.assertEqual(invoke(0)["matched"], 2)
            self.assertEqual(a.read_bytes(), first)
            self.assertEqual(b.read_bytes(), second)
            b.write_bytes(iphone([751, 851]).getvalue())
            self.assertEqual(invoke(1)["matched"], 0)
            b.write_bytes(b"invalid")
            invoke(2)
            args.pop()
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                pair.main(args)


if __name__ == "__main__":
    unittest.main()
