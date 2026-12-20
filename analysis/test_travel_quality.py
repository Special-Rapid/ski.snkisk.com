"""Aggregate-only travel diagnostics from synthetic data, in elapsed milliseconds."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from replay import ANDROID
from test_session_quality import PRIVATE, session
import travel_quality as travel


MS = 1_000_000
EVENTS = ((0, "waiting"), (1000, "receiving"), (3500, "stopped"))
FIELDS = "0,0,0,0"


def sample(n, t, received=None, status="ok", fields=FIELDS):
    if received is None:
        received = t
    return f"{n},{t*MS},{received*MS},{status},{fields}\n"


def fixture(data="", events=EVENTS, motion=(), duration=30000, reason="stopped"):
    def update(rows, files):
        files["metadata.json"]["source"] = ANDROID
    source = session(change=update, events=motion, duration=duration, reason=reason)
    with ZipFile(source, "a") as z:
        if data is not None:
            z.writestr("travel.csv", "sequence,measured_elapsed_ns,received_elapsed_ns,status,"
                       "speed_mps,speed_accuracy_mps,bearing_deg,bearing_accuracy_deg\n" + data)
        if events is not None:
            z.writestr("travel-events.csv", "session_elapsed_ns,state,requested_interval_ms\n" +
                       "".join(f"{t*MS},{s},1000\n" for t, s in events))
    source.seek(0)
    return source


class TravelTests(unittest.TestCase):
    def check_cli(self, source, code):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private-route.zip"
            path.write_bytes(source.getvalue())
            out, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(error), contextlib.redirect_stdout(out):
                self.assertEqual(travel.main([str(path)]), code)
            self.assertEqual(path.read_bytes(), source.getvalue())
            for token in [PRIVATE, tmp, "private", "2026", "123.456", "359.94"]:
                self.assertNotIn(token, out.getvalue() + error.getvalue())
            if code == 2:
                self.assertFalse(out.getvalue())
                self.assertIn("Cannot check", error.getvalue())
                return
            self.assertEqual(error.getvalue(), "")
            return json.loads(out.getvalue())

    def test_standard_zip_does_not_imply_permission_or_availability(self):
        report = self.check_cli(fixture(None, None), 0)
        self.assertEqual(report, {"status": "not_included", "issues": []})
        for data, events in [("", None), (None, EVENTS)]:
            self.assertEqual(self.check_cli(fixture(data, events), 1)["status"], "incomplete_pair")

    def test_zero_values_wraparound_and_no_raw_values(self):
        rows = sample(1, 920, 1000, fields="123.456,0,359.94,0") + sample(2, 1998, 2000)
        rows += sample(3, 2999, 3000, fields="0,0,1,0")
        report = self.check_cli(fixture(rows), 0)
        self.assertEqual(report["status"], "recorded")
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["samples"], 3)
        for field in report["fields"].values():
            self.assertEqual(field, {"present": 3, "missing": 0, "missing_fraction": 0})
        self.assertEqual(report["maximum"]["delay_ns"], 80 * MS)
        self.assertEqual(report["maximum"]["measurement_interval_ns"], 1078 * MS)
        self.assertEqual(report["maximum"]["receipt_interval_ns"], 1000 * MS)
        self.assertEqual(report["maximum"]["first_receipt_wait_ns"], 1000 * MS)

    def test_stop_includes_receipts_at_the_same_instant(self):
        for count in [1, 2]:
            t = count * 1000
            events = [(0, "waiting"), (1000, "receiving"), (t, "stopped")]
            data = "".join(sample(i, 1000 * i) for i in range(1, count + 1))
            report = self.check_cli(fixture(data, events), 0)
            self.assertEqual(report["samples"], count)
            self.assertEqual(report["anomalies"]["receipt_gap"], 0)
            self.check_cli(fixture(data + sample(count + 1, t + 1), events), 2)

    def test_pause_and_stop_at_the_same_instant(self):
        for end in [[(2000, "stopped")], [(2000, "paused"), (2000, "stopped")]]:
            events = [(0, "waiting"), (1000, "receiving"), *end]
            report = self.check_cli(fixture(sample(1, 1000), events, [(2000, "pause")]), 0)
            self.assertEqual(report["pauses"], len(end) - 1)

    def test_missing_fields_are_independent(self):
        data = sample(1, 1000, fields="0,,0,1.23") + sample(2, 2000, fields=",,1,")
        fields = self.check_cli(fixture(data), 1)["fields"]
        self.assertEqual(fields["speed_mps"]["missing_fraction"], 0.5)
        self.assertEqual(fields["speed_accuracy_mps"]["present"], 0)
        self.assertEqual(fields["bearing_deg"]["present"], 2)
        self.assertEqual(fields["bearing_accuracy_deg"]["missing"], 1)

    def test_denied_unavailable_and_zero_receipts(self):
        for state in ["denied", "approximate", "disabled", "unavailable", "failed", "stopped"]:
            report = travel.inspect(fixture(events=[(0, "waiting"), (200, state)]))
            self.assertEqual(report["terminal"], state)
            self.assertEqual(report["status"], "no_receipts")
            self.assertIsNone(report["fields"]["speed_mps"]["missing_fraction"])
            self.assertIsNone(report["maximum"]["first_receipt_wait_ns"])
            self.assertEqual("subscription_ended" in report["issues"], state != "stopped")

    def test_silence_edges_and_different_measurement_and_receipt_clocks(self):
        events = [(0, "waiting"), (5000, "silent"), (6000, "receiving"), (11000, "silent"),
                  (11200, "receiving"), (16200, "stopped")]
        result = travel.inspect(fixture(sample(1, 5900, 6000) + sample(2, 6900, 11200), events))
        self.assertEqual(result["anomalies"]["receipt_gap"], 3)
        self.assertEqual(result["anomalies"]["measurement_gap"], 0)
        self.assertEqual(result["maximum"]["delay_ns"], 4300 * MS)
        self.assertEqual(result["silent_events"], 2)
        silent = travel.inspect(fixture(events=[(0, "waiting"), (5000, "silent"), (5100, "stopped")]))
        self.assertEqual(silent["anomalies"]["receipt_gap"], 1)

    def test_resume_resets_both_clocks_and_can_end_without_another_receipt(self):
        motion = [(2300, "pause"), (16200, "resume"), (18000, "pause")]
        events = [(0, "waiting"), (1000, "receiving"), (2300, "paused"), (16200, "waiting"),
                  (17000, "receiving"), (18000, "paused"), (29000, "stopped")]
        data = sample(1, 1000) + sample(2, 2000) + sample(3, 17000)
        result = travel.inspect(fixture(data, events, motion))
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["pauses"], 2)
        self.assertEqual(result["maximum"]["measurement_interval_ns"], 1000 * MS)
        self.assertEqual(result["anomalies"]["receipt_gap"], 0)
        with self.assertRaises(ValueError):
            travel.inspect(fixture(data, events, []))
        with self.assertRaises(ValueError):
            travel.inspect(fixture(data + sample(4, 19000), events, motion))
        with self.assertRaises(ValueError):
            travel.inspect(fixture(sample(1, 1000) + sample(2, 2500, 17000), events, motion))
        with self.assertRaises(ValueError):
            travel.inspect(fixture(data + sample(4, 17100, 16000, "early_receipt"), events, motion))

    def test_early_receipt_duplicate_reverse_order_and_inconsistent_status(self):
        data = sample(1, 1001, 1000, "early_receipt") + sample(2, 1001, 2000, "duplicate")
        data += sample(4, 800, 1900, "ok")
        result = self.check_cli(fixture(data), 1)
        self.assertEqual(result["maximum"]["lead_ns"], MS)
        for key in ("duplicate", "reversed", "receipt_reversed", "early_receipt", "sequence"):
            self.assertEqual(result["anomalies"][key], 1)
        self.assertIn("status_mismatch", result["issues"])

    def test_incomplete_states_wrong_clock_and_bad_values(self):
        for bad in ("-1,0,0,0", ",0,1,2", "0,0,,1", "0,0,360,0", "NaN,0,0,0", "private,0,1,0"):
            self.check_cli(fixture(sample(1, 1000, fields=bad)), 2)
        for events in [(), EVENTS[:-1], EVENTS[1:], [(0, "waiting"), (1, "silent"), (9000, "stopped")],
                       [(0, "waiting"), (999, "receiving"), (3500, "failed")],
                       [(0, "waiting"), (1, "stopped"), (2, "receiving")]]:
            self.check_cli(fixture(sample(1, 1000), events), 2)
        self.check_cli(fixture(reason="interrupted"), 2)
        self.check_cli(fixture(), 2)
        with patch.object(travel, "MAX_ROWS", 1):
            self.check_cli(fixture(sample(1, 1000)), 2)


if __name__ == "__main__":
    unittest.main()
