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
from test_device_report import BASE, FULL, POWER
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


def keep_measurements(rows, files, include):
    rows[:] = [row for row in rows if include(row["session_elapsed_ns"] // 1_000_000)]
    for index, row in enumerate(rows, 1):
        row["sequence"] = index
    files["end.json"]["samples"] = len(rows)
    files["recording-quality.json"]["accelerometer"]["count"] = len(rows)


def mixed_trial(*, batch=False):
    def change(rows, files):
        files["metadata.json"]["requested_hz"] = 25
        files["end.json"].update(rate_changes=2, final_requested_hz=50)
        keep_measurements(rows, files, lambda ms: (ms < 400 and ms % 40 == 0) or
                          700 <= ms < 1100 or (ms >= 1300 and ms % 20 == 0))
        if batch:
            for row in rows:
                t = row["session_elapsed_ns"]
                if t == 700_000_000:
                    row["received_elapsed_ns"] = 950_000_000
                elif 710_000_000 <= t <= 960_000_000:
                    row["received_elapsed_ns"] = 960_000_001

    events = [(0, "screen_off"), (400, "pause"), (500, "screen_on"), (600, "screen_off"),
              (700, "resume"), (700, "rate_100hz"), (1100, "pause"), (1300, "resume"),
              (1300, "rate_50hz"), (1900, "screen_on")]
    return trial(step=10, events=events, extra=change)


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

    def test_stop_source_is_supplementary_and_unknown_values_stay_private(self):
        baseline = json.loads(self.run_check("--json"))
        self.assertEqual(baseline.pop("stop_source"), "missing")
        self.assertIn("終了操作（参考）　記録なし", self.run_check())
        for value, code, label in (
                ("app", "app", "アプリ内の「記録を終了」"),
                ("notification_action", "notification_action", "通知の「記録を終了」"),
                ("notification_delete", "notification_delete", "通知の削除を検知"),
                (PRIVATE, "unrecognized", "形式または値が不明"),
                ([PRIVATE], "unrecognized", "形式または値が不明"),
                (None, "unrecognized", "形式または値が不明")):
            with self.subTest(value=value):
                self.path.write_bytes(trial(extra=lambda _, f: f["end.json"].update(stop_source=value)))
                report = json.loads(self.run_check("--json"))
                self.assertEqual(report.pop("stop_source"), code)
                self.assertEqual(report, baseline)
                self.assertIn("終了操作（参考）　" + label, self.run_check())

    def test_stop_source_needs_a_consistent_terminal_record_and_mode(self):
        def notification(_, files):
            files["end.json"]["stop_source"] = "notification_action"

        for reason in ("time_limit", "unclean", "interrupted", "error", "notifications_disabled"):
            self.path.write_bytes(trial(reason=reason))
            baseline = json.loads(self.run_check("--json"))
            self.assertEqual(baseline.pop("stop_source"), "not_applicable")
            self.path.write_bytes(trial(reason=reason, extra=notification))
            report = json.loads(self.run_check("--json"))
            self.assertEqual(report.pop("stop_source"), "inconsistent")
            self.assertEqual(report, baseline)
        for mode in (False, None, 1, "true"):
            def screen_only(rows, files):
                notification(rows, files)
                files["metadata.json"]["screen_off_enabled"] = mode

            self.path.write_bytes(trial(extra=screen_only))
            self.assertEqual(json.loads(self.run_check("--json"))["stop_source"], "inconsistent")
        self.path.write_bytes(trial(extra=lambda _, f: f["end.json"].update(
            stop_source="app", stop_detail="low_storage")))
        self.assertIn("終了理由または記録設定と不一致", self.run_check())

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
            self.assertNotIn("receipt_delay", plain["screen_off"][0])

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
        first, second = self.intervals()
        self.assertEqual(first["streams"]["gyroscope"]["receipt_delay"], item["receipt_delay"])
        self.assertEqual(second["streams"]["gyroscope"]["receipt_delay"], {
            "maximum_ns": 450_000_000, "reference_ns": 250_000_000, "above_reference": 2, "early": 0,
        })

    def test_delivery_distinguishes_early_empty_and_zero(self):
        events = [(100, "screen_off"), (200, "screen_on")]
        for received, maximum, early in [(99, None, 1), (100, 0, 0)]:
            self.path.write_bytes(trial(duration=300, step=100, events=events, receive=[0, received, 200, 300]))
            item = json.loads(self.run_check("--json"))["screen_off"]["streams"]["accelerometer"]
            self.assertEqual(item["receipt_delay"]["maximum_ns"], maximum)
            self.assertEqual(item["receipt_delay"]["early"], early)
            self.assertEqual(item["receipt_delay"]["above_reference"], 0)
            sample = self.intervals()[0]["streams"]["accelerometer"]
            self.assertEqual(sample["receipt_delay"], item["receipt_delay"])
            self.assertIsNone(sample["measured_hz"])
            self.assertIn("最大 不明" if early else "最大 0 ms", self.run_check())
        self.path.write_bytes(trial(duration=300, step=100, events=[(110, "screen_off"), (120, "screen_on")]))
        item = json.loads(self.run_check("--json"))["screen_off"]["streams"]["accelerometer"]
        self.assertEqual(item["samples"], 0)
        self.assertIsNone(item["receipt_delay"]["maximum_ns"])
        self.assertIsNone(self.intervals()[0]["streams"]["accelerometer"]["receipt_delay"])

    def test_delay_distribution_uses_nearest_ranks_without_changing_checks_or_rescanning(self):
        def edit(rows, files):
            # Exactly 100 in the window. The final measurement is on its end boundary.
            delays = [0] * 50 + [1] * 45 + [1_000_001] * 4 + [250_000_001]
            for row, delay in zip(rows, delays):
                row["received_elapsed_ns"] += delay

        self.path.write_bytes(trial(extra=edit))
        baseline = json.loads(self.run_check("--json", "--intervals"))
        self.assertNotIn("delay_distribution", json.dumps(baseline))
        self.assertNotIn("50%が", self.run_check())
        with patch.object(quality, "read_csv", wraps=quality.read_csv) as reader:
            report = json.loads(self.run_check("--delay-distribution", "--json", "--intervals"))
        for name in quality.PRIMARY:
            self.assertEqual(sum(call.args[1] == name + ".csv" for call in reader.call_args_list), 1)
            item = report["screen_off"]["streams"][name]
            self.assertEqual(item["receipt_delay"]["above_reference"], 1)
            self.assertEqual(item.pop("delay_distribution"), {
                "samples": 100, "excluded_early": 0, "limit_ms": 250,
                "upper_ms": {"p50": 0, "p95": 1, "p99": 2},
            })
        self.assertEqual(report, baseline)
        self.assertIn("50%が0 ms以内　95%が1 ms以内　99%が2 ms以内", self.run_check("--delay-distribution"))

    def test_delay_distribution_rounds_up_and_counts_overflow(self):
        for delay, bound in [(0, 0), (1, 1), (1_000_000, 1), (1_000_001, 2),
                             (250_000_000, 250), (250_000_001, None)]:
            with self.subTest(delay=delay):
                def edit(rows, files):
                    rows[0]["received_elapsed_ns"] = delay

                self.path.write_bytes(trial(duration=700, step=350, events=[(0, "screen_off"), (300, "screen_on")],
                                            extra=edit))
                report = json.loads(self.run_check("--delay-distribution", "--json"))
                item = report["screen_off"]["streams"]["accelerometer"]["delay_distribution"]
                self.assertEqual(item["samples"], 1)
                self.assertEqual(item["upper_ms"], dict.fromkeys(("p50", "p95", "p99"), bound))
        self.assertIn("50%点は250 ms超　95%点は250 ms超　99%点は250 ms超", self.run_check("--delay-distribution"))

    def test_delay_distribution_uses_measurements_in_first_longest_window_and_excludes_early(self):
        events = [(100, "screen_off"), (400, "pause"), (600, "resume"), (900, "screen_on")]
        # The first window has one early sample, one at 250 ms and one above.
        # The 300 ms sample arrives during the pause. The report keeps its timing warning.
        arrivals = [0, 99, 450, 551, 600, 600, 600, 700, 800, 900, 1000]
        self.path.write_bytes(trial(duration=1000, step=100, events=events, receive=arrivals))
        report = json.loads(self.run_check("--delay-distribution", "--json"))
        self.assertIn("screen_off", report["needs_review"])
        item = report["screen_off"]["streams"]["gyroscope"]
        self.assertIn("sample_during_pause", item["whole_session_issues"])
        self.assertEqual(item["delay_distribution"], {
            "samples": 2, "excluded_early": 1, "limit_ms": 250,
            "upper_ms": {"p50": 250, "p95": None, "p99": None},
        })
        self.assertIn("対象 2件　受信先行 1件を除外", self.run_check("--delay-distribution"))

    def test_delay_distribution_does_not_infer_missing_delays(self):
        for start, early in [(100, 1), (110, 0)]:
            self.path.write_bytes(trial(duration=300, step=100, receive=[0, 99, 200, 300],
                                        events=[(start, "screen_off"), (200, "screen_on")]))
            report = json.loads(self.run_check("--delay-distribution", "--json"))
            self.assertEqual(report["screen_off"]["streams"]["gyroscope"]["delay_distribution"],
                             {"samples": 0, "excluded_early": early, "limit_ms": 250, "upper_ms": {}})
            self.assertIn("対象がないため分布は不明です", self.run_check("--delay-distribution"))
        self.path.write_bytes(trial(events=[(0, "screen_on")]))
        self.assertNotIn("delay_distribution", self.run_check("--delay-distribution", "--json"))
        self.path.write_bytes(trial(csv_override=PRIVATE))
        self.run_check("--delay-distribution", "--json", expected=2)

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_delay_distribution_preserves_pass_and_ignores_secondary_sensors(self):
        with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
            self.run_check("--copy", self.other, "--delay-distribution", expected=0)
        data = android(times=[0, 100, 200], stream="gravity")
        report = quality.inspect(data, include_screen_span=True, delay_distribution=True)
        self.assertNotIn("screen_delay_distribution", report["streams"]["gravity"])

    def test_early_receipts_nearest_ranks_do_not_change_existing_distributions(self):
        def edit(rows, files):
            # Exactly 100 early receipts in the selected interval. Two exceed the last bound.
            leads = [1] * 49 + [100_000] + [100_001] * 44 + [250_000_000] * 4 + [250_000_001] * 2
            for row, lead in zip(rows[15:], leads):
                row["received_elapsed_ns"] = row["session_elapsed_ns"] - lead

        self.path.write_bytes(trial(duration=2300, events=[(300, "screen_off")], extra=edit))
        options = ("--json", "--delay-distribution", "--intervals")
        baseline = json.loads(self.run_check(*options))
        self.assertNotIn("受信時刻が早い行の時間差", self.run_check("--delay-distribution"))
        with patch.object(quality, "read_csv", wraps=quality.read_csv) as reader:
            report = json.loads(self.run_check("--early-receipts", *options))
        for name in quality.PRIMARY:
            self.assertEqual(sum(call.args[1] == name + ".csv" for call in reader.call_args_list), 1)
            item = report["screen_off"]["streams"][name]
            self.assertEqual(item["samples"], 100)
            self.assertEqual(item["delay_distribution"]["samples"], 0)
            self.assertEqual(item["delay_distribution"]["excluded_early"], 100)
            self.assertEqual(item.pop("early_receipts"), {
                "samples": 100, "maximum_ns": 250_000_001, "above_limit": 2,
                "step_us": 100, "limit_us": 250_000,
                "upper_us": {"p50": 100, "p95": 250_000, "p99": None},
            })
        self.assertEqual(report, baseline)
        output = self.run_check("--early-receipts")
        self.assertIn("測定 100件　受信時刻が測定時刻より早い行 100件", output)
        self.assertIn("最大 250.000001 ms　250 ms超 2件", output)
        self.assertIn("50%点は0.1 ms以内　95%点は250 ms以内　99%点は250 ms超", output)
        self.assertIn("0.1 ms単位で切り上げ", output)

    def test_early_receipts_follow_measurement_time_in_first_longest_active_interval(self):
        events = [(100, "screen_off"), (400, "pause"), (600, "resume"), (900, "screen_on")]
        # Only the sample at 100 ms leads within [100, 400). A receipt during that
        # interval for the 400 ms measurement must not count. Neither does the tie.
        arrivals = [0, 99, 200, 310, 398, 500, 597, 696, 795, 894, 1000]
        self.path.write_bytes(trial(duration=1000, step=100, events=events, receive=arrivals))
        report = json.loads(self.run_check("--early-receipts", "--json"))
        for name in quality.PRIMARY:
            item = report["screen_off"]["streams"][name]
            self.assertNotIn("delay_distribution", item)
            self.assertEqual(item["samples"], 3)
            self.assertEqual(item["whole_session_early_receipts"], 6)
            self.assertEqual(item["early_receipts"]["samples"], 1)
            self.assertEqual(item["early_receipts"]["maximum_ns"], 1_000_000)
            self.assertEqual(item["early_receipts"]["upper_us"], {"p50": 1000, "p95": 1000, "p99": 1000})
            self.assertIn("negative_receipt_delay", item["whole_session_issues"])

    def test_early_receipts_round_up_only_strictly_positive_leads(self):
        for lead, upper in [(1, 100), (99_999, 100), (100_000, 100), (100_001, 200),
                            (250_000_000, 250_000), (250_000_001, None)]:
            with self.subTest(lead=lead):
                def edit(rows, files):
                    rows[3]["received_elapsed_ns"] = 300_000_000 - lead

                self.path.write_bytes(trial(duration=500, step=100, events=[(300, "screen_off")], extra=edit))
                report = json.loads(self.run_check("--early-receipts", "--json"))
                item = report["screen_off"]["streams"]["accelerometer"]["early_receipts"]
                self.assertEqual(item["samples"], 1)
                self.assertEqual(item["maximum_ns"], lead)
                self.assertEqual(item["above_limit"], int(upper is None))
                self.assertEqual(item["upper_us"], dict.fromkeys(("p50", "p95", "p99"), upper))

    def test_early_receipts_do_not_infer_samples_or_change_the_checklist(self):
        for start, expected in [(100, 1), (101, 0)]:
            self.path.write_bytes(trial(duration=300, step=100, events=[(start, "screen_off"), (200, "screen_on")]))
            report = json.loads(self.run_check("--early-receipts", "--json"))
            item = report["screen_off"]["streams"]["gyroscope"]
            self.assertEqual(item["samples"], expected)
            self.assertEqual(item["early_receipts"], {
                "samples": 0, "maximum_ns": None, "above_limit": 0,
                "step_us": 100, "limit_us": 250_000, "upper_us": {},
            })
            self.assertIn("時間差の分布はありません", self.run_check("--early-receipts"))
        self.path.write_bytes(trial(events=[(0, "screen_on")]))
        self.assertNotIn('"early_receipts"', self.run_check("--early-receipts", "--json"))
        self.path.write_bytes(trial(csv_override=PRIVATE))
        self.run_check("--early-receipts", "--json", expected=2)
        data = android(times=[0, 100, 200], stream="gravity")
        report = quality.inspect(data, include_screen_span=True, early_receipts=True)
        self.assertNotIn("screen_early_receipts", report["streams"]["gravity"])

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_early_receipts_allow_the_same_clean_trial_to_pass(self):
        with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
            self.run_check("--copy", self.other, "--early-receipts", expected=0)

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
            keep_measurements(rows, files, lambda ms: not 500 <= ms < 1000)

        self.path.write_bytes(trial(events=[(0, "screen_off"), (500, "pause"), (1000, "resume"),
                                           (1000, "rate_25hz")], extra=trim))
        screen = json.loads(self.run_check("--json"))["screen_off"]
        self.assertEqual(screen["longest_ns"], quality.SECOND)
        self.assertEqual(screen["unknown_rate"], list(check.PRIMARY))
        self.assertIsNone(screen["streams"]["gyroscope"]["fraction_of_request"])
        self.assertEqual(screen["streams"]["gyroscope"]["receipt_delay"]["maximum_ns"], 0)

    def intervals(self):
        regular = json.loads(self.run_check("--json"))
        detailed = json.loads(self.run_check("--intervals", "--json"))
        intervals = detailed["screen_off"].pop("intervals")
        self.assertEqual(detailed, regular)
        return intervals

    def test_off_intervals_follow_resumes_without_changing_the_checklist(self):
        self.path.write_bytes(mixed_trial())
        intervals = self.intervals()
        self.assertEqual([part["segment"] for part in intervals], [0, 1, 2])
        self.assertEqual([part["duration_ns"] for part in intervals], [400_000_000, 400_000_000, 600_000_000])
        for part, hz, count in zip(intervals, (25, 100, 50), (10, 40, 30)):
            self.assertEqual(part["requested_hz"], hz)
            for name in check.PRIMARY:
                self.assertEqual(part["streams"][name], {
                    "state": "observed", "samples": count, "measured_hz": hz, "max_gap_ns": quality.SECOND // hz,
                    "receipt_delay": {"maximum_ns": 0, "reference_ns": 250_000_000, "above_reference": 0, "early": 0},
                })
            self.assertNotIn("device_observation", part)
        default = self.run_check()
        self.assertNotIn("消灯区間ごとの測定", default)
        self.assertIn("頻度比は不明", default)
        text = self.run_check("--intervals")
        self.assertIn("再開1回目　指定 100 Hz", text)
        self.assertIn("加速度　40件　実測 100 Hz　最大間隔 10.00 ms", text)
        self.assertIn("角速度　30件　実測 50 Hz", text)

    def test_delay_only_in_shorter_interval_after_resume_does_not_change_longest(self):
        self.path.write_bytes(mixed_trial(batch=True))
        intervals = self.intervals()
        screen = json.loads(self.run_check("--json"))["screen_off"]
        for name in check.PRIMARY:
            delays = [part["streams"][name]["receipt_delay"] for part in intervals]
            self.assertEqual(delays[0], delays[2])
            self.assertEqual(delays[2], screen["streams"][name]["receipt_delay"])
            self.assertEqual(delays[2]["maximum_ns"], 0)
            self.assertEqual(delays[1], {
                "maximum_ns": 250_000_001, "reference_ns": 250_000_000, "above_reference": 1, "early": 0,
            })
            self.assertEqual(intervals[1]["streams"][name]["max_gap_ns"], 10_000_000)
        late = "最大 250.000001 ms　250 ms超 1件"
        self.assertNotIn(late, self.run_check())
        self.assertEqual(self.run_check("--intervals").count(late), 2)

    def test_individual_intervals_count_exact_boundaries_and_shorter_gaps(self):
        def change(rows, files):
            keep_measurements(rows, files, lambda ms: not 1100 <= ms < 1400)

        events = [(0, "screen_off"), (500, "screen_on"), (500, "screen_off"), (1000, "screen_on"),
                  (1000, "screen_off"), (1450, "screen_on"), (1600, "screen_off"), (1610, "screen_on")]
        self.path.write_bytes(trial(events=events, extra=change))
        intervals = self.intervals()
        self.assertEqual([part["segment"] for part in intervals], [0] * 4)
        samples = [part["streams"]["gyroscope"] for part in intervals]
        self.assertEqual([item["samples"] for item in samples], [25, 25, 8, 1])
        self.assertEqual(samples[2]["max_gap_ns"], 320_000_000)
        self.assertIsNone(samples[3]["measured_hz"])
        self.assertEqual(samples[3]["max_gap_ns"], 10_000_000)
        self.assertIn("実測 不明", self.run_check("--intervals"))

    def test_missing_or_untrustworthy_measurements_do_not_get_rates(self):
        def stop(rows, files):
            keep_measurements(rows, files, lambda ms: ms < 500)

        events = [(0, "screen_off"), (500, "pause"), (1000, "resume"), (1000, "resume_failed_gyroscope")]
        self.path.write_bytes(trial(events=events, extra=stop))
        after = self.intervals()[1]["streams"]
        self.assertEqual(after["accelerometer"]["state"], "empty")
        self.assertEqual(after["gyroscope"]["state"], "registration_failed")
        self.assertIn("再登録失敗", self.run_check("--intervals"))
        for item in after.values():
            self.assertIsNone(item["measured_hz"])
            self.assertIsNone(item["max_gap_ns"])
            self.assertIsNone(item["receipt_delay"])

        for order in (0, 1):
            def reorder(rows, files):
                rows[2] = dict(rows[order], sequence=3)

            self.path.write_bytes(trial(extra=reorder))
            item = self.intervals()[0]["streams"]["accelerometer"]
            self.assertEqual(item["state"], "inconsistent")
            self.assertIsNone(item["measured_hz"])
            self.assertIsNone(item["max_gap_ns"])
            self.assertIsNone(item["receipt_delay"])

    def test_unknown_segment_and_old_or_unavailable_frequency(self):
        self.path.write_bytes(trial(events=[(0, "screen_off"), (200, "rate_25hz")]))
        item = self.intervals()[0]
        self.assertIsNone(item["requested_hz"])
        self.assertIsNone(item["segment"])
        self.assertIsNone(item["streams"]["accelerometer"]["measured_hz"])
        self.assertIsNone(item["streams"]["accelerometer"]["receipt_delay"])
        self.assertIn("記録設定が不明", self.run_check("--intervals"))
        self.path.write_bytes(trial(extra=lambda rows, files: files["metadata.json"].pop("requested_hz")))
        item = self.intervals()[0]
        self.assertIsNone(item["requested_hz"])
        self.assertEqual(item["streams"]["accelerometer"]["measured_hz"], 50)
        self.path.write_bytes(trial(events=[]))
        self.assertEqual(self.intervals(), [])
        self.assertIn("確認できる消灯区間がありません", self.run_check("--intervals"))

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

    def write_power(self, snapshots, events, *, awake=()):
        def update(rows, files):
            files["device-status.csv"] = POWER + "\n" + "".join(
                f"{t * 1_000_000},{'true' if t in awake else 'false'},70,false,700,none,{value}\n"
                for t, value in snapshots)
            if (400, "pause") in events:
                keep_measurements(rows, files, lambda ms: not 400 <= ms < 600)

        self.path.write_bytes(trial(thermal=None, events=events, extra=update))

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_connected_alone_does_not_change_coverage_or_battery_checks(self):
        for value in ("true", "false", ""):
            self.write_power([(0, value), (2000, value)], [(0, "screen_off")])
            with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
                report = json.loads(self.run_check("--copy", self.other, "--intervals", "--json",
                                                   expected=0 if value else 1))
            self.assertEqual(report["needs_review"], [] if value else ["device"])
            self.assertEqual(report["device"]["battery_change_points"], 0)
            self.assertEqual(report["screen_off"]["low_rate"], [])

    def test_interactive_conflict_wins_only_in_the_first_longest_interval(self):
        for awake, state in [([200], "conflict"), ([1000], "observed")]:
            self.write_power([(0, "false"), (200, "true"), (300, "false"), (1000, "false"), (2000, "true")],
                             [(0, "screen_off"), (1000, "screen_on"), (1000, "screen_off")], awake=awake)
            report = json.loads(self.run_check("--intervals", "--json"))
            self.assertEqual(report["screen_off"]["device_observation"], state)
            self.assertEqual(report["screen_off"]["intervals"][0]["power_connected"]["connected"], 1)

    def test_power_counts_follow_active_intervals_without_carrying_forward(self):
        self.write_power([(0, "false"), (399, "true"), (400, "true"), (590, "true"),
                          (600, ""), (999, "false"), (1000, "false"), (2000, "true")],
                         [(0, "screen_off"), (400, "pause"), (600, "resume"), (1000, "screen_on"),
                          (1200, "screen_off"), (1600, "screen_on")])
        report = json.loads(self.run_check("--json"))
        self.assertEqual(report["device"]["power_connected"],
                         {"connected": 4, "disconnected": 3, "unknown": 1})
        self.assertEqual(report["screen_off"]["device_observation"], "observed")
        self.assertEqual([item["power_connected"] for item in self.intervals()], [
            {"connected": 1, "disconnected": 1, "unknown": 0},
            {"connected": 0, "disconnected": 1, "unknown": 1},
            {"connected": 0, "disconnected": 0, "unknown": 0}])
        text = self.run_check("--intervals")
        self.assertIn("記録全体の外部電源　接続あり4件　なし3件　不明1件", text)
        self.assertIn("外部電源　接続あり0件　なし1件　不明1件", text)
        self.assertIn("外部電源　観測なし", text)
        self.assertNotIn("399000000", self.run_check("--intervals", "--json"))

    def test_duplicate_power_snapshots_count_at_the_new_start_only(self):
        self.write_power([(0, "true"), (900, "false"), (900, "true"), (2000, "false")],
                         [(0, "screen_off"), (900, "screen_on"), (900, "screen_off")])
        report = json.loads(self.run_check("--intervals", "--json"))
        self.assertIn("duplicate_time", report["device"]["issues"])
        self.assertEqual([item["power_connected"] for item in report["screen_off"]["intervals"]], [
            {"connected": 1, "disconnected": 0, "unknown": 0},
            {"connected": 1, "disconnected": 1, "unknown": 0}])
        self.assertEqual([item["power_save"]["off"] for item in report["screen_off"]["intervals"]], [1, 2])

    def write_saver(self, columns, snapshots, events):
        suffix = {BASE: "", FULL: ",700,none", POWER: ",700,none,false"}[columns]

        def update(rows, files):
            files["device-status.csv"] = columns + "\n" + "".join(
                f"{ms * 1_000_000},false,70,{state}{suffix}\n" for ms, state in snapshots)
            if (400, "pause") in events:
                keep_measurements(rows, files, lambda ms: not 400 <= ms < 600)

        self.path.write_bytes(trial(thermal=None, events=events, extra=update))

    def test_saver_in_all_layouts_excludes_pauses_wake_and_stop(self):
        for columns in (BASE, FULL, POWER):
            with self.subTest(columns=columns):
                self.write_saver(columns,
                                 [(0, "true"), (399, "false"), (400, "true"), (599, "false"),
                                  (600, "true"), (1000, "false"), (1500, "false"), (2000, "true")],
                                 [(0, "screen_off"), (400, "pause"), (600, "resume"),
                                  (1000, "screen_on"), (1500, "screen_off")])
                parts = self.intervals()
                self.assertEqual([item["power_save"] for item in parts], [
                    {"on": 1, "off": 1, "unknown": 0}, {"on": 1, "off": 0, "unknown": 0},
                    {"on": 0, "off": 1, "unknown": 0}])
                self.assertEqual("power_connected" in parts[0], columns == POWER)
                self.assertNotIn("省電力", self.run_check())
                self.assertIn("省電力モード　オン1件　オフ1件　不明0件", self.run_check("--intervals"))

    def test_saver_no_observations_differs_from_missing_values(self):
        self.write_saver(BASE, [(0, "true"), (700, ""), (2000, "false")],
                         [(20, "screen_off"), (300, "screen_on"), (500, "screen_off")])
        self.assertEqual([item["power_save"] for item in self.intervals()], [
            {"on": 0, "off": 0, "unknown": 0}, {"on": 0, "off": 0, "unknown": 1}])
        text = self.run_check("--intervals")
        self.assertIn("省電力モード　観測なし", text)
        self.assertIn("省電力モード　オン0件　オフ0件　不明1件", text)
        self.assertIn("missing_fields", json.loads(self.run_check("--json"))["device"]["issues"])

    def test_saver_unusable_table_never_returns_partial_counts(self):
        for snapshots in ([], [(0, "true"), (2000, "private")], [(700, "false"), (200, "true")]):
            self.write_saver(POWER, snapshots, [(0, "screen_off")])
            self.assertNotIn("power_save", self.intervals()[0])
            self.assertNotIn("省電力モード", self.run_check("--intervals"))
        self.path.write_bytes(trial(thermal=None))
        self.assertNotIn("power_save", self.intervals()[0])

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    def test_mixed_saver_observations_are_informational(self):
        self.write_saver(FULL, [(0, "true"), (800, "false"), (2000, "false")], [(0, "screen_off")])
        with patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"}):
            report = json.loads(self.run_check("--copy", self.other, "--intervals", "--json", expected=0))
        self.assertEqual(report["needs_review"], [])
        self.assertEqual(report["screen_off"]["intervals"][0]["power_save"], {"on": 1, "off": 1, "unknown": 0})

    def test_power_is_optional_but_malformed_values_discard_device_counts(self):
        self.assertNotIn("power_connected", self.run_check("--intervals", "--json"))
        self.write_power([(0, "true"), (2000, "private")], [(0, "screen_off")])
        report = json.loads(self.run_check("--intervals", "--json"))
        self.assertEqual(report["device"], {"status": "unverified"})
        self.assertEqual(report["screen_off"]["device_observation"], "unknown")
        self.assertNotIn("power_connected", report["screen_off"]["intervals"][0])
        self.assertIn("device", report["needs_review"])
        self.assertEqual(report["recording"], "counts_match")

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
