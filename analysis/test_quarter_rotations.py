"""Android rotation vectors with independent headings, rates and clock offsets."""
import contextlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_quarter_turn as turn
from test_android_motion import motion_zip
from test_check_quarter_turn import CCW, CW, END, android, iphone, vectors
from test_replay import MS, PRIVATE
from waveform import LimitError


ROTATION = "rotation-vector"
GAME = "game-rotation-vector"


def poses(angle=90, *, tilt=0, initial=162, offset=4, step=20, delay=3, width=5,
          extra_yaw=lambda t: 0, extra_tilt=lambda t: 0):
    result = []
    for i, t in enumerate(range(offset, END, step)):
        yaw = initial + angle * min(1, max(0, (t - 1000) / 2000)) + extra_yaw(t)
        half_yaw = math.radians(yaw) / 2
        half_tilt = math.radians(tilt + extra_tilt(t)) / 2
        sy, cy = math.sin(half_yaw), math.cos(half_yaw)
        st, ct = math.sin(half_tilt), math.cos(half_tilt)
        values = (st * cy, st * sy, ct * sy, ct * cy)
        # Three-component rotations imply a nonnegative scalar. Others can flip sign freely.
        if (values[-1] < 0 if width == 3 else i % 2):
            values = tuple(-v for v in values)
        result.append((t, min(END, t + delay), (values + (-1,))[:width]))
    return result


def sensors(angle=90, tilt=0):
    beta = math.radians(tilt)
    return {**vectors((0, math.sin(beta), math.cos(beta)), angle),
            ROTATION: poses(angle, tilt=tilt),
            GAME: poses(angle, tilt=tilt, initial=-75, offset=17, step=40, delay=15, width=4)}


def compare(data, direction=CCW, **options):
    return turn.inspect(android(data, **options), direction, compare_rotations=True)["android_rotations"]


