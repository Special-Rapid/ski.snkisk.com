"""Prefix inspection uses synthetic files. An interrupted recording never becomes a clean one."""
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import recover_motion as recovery
from replay import ANDROID, replay
from session_quality import SENSORS
from verify_backup import verify


ID = "32fb26e5-c09e-4137-be33-98d0063c553a"
UTC = "2025-02-08T12:00:00.123456789Z"
GYRO, PRESSURE = "gyroscope", "pressure"
HEADER = (b"session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns,"
          b"received_elapsed_ns,received_utc,accuracy,status,values_native\n")


def row(i, stream=GYRO, *, measured=None, value=None, status="ok"):
    t = i * 10_000_000 if measured is None else measured
    if value is None:
        value = "990.0" if stream == PRESSURE else "-1 2.0 0.03125"
    return f"{ID},{stream},{i},{t + 10000},{t},{t + 200},{UTC},3,{status},{value}\n".encode()


def files():
    return {
        "metadata.json": {"schema": 1, "session_id": ID, "source": ANDROID, "clock": "elapsedRealtimeNanos",
                          "requested_streams": [GYRO, PRESSURE], "start_ns": "10000", "start_utc": UTC},
        "end.json": {"reason": "unclean"},
        "sensor-capabilities.json": {GYRO: "active", PRESSURE: "active"},
        "events.csv": b"session_elapsed_ns,event\n0,start\n40000000,pause\n",
        GYRO + ".csv": HEADER + row(1) + row(2) + row(3),
        PRESSURE + ".csv": HEADER + row(1, PRESSURE) + row(2, PRESSURE),
        "device-status.csv": b"private status", "annotations.json": {"title": "private annotation"},
        "travel.csv": b"private GPS", "travel-events.csv": b"private route",
    }


def pack(members, compression=ZIP_DEFLATED):
    result = BytesIO()
    with ZipFile(result, "w", compression=compression) as archive:
        for name, data in members.items():
            archive.writestr(name, json.dumps(data) if isinstance(data, dict) else data)
    return result.getvalue()


