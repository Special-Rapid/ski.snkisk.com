"""Synthetic Android schema-1 archives only."""
import contextlib
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import pressure_change as change
from session_quality import SECOND
from test_session_quality import ANCHOR, PRIVATE, utc


def example(values, *, times=None, events=(), adjust=None, active=True):
    times = list(times) if times is not None else [n * SECOND for n in range(len(values))]
    end = max(times, default=0) + SECOND
    sensor = "pressure"
    rows = [dict(session_id=PRIVATE, stream_id=sensor, sequence=i+1, native_timestamp_ns=ANCHOR+t,
                 session_elapsed_ns=t, received_elapsed_ns=t, received_utc=utc(t), accuracy=3,
                 status="gap" if i and t-times[i-1] > SECOND//4 else "ok", values_native=value)
            for i, (t, value) in enumerate(zip(times, values))]
    files = {
        "metadata.json": {"schema": 1, "source": change.ANDROID, "start_ns": str(ANCHOR),
                          "session_id": PRIVATE, "requested_hz": 50, "clock": "elapsedRealtimeNanos"},
        "sensor-capabilities.json": {sensor: "active" if active else "unsupported"},
        "end.json": {"elapsed_ns": str(end), "reason": "stopped", "samples": len(rows)},
        "recording-quality.json": {sensor: {"count": len(rows)}},
        "events.csv": "session_elapsed_ns,event\n" + "".join(f"{t},{name}\n" for t, name in events),
    }
    if adjust:
        adjust(files, rows)
    if active:
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=sorted(change.COLUMNS | {"accuracy", "status"}))
        writer.writeheader()
        writer.writerows(rows)
        files["pressure.csv"] = out.getvalue()
    src = io.BytesIO()
    with ZipFile(src, "w", ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, json.dumps(value) if isinstance(value, dict) else value)
    src.seek(0)
    return src


