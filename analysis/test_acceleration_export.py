"""An iPhone accelerometer export has its own sample clock and count."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from compare_motion import compare
from replay import G, IOS, replay
from test_compare_motion import WINDOW, android, iphone
from verify_backup import verify
from waveform import analyze


IDENTIFIER = "37d7808b-3e20-45d7-99f7-788b44cd974e"
NAME = "accelerometer"


def capture(*, meta=None, end=None, data=None, extra=False):
    archive = io.BytesIO()
    with ZipFile(archive, "w") as output:
        output.writestr("metadata.json", json.dumps({
            "schema": 3, "clock": "sessionElapsed", "source": IOS, "start_ns": "0",
            "session_id": IDENTIFIER, "stream": NAME, "unit": "g", "requested_hz": 25,
            **(meta or {})}))
        output.writestr("sensor-capabilities.json", json.dumps({NAME: "active"}))
        output.writestr("end.json", json.dumps({
            "reason": "stopped", "elapsed_ns": "1000000000", "frames": 2, "samples": 2,
            "stream_status": "finished", "timing_warnings": 0, "excluded_before_start": 0,
            **(end or {})}))
        output.writestr(NAME + ".csv",
                        "session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns,status,values_native\n"
                        + (data if data is not None else
                           f"{IDENTIFIER},accelerometer,1,800000000,801000000,ok,0 0 -1\n"
                           f"{IDENTIFIER},accelerometer,2,850000000,851000000,ok,1 0 0\n"))
        if extra:
            output.writestr("attitude.csv", "")
    archive.seek(0)
    return archive


class AccelerationExport(unittest.TestCase):
    def test_replay_and_alignment_in_si_units(self):
        for order in ("measured", "received"):
            items = list(replay(capture(), order=order))
            self.assertEqual([s.values for s in items], [(0, 0, G), (-G, 0, 0)])
            self.assertEqual([s.received_ns - s.measured_ns for s in items], [1_000_000] * 2)
        other = android([500, 550], [(0, 0, G), (-G, 0, 0)], NAME)
        report = compare(other, capture(), NAME, WINDOW)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["matched"], 2)
        self.assertTrue(all(axis["rmse"] == 0 for axis in report["android_minus_iphone"].values()))
        with self.assertRaises(ValueError):
            compare(other, iphone([800, 850]), NAME, WINDOW)

    def test_reject_mixed_streams_and_other_formats(self):
        for fields in [{"schema": 1}, {"schema": 2}, {"unit": "m/s^2"}, {"source": "Android SensorEvent"},
                       {"stream": "gravity"}, {"requested_hz": 25.0}, {"start_ns": "1"},
                       {"session_id": "invalid"}, {"placement": "chest"}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                list(replay(capture(meta=fields)))
        with self.assertRaises(ValueError):
            list(replay(capture(extra=True)))
        with self.assertRaises(ValueError):
            list(replay(capture(), ["linear-acceleration"]))

    def test_incomplete_and_damaged(self):
        for fields in [{"frames": 1}, {"samples": 8}, {"frames": 1, "samples": 1},
                       {"frames": 3, "samples": 3}, {"stream_status": "silent"},
                       {"reason": "interrupted"}, {"timing_warnings": 3},
                       {"elapsed_ns": "850000000"}, {"excluded_before_start": 1}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                list(replay(capture(end=fields)))
        for row in ["", "bad", f"{IDENTIFIER},accelerometer,2,1,2,ok,0 0 -1\n"]:
            with self.assertRaises(ValueError):
                list(replay(capture(data=row)))

    def test_backup_and_waveform(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "private.zip"
            archive.write_bytes(capture(end={"reason": "time_limit", "excluded_before_start": 1,
                                             "timing_warnings": 1}).getvalue())
            with archive.open("rb") as source:
                report, _ = analyze(source)
            self.assertEqual(list(report["streams"]), [NAME])
            backup, code = verify(archive)
            self.assertEqual(code, 0)
            self.assertEqual(backup["recording"]["status"], "counts_match")
            self.assertEqual(backup["recording"]["motion_rows"], 2)
            self.assertIn("excluded_before_start", backup["recording"]["quality_warnings"])
            archive.write_bytes(capture(end={"reason": "interrupted"}).getvalue())
            self.assertNotEqual(verify(archive)[0]["recording"]["status"], "counts_match")