class InterruptedRecording(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "private-slope.zip"

    def inspect(self, data, status=1):
        original = pack(data)
        self.path.write_bytes(original)
        report, code = recovery.inspect(self.path)
        self.assertEqual(code, status)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        if status == 2:
            self.assertEqual(set(report), {"status"})
        return report

    def test_interruption_during_pause_reports_each_stream_and_never_changes_replay(self):
        for reason in ("unclean", "interrupted", "error", "overloaded", "notifications_disabled"):
            data = files()
            data["end.json"]["reason"] = reason
            report = self.inspect(data)
            self.assertEqual((report["status"], report["reason"]), ("interrupted", reason))
            self.assertEqual(report["motion_rows"], 5)
            self.assertEqual(report["streams"][GYRO], {
                "rows": 3, "last_measured_ns": 30_000_000, "last_received_ns": 30_000_200,
                "boundary": "end_of_file", "timing_warnings": 0,
            })
            self.assertEqual(report["streams"][PRESSURE]["last_measured_ns"], 20_000_000)
            self.assertEqual(verify(self.path)[0]["recording"], {"status": "interrupted", "reason": reason})
            with self.assertRaises(ValueError):
                list(replay(self.path))

    def test_first_bad_line_stops_only_this_sensor_even_if_a_later_row_is_valid(self):
        for bad, reason in [
                (row(2)[:-4], "unfinished_line"), (row(2)[:-1], "unfinished_line"),
                (row(2).replace(ID.encode(), b"other"), "wrong_recording_or_sensor"),
                (row(2, PRESSURE), "wrong_recording_or_sensor"),
                (row(2).replace(b"20010000,", b"20010001,"), "invalid_clock"),
                (row(2).replace(UTC.encode(), b"not-utc"), "invalid_row"),
                (row(2).replace(b",3,ok,", b",4,ok,"), "invalid_flags"),
                (row(2, status="unknown"), "invalid_flags"), (row(1), "sequence_mismatch"),
                (b",,,\n", "invalid_columns"), (b"\xff\n", "invalid_row"),
                (b"x" * 8193, "oversized_row"), (row(2, value="1 2 nan"), "invalid_row"),
                (row(2, value="1 2 1e999"), "invalid_row"), (row(2, value="1 2"), "invalid_row")]:
            with self.subTest(reason=reason):
                data = files()
                data[GYRO + ".csv"] = HEADER + row(1) + bad + (row(3) if bad.endswith(b"\n") else b"")
                report = self.inspect(data)
                self.assertEqual(report["motion_rows"], 3)
                self.assertEqual(report["streams"][PRESSURE]["rows"], 2)
                item = report["streams"][GYRO]
                self.assertEqual((item["rows"], item["boundary"], item["last_measured_ns"]), (1, reason, 10_000_000))

    def test_missing_empty_and_invalid_header_have_no_rows(self):
        for contents, why in [(None, "missing_stream"), (HEADER, "no_samples"), (b"", "invalid_header"),
                              (b"x\n" + row(1), "invalid_header")]:
            data = files()
            if contents is None:
                del data[GYRO + ".csv"]
            else:
                data[GYRO + ".csv"] = contents
            item = self.inspect(data)["streams"][GYRO]
            self.assertEqual((item["rows"], item["boundary"]), (0, why))
            self.assertIsNone(item["last_measured_ns"])
            self.assertIsNone(item["last_received_ns"])

    def test_anomalies_are_visible_in_the_original_order(self):
        data = files()
        data["end.json"] = {"reason": "interrupted", "elapsed_ns": "25000000", "stop_detail": "low_storage"}
        data[GYRO + ".csv"] = (HEADER + row(1, measured=-100, status="before_start") +
                              row(2) + row(3, measured=10, status="reversed") + row(4))
        item = self.inspect(data)["streams"][GYRO]
        self.assertEqual((item["rows"], item["last_measured_ns"], item["timing_warnings"]), (4, 40_000_000, 3))

    def test_current_android_sensor_shapes(self):
        data = files()
        data["metadata.json"]["requested_streams"] = SENSORS
        data["sensor-capabilities.json"] = {name: "active" for name in SENSORS}
        for name in SENSORS:
            value = None
            if "rotation-vector" in name:
                value = "0 0 0 1 0.2"
            elif name.endswith("-uncalibrated"):
                value = "1.0 -2 3 0.1 0.2 0.3"
            data[name + ".csv"] = HEADER + row(1, name, value=value)
        self.assertEqual(self.inspect(data)["motion_rows"], 12)
        data["pressure.csv"] = HEADER + row(1, PRESSURE, value="-1")
        data["rotation-vector.csv"] = HEADER + row(1, "rotation-vector", value="1 1 1")
        self.assertEqual(self.inspect(data)["motion_rows"], 10)

    def test_refuse_ambiguous_inputs(self):
        for member, fields in [
                ("metadata.json", {"source": "iOS Core Motion"}), ("metadata.json", {"schema": 4}),
                ("metadata.json", {"schema": True}), ("metadata.json", {"session_id": "invalid"}),
                ("metadata.json", {"requested_streams": [GYRO, GYRO]}),
                ("sensor-capabilities.json", {GYRO: "failed"}),
                ("end.json", {"reason": "unknown"}), ("end.json", {"reason": "time_limit"}),
                ("end.json", {"reason": "stopped"})]:
            data = files()
            data[member].update(fields)
            self.inspect(data, 2)
        data = files()
        data["extra.csv"] = row(1)
        self.inspect(data, 2)
        for name in ("metadata.json", "sensor-capabilities.json", "end.json"):
            data = files()
            del data[name]
            self.inspect(data, 2)

    def test_crc_failure_outside_motion_and_zip_truncation_discard_all_totals(self):
        original = pack(files(), ZIP_STORED)
        for broken in [original[:-3], original.replace(b"private GPS", b"PRIVATE GPS")]:
            self.path.write_bytes(broken)
            report, code = recovery.inspect(self.path)
            self.assertEqual(code, 2)
            self.assertNotIn("streams", report)

    def test_limits_and_file_replacement_discard_all_totals(self):
        original = pack(files())
        self.path.write_bytes(original)
        for target in ("MAX_ROWS", "MAX_BYTES", "MAX_EXPANDED", "MAX_SECONDS"):
            with patch("verify_backup." + target, -1 if target == "MAX_SECONDS" else 1):
                self.assertEqual(recovery.inspect(self.path), ({"status": "limit_reached"}, 2))
        read = recovery.inspect_stream

        def replace(*args):
            item = read(*args)
            copy = self.root / "replacement.zip"
            copy.write_bytes(original)
            copy.replace(self.path)
            return item

        with patch("recover_motion.inspect_stream", side_effect=replace):
            report, code = recovery.inspect(self.path)
        self.assertEqual(code, 2)
        self.assertNotIn("streams", report)

    def test_cli_emits_only_aggregate_labels_and_progress(self):
        self.path.write_bytes(pack(files()))
        output, diagnostics = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostics):
            self.assertEqual(recovery.main([str(self.path), "--progress"]), 1)
        self.assertEqual(json.loads(output.getvalue())["motion_rows"], 5)
        self.assertIn("Motion rows", diagnostics.getvalue())
        for private in ("private", str(self.root), UTC, ID, "0.03125", "travel", "annotation"):
            self.assertNotIn(private, output.getvalue() + diagnostics.getvalue())
        with patch("recover_motion.inspect", side_effect=KeyboardInterrupt), \
                redirect_stdout(StringIO()) as cancelled, redirect_stderr(StringIO()):
            self.assertEqual(recovery.main([str(self.path)]), 130)
            self.assertEqual(cancelled.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
