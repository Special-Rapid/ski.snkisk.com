"""Incomplete iPhone projections are transfer evidence, never clean recordings."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from iphone_channel import COLUMNS
from iphone_recovery import CHANNELS
from motion_zip import FIXED_DATE
from replay import IOS, replay
from verify_backup import verify


KEY = "5d145ca8-fc7a-422c-a685-74397535e073"


def archive(*, meta=None, counts=None, extra=None, change=None):
    metadata = dict(schema=7, source=IOS, session_id=KEY, clock="sessionElapsed", start_ns="0",
                    requested_hz=100, attitude_frame="xArbitraryZVertical", attitude_direction="unknown")
    status = dict(reason="missing_end", boundary="partial_row", frames=2, samples=8,
                  last_observed_ns="700000001", timing_warnings=1, excluded_before_start=0)
    members = {"metadata.json": json.dumps({**metadata, **(meta or {})}),
               "recovery.json": json.dumps({**status, **(counts or {})})}
    for channel in CHANNELS:
        values = "0 0 0 1" if channel == "attitude" else "0 1 2"
        rows = [",".join(COLUMNS), f"{KEY},{channel},1,100,101,ok,{values}",
                f"{KEY},{channel},2,700000000,700000001,gap,{values}"]
        if change:
            change(channel, rows)
        members[channel + ".csv"] = "\n".join(rows) + "\n"
    data = io.BytesIO()
    with ZipFile(data, "w") as output:
        for name, payload in {**members, **(extra or {})}.items():
            output.writestr(ZipInfo(name, FIXED_DATE), payload, compress_type=ZIP_DEFLATED)
    return data.getvalue()


class RecoveryTests(unittest.TestCase):
    def check(self, data, code=2):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.zip"
            source.write_bytes(data)
            report, rc = verify(source)
            self.assertEqual(rc, code, report)
            self.assertEqual(source.read_bytes(), data)
        self.assertNotIn(KEY, str(report))
        self.assertEqual(report["archive"]["status"], "crc_checked")
        self.assertEqual(report["recording"]["status"], "invalid_or_unsupported" if code == 2 else "recovered_prefix")
        return report["recording"]

    def test_recovery_is_always_incomplete(self):
        for reason in ("available_end", "partial_row", "unequal_lengths", "inconsistent_row"):
            data = archive(counts={"boundary": reason})
            record = self.check(data, 1)
            self.assertEqual((record["boundary"], record["motion_rows"], record["timing_warnings"]), (reason, 8, 1))
            with self.assertRaises((ValueError, KeyError)):
                list(replay(io.BytesIO(data)))

    def test_rejects_normal_markers_extra_fields_and_wrong_counts(self):
        for key in ["end.json", "notes.json", "altimeter.csv", "sensor-capabilities.json"]:
            self.check(archive(extra={key: "{}"}))
        for key, value in [("schema", 7.0), ("session_id", "bad"), ("start_ns", "1"),
                           ("clock", "systemUptime"), ("requested_hz", 42), ("start_utc", "private")]:
            self.check(archive(meta={key: value}))
        for key, value in [("frames", 1), ("frames", 2.0), ("samples", True), ("reason", "stopped"),
                           ("boundary", "complete"), ("elapsed_ns", "1"), ("last_observed_ns", "700000000"),
                           ("last_observed_ns", "700000002"), ("timing_warnings", 0),
                           ("excluded_before_start", -1), ("excluded_before_start", 2_000_000)]:
            self.check(archive(counts={key: value}))

    def test_four_channels_must_match(self):
        for channel in CHANNELS:
            for before, after in [(KEY, "wrong"), ("700000000", "700000001"), ("700000001", "700000000"),
                                  ("gap", "ok"), (",2,", ",3,"), ("0 0 0 1" if channel == "attitude" else "0 1 2",
                                                                    "0 0 0 0" if channel == "attitude" else "1 nan 3")]:
                def change(name, rows):
                    if name == channel:
                        rows[2] = rows[2].replace(before, after)
                self.check(archive(change=change))
            self.check(archive(change=lambda name, rows: rows.pop() if name == channel else None))
            self.check(archive(change=lambda name, rows: rows.append(rows[-1]) if name == channel else None))
        self.check(archive(change=lambda _, rows: rows.__setitem__(2, rows[2].replace("gap", "ok")),
                           counts={"timing_warnings": 0}))