class QuarterRotationTests(unittest.TestCase):
    def test_independent_ticks_tilt_sign_flips_and_headings_keep_the_reference_and_anchor(self):
        for direction, angle in [(CCW, 90), (CW, -90)]:
            for tilt in (0, 30, 110):
                archive = android(sensors(angle, tilt))
                before = archive.getvalue()
                base = turn.inspect(archive, direction, suggest_anchor=True)
                result = turn.inspect(archive, direction, suggest_anchor=True, compare_rotations=True)
                details = result.pop("android_rotations")
                self.assertEqual(result, base)
                self.assertIn("anchor_candidate", base)
                self.assertEqual(details["status"], "compared")
                self.assertEqual(set(details["streams"]), {ROTATION, GAME})
                # The reference spans 1000..2980 ms. Each stream samples its edges differently.
                for name, count, overlap in [(ROTATION, 200, 88.96), (GAME, 100, 88.60)]:
                    self.assertEqual(details["streams"][name],
                                     dict(samples=count, status="compared", reasons=[], vertical_deg=angle,
                                          during_turn_deg=math.copysign(overlap, angle), absolute_error_deg=0,
                                          opposite_deg=0, off_axis_deg=0))
                self.assertEqual(before, archive.getvalue())

    def test_fitting_total_without_motion_at_the_expected_time_needs_review(self):
        for sign, direction in [(1, CCW), (-1, CW)]:
            data = sensors(sign * 90)
            # This sensor turns through 90 degrees later, between 2200 and 3400 ms.
            data[GAME] = poses(0, offset=50, step=100,
                               extra_yaw=lambda t: sign * 90 * max(0, min(1, (t - 2200) / 1200)))
            details = compare(data, direction)
            self.assertEqual(details["status"], "review")
            delayed = details["streams"][GAME]
            self.assertEqual(delayed["reasons"], ["weak_overlap"])
            self.assertEqual(delayed["vertical_deg"], sign * 90)
            self.assertEqual(delayed["during_turn_deg"], sign * 58.5)
            self.assertEqual(details["streams"][ROTATION]["status"], "compared")

    def test_slow_drift_is_not_a_quarter_turn_response(self):
        data = sensors()
        for name, rows in data.items():
            if name != GAME:
                rows.extend((t, t, rows[-1][2]) for t in range(4020, 20001, 20))
        data[GAME] = []
        for t in range(0, 20001, 50):
            half = math.pi / 4 * t / 20000
            data[GAME].append((t, t, (0, 0, math.sin(half), math.cos(half))))
        streams = compare(data, elapsed_ns=str(20000 * MS))["streams"]
        self.assertEqual(streams[ROTATION]["status"], "compared")
        self.assertEqual(streams[GAME]["reasons"], ["weak_overlap"])
        self.assertEqual(streams[GAME]["vertical_deg"], 90)
        self.assertEqual(streams[GAME]["during_turn_deg"], 8.91)

    def test_signed_overlap_splits_one_slow_step_across_separate_active_ranges(self):
        steps = [(0, 10, 1), (10, 90, 2), (90, 150, -1)]
        ranges = [(10, 20), (30, 60), (70, 120), (150, 160)]
        # 60 of 80 ticks in the second step and half the reversed final step.
        self.assertAlmostEqual(turn.during_turn(steps, ranges), math.degrees(2 * 60 / 80 - 0.5))

    def test_separate_active_ranges_need_no_single_anchor(self):
        data = sensors()
        data["gyroscope"] = [(t, r, (0, 0, math.pi / 2 if 1000 <= t < 1500 or 2500 <= t < 3000 else 0))
                             for t, r, _ in data["gyroscope"]]

        def split(t):
            return sum(45 * max(0, min(1, (t - start) / 500)) for start in (1000, 2500))

        data[GAME] = poses(0, extra_yaw=split, offset=50, step=100)
        result = turn.inspect(android(data), CCW, compare_rotations=True, suggest_anchor=True)
        self.assertNotIn("anchor_candidate", result)
        streams = result["android_rotations"]["streams"]
        self.assertEqual(streams[GAME]["status"], "compared")
        self.assertEqual(streams[ROTATION]["reasons"], ["weak_overlap"])

    def test_legacy_vector_and_delay_limit(self):
        data = sensors()
        data[ROTATION] = poses(width=3, delay=250)
        self.assertEqual(compare(data)["status"], "compared")

    def test_wrong_frozen_reversed_or_tilted_responses_keep_independent_angles(self):
        for rows, reason in [
                (poses(-90), "opposite_motion"), (poses(0), "angle_error"),
                (poses(105.001), "angle_error"),
                (poses(extra_yaw=lambda t: max(0, 40 - abs(t - 2000) / 10)), "opposite_motion"),
                (poses(extra_tilt=lambda t: max(0, 20 - abs(t - 2000) / 20)), "off_axis")]:
            details = compare({**sensors(), GAME: rows})
            self.assertEqual(details["status"], "review")
            self.assertEqual(details["streams"][ROTATION]["status"], "compared")
            result = details["streams"][GAME]
            self.assertEqual(result["status"], "review")
            self.assertIn(reason, result["reasons"])
            self.assertIn("vertical_deg", result)
        reversed_game = compare({**sensors(), GAME: poses(-90)})["streams"][GAME]
        self.assertEqual(reversed_game["absolute_error_deg"], 180)
        self.assertEqual(reversed_game["opposite_deg"], 90)

    def test_coverage_delivery_jump_or_moving_end_withhold_only_that_sensor(self):
        for rows, reason in [
                (poses(delay=251), "receipt_time"), (poses(delay=-1), "receipt_time"),
                (poses()[26:], "short_coverage"), (poses()[:-26], "short_coverage"),
                (poses()[:85] + poses()[90:], "missing_or_sparse"),
                (poses(extra_yaw=lambda t: 40 if t == 1504 else 0), "attitude_jump"),
                (poses(extra_yaw=lambda t: 1 if t == 3804 else 0), "attitude_not_still")]:
            result = compare({**sensors(), ROTATION: rows})
            self.assertEqual(result["status"], "insufficient")
            self.assertEqual(result["streams"][GAME]["status"], "compared")
            self.assertEqual(result["streams"][ROTATION],
                             dict(samples=len(rows), status="insufficient", reasons=[reason]))

    def test_status_accuracy_and_missing_sequence_are_stream_specific(self):
        for before, after, reason in [
                (",3,ok,", ",0,ok,", "sensor_accuracy"),
                (",3,ok,", ",3,gap,", "reported_timing"),
                (GAME + ",100,", GAME + ",101,", "missing_or_sparse")]:
            def change(files):
                key = GAME + ".csv"
                files[key] = files[key].replace(before, after, 1)

            streams = compare(sensors(), change=change)["streams"]
            self.assertEqual(streams[GAME], dict(samples=100, status="insufficient", reasons=[reason]))
            self.assertEqual(streams[ROTATION]["status"], "compared")

    def test_bad_reference_withholds_both_angles(self):
        for data in [sensors(-90), {**sensors(), "gravity": vectors((0, 0, 0))["gravity"]}]:
            details = compare(data)
            self.assertEqual(details["status"], "insufficient")
            for report in details["streams"].values():
                self.assertEqual(report["reasons"], ["check_reference_motion"])
                self.assertNotIn("vertical_deg", report)

    def test_selected_window_and_limits_apply_across_all_four_channels(self):
        data = sensors()
        for name, rows in sensors(-90, 70).items():
            data[name].extend((60000 + t, 60000 + r, q) for t, r, q in rows)
        source = android(data, elapsed_ns=str(64000 * MS))
        bounds = (60000 * MS, 64000 * MS)
        result = turn.inspect(source, CW, window=bounds, compare_rotations=True)
        self.assertEqual(result["android_rotations"]["status"], "compared")
        for item in result["android_rotations"]["streams"].values():
            self.assertEqual(item["vertical_deg"], -90)
        for key, maximum in [("MAX_SOURCE_ROWS", 1403), ("MAX_ROWS", 701)]:
            with patch.object(turn, key, maximum), self.assertRaises(LimitError):
                turn.inspect(source, CW, window=bounds, compare_rotations=True)
        with patch.object(turn, "MAX_ROWS", 701), self.assertRaises(LimitError):
            turn.inspect(android(sensors()), CCW, compare_rotations=True)

    def test_all_rows_checked_and_unsupported_inputs_rejected(self):
        data = sensors()
        del data[GAME]
        for source in (android(), android(data), iphone(vectors()), motion_zip()):
            with self.assertRaises(ValueError):
                turn.inspect(source, CCW, compare_rotations=True)
        for bad in [(0, 0, 0, 0), (0, 1), (0, 0, math.nan), (0, 0, 0, 1, 2, 3)]:
            data = sensors()
            data[GAME][-1] = (3999, 4000, bad)
            with self.assertRaises(ValueError):
                turn.inspect(android(data), CCW, window=(0, 3700 * MS), compare_rotations=True)
        data = sensors()
        data[ROTATION][-1] = data[ROTATION][-2]
        with self.assertRaises(ValueError):
            turn.inspect(android(data), CCW, compare_rotations=True)

    def test_cli_keeps_paths_headings_and_identifiers_private(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "private-test.zip"
            for source, code in [(android(sensors()), 0), (android({**sensors(), GAME: poses(0)}), 1),
                                 (android({**sensors(), GAME: poses(delay=251)}), 1), (android(), 2)]:
                path.write_bytes(source.getvalue())
                args = [str(path), "--direction", CCW, "--compare-rotations"]
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(turn.main(args), code)
                    with self.assertRaises(SystemExit) as caught:
                        turn.main(args + ["--compare-attitude"])
                    self.assertEqual(caught.exception.code, 2)
                for token in (work, path.name, PRIVATE, "values_native", "session_id", "heading", "xyzw"):
                    self.assertNotIn(token, out.getvalue() + err.getvalue())
                if code == 2:
                    self.assertFalse(out.getvalue())
                else:
                    self.assertEqual(json.loads(out.getvalue())["status"], "consistent")


if __name__ == "__main__":
    unittest.main()
