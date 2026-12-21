"""No real recordings are needed for the screen-off checklist."""
from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import screen_check as check
import session_quality as quality
from test_device_report import FULL
from test_session_quality import PRIVATE
from test_verify_backup import android


def trial(duration=2000, step=20, extra=None, thermal="none", events=None, interactive="false", **kwargs):
    def edit(rows, files):
        files["metadata.json"]["screen_off_enabled"] = True
        if extra:
            extra(rows, files)
        files["sensor-capabilities.json"]["gyroscope"] = "active"
        files["recording-quality.json"]["gyroscope"] = {"count": len(rows)}
        files["end.json"]["samples"] *= 2
        table = io.StringIO()
        writer = csv.DictWriter(table, fieldnames=sorted(quality.COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row, stream_id="gyroscope"))
        files["gyroscope.csv"] = table.getvalue()
        if thermal is not None:
            times = [*range(0, duration, 60_000), duration]
            files["device-status.csv"] = FULL + "\n" + "".join(
                f"{t * 1_000_000},{interactive},{79 if t == duration else 80},false,700,{thermal}\n"
                for t in times)

    return android(edit, times=range(0, duration + 1, step), duration=duration,
                   events=events if events is not None else [(0, "screen_off")], **kwargs).getvalue()


class ScreenCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "private-session.zip")
        self.other = self.path.with_name("private-copy.zip")
        self.path.write_bytes(trial())

    def run_check(self, *args, expected=1):
        before = self.path.read_bytes()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = check.main([str(self.path), *map(str, args)])
        self.assertEqual(code, expected, err.getvalue())
        self.assertEqual(before, self.path.read_bytes())
        for token in (PRIVATE, str(self.path.parent), "private", "2026-", "0.01 -1.23"):
            self.assertNotIn(token, out.getvalue() + err.getvalue())
        if expected in (2, 130):
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue())
        return out.getvalue()

    def test_thirty_minutes_at_five_hz_does_not_pass_a_fifty_hz_request(self):
        self.path.write_bytes(trial(duration=1_800_000, step=200))
        screen = json.loads(self.run_check("--json"))["screen_off"]
        self.assertEqual(screen["longest_ns"], 1800 * quality.SECOND)
        self.assertEqual(screen["reasons"], ["low_primary_rate"])
        self.assertEqual(screen["low_rate"], ["accelerometer", "gyroscope"])
        item = screen["streams"]["gyroscope"]
        self.assertEqual(item["measured_hz"], 5)
        self.assertEqual(item["fraction_of_request"], 0.1)
        self.assertTrue(item["within_gap_limit"])
        self.assertIn("指定の8割未満", self.run_check())

    def test_eighty_percent_threshold_uses_unrounded_intervals(self):
        for delta in (-1, 0, 1):
            def change(rows, files):
                for name in ("session_elapsed_ns", "received_elapsed_ns", "native_timestamp_ns"):
                    rows[-1][name] += delta

            self.path.write_bytes(trial(duration=2010, step=25, extra=change))
            screen = json.loads(self.run_check("--json"))["screen_off"]
            self.assertEqual(screen["low_rate"], list(check.PRIMARY) if delta > 0 else [])
            for item in screen["streams"].values():
                self.assertEqual(item["sample_span_ns"], 2 * quality.SECOND + delta)
                self.assertEqual(round(item["measured_hz"], 3), 40)
                self.assertEqual(item["fraction_of_request"] < 0.8, delta > 0)
        self.assertIn("40未満 / 50 Hz", self.run_check())
        with self.path.open("rb") as source:
            plain = quality.inspect(source)["streams"]["accelerometer"]["screen_off"][0]
            self.assertNotIn("sample_span_ns", plain)

    def test_short_recording_and_missing_copy(self):
        report = json.loads(self.run_check("--json", "--progress"))
        self.assertEqual(report["needs_review"], ["screen_off", "copy"])
        self.assertEqual(report["device"]["battery_change_points"], -1)
        self.assertEqual(report["device"]["peak_thermal"], "none")
        self.assertEqual(report["screen_off"]["inactive"], {"pressure": "unsupported"})
        self.assertIn("30分未満", self.run_check())
        self.assertIn("コピー　未指定", self.run_check())

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_file_and_filesystem_are_separate_checks(self):
        self.other.write_bytes(self.path.read_bytes())
        duplicate = json.loads(self.run_check("--copy", self.other, "--json"))
        self.assertEqual(duplicate["needs_review"], ["copy"])
        self.assertEqual(duplicate["copy"], {"status": "identical", "filesystem": "same"})
        self.other.write_bytes(b"different")
        self.assertIn("内容が不一致", self.run_check("--copy", self.other))
        self.assertEqual(self.other.read_bytes(), b"different")
        self.other.unlink()
        self.assertIn("確認できません", self.run_check("--copy", self.other))
        os.link(self.path, self.other)
        self.assertIn("原本と同じファイル", self.run_check("--copy", self.other))
        with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
            summary = json.loads(self.run_check("--copy", self.other, "--json", expected=0))
            self.assertFalse(summary["needs_review"])

    def test_interrupted_transfer_is_not_a_completed_experiment(self):
        self.path.write_bytes(trial(reason="interrupted"))
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["recording"], "interrupted")
        self.assertNotIn("screen_off", report)
        self.assertIn("原本を残して", self.run_check())

    def test_pause_splits_interval_and_rate_changes_disable_comparison(self):
        def trim(rows, files):
            rows[:] = [r for r in rows if not 500_000_000 <= r["session_elapsed_ns"] < 1_000_000_000]
            for index, row in enumerate(rows, 1):
                row["sequence"] = index
            files["end.json"]["samples"] = len(rows)
            files["recording-quality.json"]["accelerometer"]["count"] = len(rows)

        self.path.write_bytes(trial(events=[(0, "screen_off"), (500, "pause"), (1000, "resume"),
                                           (1000, "rate_25hz")], extra=trim))
        screen = json.loads(self.run_check("--json"))["screen_off"]
        self.assertEqual(screen["longest_ns"], quality.SECOND)
        self.assertEqual(screen["unknown_rate"], list(check.PRIMARY))
        self.assertIsNone(screen["streams"]["gyroscope"]["fraction_of_request"])

    def test_early_receipts_gaps_and_unavailable_telemetry(self):
        self.path.write_bytes(trial(step=400, receive=[0, 399, 800, 1200, 1600, 2000]))
        report = json.loads(self.run_check("--json"))
        item = report["screen_off"]["streams"]["accelerometer"]
        self.assertEqual(item["whole_session_early_receipts"], 1)
        self.assertFalse(item["within_gap_limit"])
        self.assertIn("negative_receipt_delay", report["timing_warnings"])
        for value, display in [("unsupported", "非対応"), (None, "不明"), ("severe", "重度")]:
            self.path.write_bytes(trial(thermal=value))
            self.assertIn("熱状態 " + display, self.run_check())
            self.assertIn("device", json.loads(self.run_check("--json"))["needs_review"])

    def test_conflicting_snapshot_and_legacy_recording(self):
        self.path.write_bytes(trial(interactive="true"))
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["screen_off"]["device_observation"], "conflict")
        self.assertIn("screen_conflict", report["screen_off"]["reasons"])
        self.assertIn("操作可能", self.run_check())
        self.path.write_bytes(trial(extra=lambda rows, files: files.pop("time-anchors.csv")))
        self.assertIn("確認用ファイルが不足", self.run_check())
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["recording_problems"], ["missing_evidence"])
        self.assertEqual(report["archive"], "crc_checked")

    def test_no_screen_observations(self):
        self.path.write_bytes(trial(events=[]))
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["screen_off"]["longest_ns"], 0)
        self.assertIsNone(report["screen_off"]["streams"]["accelerometer"]["samples"])

    def test_changed_or_unreadable_input_has_no_partial_result(self):
        with patch.object(check, "identity", side_effect=[(1,), (2,)]):
            self.run_check("--json", expected=2)
        with patch.object(check, "recording", side_effect=KeyboardInterrupt):
            self.run_check(expected=130)
        self.path.write_bytes(b"not an archive")
        self.run_check("--json", expected=2)
