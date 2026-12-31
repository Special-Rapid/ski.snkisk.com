"""Independent iPhone sensor clocks stay separate from processed device motion."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from compare_motion import collect, compare, main
from iphone_channel import COLUMNS
from motion_zip import FIXED_DATE, check_deflate
from replay import ANDROID, IOS, compare as exact_compare, replay, summarize
from test_acceleration_export import IDENTIFIER, capture
from test_compare_motion import AXIS, WINDOW, android, iphone
from verify_backup import verify
from waveform import LimitError, analyze


GYRO, FIELD = "gyroscope", "magnetometer"
TIMES = ("1,800000000,801000000,ok,1 2 -1", "2,850000000,851000000,ok,1 2 -1")


def single(name=GYRO, *, meta=None, end=None, streams=None, rows=TIMES,
           columns=COLUMNS, extra=None, stamp=FIXED_DATE, comment=b"", swift=False, fields=None):
    data = io.BytesIO()
    if fields is None:
        fields = {"schema": 5, "unit": "uT" if name == FIELD else "rad/s", "requested_hz": 50}
    metadata = {"source": IOS, "session_id": IDENTIFIER, "clock": "sessionElapsed",
                "start_ns": "0", "stream": name, **fields, **(meta or {})}
    terminal = {"reason": "stopped", "elapsed_ns": "1000000000", "frames": 2, "samples": 2,
                "stream_status": "finished", "excluded_before_start": 0, "timing_warnings": 0,
                **(end or {})}
    capabilities = {name: "active"} if streams is None else streams
    csv = ",".join(columns) + "\n" + "".join(f"{IDENTIFIER},{name},{r}\n" for r in rows)
    with ZipFile(data, "w") as archive:
        archive.comment = comment
        for key, value in {"metadata.json": json.dumps(metadata), "end.json": json.dumps(terminal),
                           "sensor-capabilities.json": json.dumps(capabilities),
                           name + ".csv": csv, **(extra or {})}.items():
            entry = ZipInfo(key, stamp)
            if swift:
                entry.create_version = 21
                entry.external_attr = 0o100644 << 16
            archive.writestr(entry, value, compress_type=ZIP_DEFLATED)
    if swift:
        # Use the UTF-8 bit ZIPFoundation emits even for the ASCII member names.
        raw = bytearray(data.getvalue())
        with ZipFile(data) as archive:
            offset = archive.start_dir
            for info in archive.infolist():
                raw[info.header_offset + 7] = raw[offset + 9] = 8
                offset += 46 + len(info.filename)
        return io.BytesIO(raw)
    data.seek(0)
    return data


class IndependentChannel(unittest.TestCase):
    def test_replay_backup_and_waveform(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.zip"
            for name, unit in ((GYRO, "rad/s"), (FIELD, "uT")):
                source = single(name, swift=True, end={"reason": "time_limit"})
                for order in ("received", "measured"):
                    samples = list(replay(source, order=order))
                    self.assertEqual([s.unit for s in samples], [unit, unit])
                    self.assertEqual([s.values for s in samples], [AXIS, AXIS])
                    self.assertEqual([s.sequence for s in samples], [1, 2])
                    self.assertEqual([s.received_ns - s.measured_ns for s in samples], [1_000_000] * 2)
                wave, svg = analyze(source)
                self.assertEqual(list(wave["streams"]), [name])
                self.assertNotIn(IDENTIFIER, str(svg))
                path.write_bytes(source.getvalue())
                report, status = verify(path)
                self.assertEqual(status, 0)
                self.assertEqual(report["recording"]["status"], "counts_match")
                self.assertEqual(report["recording"]["motion_rows"], 2)
                self.assertNotIn(IDENTIFIER, json.dumps(report))

    def test_independent_and_processed_gyro_require_separate_choices(self):
        other = android([500, 550])
        report = compare(other, single(), GYRO, WINDOW, iphone_stream=GYRO)
        self.assertEqual(report["iphone"]["stream"], GYRO)
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["unit"], "rad/s")
        self.assertTrue(all(a["rmse"] == 0 for a in report["android_minus_iphone"].values()))
        report = compare(other, iphone([800, 850]), GYRO, WINDOW)
        self.assertEqual(report["iphone"]["stream"], "rotation-rate")
        with self.assertRaises(ValueError):
            compare(other, single(), GYRO, WINDOW)
        with self.assertRaises(ValueError):
            compare(other, iphone([800, 850]), GYRO, WINDOW, iphone_stream=GYRO)
        with self.assertRaises(ValueError):
            compare(other, single(FIELD), GYRO, WINDOW, iphone_stream=FIELD)
        with self.assertRaises(ValueError):
            list(replay(single(), ["rotation-rate"]))

    def test_compare_cli_with_explicit_gyro_and_magnetic_units(self):
        with TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.zip", Path(tmp) / "b.zip"
            for name, unit in ((GYRO, "rad/s"), (FIELD, "uT")):
                a.write_bytes(android([500, 550], name=name).getvalue())
                b.write_bytes(single(name).getvalue())
                result = io.StringIO()
                with contextlib.redirect_stdout(result):
                    self.assertEqual(main([str(a), str(b), "--stream", name, "--aligned-axes",
                                           "--android-at", "0.5", "--iphone-at", "0.8", "--before", "0.1",
                                           "--after", "0.1", "--tolerance-ms", "5"] +
                                          (["--iphone-stream", GYRO] if name == GYRO else [])), 0)
                report = json.loads(result.getvalue())
                self.assertEqual(report["unit"], unit)
                self.assertEqual(report["iphone"]["stream"], name)
                self.assertEqual(report["issues"], [])
                self.assertNotIn(IDENTIFIER, result.getvalue())

    def test_one_channel_only(self):
        for args in ({"streams": {}}, {"streams": {GYRO: "silent"}},
                     {"streams": {GYRO: "active", FIELD: "active"}}, {"name": "rotation-rate"},
                     {"name": "accelerometer", "meta": {"unit": "g"}},
                     {"name": FIELD, "meta": {"unit": "rad/s"}}, {"extra": {"events.csv": "notes"}},
                     {"stamp": (2025, 1, 1, 0, 0, 0)}, {"comment": b"notes"},
                     {"columns": COLUMNS + ("native_timestamp_ns",),
                      "rows": [r + ",1000000000" for r in TIMES]}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                list(replay(single(**args)))
        for fields in [{"schema": 3}, {"source": ANDROID}, {"clock": "systemUptime"},
                       {"requested_hz": 40}, {"requested_hz": 50.0}, {"stream": FIELD}, {"unit": "uT"},
                       {"session_id": "PRIVATE"}, {"start_ns": "2"}, {"position": "chest"}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                list(replay(single(meta=fields)))
        with self.assertRaises(ValueError):
            list(replay(capture(meta={"schema": 5})))

    def test_terminal_mismatch_and_missing_samples(self):
        for terminal in [{"samples": 10}, {"samples": 1, "frames": 1}, {"samples": 3, "frames": 3},
                         {"stream_status": "silent"}, {"reason": "error"}, {"elapsed_ns": "850000000"},
                         {"elapsed_ns": "10800000000001"}, {"excluded_before_start": 1},
                         {"timing_warnings": 1}, {"timing_warnings": 0.0}, {"start_utc": "date"}]:
            with self.subTest(terminal=terminal), self.assertRaises(ValueError):
                list(replay(single(end=terminal)))
        for rows in [(), [TIMES[1]], [TIMES[0], TIMES[0]], [*TIMES, TIMES[1]]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                list(replay(single(rows=rows)))

    def test_invalid_rows_stop_both_replay_and_transfer_check(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.zip"
            for key, replacement in [("ok", "unavailable"), ("ok", "gap"),
                                     ("1 2 -1", "1 2 3 4"), ("1 2 -1", "nan 1 2"),
                                     ("1 2 -1", "1 2 1e13"), ("801000000", "799999999"),
                                     ("800000000", "-100"), ("800000000", "0800000000")]:
                bad = single(rows=[TIMES[0].replace(key, replacement), TIMES[1]])
                with self.subTest(key=key, replacement=replacement), self.assertRaises(ValueError):
                    list(replay(bad))
                path.write_bytes(bad.getvalue())
                self.assertNotEqual(verify(path)[0]["recording"]["status"], "counts_match")

    def test_flags_after_a_pre_start_exclusion_require_a_possible_predecessor(self):
        end = {"excluded_before_start": 1, "timing_warnings": 2, "frames": 1, "samples": 1}

        def example(measured, received, flags):
            return single(end=end, rows=[f"1,{measured},{received},{flags},1 2 3"])

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.zip"
            for measured, received, flags in [
                    (1, 2, "reversed|receipt_reversed"), (1, 2, "duplicate|receipt_reversed"),
                    (250000000, 250000001, "receipt_reversed"),
                    (1, 1000000000, "receipt_reversed"), (1000000000, 1000000000, "reversed"),
                    (1, 2, "duplicate|gap"), (1, 2, "unknown")]:
                archive = example(measured, received, flags)
                with self.subTest(flags=flags), self.assertRaises(ValueError):
                    list(replay(archive))
                path.write_bytes(archive.getvalue())
                self.assertNotEqual(verify(path)[0]["recording"]["status"], "counts_match")
            for measured, received, flags in [
                    (1, 2, "reversed"), (1, 2, "duplicate"), (249999999, 250000000, "receipt_reversed"),
                    (250000000, 250000001, "receipt_reversed|gap"), (1, 0, "early_receipt|gap")]:
                self.assertEqual(len(list(replay(example(measured, received, flags)))), 1)

    def test_omitted_predecessor_flags_remain_visible_even_when_exported_times_are_regular(self):
        for flag in ("gap", "receipt_reversed|gap", "duplicate", "reversed"):
            source = single(end={"excluded_before_start": 1, "timing_warnings": 2},
                            rows=[TIMES[0].replace("ok", flag), TIMES[1]])
            samples = list(replay(source))
            self.assertEqual(samples[0].status, flag)
            self.assertFalse(samples[1].native_warning)
            report = summarize(samples)[GYRO]
            self.assertEqual(report["native_warning_rows"], 1)
            self.assertEqual(report["gaps"], int("gap" in flag))
            wave, svg = analyze(source)
            self.assertTrue(wave["review"])
            self.assertEqual(wave["streams"][GYRO]["native_warning_rows"], 1)
            self.assertIn(f"測定間隔 250 ms超 {int('gap' in flag)} 回", svg)
            self.assertIn("元の時刻警告 1 件", svg)
            result = compare(android([500, 550]), source, GYRO, WINDOW, iphone_stream=GYRO)
            self.assertEqual(result["matched"], 2)
            self.assertEqual(result["iphone"]["native_warning_rows"], 1)
            self.assertEqual(result["issues"], ["iphone_timing"])
            self.assertTrue(exact_compare(single(), source, GYRO, GYRO)["timing_warning"])

    def test_comparison_applies_size_and_row_limits_before_csv_inflation(self):
        for bound in ("MAX_CHANNEL_BYTES", "MAX_ROWS"):
            with patch("compare_motion." + bound, 1), patch("iphone_channel.check_deflate",
                                                           wraps=check_deflate) as checked:
                with self.assertRaises(LimitError):
                    collect(single(), IOS, GYRO, WINDOW, float("inf"))
                checked.assert_not_called()

    def test_deadline_is_checked_between_inflated_chunks_before_rows_are_read(self):
        # A small compressed block can require many rounds of output.
        source = single(rows=TIMES * 2000)
        calls = []

        def observe(archive, info, *, checkpoint=None):
            if info.filename.endswith(".csv"):
                def check():
                    calls.append(info.filename)
                    checkpoint()
                return check_deflate(archive, info, checkpoint=check)
            return check_deflate(archive, info, checkpoint=checkpoint)

        with patch("iphone_channel.check_deflate", side_effect=observe), \
                patch("time.monotonic", side_effect=lambda: 1 if len(calls) < 2 else 3), \
                patch("iphone_channel.read_csv", side_effect=AssertionError("read rows past deadline")):
            with self.assertRaises(LimitError):
                collect(source, IOS, GYRO, WINDOW, 2)
        self.assertEqual(calls, ["gyroscope.csv"] * 2)

    def test_preserve_warnings_and_keep_replay_stricter_than_transfer(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.zip"
            delayed = single(FIELD, end={"excluded_before_start": 1, "timing_warnings": 3},
                             rows=[TIMES[0].replace("ok", "gap"),
                                   TIMES[1].replace("851000000,ok", "849000000,early_receipt")])
            self.assertEqual(len(list(replay(delayed))), 2)
            path.write_bytes(delayed.getvalue())
            report, status = verify(path)
            self.assertEqual(status, 0)
            self.assertEqual(report["recording"]["quality_warnings"], ["excluded_before_start", "timing"])
            duplicate = single(end={"timing_warnings": 1},
                               rows=[TIMES[0], TIMES[1].replace("850000000", "800000000")
                                     .replace("ok", "duplicate")])
            path.write_bytes(duplicate.getvalue())
            report, status = verify(path)
            self.assertEqual(status, 0)
            self.assertIn("duplicate", report["recording"]["quality_warnings"])
            with self.assertRaises(ValueError):
                list(replay(duplicate))
            with self.assertRaises(ValueError):
                analyze(duplicate)
