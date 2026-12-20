"""Motion-only Android archives use independent sensor clocks and counts."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from android_motion import COLUMNS
from compare_motion import compare
from motion_zip import FIXED_DATE, check_deflate, check_member_headers, checked_sizes
from replay import ANDROID, replay
from test_compare_motion import WINDOW, iphone
from verify_backup import verify
from waveform import analyze


KEY = "22178126-29ff-46b3-95f4-a3edc1379a3c"
GYRO = "gyroscope"
ROTATION = "game-rotation-vector"
MS = 1_000_000
EVENTS = ("session_elapsed_ns,event\n700000000,pause\n900000000,resume\n"
          "900000000,rate_25hz\n")


def motion_zip(*, meta=None, end=None, samples=None, events=EVENTS, change=None,
               stamp=FIXED_DATE, extra=b"", comment=b"", local_stamp=None, local_extra=b"", streamed=False):
    streams = samples if samples is not None else {
        GYRO: [(400, 404, "1 2 -1"), (500, 502, "1 2 -1"), (600, 602, "1 2 -1"),
               (900, 904, "1 2 -1")],
        ROTATION: [(401, 402, "0 0 0"), (480, 480, "0 0 0 1"), (910, 912, "0 0 0 1 -1")],
    }
    counts = {k: len(rows) for k, rows in streams.items()}
    files = {
        "metadata.json": json.dumps({"schema": 4, "session_id": KEY, "source": ANDROID, "start_ns": "0",
                                     "clock": "sessionElapsed", "requested_hz": 50, **(meta or {})}),
        "end.json": json.dumps({"reason": "stopped", "elapsed_ns": "1000000000",
                                "samples": sum(counts.values()), "stream_counts": counts,
                                "pause_count": 1, "paused_ns": "200000000", "rate_changes": 1,
                                "final_requested_hz": 25, **(end or {})}),
        "events.csv": events,
        "sensor-capabilities.json": json.dumps({k: "active" for k in streams}),
    }
    for name, rows in streams.items():
        files[name + ".csv"] = ",".join(COLUMNS) + "\n" + "".join(
            f"{KEY},{name},{n},{t*MS},{r*MS},3,ok,{values}\n" for n, (t, r, values) in enumerate(rows, 1))
    if change:
        change(files)
    class Streaming(io.BytesIO):
        def seek(self, *args):
            raise io.UnsupportedOperation()

    buf = Streaming() if streamed else io.BytesIO()
    with ZipFile(buf, "w") as output:
        output.comment = comment
        for name, content in files.items():
            item = ZipInfo(name, local_stamp or stamp)
            if streamed:
                item.compress_type = ZIP_DEFLATED
            item.extra = local_extra or extra
            output.writestr(item, content)
            # The central directory is serialized later, when closing the archive.
            item.date_time = stamp
            item.extra = extra
    return io.BytesIO(buf.getvalue())


class AndroidProjection(unittest.TestCase):
    def assert_invalid(self, **kwargs):
        with self.assertRaises((ValueError, KeyError, TypeError)):
            list(replay(motion_zip(**kwargs)))

    def test_independent_rates_pauses_and_receipt_order(self):
        rows = list(replay(motion_zip()))
        received = list(replay(motion_zip(), order="received"))
        self.assertEqual((rows[0].stream, received[0].stream), (GYRO, ROTATION))
        self.assertEqual([r.sequence for r in rows if r.stream == GYRO], [1, 2, 3, 4])
        self.assertEqual([r.segment for r in rows], [0] * 5 + [1] * 2)
        self.assertTrue(all(not r.missing and not r.gap for r in rows))
        self.assertEqual(rows[1].values, (0, 0, 0, 1))
        self.assertEqual(rows[0].unit, "rad/s")
        report = compare(motion_zip(), iphone([700, 802, 900]), GYRO, WINDOW)
        self.assertEqual(report["matched"], 3)
        self.assertEqual(report["android_minus_iphone"]["x"]["rmse"], 0)

    def test_motion_only_waves_and_backup(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.zip"
            copy = Path(tmp) / "copy.zip"
            path.write_bytes(motion_zip().getvalue())
            copy.write_bytes(path.read_bytes())
            report, code = verify(path, copy)
            self.assertEqual(code, 0)
            self.assertEqual(report["recording"]["streams"], {GYRO: 4, ROTATION: 3})
            self.assertEqual(report["recording"]["motion_rows"], 7)
            self.assertEqual(report["recording"]["rate_changes"], 1)
            self.assertTrue(report["recording"]["motion_only"])
            self.assertNotIn(KEY, json.dumps(report))
            self.assertEqual(report["copy"]["status"], "identical")
            with path.open("rb") as source:
                wave, svg = analyze(source)
            self.assertEqual(set(wave["streams"]), {GYRO, ROTATION})
            self.assertEqual(wave["visible_pauses_ns"], [[700 * MS, 900 * MS]])
            self.assertNotIn(KEY, svg)

    def test_all_channels_and_early_receipts(self):
        streams = {name: [(430, 428, "0.0 -1.0E-5 9.81")] for name in
                   ("accelerometer", "linear-acceleration", "gravity", GYRO)}
        self.assertEqual(len(list(replay(motion_zip(samples=streams)))), 4)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "early.zip"
            path.write_bytes(motion_zip(samples=streams).getvalue())
            report, code = verify(path)
            self.assertEqual(code, 0)
            self.assertIn("negative_receipt_delay", report["recording"]["quality_warnings"])

    def test_keep_final_pause_and_independent_resume_failures(self):
        active = {GYRO: [(401, 402, "1 2 3")], ROTATION: [(940, 942, "0 0 0")]}
        event = "900000000,resume_failed_gyroscope\n"
        self.assertEqual(len(list(replay(motion_zip(samples=active, events=EVENTS + event)))), 2)
        self.assert_invalid(events=EVENTS + event)
        self.assert_invalid(events=EVENTS + "900000000,resume_failed_gravity\n")
        pause = motion_zip(events=EVENTS + "950000000,pause\n",
                           end={"reason": "time_limit", "pause_count": 2, "paused_ns": "250000000"})
        self.assertEqual(len(list(replay(pause))), 7)

    def test_every_exported_stream_can_fail_while_a_private_sensor_keeps_recording(self):
        data = {GYRO: [(410, 415, "1 0 0")]}
        events = EVENTS + "900000000,resume_failed_gyroscope\n"
        archive = motion_zip(samples=data, events=events)
        self.assertEqual([row.segment for row in replay(archive)], [0])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "subset.zip"
            path.write_bytes(archive.getvalue())
            report, code = verify(path)
            self.assertEqual(code, 0)
            self.assertIn("resume_failure", report["recording"]["quality_warnings"])
        data[GYRO].append((920, 921, "0 0 0"))
        self.assert_invalid(samples=data, events=events)

    def test_reject_clock_counts_and_scope_mismatches(self):
        for meta in [{"schema": 1}, {"schema": 3}, {"schema": True}, {"session_id": "old"},
                     {"start_ns": "1"}, {"requested_hz": 50.0}, {"source": "iOS Core Motion"},
                     {"clock": "elapsedRealtimeNanos"}, {"placement": {}}, {"start_utc": "date"}]:
            with self.subTest(meta=meta):
                self.assert_invalid(meta=meta)
        for end in [{"reason": "interrupted"}, {"rate_changes": 0}, {"samples": 6}, {"samples": 7.0},
                    {"final_requested_hz": 50}, {"pause_count": 0}, {"paused_ns": "0"},
                    {"elapsed_ns": "0"}, {"stream_counts": {GYRO: 7}},
                    {"stream_counts": {GYRO: 3, ROTATION: 4}}, {"end_utc": "date"}]:
            with self.subTest(end=end):
                self.assert_invalid(end=end)
        for name in ["pressure", "magnetometer", "rotation-vector", "gyroscope-uncalibrated"]:
            self.assert_invalid(samples={name: [(100, 101, "0 0 0")]})

    def test_reject_extra_members_and_fields(self):
        self.assert_invalid(change=lambda files: files.update({"annotations.json": "[]"}))
        self.assert_invalid(change=lambda files: files.update({"travel.csv": ""}))
        self.assert_invalid(stamp=(2026, 1, 1, 12, 0, 0))
        self.assert_invalid(comment=b"notes")
        self.assert_invalid(extra=b"UT\x01\x00\x00")
        self.assert_invalid(events=EVENTS.replace("event\n", "event,utc\n"))
        self.assert_invalid(events=EVENTS + "990000000,screen_off\n")
        self.assert_invalid(events=EVENTS.replace("rate_25hz", "rate_60hz"))
        self.assert_invalid(events=EVENTS.replace("900000000,rate", "910000000,rate"))
        self.assert_invalid(change=lambda f: f.update({"metadata.json": '{"session_id":"old",' +
                                                      f["metadata.json"][1:]}))

    def test_local_and_central_metadata_must_both_match(self):
        for options in [{"local_stamp": (2026, 1, 1, 12, 0, 0)}, {"local_stamp": (2000, 1, 1, 11, 0, 0)},
                        {"local_extra": b"UT\x01\x00\x00"}]:
            with self.subTest(options=options), TemporaryDirectory() as tmp:
                archive = motion_zip(**options)
                with ZipFile(archive) as opened:
                    self.assertIsNone(opened.testzip())
                    self.assertTrue(all(m.date_time == FIXED_DATE and not m.extra for m in opened.infolist()))
                self.assert_invalid(**options)
                path = Path(tmp) / "metadata.zip"
                path.write_bytes(archive.getvalue())
                result, code = verify(path)
                self.assertEqual(code, 2)
                self.assertEqual(result["recording"]["status"], "invalid_or_unsupported")

    def test_streaming_and_seekable_header_values(self):
        # Non-seekable output puts the CRC and both sizes after the compressed bytes.
        for streamed in (False, True):
            data = motion_zip(streamed=streamed).getvalue()
            self.assertEqual(len(list(replay(io.BytesIO(data)))), 7)
            with ZipFile(io.BytesIO(data)) as archive:
                member = archive.infolist()[0]
                self.assertEqual(bool(member.flag_bits & 8), streamed)
                after = archive.infolist()[1].header_offset
            with TemporaryDirectory() as folder:
                path = Path(folder) / "test.zip"
                path.write_bytes(data)
                self.assertEqual(verify(path)[1], 0)
                # Mismatched version, CRC, compressed size or original size in either location.
                offsets = [4, 14, 18, 22]
                if streamed:
                    offsets.extend([after - 16, after - 12, after - 8, after - 4])
                for index in offsets:
                    with self.subTest(streamed=streamed, index=index):
                        invalid = bytearray(data)
                        invalid[index] ^= 1
                        with self.assertRaises(ValueError):
                            list(replay(io.BytesIO(invalid)))
                        path.write_bytes(invalid)
                        self.assertEqual(verify(path)[1], 2)

    def test_uncompressed_sizes_must_match_and_deflate_must_end_at_boundary(self):
        for streamed in (False, True):
            with self.subTest(streamed=streamed), ZipFile(motion_zip(streamed=streamed)) as archive:
                info = archive.getinfo("gyroscope.csv")
                check_member_headers(archive)
                check_deflate(archive, info)
                validate = (lambda: check_deflate(archive, info)) if streamed else (lambda: checked_sizes(info))
                original = info.compress_size
                for delta in (-1, 1):
                    info.compress_size = original + delta
                    with self.assertRaises(ValueError):
                        validate()
                info.compress_size = original
                info.file_size += 1
                with self.assertRaises(ValueError):
                    validate()

    def test_large_deflate_output_stays_streamable(self):
        times = list(range(1, 700)) + list(range(900, 1001))
        samples = {GYRO: [(i, i, "1.0 2.0 3.0") for i in times]}
        with ZipFile(motion_zip(streamed=True, samples=samples)) as archive:
            info = archive.getinfo("gyroscope.csv")
            self.assertGreater(info.file_size, 65536)
            check_deflate(archive, info)

    def test_reject_bad_rows_endpoints_and_pauses(self):
        def replace(old, new):
            def changed(files):
                name = GYRO + ".csv"
                self.assertIn(old, files[name])
                files[name] = files[name].replace(old, new, 1)
            return changed
        for old, new in [("accuracy", "utc"), (KEY, "old"), ("gyroscope,", "gravity,"),
                         (",2,500", ",3,500"), ("400000000", "0400000000"), ("400000000", "500000000"),
                         ("400000000", "-1"), ("404000000", "700000000"), ("900000000", "850000000"),
                         ("904000000", "1000000001"), ("3,ok,", "6,ok,"), ("ok,", "anything,"),
                         ("1 2 -1", "1 2"), ("1 2 -1", "NaN 0 1"), ("1 2 -1", "1 2 0 4")]:
            with self.subTest(old=old, new=new):
                self.assert_invalid(change=replace(old, new))

    def test_transfer_verifies_unselected_rows(self):
        def truncate(files):
            files[ROTATION + ".csv"] = files[ROTATION + ".csv"].rsplit("\n", 2)[0] + "\n"
        source = motion_zip(change=truncate)
        self.assertEqual(len(list(replay(source, [GYRO]))), 4)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cut.zip"
            path.write_bytes(source.getvalue())
            report, code = verify(path)
            self.assertEqual(code, 2)
            self.assertEqual(report["archive"]["status"], "crc_checked")
            self.assertEqual(report["recording"]["status"], "invalid_or_unsupported")
