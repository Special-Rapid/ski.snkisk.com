"""Synthetic short rotations for the preflight experiment, without a known attitude frame."""
import contextlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import check_quarter_turn as turn
import compare_motion as pair
from replay import G
from test_android_motion import motion_zip
from test_replay import MS, PRIVATE, make
from test_turn_candidates import relative_ios


CCW = "counterclockwise"
CW = "clockwise"
END = 4000
TIMES = range(0, END + 1, 20)
UP = (0, 0, 1)


def vectors(up=UP, angle=90):
    gravity = [(ms, ms, tuple(G * v for v in up)) for ms in TIMES]
    gyro = [(ms, ms, tuple(v * math.radians(angle) / 2 if 1000 <= ms < 3000 else 0
                            for v in up)) for ms in TIMES]
    return {"gravity": gravity, "gyroscope": gyro}


def rewrite(source, transform):
    result = io.BytesIO()
    with ZipFile(source) as src, ZipFile(result, "w") as dst:
        files = {key: src.read(key).decode() for key in src.namelist()}
        transform(files)
        for key, body in files.items():
            dst.writestr(key, body)
    result.seek(0)
    return result


def android(data=None, *, change=None, **end):
    channels = data or vectors()
    native = {name: [(t * MS, r * MS, values) for t, r, values in rows]
              for name, rows in channels.items()}
    counts = {name: {"count": len(rows)} for name, rows in native.items()}

    def fill(files):
        meta = json.loads(files["metadata.json"])
        files["metadata.json"] = json.dumps(dict(meta, requested_hz=50))
        files["end.json"] = json.dumps({"reason": "stopped", "elapsed_ns": str(END * MS),
                                         "samples": sum(map(len, native.values())), **end})
        files["events.csv"] = "session_elapsed_ns,event\n"
        files["recording-quality.json"] = json.dumps(counts)
        if change:
            change(files)

    return rewrite(make(native, duration_ns=END * MS), fill)


def iphone(data, **end):
    groups = {"gravity": [tuple(-v / G for v in xyz) for _, _, xyz in data["gravity"]],
              "rotation-rate": [xyz for _, _, xyz in data["gyroscope"]]}
    rows = [(t * MS, t * MS, (0, 0, 0, 1)) for t in TIMES]

    def extend(files):
        final = json.loads(files["end.json"])
        files["end.json"] = json.dumps(dict(final, elapsed_ns=str(END * MS), **end))

    return rewrite(relative_ios(rows, "unknown", groups), extend)


