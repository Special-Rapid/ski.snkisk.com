"""Independently prescribed yaw about the vertical with a fixed device tilt."""
import contextlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_quarter_turn as turn
from check_attitude import DEVICE, REFERENCE
from replay import TimelineError, replay
from test_check_quarter_turn import CCW, CW, END, TIMES, android, rewrite
from test_replay import MS, PRIVATE
from test_turn_candidates import relative_ios
from waveform import LimitError


def recording(angle=90, *, inverse=False, tilt=0, flip=True, delay_ms=0,
              offset=0, freeze=False, jump=False, times=TIMES, reported=False, edge_motion=False):
    beta = math.radians(tilt)
    up = (0, math.sin(beta), math.cos(beta))
    sx, cx = math.sin(beta / 2), math.cos(beta / 2)
    attitudes, rates = [], []
    for i, t in enumerate(times):
        yaw = 0 if freeze else angle * min(1, max(0, (t - 1000) / 2000))
        if jump and t == 1440:
            yaw += 60
        if edge_motion and t == 180:
            yaw += 1
        # Start at an arbitrary heading and cross the 180-degree wrap.
        heading = math.radians(157 + yaw)
        sz, cz = math.sin(heading / 2), math.cos(heading / 2)
        sign = -1 if inverse else 1
        q = (sign * sx * cz, sign * sx * sz, sign * cx * sz, cx * cz)
        if flip and i % 2:
            q = tuple(-v for v in q)
        ns = (offset + t) * MS
        attitudes.append((ns, ns + delay_ms * MS, q))
        speed = math.radians(angle) / 2 if 1000 <= t < 3000 else 0
        rates.append(tuple(speed * component for component in up))
    fixture = relative_ios(attitudes, "unknown", {"rotation-rate": rates,
                           "gravity": [tuple(-v for v in up)] * len(rates)})

    def change(files):
        end = json.loads(files["end.json"])
        end["elapsed_ns"] = str((offset + END + delay_ms) * MS)
        if reported:
            token = "f0b4fa55-a2e1-4cca-a133-7b0065a838ea"
            for key in files:
                files[key] = files[key].replace(PRIVATE, token)
            fields = json.loads(files["metadata.json"])
            fields.update(schema=8, requested_hz=50, reported_intervals=1)
            files["metadata.json"] = json.dumps(fields)
            end.update(excluded_before_start=0, timing_warnings=0)
            files["reported-intervals.json"] = json.dumps({
                "schema": 1, "session_id": token, "method": "self_report_after_recording",
                "duration_ns": end["elapsed_ns"], "current": [
                    {"start_ns": "0", "end_ns": "1", "kind": "handling", "confidence": "low"}]})
        files["end.json"] = json.dumps(end)

    return rewrite(fixture, change)


