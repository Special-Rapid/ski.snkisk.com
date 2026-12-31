"""Android auxiliary channels use the original time axis and only synthetic data."""
import io
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from replay import GEOMAGNETIC, compare, replay, summarize
from test_replay import MS, PRIVATE, U, XYZ, make, single
from test_waveform import paths
from waveform import analyze


GYRO = "gyroscope-uncalibrated"
BOTH = (0.25, -0.5, 4, 3, -1, 2)


class AdditionalSensors(unittest.TestCase):
    def test_uncalibrated_xyz_and_estimates_never_combine(self):
        for name, unit in [("accelerometer-uncalibrated", "m/s^2"), (GYRO, "rad/s"),
                           ("magnetometer-uncalibrated", "uT")]:
            with self.subTest(name=name):
                lines = []
                data = make({name: [(1, 5, BOTH), (6, 7, XYZ)]})
                summary = summarize(replay(data, [name]), lines.append)
                self.assertEqual(summary[name]["unit"], unit)
                self.assertEqual(summary[name]["bias_samples"], 1)
                self.assertEqual(json.loads(lines[0])["values"], list(BOTH[:3]))
                self.assertEqual(json.loads(lines[0])["bias"], list(BOTH[3:]))
                self.assertIsNone(json.loads(lines[1])["bias"])
                self.assertNotIn(PRIVATE, "".join(lines))
                report, svg = analyze(data, [name])
                self.assertEqual(len(paths(svg)), 6)
                self.assertTrue(report["review"])

    def test_default_behavior_and_explicit_order_with_multiple_sources(self):
        data = make({"gravity": [(1, 8, XYZ)], "magnetometer": [(2, 3, (23, 5, -9))],
                     GYRO: [(3, 7, BOTH)], GEOMAGNETIC: [(4, 4, XYZ)]})
        lines = []
        self.assertEqual(list(summarize(replay(data), lines.append)), ["gravity"])
        self.assertNotIn("bias", json.loads(lines[0]))
        self.assertEqual(set(analyze(data)[0]["streams"]), {"gravity"})
        selected = [GEOMAGNETIC, GYRO, "magnetometer"]
        rows = list(replay(data, selected, order="received"))
        self.assertEqual([s.received_ns for s in rows], [3, 4, 7])
        self.assertEqual([s.measured_ns for s in rows], [2, 4, 3])
        self.assertEqual((rows[0].unit, rows[0].values), ("uT", (23, 5, -9)))
        report, svg = analyze(data, selected)
        self.assertEqual(len(paths(svg)), 13)
        self.assertFalse(report["review"])
        self.assertIn("µT", svg)
        self.assertNotIn(PRIVATE, svg + json.dumps(report))

    def test_geomagnetic_heading_accuracy_is_not_an_axis(self):
        data = make({GEOMAGNETIC: [(1, 1, XYZ), (2, 2, (0, 0, U, U, 0.125)),
                                   (3, 3, (0, 0, -U, -U, -1)), (4, 4, (0, 0, 0, 1, 0))]})
        rows = list(replay(data, [GEOMAGNETIC]))
        self.assertEqual([s.heading_accuracy_rad for s in rows], [None, 0.125, None, 0])
        self.assertEqual(rows[0].values, (0, 0, 0, 1))
        self.assertLess(math.dist(rows[1].values, (0, 0, U, U)), 1e-12)
        self.assertEqual(rows[1].values, rows[2].values)
        self.assertEqual(summarize(rows)[GEOMAGNETIC]["heading_accuracy_samples"], 2)
        report, svg = analyze(data, [GEOMAGNETIC])
        self.assertEqual(len(paths(svg)), 4)
        self.assertNotIn("bias", report["streams"][GEOMAGNETIC])

    def test_missing_bias_does_not_invent_a_zero_or_bridge_a_hole(self):
        data = make({GYRO: [(1, 1, BOTH), (2, 2, XYZ), (3, 3, BOTH)]})
        report, svg = analyze(data, [GYRO], width=1)
        trace = report["streams"][GYRO]
        self.assertEqual((trace["samples"], trace["bias"]["samples"], trace["bias"]["unavailable"]), (3, 2, 1))
        self.assertEqual(trace["bias"]["window"]["axes"]["x"], {"min": 3.0, "max": 3.0})
        self.assertEqual([p.count("M") for p in paths(svg)], [1] * 3 + [2] * 3)
        report, svg = analyze(single(GYRO, XYZ), [GYRO])
        self.assertTrue(report["review"])
        self.assertEqual(report["streams"][GYRO]["bias"]["window"]["axes"], {})
        self.assertEqual(len(paths(svg)), 3)
        self.assertIn("推定値がありません", svg)

    def test_bias_recovery_before_the_view_does_not_mark_an_unrelated_point(self):
        data = make({GYRO: [(1, 1, XYZ), (2, 2, BOTH), (3, 3, BOTH), (4, 4, BOTH)]})
        report, svg = analyze(data, [GYRO], start=3, span=1, width=1)
        self.assertTrue(report["review"])
        self.assertEqual(report["streams"][GYRO]["bias"]["window"]["samples"], 2)
        self.assertIn("記録全体 推定値あり 3 件", svg)
        self.assertIn("推定値なし 1 件", svg)
        self.assertNotIn('stroke-dasharray="3 4"', svg)
        _, boundary = analyze(data, [GYRO], start=2, span=2, width=1)
        self.assertIn('stroke-dasharray="3 4"', boundary)

    def test_pause_breaks_all_six_axes_without_marking_a_gap(self):
        source = make({GYRO: [(0, 0, BOTH), (100 * MS, 100 * MS, BOTH),
                              (900 * MS, 900 * MS, BOTH), (1000 * MS, 1000 * MS, BOTH)]})
        archive = io.BytesIO(source.getvalue())
        with ZipFile(archive, "a") as output:
            output.writestr("events.csv", "session_elapsed_ns,event\n200000000,pause\n900000000,resume\n")
        report, svg = analyze(archive, [GYRO], width=1)
        self.assertEqual([p.count("M") for p in paths(svg)], [2] * 6)
        self.assertFalse(report["review"])
        self.assertEqual(report["streams"][GYRO]["bias"]["window"]["breaks"], 1)

    def test_comparison_keeps_bias_distance_separate_and_counts_only_matched_estimates(self):
        a = single(GYRO, BOTH)
        b = single(GYRO, BOTH[:3] + (6, 3, 2))
        report = compare(a, b, GYRO, GYRO)
        self.assertEqual((report["max_difference"], report["max_bias_difference"]), (0, 5))
        self.assertEqual(report["bias_matched_times"], 1)
        report = compare(a, single(GYRO, XYZ), GYRO, GYRO)
        self.assertIsNone(report["max_bias_difference"])
        self.assertEqual(report["bias_matched_times"], 0)

    def test_missing_bias_signals_review_in_the_cli_and_comparison(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.zip"
            command = [sys.executable, "-B", str(Path(__file__).with_name("replay.py")), str(path),
                       "--stream", GYRO]
            for values, expected in [(XYZ, 1), (BOTH, 0)]:
                path.write_bytes(single(GYRO, values).getvalue())
                for flags in [[], ["--compare", str(path), "--against", GYRO]]:
                    result = subprocess.run(command + flags, capture_output=True, text=True)
                    self.assertEqual(result.returncode, expected)
                    self.assertEqual(result.stderr, "")
                    self.assertNotIn(PRIVATE, result.stdout)
                    self.assertNotIn("values", result.stdout)

    def test_partial_or_invalid_component_sets_do_not_become_valid_measurements(self):
        for name, values in [(GYRO, BOTH[:4]), (GYRO, BOTH[:5]), (GYRO, BOTH + (1,)),
                             (GYRO, BOTH[:5] + (float("nan"),)), ("magnetometer", BOTH),
                             (GEOMAGNETIC, (1, 2, 3)), (GEOMAGNETIC, (0, 0, 0, 1, float("inf")))]:
            with self.subTest(name=name, values=values), self.assertRaises(ValueError):
                analyze(single(name, values), [name])
        with self.assertRaises(ValueError):
            list(replay(single(GYRO, BOTH, ios=True), [GYRO]))