class QuarterTurnTests(unittest.TestCase):
    def test_both_directions_and_tilted_mount_on_both_platforms(self):
        for up in (UP, (0, -1, 0), (0.6, 0, 0.8), (0, 0, -1)):
            for angle, expected in [(90, CCW), (-90, CW)]:
                data = vectors(up, angle)
                for source, stream in [(android(data), "gyroscope"), (iphone(data), "rotation-rate")]:
                    with self.subTest(up=up, angle=angle, stream=stream):
                        result = turn.inspect(source, expected)
                        self.assertEqual(result["status"], "consistent")
                        self.assertEqual(result["vertical_deg"], angle)
                        self.assertEqual(result["absolute_error_deg"], 0)
                        self.assertEqual(result["rate"], stream)
                        self.assertNotIn(PRIVATE, json.dumps(result))

    def test_android_motion_only_handles_independent_times(self):
        samples = {name: [(t, r, " ".join(map(str, xyz))) for t, r, xyz in rows]
                   for name, rows in vectors().items()}
        samples["gravity"] = samples["gravity"][1::2]
        archive = motion_zip(samples=samples, events="session_elapsed_ns,event\n",
                             end=dict(pause_count=0, paused_ns="0", rate_changes=0,
                                      final_requested_hz=50, elapsed_ns=str(END * MS)))
        report = turn.inspect(archive, CCW)
        self.assertEqual(report["status"], "consistent")
        self.assertEqual(report["paired_rates"], 200)

    def test_wrong_direction_short_turn_and_no_motion(self):
        wrong = turn.inspect(android(), CW)
        self.assertEqual(wrong["status"], "review")
        self.assertEqual(wrong["opposite_deg"], 90)
        self.assertEqual(wrong["absolute_error_deg"], 180)
        for angle in (0, 60, 125):
            report = turn.inspect(android(vectors(angle=angle)), CCW)
            self.assertIn("angle_error", report["reasons"])

    def test_slow_drift_and_a_single_spike_do_not_establish_a_turn(self):
        for direction, sign in ((CCW, 1), (CW, -1)):
            for spike in (0, 1):
                times = range(0, 16_001, 20)
                rate = (math.pi / 2 - spike * 0.02) / 16
                data = {"gravity": [(t, t, (0, 0, G)) for t in times],
                        "gyroscope": [(t, t, (0, 0, sign * (rate + (spike if t == 8000 else 0))))
                                      for t in times]}
                report = turn.inspect(android(data, elapsed_ns=str(16_000 * MS)), direction)
                self.assertEqual(report["vertical_deg"], sign * 90)
                self.assertEqual(report["active_deg"], 0)
                self.assertEqual(report["status"], "review")
                self.assertEqual(report["reasons"], ["weak_turn"])

    def test_backtracking_tilt_and_unsteady_endpoints(self):
        samples = vectors()
        gyro = samples["gyroscope"]
        gyro[0] = (0, 0, (0.9, 0, 0))
        for i, (t, receipt, _) in enumerate(gyro):
            if 1000 <= t < 3000:
                rate = 120 if t < 2000 else -30
                gyro[i] = (t, receipt, (0.5, 0, math.radians(rate)))
        report = turn.inspect(android(samples), CCW)
        self.assertEqual(report["vertical_deg"], 90)
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["reasons"], ["not_still", "off_axis", "opposite_motion"])
        samples = vectors()
        samples["gravity"][100] = (2000, 2000, (0, G, 0))
        self.assertIn("changing_tilt", turn.inspect(android(samples), CCW)["reasons"])

    def test_unobserved_or_unreliable_rotation_is_not_scored(self):
        for name, index, change in [
                ("gyroscope", 50, (1000, 999, UP)),
                ("gyroscope", 50, (1000, 1000, (0, 0, 9))),
                ("gravity", 50, (1000, 1000, (0, 0, 0))),
                ("gravity", 10, None), ("gyroscope", 10, None)]:
            data = vectors()
            if change:
                data[name][index] = change
            else:
                del data[name][index:index + 7]
            report = turn.inspect(android(data), CCW)
            self.assertEqual(report["status"], "insufficient")
            self.assertNotIn("vertical_deg", report)
        data = vectors()
        data["gravity"] = data["gravity"][::4]
        self.assertIn("unpaired_or_excessive_rate", turn.inspect(android(data), CCW)["reasons"])
        data = vectors()
        data["gravity"].pop(0)
        data["gyroscope"][0] = (0, 0, (0, 0, 3))
        self.assertIn("movement_before_gravity", turn.inspect(android(data), CCW)["reasons"])
        self.assertEqual(turn.inspect(iphone(vectors(), timing_warnings=1), CCW)["status"], "insufficient")

    def test_short_missing_and_interrupted_recordings(self):
        data = vectors()
        data["gyroscope"] = data["gyroscope"][50:]
        self.assertIn("short_coverage", turn.inspect(android(data), CCW)["reasons"])
        for source in [android(reason="interrupted"), android(samples=123),
                       android(elapsed_ns=str(31_000 * MS)), android({"gravity": vectors()["gravity"]})]:
            with self.assertRaises(ValueError):
                turn.inspect(source, CCW)

    def test_optional_elapsed_midpoint_has_explicit_bounds(self):
        for angle, direction in [(90, CCW), (-90, CW)]:
            for source in (android(vectors(angle=angle)), iphone(vectors(angle=angle))):
                plain = turn.inspect(source, direction)
                self.assertNotIn("anchor_candidate", plain)
                source.seek(0)
                with_hint = turn.inspect(source, direction, suggest_anchor=True)
                hint = with_hint.pop("anchor_candidate")
                self.assertEqual(plain, with_hint)
                self.assertEqual(hint, {"elapsed_s": "1.990000000", "left_ns": 1980 * MS,
                                        "right_ns": 2000 * MS, "interval_ns": 20 * MS})

    def test_half_angle_integrates_changing_rate_within_the_bracket(self):
        for u, v, expected in [(1, 3, (math.sqrt(5) - 1) / 2), (3, 1, (3 - math.sqrt(5)) / 2)]:
            hint = turn.half_rotation([(0, 40 * MS, u, v, 0.08)], 0.08)
            self.assertEqual(pair.seconds(hint["elapsed_s"]), round(expected * 40 * MS))

    def test_anchor_times_for_unequal_periods_and_jitter(self):
        for step in (10, 40):
            # Symmetric motion including the endpoints, independent of the sampling period.
            data = {"gravity": [], "gyroscope": []}
            for i, t in enumerate(range(0, END + 1, step)):
                jitter = (i % 3 - 1) if 0 < t < END else 0
                when = t + jitter
                rate = math.pi / 4 if 1000 <= t <= 3000 else 0
                data["gravity"].append((when, when, (0, 0, G)))
                data["gyroscope"].append((when, when, (0, 0, rate)))
            hint = turn.inspect(android(data), CCW, suggest_anchor=True)["anchor_candidate"]
            center = pair.seconds(hint["elapsed_s"])
            self.assertLessEqual(abs(center - 2000 * MS), MS)
            self.assertLessEqual(hint["left_ns"], center)
            self.assertLessEqual(center, hint["right_ns"])
            self.assertLessEqual(hint["interval_ns"], (step + 2) * MS)

    def test_split_missing_or_rejected_motion_has_no_candidate(self):
        split = vectors()
        split["gyroscope"] = [(t, t, (0, 0, math.pi / 4 if 800 <= t < 1800 or 2200 <= t < 3200 else 0))
                              for t in TIMES]
        gap = vectors()
        del gap["gyroscope"][90:100]
        for source, status in [(iphone(split), "consistent"), (android(gap), "insufficient"),
                               (android(vectors(angle=-90)), "review")]:
            result = turn.inspect(source, CCW, suggest_anchor=True)
            self.assertEqual(result["status"], status)
            self.assertNotIn("anchor_candidate", result)

    def test_equal_match_counts_can_hide_a_wrong_manual_offset(self):
        delayed = vectors()
        delayed["gyroscope"] = [(t, t, (0, 0, math.pi / 4 if 1300 <= t < 3300 else 0)) for t in TIMES]

        def anchor(source):
            hint = turn.inspect(source, CCW, suggest_anchor=True)["anchor_candidate"]
            return pair.seconds(hint["elapsed_s"])

        left, right = anchor(android()), anchor(iphone(delayed))
        self.assertEqual(right - left, 300 * MS)
        for selected in (left, right):
            window = pair.Window(left, selected, 1500 * MS, 1500 * MS, 5 * MS)
            result = pair.compare(android(), iphone(delayed), "gyroscope", window)
            self.assertEqual(result["matched"], 150)
            self.assertEqual(result["max_absolute_offset_ns"], 0)
            error = result["android_minus_iphone"]["z"]["rmse"]
            self.assertEqual(error == 0, selected == right)

    def test_pause_and_accuracy(self):
        def pause(files):
            files["events.csv"] += "1000000000,pause\n1300000000,resume\n"

        def unreliable(files):
            files["gravity.csv"] = files["gravity.csv"].replace(",3,ok,", ",0,ok,", 1)

        channels = {name: [row for row in rows if not 1000 <= row[0] < 1300]
                    for name, rows in vectors().items()}
        paused = android(channels, change=pause, pause_count=1, paused_ns=str(300 * MS))
        self.assertIn("paused", turn.inspect(paused, CCW)["reasons"])
        self.assertIn("sensor_accuracy", turn.inspect(android(change=unreliable), CCW)["reasons"])

    def test_cli_reports_only_aggregates_and_rechecks_input(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "private.zip")
            original = android().getvalue()
            path.write_bytes(original)
            for direction, expected in [(CCW, 0), (CW, 1)]:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(turn.main([str(path), "--direction", direction]), expected)
                self.assertNotIn(str(path), output.getvalue())
                self.assertNotIn(PRIVATE, output.getvalue())
                self.assertEqual(path.read_bytes(), original)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(turn.main([str(path), "--direction", CCW, "--suggest-anchor"]), 0)
            self.assertEqual(json.loads(output.getvalue())["anchor_candidate"]["elapsed_s"], "1.990000000")
            self.assertNotIn(PRIVATE, output.getvalue())
            self.assertEqual(path.read_bytes(), original)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    patch.object(turn, "identity", side_effect=[(1,), (2,)]):
                self.assertEqual(turn.main([str(path), "--direction", CCW]), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn(str(path), err.getvalue())
