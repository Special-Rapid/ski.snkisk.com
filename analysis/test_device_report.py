"""Synthetic Android device snapshots, with timestamps in whole seconds."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import device_report as device
from replay import ANDROID
from session_quality import SECOND
from test_session_quality import session


BASE = "session_elapsed_ns,interactive,battery_percent,power_save"
FULL = BASE + ",available_mib,thermal_status"
POWER = FULL + ",power_connected"
NORMAL = "true,100,false,1000,none"


def recording(rows, *, header=FULL, events=(), end="stopped", duration=120, extra=None):
    def update(samples, files):
        files["metadata.json"]["source"] = ANDROID
        if rows is not None:
            files[device.TABLE] = header + "\n" + "".join(f"{t * SECOND},{data}\n" for t, data in rows)
        files["travel.csv"] = "unread GPS data"
        if end == "unclean":
            files["end.json"] = {"reason": end}
        if extra:
            files["end.json"].update(extra)
    transitions = [(t * 1000, event) for t, event in events] if events is not None else None
    return session(events=transitions, change=update, reason=end, duration=duration * 1000,
                   csv_override="unread motion data")


class DeviceReportTests(unittest.TestCase):
    def invoke(self, source, expected):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private-report.zip"
            path.write_bytes(source.getvalue())
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(device.main([str(path)]), expected)
            self.assertEqual(path.read_bytes(), source.getvalue())
            text = out.getvalue() + err.getvalue()
            for token in (tmp, "private", "session_id", "2026-", "unread"):
                self.assertNotIn(token, text)
            if expected == 2:
                self.assertFalse(out.getvalue())
                self.assertTrue(err.getvalue())
                return err.getvalue()
            self.assertEqual(err.getvalue(), "")
            return json.loads(out.getvalue())

    def test_observed_changes_and_counts_are_not_durations(self):
        result = self.invoke(recording([
            (1, "true,50,false,200,light"), (60, "false,48,true,100,severe"),
            (62, "false,48,true,100,critical"), (120, "true,55,false,201,moderate"),
        ]), 0)
        self.assertEqual(result["observations"], 4)
        self.assertEqual(result["longest_gap_ns"], 59 * SECOND)
        self.assertEqual(result["battery_percent"]["change"], 5)
        self.assertEqual(result["battery_percent"]["minimum"], 48)
        self.assertEqual(result["available_mib"]["change"], 1)
        self.assertEqual(result["thermal_status"]["highest"], "critical")
        self.assertEqual(result["power_save"]["counts"], {"true": 2, "false": 2})
        self.assertEqual(result["interactive"]["counts"]["true"], 2)
        self.assertEqual(result["issues"], [])

    def test_legacy_columns_and_unknowns_are_not_zero(self):
        result = self.invoke(recording([(10, "true,0,false"), (120, ",,")], header=BASE), 1)
        self.assertNotIn("available_mib", result)
        self.assertNotIn("thermal_status", result)
        battery = result["battery_percent"]
        self.assertEqual((battery["first"], battery["minimum"], battery["missing"]), (0, 0, 1))
        self.assertIsNone(battery["change"])
        self.assertEqual(battery["longest_gap_ns"], 110 * SECOND)
        self.assertEqual(result["issues"], ["missing_fields"])
        result = self.invoke(recording([(1, "true,0,false,0,unsupported"),
                                        (120, "true,0,false,0,unsupported")]), 0)
        self.assertIsNone(result["thermal_status"]["highest"])
        self.assertEqual(result["thermal_status"]["unsupported"], 2)
        self.assertEqual(result["thermal_status"]["missing"], 0)
        self.assertEqual(result["available_mib"]["change"], 0)
        none = self.invoke(recording([(1, NORMAL), (120, NORMAL)]), 0)
        self.assertEqual(none["thermal_status"]["highest"], "none")

    def test_absence_empty_and_missing_end_observation(self):
        self.assertEqual(self.invoke(recording(None), 0), {"status": "not_included", "issues": []})
        self.assertEqual(self.invoke(recording([]), 1)["status"], "empty")
        only = self.invoke(recording([(2, NORMAL)], duration=122), 1)
        self.assertIsNone(only["battery_percent"]["change"])
        self.assertEqual(only["issues"], ["long_gap", "missing_final_observation"])
        self.assertEqual(only["longest_gap_ns"], 120 * SECOND)
        first = self.invoke(recording([(120, NORMAL)]), 1)
        self.assertEqual(first["issues"], ["long_gap"])

    def test_power_is_observed_independently_of_battery_change(self):
        for header, reading in [(BASE, "true,100,false"), (FULL, NORMAL)]:
            old = self.invoke(recording([(1, reading), (120, reading)], header=header), 0)
            self.assertNotIn("power_connected", old)
        result = self.invoke(recording([(1, NORMAL + ",true"), (50, NORMAL + ",false"),
                                        (120, NORMAL + ",true")], header=POWER), 0)
        self.assertEqual(result["power_connected"], {"connected": 2, "disconnected": 1, "unknown": 0})
        self.assertEqual(result["battery_percent"]["change"], 0)
        unknown = self.invoke(recording([(1, NORMAL + ","), (120, NORMAL + ",")], header=POWER), 1)
        self.assertEqual(unknown["power_connected"], {"connected": 0, "disconnected": 0, "unknown": 2})
        self.assertEqual(unknown["issues"], ["missing_fields"])
        self.assertEqual(self.invoke(recording([], header=POWER), 1)["status"], "empty")

    def test_power_columns_and_values_are_bounded_and_checked(self):
        for header, row in [(POWER, NORMAL + ",private"), (POWER, NORMAL + ",0"), (POWER, NORMAL),
                            (FULL, NORMAL + ",true"), (BASE + ",power_connected", "true,50,true,true"),
                            (POWER + ",power_connected", NORMAL + ",true,false")]:
            self.invoke(recording([(1, row)], header=header), 2)
        self.invoke(recording([], header=FULL + ",private"), 2)
        with patch.object(device, "MAX_ROWS", 1):
            self.invoke(recording([(1, NORMAL + ",true"), (2, NORMAL + ",false")], header=POWER), 2)

    def test_pause_resume_and_pause_at_end(self):
        events = [(30, "pause"), (90, "resume"), (100, "pause")]
        rows = [(t, NORMAL) for t in (2, 30, 45, 90, 100, 120)]
        self.assertEqual(self.invoke(recording(rows, events=events), 0)["paused_observations"], 4)
        for transitions in [None, [(2, "resume")], [(30, "pause"), (29, "resume")]]:
            report = self.invoke(recording(rows, events=transitions), 1)
            self.assertIsNone(report["paused_observations"])
            self.assertEqual(report["issues"], ["pause_history_unavailable"])
        malformed = self.invoke(recording(rows, events=events, extra={"pause_count": 0}), 1)
        self.assertIsNone(malformed["paused_observations"])

    def test_incomplete_ends_do_not_claim_complete_coverage(self):
        rows = [(10, NORMAL), (45, NORMAL)]
        report = self.invoke(recording(rows, end="unclean"), 1)
        self.assertIsNone(report["duration_ns"])
        self.assertEqual(report["longest_gap_ns"], 35 * SECOND)
        self.assertEqual(report["issues"], ["incomplete_recording", "pause_history_unavailable"])
        low = self.invoke(recording(rows, end="interrupted", extra={"stop_detail": "low_storage"}), 1)
        self.assertIn("low_storage_stop", low["issues"])
        self.assertIn("missing_final_observation", low["issues"])

    def test_times_and_limits(self):
        duplicate = self.invoke(recording([(1, NORMAL), (1, NORMAL)], duration=1), 1)
        self.assertEqual(duplicate["issues"], ["duplicate_time"])
        self.assertIsNone(duplicate["available_mib"]["change"])
        reversed_time = self.invoke(recording([(3, NORMAL), (2, NORMAL)]), 2)
        self.assertIn("backwards", reversed_time)
        for t in [-1, 121]:
            self.invoke(recording([(t, NORMAL)]), 2)
        with patch.object(device, "MAX_ROWS", 1):
            self.invoke(recording([(1, NORMAL), (2, NORMAL)]), 2)

    def test_invalid_fields_are_not_echoed(self):
        for text in ("true,101,false,200,light", "true,-1,false,200,none", "bad,1,true,1,none",
                     "true,20,no,1,none", "true,20,false,-1,light", "true,,false,,private", ",,"):
            self.invoke(recording([(2, text)]), 2)
        self.invoke(recording([(1, "true,1,false,2")], header=BASE + ",available_mib"), 2)
