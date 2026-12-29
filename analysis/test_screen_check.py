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

    def write_clock(self, changes="", declared=0):
        def edit(rows, files):
            files["time-anchors.csv"] += "0,2026-01-01T00:00:00Z,0\n" + changes
            if declared is not None:
                files["end.json"]["clock_shifts"] = declared

        self.path.write_bytes(trial(extra=edit))

    def test_clock_changes_use_anchor_intervals_and_include_stop(self):
        # Truncate each elapsed interval and each UTC instant independently, as on Android.
        self.write_clock("500999999,2026-01-01T00:00:02.501999999Z,2001\n"
                         "1000000000,2025-12-31T23:59:59.999999999Z,-3001\n"
                         "2000000000,2026-01-01T00:00:04Z,3001\n", 3)
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["clock_changes"], {
            "status": "counts_match", "count": 3, "declared_count": 3,
            "forward": 2, "backward": 1, "largest_shift_ms": -3001,
        })
        self.assertIn("utc_clock_shift", report["timing_warnings"])
        for sensor in report["screen_off"]["streams"].values():
            self.assertEqual(sensor["max_gap_ns"], 20_000_000)
        text = self.run_check()
        self.assertIn("進み2件、遅れ1件", text)
        self.assertIn("最大 -3001 ms", text)
        self.assertNotIn("2025-", text)

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_clock_count_is_supplementary_even_for_a_change_only_at_stop(self):
        for declared, status in ((1, "counts_match"), (0, "count_mismatch"), (None, "undeclared")):
            self.write_clock("2000000000,2026-01-01T00:00:03.001Z,1001\n", declared)
            # A nonzero end declaration already triggers the existing UTC warning.
            with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
                report = json.loads(self.run_check("--copy", self.other, "--json", expected=int(bool(declared))))
            self.assertEqual(report["needs_review"], ["screen_off"] if declared else [])
            self.assertEqual(report["clock_changes"], {
                "status": status, "count": 1, "declared_count": declared, "forward": 1,
                "backward": 0, "largest_shift_ms": 1001,
            })
            self.assertIn("+1001 ms", self.run_check())
        self.write_clock()
        self.assertEqual(json.loads(self.run_check("--json"))["clock_changes"], {
            "status": "counts_match", "count": 0, "declared_count": 0,
            "forward": 0, "backward": 0, "largest_shift_ms": None,
        })

    def test_corrupt_clock_table_does_not_count_as_zero(self):
        base = "session_elapsed_ns,received_utc,shift_ms\n"
        first = base + "0,2026-01-01T00:00:00Z,0\n"
        for table, status in [
            ("", "empty"), (base, "empty"), ("x" * (1024**2 + 1), "too_large"),
            (first.replace("00Z", "01Z"), "invalid"), (first.replace("0,", "1,"), "invalid"),
            (first.replace("shift_ms", "wrong"), "invalid"), (first.encode() + b"\xff", "invalid"),
            (first + "2000000000,2026-01-01T00:00:03Z,1000", "invalid"),
            (first + "2000000000,2026-01-01T00:00:01Z,-1000", "invalid"),
            (first + "2000000000,2026-01-01T00:00:05Z,1001", "invalid"),
            (first + "2000000001,2026-01-01T00:00:05Z,3000", "invalid"),
            (first + "2000000000,2026-01-01T00:00:05Z,3000,extra", "invalid"),
            (first + "2000000000,2026-01-01T00:00:05+00:00Z,3000", "invalid"),
            (first + "2000000000,2026-01-01T00:00:05Z,3000\n1000000000,2026-01-01T00:00:06Z,2000", "invalid"),
        ]:
            with self.subTest(prefix=table[:120]):
                self.path.write_bytes(trial(extra=lambda rows, files: files.update({"time-anchors.csv": table})))
                self.assertEqual(json.loads(self.run_check("--json"))["clock_changes"], {"status": status})
        for invalid in (True, -1, "0"):
            self.write_clock(declared=invalid)
            self.assertEqual(json.loads(self.run_check("--json"))["clock_changes"], {"status": "invalid"})
            self.assertIn("件数不明", self.run_check())

    def test_anchor_row_and_deadline_limits(self):
        self.write_clock("2000000000,2026-01-01T00:00:03.001Z,1001\n", 1)
        with patch.object(check, "MAX_ANCHORS", 1):
            self.assertEqual(json.loads(self.run_check("--json"))["clock_changes"], {"status": "too_large"})
        with self.assertRaises(check.LimitError):
            check.clock_changes(self.path, -1)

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

    def test_outside_times_are_for_the_entire_session_and_never_change_the_transfer(self):
        def late(rows, files):
            rows[-1]["session_elapsed_ns"] += 9_501_967
            rows[-1]["native_timestamp_ns"] += 9_501_967

        self.path.write_bytes(trial(extra=late, events=[(0, "screen_off"), (1000, "screen_on")]))
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["recording"], "counts_match")
        self.assertIn("outside_session", report["timing_warnings"])
        for item in report["screen_off"]["streams"].values():
            outside = item["whole_session_outside_times"]
            self.assertEqual(outside["rows"], 1)
            self.assertEqual(outside["after_end"]["measurement"], {"count": 1, "max_ns": 9_501_967})
            self.assertEqual(outside["after_end"]["receipt"], {"count": 0, "max_ns": None})
            self.assertEqual(item["receipt_delay"]["early"], 0)
            self.assertIsNone(item["fraction_of_request"])
        text = self.run_check()
        self.assertIn("記録全体の範囲外　1行", text)
        self.assertIn("終了後　測定1件（最大9.501967 ms）　受信0件", text)

    def test_outside_times_distinguish_a_missing_end_from_no_excess(self):
        self.assertNotIn("範囲外", self.run_check())

        def old(rows, files):
            del files["end.json"]["elapsed_ns"]
            rows[0]["received_elapsed_ns"] = -1

        self.path.write_bytes(trial(extra=old))
        report = json.loads(self.run_check("--json"))
        self.assertIn("missing_evidence", report["recording_problems"])
        for item in report["screen_off"]["streams"].values():
            outside = item["whole_session_outside_times"]
            self.assertIsNone(outside["after_end"])
            self.assertEqual(outside["before_start"]["receipt"], {"count": 1, "max_ns": 1})
        text = self.run_check()
        self.assertIn("終了時刻が不明", text)
        self.assertIn("開始前　1行　測定0件　受信1件（最大0.000001 ms）", text)

    def test_late_measurements_stay_with_their_stream_across_both_reports(self):
        counts = {"accelerometer": 0, "gyroscope": 0, "rotation-vector": 4, "game-rotation-vector": 4,
                  "gravity": 4, "linear-acceleration": 4, "magnetometer": 2, "pressure": 3}

        def add_streams(rows, files):
            end = int(files["end.json"]["elapsed_ns"])
            files["end.json"]["samples"] = len(rows) * len(counts)
            for name, late in counts.items():
                if name == "accelerometer":
                    continue
                files["sensor-capabilities.json"][name] = "active"
                files["recording-quality.json"][name] = {"count": len(rows)}
                table = io.StringIO()
                writer = csv.DictWriter(table, fieldnames=sorted(quality.COLUMNS))
                writer.writeheader()
                for index, source in enumerate(rows):
                    row = dict(source, stream_id=name)
                    excess = index + late + 1 - len(rows)
                    if excess > 0:
                        row["native_timestamp_ns"] += end + excess - row["session_elapsed_ns"]
                        row["session_elapsed_ns"] = end + excess
                    writer.writerow(row)
                files[name + ".csv"] = table.getvalue()

        self.path.write_bytes(android(add_streams).getvalue())
        with self.path.open("rb") as source:
            streams = quality.inspect(source)["streams"]
        screen = json.loads(self.run_check("--json"))
        self.assertEqual(screen["recording"], "counts_match")
        self.assertEqual(sum(s["outside_times"]["rows"] for s in streams.values()), 21)
        for name, late in counts.items():
            outside = streams[name]["outside_times"]
            self.assertEqual(outside, screen["screen_off"]["streams"][name]["whole_session_outside_times"])
            self.assertEqual(outside["rows"], late)
            self.assertEqual(outside["after_end"]["measurement"], {"count": late, "max_ns": late or None})
            self.assertEqual(outside["after_end"]["receipt"], {"count": 0, "max_ns": None})

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_delivery_reference_is_strict_and_does_not_change_coverage_or_exit(self):
        def batch(rows, files):
            # Preserve receipt order while the sensor continues sampling every 20 ms.
            rows[0]["received_elapsed_ns"] = 250_000_000
            for row in rows[1:14]:
                row["received_elapsed_ns"] = 270_000_001

        self.path.write_bytes(trial(extra=batch))
        with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
            report = json.loads(self.run_check("--copy", self.other, "--json", expected=0))
        self.assertFalse(report["needs_review"])
        for item in report["screen_off"]["streams"].values():
            self.assertEqual(item["max_gap_ns"], 20_000_000)
            self.assertEqual(item["receipt_delay"], {
                "maximum_ns": 250_000_001, "reference_ns": 250_000_000, "above_reference": 1, "early": 0,
            })
        self.assertIn("最大 250.000001 ms　250 ms超 1件", self.run_check())
        with self.path.open("rb") as source:
            plain = quality.inspect(source)["streams"]["accelerometer"]
            self.assertNotIn("screen_receipt_delay", plain)

    def test_delivery_uses_measurement_time_and_first_longest_window(self):
        # Measurements at 200 and 300 ms qualify. Both arrive after wake.
        events = [(200, "screen_off"), (400, "screen_on"), (800, "screen_off"), (1000, "screen_on")]
        arrivals = [0, 490, 500, 510, 770, 780, 790, 800, 1250, 1250, 1250, 1250, 1250]
        self.path.write_bytes(trial(duration=1300, step=100, events=events, receive=arrivals + [1300]))
        screen = json.loads(self.run_check("--json"))["screen_off"]
        item = screen["streams"]["gyroscope"]
        self.assertEqual(item["samples"], 2)
        self.assertEqual(item["receipt_delay"]["maximum_ns"], 300_000_000)
        self.assertEqual(item["receipt_delay"]["above_reference"], 1)

    def test_delivery_distinguishes_early_empty_and_zero(self):
        events = [(100, "screen_off"), (200, "screen_on")]
        for received, maximum, early in [(99, None, 1), (100, 0, 0)]:
            self.path.write_bytes(trial(duration=300, step=100, events=events, receive=[0, received, 200, 300]))
            item = json.loads(self.run_check("--json"))["screen_off"]["streams"]["accelerometer"]
            self.assertEqual(item["receipt_delay"]["maximum_ns"], maximum)
            self.assertEqual(item["receipt_delay"]["early"], early)
            self.assertEqual(item["receipt_delay"]["above_reference"], 0)
            self.assertIn("最大 不明" if early else "最大 0 ms", self.run_check())
        self.path.write_bytes(trial(duration=300, step=100, events=[(110, "screen_off"), (120, "screen_on")]))
        item = json.loads(self.run_check("--json"))["screen_off"]["streams"]["accelerometer"]
        self.assertEqual(item["samples"], 0)
        self.assertIsNone(item["receipt_delay"]["maximum_ns"])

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
            rows[0]["received_elapsed_ns"] = 10_000_000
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
        self.assertEqual(screen["streams"]["gyroscope"]["receipt_delay"]["maximum_ns"], 0)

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
        self.assertEqual(report["clock_changes"], {"status": "missing"})
        self.assertEqual(report["archive"], "crc_checked")

    def test_no_screen_observations(self):
        self.path.write_bytes(trial(events=[]))
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["screen_off"]["longest_ns"], 0)
        self.assertIsNone(report["screen_off"]["streams"]["accelerometer"]["samples"])
        self.assertIsNone(report["screen_off"]["streams"]["accelerometer"]["receipt_delay"])

    def test_changed_or_unreadable_input_has_no_partial_result(self):
        with patch.object(check, "identity", side_effect=[(1,), (2,)]):
            self.run_check("--json", expected=2)
        with patch.object(check, "recording", side_effect=KeyboardInterrupt):
            self.run_check(expected=130)
        self.path.write_bytes(b"not an archive")
        self.run_check("--json", expected=2)
