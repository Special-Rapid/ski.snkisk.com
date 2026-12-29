"""Only synthetic in-memory sessions are used in CI."""
import contextlib
import csv
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZIP_LZMA, ZIP_STORED, ZipFile

import session_quality as quality

ANCHOR = 9_900_000_000_000_001
ORIGIN = datetime(2026, 1, 1)
PRIVATE = "private-session-id"
NAME = "accelerometer"


def utc(ns):
    return (ORIGIN + timedelta(microseconds=ns // 1000)).isoformat() + "Z"


def session(times=(0, 100, 200, 300, 400, 500), *, events=((0, "screen_on"), (100, "screen_off"),
            (500, "screen_on")), reason="stopped", duration=600, receive=None, change=None, compression=ZIP_STORED, csv_override=None,
            stream=NAME):
    rows = []
    for i, ms in enumerate(times):
        t = ms * 1_000_000
        delivery = t if receive is None else receive[i] * 1_000_000
        rows.append({
            "session_id": PRIVATE, "stream_id": stream, "sequence": i + 1,
            "session_elapsed_ns": t, "received_elapsed_ns": delivery,
            "native_timestamp_ns": ANCHOR + t, "received_utc": utc(delivery),
            "values_native": "0 0.01 -1.23",
        })
    members = {
        "metadata.json": {"schema": 1, "session_id": PRIVATE, "start_ns": str(ANCHOR),
                          "start_utc": utc(0), "clock": "elapsedRealtimeNanos", "requested_hz": 50},
        "sensor-capabilities.json": {stream: "active", "pressure": "unsupported"},
        "recording-quality.json": {stream: {"count": len(rows)}},
        "end.json": {"elapsed_ns": str(duration * 1_000_000), "reason": reason, "samples": len(rows)},
    }
    if events is not None:
        members["events.csv"] = "session_elapsed_ns,event\n" + "".join(
            f"{ms * 1_000_000},{event}\n" for ms, event in events)
    if change:
        change(rows, members)
    table = io.StringIO()
    writer = csv.DictWriter(table, fieldnames=sorted(quality.COLUMNS))
    writer.writeheader()
    writer.writerows(rows)
    members[stream + ".csv"] = csv_override if csv_override is not None else table.getvalue()
    result = io.BytesIO()
    with ZipFile(result, "w", compression=compression) as archive:
        for name, value in members.items():
            archive.writestr(name, json.dumps(value) if isinstance(value, dict) else value)
    result.seek(0)
    return result


class QualityTests(unittest.TestCase):
    def test_optional_sensor_archives_do_not_require_a_default_channel(self):
        for name in ("accelerometer-uncalibrated", "gyroscope-uncalibrated",
                     "magnetometer-uncalibrated", "geomagnetic-rotation-vector"):
            def update(rows, files):
                files["metadata.json"]["requested_streams"] = [name, "pressure"]
                for row in rows:
                    row["values_native"] = "0 0 0 1 0.1" if "rotation" in name else "1 2 3 0.1 0.2 0.3"
            with self.subTest(name=name):
                report = quality.inspect(session(stream=name, change=update))
                self.assertEqual(report["issues"], [])
                self.assertEqual(set(report["streams"]), {name})
                self.assertEqual(report["streams"][name]["count"], 6)
                self.assertEqual(report["streams"][name]["segments"][0]["measured_hz"], 10)
                self.assertIn(NAME, report["unselected"])

    def test_selection_is_distinct_from_an_unavailable_stream_or_legacy_unknown(self):
        legacy = quality.inspect(session())
        self.assertIsNone(legacy["unselected"])
        update = lambda _, files: files["metadata.json"].update(requested_streams=[NAME, "pressure"])
        subset = quality.inspect(session(change=update))
        self.assertEqual(set(subset["unselected"]), set(quality.SENSORS) - {NAME, "pressure"})
        self.assertEqual(subset["inactive"], {"pressure": "unsupported"})
        self.assertEqual(subset["issues"], [])

    def test_disagreement_does_not_infer_exclusions_or_coverage(self):
        for selection in (None, [], [NAME], [NAME, NAME], ["private", NAME], [NAME, {}]):
            def update(_, files):
                files["metadata.json"]["requested_streams"] = selection
            report = quality.inspect(session(change=update))
            self.assertIsNone(report["unselected"])
            self.assertEqual(report["screen_off_status"], "unknown")
            self.assertIn("selection_mismatch", report["issues"])
            self.assertNotIn("private", json.dumps(report))

    def test_screen_state_loss_splits_coverage_even_if_still_off_after_recovery(self):
        events = ((0, "screen_off"), (200, "screen_unknown"), (400, "screen_off"))
        data = quality.inspect(session(events=events), 0.3)
        self.assertEqual(data["longest_screen_off_ns"], 200_000_000)
        self.assertIn("unknown_screen_state", data["issues"])
        self.assertIn("screen_off_duration_unverified", data["issues"])
        self.assertEqual(data["screen_off_status"], "unknown")
        self.assertEqual([window["count"] for window in data["streams"][NAME]["screen_off"]], [2, 2])

    def test_unknown_screen_does_not_extend_last_off_window_to_end(self):
        data = quality.inspect(session(events=((100, "screen_off"), (300, "screen_unknown"))))
        self.assertEqual(data["longest_screen_off_ns"], 200_000_000)
        self.assertEqual(data["screen_off_status"], "unknown")
        self.assertIn("unknown_screen_state", data["issues"])

    def test_batched_receipt_separate_from_measurement(self):
        data = quality.inspect(session(receive=[500] * 6))
        self.assertEqual(data["issues"], [])
        report = data["streams"][NAME]
        self.assertEqual(report["max_delay_ns"], 500_000_000)
        self.assertEqual(report["measured_hz"], 10.0)
        self.assertEqual(data["requested_hz"], 50)
        self.assertEqual(data["screen_off_status"], "within_gap_limit")
        self.assertEqual(report["screen_off"][0]["count"], 4)
        self.assertEqual(data["inactive"], {"pressure": "unsupported"})

    def test_both_edges_and_interior_are_checked(self):
        for times in ((375, 450), (100, 200), (110, 480), (0, 510)):
            with self.subTest(times=times):
                data = quality.inspect(session(times))
                self.assertEqual(data["screen_off_status"], "insufficient_coverage")
                self.assertIn("screen_off_gap_or_empty", data["issues"])
        exact = quality.inspect(session((100, 350)))
        self.assertEqual(exact["screen_off_status"], "within_gap_limit")

    def test_all_streams_and_every_off_window_matter(self):
        def extra(rows, files):
            files["sensor-capabilities.json"]["gravity"] = "active"
            files["recording-quality.json"]["gravity"] = {"count": 0}
            files["gravity.csv"] = ",".join(sorted(quality.COLUMNS)) + "\n"
        report = quality.inspect(session(change=extra, events=((100, "screen_off"),
                                 (210, "screen_on"), (300, "screen_off"))))
        self.assertIn("stream_inconsistent", report["issues"])
        self.assertEqual(len(report["streams"]["gravity"]["screen_off"]), 2)
        self.assertFalse(report["streams"]["gravity"]["screen_off"][0]["within_gap_limit"])
        self.assertEqual(report["screen_off_status"], "unknown")

    def test_minimum_is_continuous_not_sum(self):
        data = quality.inspect(session(range(0, 1600, 100), duration=1600,
                               events=((0, "screen_off"), (800, "screen_on"), (900, "screen_off"))), 1)
        self.assertEqual(data["longest_screen_off_ns"], 800_000_000)
        self.assertIn("screen_off_duration_unverified", data["issues"])
        complete = quality.inspect(session(range(0, 1000, 100), duration=1000,
                                  events=((0, "screen_off"),), reason="time_limit"), 1)
        self.assertEqual(complete["issues"], [])

    def test_legacy_and_interrupted_logs_do_not_prove_coverage(self):
        def old(rows, files):
            del files["metadata.json"]["requested_hz"]
            del files["recording-quality.json"]
            files["end.json"] = {"reason": "stopped"}
        data = quality.inspect(session(change=old, events=None), 0)
        self.assertIsNone(data["requested_hz"])
        self.assertIn("screen_off_duration_unverified", data["issues"])
        for reason in ("unclean", "interrupted", "error", "overloaded", "notifications_disabled"):
            data = quality.inspect(session(reason=reason))
            self.assertEqual(data["screen_off_status"], "unknown")
            self.assertIn("incomplete_session", data["issues"])

    def test_invalid_event_history_never_passes(self):
        for events in (((100, "screen_off"), (200, "screen_off")),
                       ((200, "screen_off"), (100, "screen_on")), ((800, "screen_off"),)):
            report = quality.inspect(session(events=events))
            self.assertEqual(report["screen_off_status"], "unknown")
            self.assertTrue(report["issues"])

    def test_history_and_csv_agree_on_measurements_outside_the_recording(self):
        for times, receipts, outside in [
            ((0, 150), (0, 150), False), ((-1, 120), (5, 125), True),
            ((0, 155), (0, 140), True), ((0, 110), (0, 151), True),
            ((0, 125), (-1, 130), True)
        ]:
            for flag in (outside, not outside, "unknown"):
                with self.subTest(times=times, receipts=receipts, flag=flag):
                    def update(rows, files):
                        files["recording-quality.json"][NAME]["outside_session"] = flag
                    result = quality.inspect(session(times, events=None, duration=150, receive=receipts, change=update))
                    stream = result["streams"][NAME]
                    self.assertEqual("outside_session" in stream["issues"], outside)
                    self.assertEqual("summary_mismatch" in result["issues"], flag is not outside)
                    self.assertEqual(stream["measured_hz"] is None, outside)
                    self.assertEqual(stream["count"], 2)

    def test_measurement_and_receipt_can_exceed_both_bounds_in_one_row(self):
        def edit(rows, files):
            end = int(files["end.json"]["elapsed_ns"])
            pairs = [(-1, -3), (0, 0), (end, end), (end + 1, end),
                     (end, end + 1), (end + 7, end + 4), (-5, end + 2)]
            for row, (measured, received) in zip(rows, pairs):
                row.update(session_elapsed_ns=measured, native_timestamp_ns=ANCHOR + measured,
                           received_elapsed_ns=received)

        data = quality.inspect(session(times=range(7), change=edit))
        item = data["streams"][NAME]
        self.assertIsNone(item["measured_hz"])
        self.assertIn("outside_session", item["issues"])
        self.assertEqual(item["outside_times"], {
            "rows": 5,
            "before_start": {"measurement": {"count": 2, "max_ns": 5}, "receipt": {"count": 1, "max_ns": 3}},
            "after_end": {"measurement": {"count": 2, "max_ns": 7}, "receipt": {"count": 3, "max_ns": 4}},
        })
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            quality.display(data)
        self.assertIn("Rows outside known session bounds: 5", out.getvalue())
        self.assertIn("measurement 2 (max 0.000007 ms)", out.getvalue())
        self.assertNotIn(PRIVATE, out.getvalue())

    def test_unknown_duration_preserves_start_check_without_inferring_an_end(self):
        data = quality.inspect(session([-2, 0, 900], events=None, change=lambda rows, files: files.pop("end.json")))
        bounds = data["streams"][NAME]["outside_times"]
        self.assertEqual(bounds["rows"], 1)
        self.assertEqual(bounds["before_start"]["measurement"], {"count": 1, "max_ns": 2_000_000})
        self.assertIsNone(bounds["after_end"])
        self.assertIn("incomplete_session", data["issues"])

    def test_closed_session_bounds_are_inclusive(self):
        data = quality.inspect(session([0, 100], duration=100, events=None))
        item = data["streams"][NAME]
        self.assertEqual(item["outside_times"]["rows"], 0)
        for key in ("before_start", "after_end"):
            for kind in ("measurement", "receipt"):
                self.assertEqual(item["outside_times"][key][kind], {"count": 0, "max_ns": None})
        self.assertNotIn("outside_session", item["issues"])

    def test_clock_shifts_and_early_delivery_preserve_frequency(self):
        def adjust(rows, files):
            rows[1]["received_utc"] = utc(90_000_000_000)
        result = quality.inspect(session(receive=[0, 99, 200, 300, 400, 500], change=adjust))
        stream = result["streams"][NAME]
        self.assertEqual(stream["clock_shifts"], 2)
        self.assertEqual(stream["early_receipts"], 1)
        self.assertEqual(stream["min_delay_ns"], -1_000_000)
        self.assertEqual(stream["measured_hz"], 10.0)
        self.assertEqual(result["screen_off_status"], "unknown")

    def test_timestamp_and_sequence_errors_are_not_smoothed_over(self):
        def adjust(rows, files):
            rows[1]["sequence"] = 42
            rows[2]["native_timestamp_ns"] += 1
        stream = quality.inspect(session((0, 100, 100, 90, 500), change=adjust))["streams"][NAME]
        self.assertEqual((stream["duplicates"], stream["reversals"], stream["gaps"]), (1, 1, 1))
        self.assertIn("sequence_mismatch", stream["issues"])
        self.assertIn("clock_inconsistent", stream["issues"])
        self.assertIsNone(stream["measured_hz"])

    def test_invalid_rate_is_isolated_to_affected_off_window(self):
        events = ((100, "screen_off"), (500, "screen_on"), (600, "screen_off"))
        for crossing in (200, 190):
            with self.subTest(crossing=crossing):
                result = quality.inspect(session((100, 200, crossing, 300, 400, 600, 700, 800),
                                                 events=events, duration=900))
                stream = result["streams"][NAME]
                first, second = stream["screen_off"]
                self.assertIsNone(stream["measured_hz"])
                self.assertIsNone(first["measured_hz"])
                self.assertIsNone(first["max_gap_including_edges_ns"])
                self.assertIsNone(first["within_gap_limit"])
                self.assertEqual(second["measured_hz"], 10)
                self.assertTrue(second["within_gap_limit"])
                self.assertEqual(result["screen_off_status"], "unknown")
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    quality.display(result)
                self.assertIn("max gap incl. edges - ms", output.getvalue())

    def test_total_mismatch_invalidates_evidence(self):
        def adjust(rows, files):
            files["end.json"]["samples"] += 1
        result = quality.inspect(session(change=adjust))
        self.assertIn("summary_mismatch", result["issues"])
        self.assertEqual(result["screen_off_status"], "unknown")

    def test_undeclared_and_inconsistent_streams_do_not_pass(self):
        def unexpected(rows, files):
            files["sensor-capabilities.json"][NAME] = "unsupported"
        result = quality.inspect(session(change=unexpected))
        self.assertIn("unexpected_stream", result["issues"])
        self.assertIn("no_active_streams", result["issues"])

        def wrong_count(rows, files):
            files["recording-quality.json"][NAME]["count"] = len(rows) + 1
        self.assertIn("summary_mismatch", quality.inspect(session(change=wrong_count))["issues"])

    def test_invalid_schema_and_cross_session_rows_are_rejected(self):
        def different_id(rows, files):
            rows[2]["session_id"] = "not-the-same"
        def new_schema(rows, files):
            files["metadata.json"]["schema"] = 2
        def invalid_header(rows, files):
            files["events.csv"] = "wrong,event"
        for alter in (different_id, new_schema, invalid_header):
            with self.subTest(change=alter.__name__), self.assertRaises(ValueError):
                quality.inspect(session(change=alter))

    def test_sub_second_empty_intervals_cannot_pass(self):
        result = quality.inspect(session((0, 200), events=((10, "screen_off"), (20, "screen_on"))))
        self.assertEqual(result["screen_off_status"], "insufficient_coverage")

    def test_limits_apply_to_headers_and_data_before_csv_parsing(self):
        header = ",".join(sorted(quality.COLUMNS)) + "\n"
        for row in ["x" * (quality.MAX_ROW_BYTES + 1), "," * quality.MAX_COLUMNS,
                    '"a\nb"']:
            for prefix in ("", header):
                with self.subTest(prefix=bool(prefix), size=len(row)), self.assertRaises((ValueError, csv.Error)):
                    quality.inspect(session(csv_override=prefix + row))

    def test_supports_logger_compression(self):
        self.assertEqual(quality.inspect(session(compression=ZIP_DEFLATED))["issues"], [])

    def test_cli_never_prints_session_ids_absolute_dates_or_paths(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / (PRIVATE + ".zip")
            for content, expected in [(session(), 0), (session(reason="unclean"), 1),
                                      (session(compression=ZIP_LZMA), 2),
                                      (session(csv_override="," * quality.MAX_COLUMNS), 2),
                                      (io.BytesIO(b"not a ZIP"), 2)]:
                path.write_bytes(content.getvalue())
                proc = subprocess.run([sys.executable, "-B", quality.__file__, "--json", str(path)],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, expected)
                for private in (PRIVATE, folder, "2026-01-01", "0.01 -1.23"):
                    self.assertNotIn(private, proc.stdout + proc.stderr)
                if expected == 2:
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertIn("Cannot verify", proc.stderr)
                else:
                    self.assertEqual(json.loads(proc.stdout)["streams"][NAME]["count"], 6)


if __name__ == "__main__":
    unittest.main()
