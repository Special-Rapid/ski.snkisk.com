"""Synthetic stationary windows with known device axes and independent channel timing."""
import contextlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_quarter_turn as turn
import check_stationary as still
from replay import G
from test_android_motion import motion_zip
from test_check_quarter_turn import TIMES, android, iphone, rewrite, vectors
from test_replay import MS, PRIVATE
from test_reported_intervals import reported


FULL = (0, 4000 * MS)


class StationaryTests(unittest.TestCase):
    def test_common_axes_include_sign_and_units_without_assuming_attitude(self):
        for up in ((0, 0, 1), (0, 0, -1), (0, 1, 0), (-1, 0, 0), (0, 0, 1 / G)):
            data = vectors(up=up, angle=0)
            for source in (android(data), iphone(data)):
                summary = still.inspect(source, FULL)["summary"]
                self.assertEqual(summary["mean_gravity_xyz_m_s2"], [v * G for v in up])
                self.assertAlmostEqual(summary["mean_gravity_magnitude_m_s2"], G * math.hypot(*up))
                for metric in ("gravity_rms_deviation_m_s2", "angular_speed_rms_rad_s", "angular_speed_max_rad_s"):
                    self.assertEqual(summary[metric], 0)

    def test_vector_deviation_and_angular_speed_with_a_single_peak(self):
        times = (0, 50, 100, 150)
        data = {"gravity": [(t, t, (1, 2 + (1 if t < 100 else -1), 9)) for t in times],
                "gyroscope": [(t, t, (3, 4, 0) if t == 100 else (0, 0, 0)) for t in times]}
        for source in (android(data), iphone(data, times=times)):
            result = still.inspect(source, (0, 150 * MS))["summary"]
            for value, expected in zip(result["mean_gravity_xyz_m_s2"], (1, 2, 9)):
                self.assertAlmostEqual(value, expected, places=12)
            self.assertAlmostEqual(result["gravity_rms_deviation_m_s2"], 1)
            self.assertAlmostEqual(result["mean_gravity_magnitude_m_s2"], math.sqrt(86))
            self.assertEqual(result["angular_speed_rms_rad_s"], 2.5)
            self.assertEqual(result["angular_speed_max_rad_s"], 5)

    def test_independent_motion_share_and_measured_edges(self):
        samples = {"gravity": [(t, t, "0 0 9.81") for t in (10, 50, 100, 200, 270)],
                   "gyroscope": [(t, t, "0 0 2") for t in range(0, 301, 20)]}
        source = motion_zip(samples=samples, events="session_elapsed_ns,event\n",
                            end=dict(pause_count=0, paused_ns="0", rate_changes=0, final_requested_hz=50))
        res = still.inspect(source, (0, 300 * MS))
        self.assertEqual(res["summary"]["angular_speed_rms_rad_s"], 2)
        gravity = res["coverage"]["gravity"]
        self.assertEqual((gravity["measurements"], res["coverage"]["gyroscope"]["measurements"]), (5, 16))
        self.assertEqual((gravity["leading_ns"], gravity["longest_interval_ns"], gravity["trailing_ns"]),
                         (10 * MS, 100 * MS, 30 * MS))

    def test_only_the_closed_interval_contributes_and_hidden_errors_still_stop_the_scan(self):
        data = vectors(angle=0)
        data["gyroscope"][0] = (0, 0, (1, 0, 0))
        data["gyroscope"][-1] = (4000, 4000, (2, 0, 0))
        bounds = 20 * MS, 3980 * MS
        for source in (android(data), iphone(data)):
            report = still.inspect(source, bounds)
            self.assertEqual(report["summary"]["angular_speed_max_rad_s"], 0)
            self.assertEqual(report["coverage"]["gravity"]["measurements"], len(TIMES) - 2)
        data["gyroscope"][-1] = (3979, 3979, (0, 0, 0))
        with self.assertRaises(ValueError):
            still.inspect(android(data), bounds)

    def test_sparse_delayed_or_paused_intervals_never_get_a_summary(self):
        def paused(files):
            files["events.csv"] += "1020000000,pause\n1180000000,resume\n"
        data = {key: [r for r in rows if not 1000 < r[0] < 1200] for key, rows in vectors().items()}
        source = android(data, change=paused, pause_count=1, paused_ns=str(160 * MS))
        report = still.inspect(source, FULL)
        self.assertIn("paused", report["window_issues"])
        self.assertIsNone(report["summary"])
        self.assertIsNotNone(still.inspect(source, (1200 * MS, 2400 * MS))["summary"])
        for bounds, issue in ((FULL, "sparse"), ((1050 * MS, 1300 * MS), "uncovered_edge"),
                              ((1050 * MS, 1150 * MS), "too_few_measurements")):
            report = still.inspect(android(data), bounds)
            self.assertIsNone(report["summary"])
            self.assertIn(issue, report["coverage"]["gyroscope"]["issues"])
        data = vectors()
        data["gyroscope"][-1] = (4000, 4251, (0, 0, 0))
        report = still.inspect(android(data, elapsed_ns=str(4300 * MS)), FULL)
        self.assertIsNone(report["summary"])
        self.assertEqual(report["coverage"]["gyroscope"]["late_receipts"], 1)

    def test_sequence_skip_early_receipt_and_warning_scope(self):
        def skip(files):
            files["gyroscope.csv"] = files["gyroscope.csv"].replace(",gyroscope,201,", ",gyroscope,202,")
        report = still.inspect(android(change=skip), FULL)
        self.assertEqual(report["coverage"]["gyroscope"]["missing_sequences"], 1)
        self.assertIsNone(report["summary"])
        data = vectors()
        data["gravity"][50] = (1000, 999, (0, 0, G))
        report = still.inspect(android(data), FULL)
        self.assertEqual(report["coverage"]["gravity"]["early_receipts"], 1)
        self.assertIsNone(report["summary"])
        self.assertIsNotNone(still.inspect(android(data), (1100 * MS, 1400 * MS))["summary"])
        def flagged(files):
            files["gravity.csv"] = files["gravity.csv"].replace(",ok,", ",gap,", 1)
        source = rewrite(iphone(vectors(), timing_warnings=1), flagged)
        report = still.inspect(source, FULL)
        self.assertIn("reported_timing", report["window_issues"])
        self.assertIsNone(report["summary"])
        crop = still.inspect(source, (1000 * MS, 2000 * MS))
        self.assertEqual(crop["window_issues"], [])
        self.assertEqual(crop["recording_issues"], ["reported_timing"])
        self.assertIsNotNone(crop["summary"])

    def test_reported_iphone_and_insufficient_coverage(self):
        report = still.inspect(reported(), (0, 100))
        self.assertEqual(report["platform"], "iOS")
        self.assertIsNone(report["summary"])
        self.assertEqual(report["coverage"]["rotation-rate"]["issues"], ["too_few_measurements"])
        with self.assertRaises(ValueError):
            still.inspect(reported(omit=True), (0, 100))

    def test_long_tail_and_limits(self):
        offset = 7196000
        late = {key: [(t + offset, r + offset, xyz) for t, r, xyz in values]
                for key, values in vectors(angle=0).items()}
        source = android(late, elapsed_ns=str(7200000 * MS))
        report = still.inspect(source, (offset * MS, 7200000 * MS))
        self.assertEqual(report["summary"]["angular_speed_max_rad_s"], 0)
        for bad in (None, (0, 0), (0, 30_000 * MS + 1), (0, 7200001 * MS), (15, 10)):
            with self.assertRaises(ValueError):
                still.inspect(source, bad)
        for name in ("MAX_SOURCE_ROWS", "MAX_ROWS"):
            with patch.object(turn, name, 401), self.assertRaises(ValueError):
                still.inspect(android(), FULL)

    def test_cli_does_not_publish_paths_or_selected_times_and_detects_changes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "private-session.zip"

            def run():
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    result = still.main([str(path), "--window", "1.200000123", "3.400000123"])
                for secret in (str(path), path.name, PRIVATE, "1.200000123", "1200000123", "3400000123"):
                    self.assertNotIn(secret, out.getvalue() + err.getvalue())
                if result == 2:
                    self.assertEqual(out.getvalue(), "")
                else:
                    self.assertEqual(json.loads(out.getvalue())["window_duration_ns"], 2200 * MS)
                return result

            path.write_bytes(android().getvalue())
            self.assertEqual(run(), 0)
            with patch.object(still, "identity", side_effect=[(1,), (2,)]):
                self.assertEqual(run(), 2)
            path.write_bytes(iphone(vectors(), timing_warnings=1).getvalue())
            self.assertEqual(run(), 1)
            path.write_bytes(b"invalid")
            self.assertEqual(run(), 2)


if __name__ == "__main__":
    unittest.main()