class PressureTests(unittest.TestCase):
    def test_flat_rise_and_fall_with_an_outlier(self):
        result = change.analyze(example([1013.25]*3 + [1013.25, 755, 1013.25] + [1012.25]*3 + [1014.25]*3))
        self.assertEqual(result["status"], "estimated")
        self.assertEqual(result["samples"], 12)
        item, = result["intervals"]
        self.assertEqual((item["reference_start_ns"], item["reference_end_ns"]), (0, 2*SECOND))
        self.assertEqual(item["comparisons"], 3)
        self.assertAlmostEqual(item["maximum_m"], 8.33, places=2)
        self.assertAlmostEqual(item["minimum_m"], -8.32, places=2)
        self.assertEqual(item["last_m"], item["minimum_m"])

    def test_short_missing_and_low_frequency_recordings(self):
        self.assertEqual(change.analyze(example([], active=False)), {"status": "not_recorded"})
        for length in [0, 1, 2, 5]:
            self.assertEqual(change.analyze(example([900]*length))["status"], "insufficient")
        times = (0, 900, 2350, 3000, 4700, 5000)
        result = change.analyze(example([930]*6, times=(t*1_000_000 for t in times)))
        self.assertEqual(result["intervals"][0]["last_m"], 0)
        self.assertEqual(result["breaks"], {})

    def test_long_gap_or_brief_pause_resets_the_reference(self):
        for times, events, reason in [
                ([0, 1, 2, 5, 6, 7, 8, 9, 10], [], "gap"),
                (range(9), [(2*SECOND+1, "pause"), (3*SECOND, "resume")], "resume")]:
            report = change.analyze(example([990]*3 + [950]*6, times=[t*SECOND for t in times], events=events))
            self.assertEqual(report["breaks"], {reason: 1})
            item, = report["intervals"]
            self.assertEqual(item["reference_start_ns"], times[3]*SECOND)
            self.assertEqual(item["last_m"], 0)
            self.assertEqual(item["comparisons"], 1)

    def test_bounded_reference_age_does_not_accumulate_climb(self):
        report = change.analyze(example([875]*300 + [775]*6))
        first, second = report["intervals"]
        self.assertEqual(first["comparisons"], 99)
        self.assertEqual((second["reference_start_ns"], second["last_m"]), (300*SECOND, 0))
        self.assertEqual(report["breaks"], {"reference_age": 1})

    def test_bad_measurements_or_receipts_do_not_bridge_windows(self):
        for adjustment, reason in [
                ({"accuracy": 0}, "unusable_reading"), ({"accuracy": -1}, "unusable_reading"),
                ({"values_native": "NaN"}, "unusable_reading"), ({"values_native": 290}, "unusable_reading"),
                ({"values_native": 1300}, "unusable_reading"), ({"status": "clock_mismatch"}, "timing_warning"),
                ({"received_elapsed_ns": 3*SECOND-1}, "receipt_time"),
                ({"received_elapsed_ns": 5*SECOND+1}, "receipt_time"),
                ({"session_elapsed_ns": 2*SECOND, "native_timestamp_ns": ANCHOR+2*SECOND}, "time_order")]:
            report = change.analyze(example([950]*4+[910]*6,
                                            adjust=lambda files, rows: rows[3].update(adjustment)))
            self.assertEqual(report["rejected"], 1)
            self.assertEqual(report["breaks"], {reason: 1})
            self.assertEqual(report["intervals"][0]["last_m"], 0)
            self.assertEqual(report["intervals"][0]["reference_start_ns"], 4*SECOND)

    def test_resume_failure_cannot_substitute_new_data(self):
        def active(files, rows):
            files["sensor-capabilities.json"]["gravity"] = "active"
            files["end.json"]["elapsed_ns"] = str(12*SECOND)
        events = [(6*SECOND, "pause"), (7*SECOND, "resume"), (7*SECOND, "resume_failed_pressure")]
        report = change.analyze(example([900]*6, events=events, adjust=active))
        self.assertEqual(report["resume_failures"], 1)
        with self.assertRaises(ValueError):
            change.analyze(example([900]*6+[800], times=[i*SECOND for i in [0, 1, 2, 3, 4, 5, 8]],
                                   events=events, adjust=active))

    def test_timing_warning_cannot_hide_a_row_during_pause_or_failed_registration(self):
        def conflicting(files, rows):
            files["sensor-capabilities.json"]["gravity"] = "active"
            rows[-1].update(status="clock_mismatch", received_elapsed_ns=8*SECOND)
        for events in [[(6*SECOND, "pause"), (7*SECOND, "resume"), (7*SECOND, "resume_failed_pressure")],
                       [(6*SECOND, "pause"), (10*SECOND, "resume")]]:
            with self.assertRaises(ValueError):
                change.analyze(example([910]*7, times=[i*SECOND for i in [0, 1, 2, 3, 4, 5, 10]],
                                       events=events, adjust=conflicting))

    def test_mismatched_members_counts_and_timeline_are_rejected(self):
        for edit in [
                lambda files, rows: files["metadata.json"].update(requested_streams=["gyroscope"]),
                lambda files, rows: files["end.json"].update(reason="interrupted"),
                lambda files, rows: files["end.json"].update(pause_count=1),
                lambda files, rows: files["recording-quality.json"]["pressure"].update(count=7),
                lambda files, rows: rows[-1].update(stream_id="gravity"),
                lambda files, rows: rows[-1].update(session_id="other"),
                lambda files, rows: rows[-1].update(sequence=5),
                lambda files, rows: rows[-1].update(native_timestamp_ns=0),
                lambda files, rows: rows[-1].update(values_native="900 800"),
                lambda files, rows: rows[-1].update(values_native="9_00"),
                lambda files, rows: rows[-1].update(status="unsupported"),
                lambda files, rows: files.update({"events.csv": "session_elapsed_ns,event\n500,pause\n"})]:
            with self.assertRaises(ValueError):
                change.analyze(example([900]*6, adjust=edit))

    def test_work_limits_never_return_a_partial_estimate(self):
        for name, value in [("MAX_ROWS", 10), ("MAX_READINGS", 2), ("MAX_INTERVALS", 0), ("MAX_RUNTIME", -1)]:
            with patch.object(change, name, value), self.assertRaises(ValueError):
                change.analyze(example([900]*12))

    def test_command_keeps_private_fields_out_of_output_and_rechecks_source(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private-track.zip"
            for n, expected in [(9, 0), (3, 1), (0, 2)]:
                payload = example([1013.25]*n).getvalue() if n else b"unreadable"
                path.write_bytes(payload)
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(change.main([str(path)]), expected)
                self.assertEqual(path.read_bytes(), payload)
                for text in (PRIVATE, str(path), path.name, "1013.25", str(ANCHOR), "2026-"):
                    self.assertNotIn(text, out.getvalue()+err.getvalue())
                if expected == 2:
                    self.assertFalse(out.getvalue())
            path.write_bytes(example([970]*6).getvalue())
            with patch.object(change, "identity", side_effect=["a", "b"]), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                self.assertEqual(change.main([str(path)]), 2)
                self.assertFalse(out.getvalue())


if __name__ == "__main__":
    unittest.main()
