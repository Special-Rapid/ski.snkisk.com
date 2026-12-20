"""Synthetic controls in the same four-channel format as an iPhone export."""
import contextlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import check_attitude as check
import replay
from test_replay import elapsed_fixture, make, MS, PRIVATE
from test_turn_candidates import relative_ios


def motion(direction=check.DEVICE, *, mode="two", times=range(0, 2001, 20), flip=True,
           declared="unknown", early=None):
    """Analytic Rx(x) Ry(y) controls, without the analysis code's quaternion operations."""
    rows, gravity, rates = [], [], []
    for i, ms in enumerate(times):
        phase = math.pi * ms / 1000
        x = 0.4 + 0.6 * math.sin(phase)
        dx = 0.6 * math.pi * math.cos(phase)
        y = 0.5 * (1 - math.cos(phase))
        dy = 0.5 * math.pi * math.sin(phase)
        if mode == "single":
            y, dy = 0.6, 0
        if mode == "static":
            x, dx, y, dy = 0, 0, 0, 0
        sx, cx = math.sin(x / 2), math.cos(x / 2)
        sy, cy = math.sin(y / 2), math.cos(y / 2)
        sign = 1 if direction == check.DEVICE else -1
        q = (sign * sx * cy, sign * cx * sy, sign * sx * sy, cx * cy)
        if mode == "frozen":
            q = (0, 0, 0, 1)
        if flip and i % 2:
            q = tuple(-v for v in q)
        rows.append((ms * MS, ms * MS - int(ms == early), q))
        gravity.append((math.sin(y)*math.cos(x), -math.sin(x), -math.cos(y)*math.cos(x)))
        rates.append((dx*math.cos(y), dy, dx*math.sin(y)))
    return relative_ios(rows, declared, {"gravity": gravity, "rotation-rate": rates})


def edit(source, name, modify):
    changed = io.BytesIO()
    with ZipFile(source) as old, ZipFile(changed, "w") as new:
        for member in old.namelist():
            data = old.read(member).decode()
            new.writestr(member, modify(data) if member == name else data)
    changed.seek(0)
    return changed