class QuarterAttitudeTests(unittest.TestCase):
    def test_directions_tilt_initial_heading_sign_flips_and_both_conventions(self):
        for sign, direction in [(1, CCW), (-1, CW)]:
            for inverse in (False, True):
                for tilt in (0, 40):
                    with self.subTest(direction=direction, inverse=inverse, tilt=tilt):
                        source = recording(sign * 90, inverse=inverse, tilt=tilt, flip=bool(tilt))
                        before = source.getvalue()
                        original = turn.inspect(source, direction)
                        self.assertNotIn("attitude", original)
                        result = turn.inspect(source, direction, compare_attitude=True)
                        details = result.pop("attitude")
                        self.assertEqual(original, result)
                        self.assertEqual(details["status"], "compared")
                        self.assertEqual(set(details["comparisons"]), {DEVICE, REFERENCE})
                        known = details["comparisons"][REFERENCE if inverse else DEVICE]
                        other = details["comparisons"][DEVICE if inverse else REFERENCE]
                        self.assertEqual(known["vertical_deg"], sign * 90)
                        self.assertEqual(known["off_axis_deg"], 0)
                        self.assertEqual(known["absolute_error_deg"], 0)
                        self.assertAlmostEqual(other["vertical_deg"], -sign * 90 * math.cos(math.radians(tilt)), 2)
                        self.assertAlmostEqual(other["off_axis_deg"], 90 * math.sin(math.radians(tilt)), 2)
                        self.assertEqual(source.getvalue(), before)
                        with self.assertRaises(TimelineError):
                            list(replay(source, ["attitude"]))

    def test_upside_down_is_ambiguous_and_frozen_matches_neither(self):
        for archive, expected in [(recording(tilt=180), "ambiguous"), (recording(tilt=160), "ambiguous"),
                                  (recording(freeze=True), "no_match")]:
            details = turn.inspect(archive, CCW, compare_attitude=True)["attitude"]
            self.assertEqual(details["status"], "review")
            self.assertIn(expected, details["reasons"])
            self.assertEqual(set(details["comparisons"]), {DEVICE, REFERENCE})

    def test_jump_bad_timing_wrong_direction_or_sparsity_withholds_attitude(self):
        for archive in [recording(jump=True), recording(delay_ms=260), recording(-90),
                        recording(times=[t for t in TIMES if not 1500 <= t <= 1800])]:
            details = turn.inspect(archive, CCW, compare_attitude=True)["attitude"]
            self.assertEqual(details["status"], "insufficient")
            self.assertNotIn("comparisons", details)

    def test_stillness_and_timing_warnings_apply_to_attitude_too(self):
        def field(files, value):
            files["end.json"] = json.dumps(dict(json.loads(files["end.json"]), timing_warnings=value))

        def flagged(files):
            for name in files:
                if name.endswith(".csv"):
                    files[name] = files[name].replace(",ok,", ",gap,", 1)

        for archive, reason in [(recording(edge_motion=True), "attitude_not_still"),
                                (rewrite(recording(), flagged), "check_reference_motion"),
                                (rewrite(recording(), lambda files: field(files, 1)), "check_reference_motion")]:
            details = turn.inspect(archive, CCW, compare_attitude=True)["attitude"]
            self.assertEqual(details, {"status": "insufficient", "reasons": [reason]})
        for bad in (False, -1, 202):
            with self.assertRaises(ValueError):
                turn.inspect(rewrite(recording(), lambda files: field(files, bad)), CCW, compare_attitude=True)

    def test_all_four_streams_are_counted_and_checked_past_the_window(self):
        bounds = 0, 3600 * MS
        for name in ("MAX_SOURCE_ROWS", "MAX_ROWS"):
            with patch.object(turn, name, 500), self.assertRaises(LimitError):
                turn.inspect(recording(), CCW, window=bounds, compare_attitude=True)

        def trailer(files):
            name = "linear-acceleration.csv"
            files[name] = files[name].replace(",4000000000,4000000000,ok,", ",4000000000,4000000000,gap,")

        with self.assertRaises(ValueError):
            turn.inspect(rewrite(recording(), trailer), CCW, window=bounds, compare_attitude=True)

    def test_reported_intervals_do_not_supply_direction_and_elapsed_window_is_respected(self):
        archive = recording(-90, tilt=20, offset=60000, reported=True)
        result = turn.inspect(archive, CW, window=(60000 * MS, 64000 * MS), compare_attitude=True)
        self.assertEqual(result["attitude"]["comparisons"][DEVICE]["vertical_deg"], -90)
        self.assertNotIn("handling", json.dumps(result))

    def test_cli_review_and_invalid_inputs_do_not_expose_private_data(self):
        def mismatch(files):
            files["attitude.csv"] = files["attitude.csv"].replace(",4000000000,4000000000,",
                                                                   ",4000000000,3999999999,")

        with TemporaryDirectory() as work:
            path = Path(work) / "private-turn.zip"
            for archive, code in [(recording(), 0), (recording(tilt=180), 1), (recording(freeze=True), 1),
                                  (recording(jump=True), 1), (android(), 2), (rewrite(recording(), mismatch), 2)]:
                path.write_bytes(archive.getvalue())
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    status = turn.main([str(path), "--direction", CCW, "--compare-attitude"])
                self.assertEqual(status, code, err.getvalue())
                for token in (work, path.name, PRIVATE, "values_native", "session_id"):
                    self.assertNotIn(token, out.getvalue() + err.getvalue())
                if code == 2:
                    self.assertFalse(out.getvalue())
                else:
                    self.assertNotIn("selected", json.loads(out.getvalue())["attitude"])


if __name__ == "__main__":
    unittest.main()