class ComparisonTests(unittest.TestCase):
    def test_tilted_two_axis_motion_for_both_conventions_and_sign_flips(self):
        for right, other in [(check.DEVICE, check.REFERENCE), (check.REFERENCE, check.DEVICE)]:
            for flip in [False, True]:
                with self.subTest(right=right, flip=flip):
                    report = check.compare(motion(right, flip=flip))
                    self.assertEqual(report["issues"], [])
                    self.assertEqual(report["frames"], 101)
                    self.assertEqual(report["moving_ns"], 2 * replay.SECOND)
                    self.assertGreater(report["axis_spread"], 0.4)
                    matches = report["comparisons"][right]
                    errors = report["comparisons"][other]
                    self.assertEqual(matches["gravity_error_deg"]["count"], 101)
                    self.assertLess(matches["gravity_error_deg"]["p95"], 1e-10)
                    self.assertGreater(errors["gravity_error_deg"]["median"], 20)
                    self.assertEqual(matches["moving_rate_error_rad_s"]["count"], 100)
                    self.assertLess(matches["moving_rate_error_rad_s"]["rms"], 0.002)
                    self.assertGreater(errors["moving_rate_error_rad_s"]["rms"], 1)
                    self.assertNotIn("direction", report)

    def test_unknown_remains_unavailable_for_normal_analysis(self):
        source = motion()
        before = source.getvalue()
        report = check.compare(source)
        self.assertEqual(before, source.getvalue())
        self.assertEqual(report, check.compare(motion(declared=check.REFERENCE)))
        for result in (replay.replay(source), replay.attitude_samples(source, "attitude")):
            with self.assertRaises(replay.TimelineError):
                list(result)
        self.assertEqual(len(list(replay.replay(source, ["gravity"]))), 101)

    def test_stationary_single_axis_and_frozen_attitude(self):
        still = check.compare(motion(mode="static"))
        self.assertCountEqual(still["issues"], ["limited_motion", "limited_axis_variation", "limited_tilt"])
        self.assertIsNone(still["axis_spread"])
        self.assertIsNone(still["comparisons"][check.DEVICE]["moving_rate_error_rad_s"]["rms"])
        oblique = check.compare(motion(mode="single"))
        self.assertAlmostEqual(oblique["axis_spread"], 0)
        self.assertEqual(oblique["issues"], ["limited_axis_variation"])
        self.assertIn("indistinguishable_errors", check.compare(motion(mode="frozen"))["issues"])

    def test_gaps_edges_and_early_receipts_never_bridge(self):
        times = list(range(300, 901, 20)) + list(range(1200, 1701, 20))
        report = check.compare(motion(times=times, early=1500))
        self.assertIn("check_timing_or_samples", report["issues"])
        self.assertEqual(report["early_receipts"], 1)
        self.assertEqual(report["gaps"], 3)
        self.assertEqual(report["moving_ns"], 1060 * MS)
        self.assertEqual(report["comparisons"][check.DEVICE]["moving_rate_error_rad_s"]["count"], 53)

    def test_reject_invalid_readings_and_excessive_steps(self):
        source = motion()
        for name, sample, field in [("gravity.csv", "0 0 0", "invalid_frames"),
                                    ("rotation-rate.csv", "2 9 0", "invalid_frames"),
                                    ("attitude.csv", "1 0 0 0", "rejected_steps")]:
            def change(text):
                lines = text.splitlines()
                lines[34] = lines[34].rsplit(",", 1)[0] + "," + sample
                return "\n".join(lines) + "\n"
            report = check.compare(edit(source, name, change))
            self.assertEqual(report[field], 2 if field == "rejected_steps" else 1)
            self.assertIn("check_timing_or_samples", report["issues"])
            self.assertEqual(report["moving_ns"], 1960 * MS)

    def test_summary_and_status_issues_are_visible(self):
        def summary(text):
            return json.dumps(dict(json.loads(text), excluded_before_start=1, timing_warnings=2))
        source = edit(motion(), "end.json", summary)
        for name in ("attitude", "gravity", "rotation-rate", "linear-acceleration"):
            source = edit(source, name + ".csv", lambda s: s.replace(",ok,", ",gap,", 1))
        report = check.compare(source)
        self.assertEqual(report["flagged_frames"], 1)
        self.assertEqual(report["excluded_before_start"], 1)
        self.assertEqual(report["timing_warnings"], 2)
        self.assertIn("check_timing_or_samples", report["issues"])

    def test_reject_inconsistent_or_unsupported_exports(self):
        for broken in (
            make({"gravity": [(1, 2, (0, 0, 1))]}),
            elapsed_fixture(omit="linear-acceleration"), elapsed_fixture(skew=2),
            elapsed_fixture(extra=True), elapsed_fixture(frames=2), motion(declared="guess"),
            motion(times=[20, 20]), motion(times=[20, 19]),
            edit(motion(), "gravity.csv", lambda s: s.replace(",ok,", ",gap,", 1)),
            edit(motion(), "metadata.json", lambda s: s.replace("xArbitraryZVertical", "horizontal")),
            edit(motion(), "end.json", lambda s: json.dumps(dict(json.loads(s), timing_warnings=-1))),
            edit(motion(), "attitude.csv", lambda s: s.replace(",ok,", ",ok,0 ", 1)),
        ):
            with self.assertRaises(ValueError):
                check.compare(broken)

    def test_limits_are_enforced_before_processing(self):
        for key in ("MAX_SPAN", "MAX_ROWS", "MAX_EXPANDED", "MAX_RUNTIME"):
            with self.subTest(key=key), patch.object(check, key, 0):
                with self.assertRaises(check.LimitError):
                    check.compare(motion())

    def test_cli_only_emits_aggregates_and_fixed_errors(self):
        with TemporaryDirectory() as folder:
            archive = Path(folder) / (PRIVATE + ".zip")
            for data, expected in [(motion(), 0), (motion(mode="static"), 1), (io.BytesIO(b"!"), 2)]:
                archive.write_bytes(data.getvalue())
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = check.main([str(archive)])
                self.assertEqual(code, expected)
                self.assertNotIn(PRIVATE, out.getvalue() + err.getvalue())
                self.assertEqual(archive.read_bytes(), data.getvalue())
                if expected == 2:
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn("Check the iPhone", err.getvalue())
                else:
                    self.assertEqual(err.getvalue(), "")
                    self.assertEqual(json.loads(out.getvalue()), check.compare(data))


if __name__ == "__main__":
    unittest.main()
