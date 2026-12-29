"""Verify private transfers, including damage outside the motion streams."""
import contextlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from replay import ANDROID, replay
from test_acceleration_export import capture
from test_replay import elapsed_fixture
from test_reported_intervals import reported
from test_session_quality import NAME, PRIVATE, session
from test_turn_candidates import data, relative_ios
import verify_backup as backup


def android(change=None, travel=False, **kwargs):
    def edit(rows, files):
        files["metadata.json"]["source"] = ANDROID
        files["time-anchors.csv"] = "session_elapsed_ns,received_utc,shift_ms\n"
        files["device-status.csv"] = "session_elapsed_ns,interactive\n"
        if travel:
            files["travel.csv"] = "private optional content"
            files["travel-events.csv"] = "private optional events"
        if change:
            change(rows, files)
    return session(change=edit, **kwargs)


class BackupTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "private-recording.zip"
        self.copy = self.root / "private-copy.zip"
        self.path.write_bytes(android().getvalue())

    def run_cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        original = self.path.read_bytes()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = backup.main([str(self.path), *map(str, args)])
        self.assertEqual(status, code)
        self.assertEqual(self.path.read_bytes(), original)
        for token in (PRIVATE, str(self.root), "private", "0.01 -1.23"):
            self.assertNotIn(token, out.getvalue() + err.getvalue())
        if code == 130:
            self.assertEqual(out.getvalue(), "")
            self.assertIn("cancelled", err.getvalue())
            return
        if "--progress" in args:
            self.assertIn("Motion rows", err.getvalue())
        else:
            self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def test_argument_mistake_does_not_print_file_names(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as failure:
            backup.main([str(self.path), "--cop", str(self.copy)])
        self.assertEqual(failure.exception.code, 2)
        self.assertNotIn(str(self.root), err.getvalue())

    def test_android_copy_is_optional_and_independent(self):
        before = self.run_cli()
        self.assertEqual(before["copy"], {"status": "not_requested"})
        self.assertEqual(before["recording"]["status"], "counts_match")
        self.assertEqual(before["recording"]["motion_rows"], 6)
        self.assertEqual(before["recording"]["streams"], {NAME: 6})
        self.assertEqual(before["recording"]["travel_files"], 0)
        self.path.write_bytes(android(travel=True).getvalue())
        original = self.path.read_bytes()
        self.copy.write_bytes(original)
        with patch.object(backup, "BLOCK", 64):
            report = self.run_cli("--copy", self.copy, "--progress")
        self.assertEqual(report["archive"]["status"], "crc_checked")
        self.assertEqual(report["archive"]["members"], 10)
        self.assertEqual(report["copy"], {"status": "identical", "filesystem": "same"})
        self.assertEqual(report["recording"]["travel_files"], 2)
        self.assertEqual(self.copy.read_bytes(), original)

    def test_same_inode_unequal_bytes_and_unavailable_copy(self):
        self.assertEqual(self.run_cli("--copy", self.path, code=1)["copy"]["status"], "same_file")
        os.link(self.path, self.copy)
        self.assertEqual(self.run_cli("--copy", self.copy, code=1)["copy"]["status"], "same_file")
        self.copy.unlink()
        self.assertEqual(self.run_cli("--copy", self.copy, code=2)["copy"]["status"], "unverified")
        original = self.path.read_bytes()
        for different in (original[:-1], original + b"x", original[:-1] + b"x"):
            self.copy.write_bytes(different)
            report = self.run_cli("--copy", self.copy, code=1)
            self.assertEqual(report["copy"]["status"], "different")
            self.assertEqual(report["recording"]["status"], "counts_match")

    def test_identical_corrupt_archives_do_not_pass(self):
        raw = android(travel=True).getvalue()
        damaged = raw.replace(b"private optional events", b"private optional eventz")
        self.assertNotEqual(raw, damaged)
        for blob in (damaged, raw[:100], raw[:-1]):
            self.path.write_bytes(blob)
            self.copy.write_bytes(blob)
            report = self.run_cli("--copy", self.copy, code=2)
            self.assertEqual(report["copy"]["status"], "identical")
            self.assertEqual(report["archive"]["status"], "unreadable_or_unsupported")
            self.assertEqual(report["recording"]["status"], "unverified")

    def test_repacked_changes_fail_even_when_all_crcs_agree(self):
        for issue, edit in [
            ("sequence_mismatch", lambda rows, f: rows[1].update(sequence=3)),
            ("summary_mismatch", lambda rows, f: f["end.json"].update(samples=5)),
            ("summary_mismatch", lambda rows, f: f["recording-quality.json"][NAME].update(count=50)),
            ("missing_evidence", lambda rows, f: f.pop("recording-quality.json")),
            ("missing_evidence", lambda rows, f: f.pop("time-anchors.csv")),
            ("unexpected_member", lambda rows, f: f.update({"private.txt": "private"})),
            ("partial_travel_files", lambda rows, f: f.update({"travel.csv": "private"})),
        ]:
            self.path.write_bytes(android(edit).getvalue())
            report = self.run_cli(code=1)
            self.assertEqual(report["archive"]["status"], "crc_checked")
            self.assertIn(issue, report["recording"]["problems"])
            self.assertEqual(report["recording"]["status"], "review")

    def test_interruption_and_quality_are_separate_from_transfer(self):
        for reason in ("interrupted", "unclean", "overloaded"):
            self.path.write_bytes(android(reason=reason).getvalue())
            report = self.run_cli(code=1)
            self.assertEqual(report["archive"]["status"], "crc_checked")
            self.assertEqual(report["recording"], {"status": "interrupted", "reason": reason})
        self.path.write_bytes(android(times=(0, 500)).getvalue())
        report = self.run_cli()
        self.assertEqual(report["recording"]["status"], "counts_match")
        self.assertIn("measurement_gap", report["recording"]["quality_warnings"])

    def test_iphone_requires_four_synchronized_channels_even_with_unknown_attitude(self):
        self.path.write_bytes(relative_ios(data(range(0, 1000, 20)), "unknown").getvalue())
        result = self.run_cli()
        self.assertEqual(result["archive"]["members"], 7)
        self.assertEqual(result["recording"]["frames"], 50)
        self.assertEqual(result["recording"]["motion_rows"], 200)
        for kwargs in [dict(omit="gravity"), dict(skew=1), dict(extra=True), dict(frames=2)]:
            self.path.write_bytes(elapsed_fixture(**kwargs).getvalue())
            result = self.run_cli(code=2)
            self.assertEqual(result["archive"]["status"], "crc_checked")
            self.assertEqual(result["recording"]["status"], "invalid_or_unsupported")

    def iphone_timing(self, times):
        rows = [(t, receipt, (0, 0, 0, 1)) for t, receipt in times]
        self.path.write_bytes(relative_ios(rows, "unknown").getvalue())
        self.copy.write_bytes(self.path.read_bytes())
        result = self.run_cli("--copy", self.copy)
        self.assertEqual(result["copy"]["status"], "identical")
        recording = result["recording"]
        self.assertEqual(recording["status"], "counts_match")
        self.assertEqual((recording["frames"], recording["motion_rows"]), (len(rows), 4 * len(rows)))
        return recording["frame_timing"], recording["quality_warnings"]

    def test_iphone_rate_uses_measurements_and_excludes_both_edges(self):
        for hz in (25, 50, 100):
            period = 1_000_000_000 // hz
            times = [(t, t + 250_000_001) for t in range(500_000_000, 1_500_000_001, period)]
            timing, warnings = self.iphone_timing(times)
            self.assertEqual(warnings, [])
            self.assertEqual(timing["measured_hz"], hz)
            self.assertEqual(timing["max_interval_ns"], period)
            self.assertEqual(timing["gaps"], 0)
            self.assertEqual((timing["start_gap_ns"], timing["end_gap_ns"]), (500_000_000,) * 2)
            self.assertEqual(timing["receipt_delay"], {
                "maximum_ns": 250_000_001, "reference_ns": 250_000_000,
                "above_reference": hz + 1, "early": 0,
            })

    def test_iphone_frame_gaps_and_early_receipts_are_independent(self):
        timing, warnings = self.iphone_timing([(0, 250_000_000), (250_000_000, 500_000_000),
                                               (500_000_001, 500_000_000)])
        self.assertEqual(warnings, ["gap", "timing"])
        self.assertEqual((timing["gaps"], timing["max_interval_ns"]), (1, 250_000_001))
        self.assertEqual(timing["gap_limit_ns"], 250_000_000)
        self.assertEqual(timing["receipt_reversals"], 0)
        self.assertEqual(timing["receipt_delay"], {
            "maximum_ns": 250_000_000, "reference_ns": 250_000_000, "above_reference": 0, "early": 1,
        })
        timing, warnings = self.iphone_timing([(10, 7), (20, 6)])
        self.assertEqual(warnings, ["receipt_reversed", "timing"])
        self.assertEqual(timing["receipt_reversals"], 1)
        self.assertIsNone(timing["receipt_delay"]["maximum_ns"])
        self.assertEqual(timing["receipt_delay"]["early"], 2)
        self.assertEqual(timing["max_interval_ns"], 10)

    def test_iphone_single_frame_intervals_and_separate_exports(self):
        for source in (elapsed_fixture(), reported()):
            self.path.write_bytes(source.getvalue())
            timing = self.run_cli()["recording"]["frame_timing"]
            self.assertEqual((timing["start_gap_ns"], timing["end_gap_ns"]), (10, 90))
            self.assertIsNone(timing["max_interval_ns"])
            self.assertIsNone(timing["measured_hz"])
            self.assertEqual(timing["receipt_delay"]["maximum_ns"], 12)
        self.path.write_bytes(capture().getvalue())
        self.assertNotIn("frame_timing", self.run_cli()["recording"])
        self.path.write_bytes(relative_ios([], "unknown").getvalue())
        self.assertEqual(self.run_cli(code=2)["recording"], {"status": "invalid_or_unsupported"})

    def test_iphone_interrupted_exports_preserve_verified_counts_without_enabling_replay(self):
        for reason in ("interrupted", "overloaded", "error"):
            with ZipFile(elapsed_fixture()) as source, ZipFile(self.path, "w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == "end.json":
                        data = json.dumps(dict(json.loads(data), reason=reason))
                    target.writestr(name, data)
            result = self.run_cli(code=1)
            self.assertEqual(result["archive"]["status"], "crc_checked")
            stored = result["recording"]
            self.assertEqual((stored["reason"], stored["status"]), (reason, "interrupted"))
            self.assertEqual((stored["frames"], stored["motion_rows"]), (1, 4))
            self.assertEqual(stored["frame_timing"]["end_gap_ns"], 90)
            with self.assertRaises(ValueError):
                list(replay(self.path, ["gravity"]))

    def test_iphone_transfer_keeps_duplicate_and_reversed_times_separate_from_replay(self):
        for reason in ("stopped", "interrupted"):
            for flag, t, receipt in [("duplicate", 20, 40), ("reversed", 15, 40),
                                     ("receipt_reversed", 30, 31)]:
                source = relative_ios(data([0, 20, 40]), "unknown")
                with ZipFile(source) as src, ZipFile(self.path, "w") as target:
                    for name in src.namelist():
                        payload = src.read(name)
                        if name == "end.json":
                            payload = json.dumps(dict(json.loads(payload), reason=reason, timing_warnings=1))
                        elif name.endswith(".csv"):
                            rows = payload.decode().splitlines()
                            for index, (measured, received) in enumerate([(0, 10), (20, 35), (t, receipt)], 1):
                                fields = rows[index].split(",")
                                fields[3:6] = [str(measured * 10**6), str(received * 10**6),
                                               "ok" if index != 3 else flag]
                                rows[index] = ",".join(fields)
                            payload = "\n".join(rows) + "\n"
                        target.writestr(name, payload)
                result = self.run_cli(code=0 if reason == "stopped" else 1)["recording"]
                self.assertEqual((result["frames"], result["motion_rows"]), (3, 12))
                self.assertEqual(result["status"], "counts_match" if reason == "stopped" else "interrupted")
                self.assertIn(flag, result["quality_warnings"])
                timing = result["frame_timing"]
                self.assertEqual(timing["duplicates"], int(flag == "duplicate"))
                self.assertEqual(timing["reversals"], int(flag == "reversed"))
                self.assertEqual(timing["receipt_reversals"], int(flag == "receipt_reversed"))
                self.assertIsNotNone(timing["receipt_delay"]["maximum_ns"])
                for key in ("measured_hz", "start_gap_ns", "end_gap_ns", "max_interval_ns", "gaps"):
                    self.assertEqual(timing[key] is None, flag != "receipt_reversed")
                with self.assertRaises(ValueError):
                    list(replay(self.path, ["gravity"]))

    def test_iphone_transfer_requires_a_unit_quaternion_even_for_unknown_direction(self):
        for invalid in [(0, 0, 0, 0), (1, 0, 0, 0.1)]:
            self.path.write_bytes(relative_ios(data([0]), "unknown", {"attitude": [invalid]}).getvalue())
            result = self.run_cli(code=2)
            self.assertEqual(result["archive"]["status"], "crc_checked")
            self.assertEqual(result["recording"]["status"], "invalid_or_unsupported")

    def test_reject_missing_channel_and_unrecognized_zip(self):
        self.path.write_bytes(android(lambda r, f: f["sensor-capabilities.json"].update(gravity="active")).getvalue())
        self.assertEqual(self.run_cli(code=2)["recording"]["status"], "invalid_or_unsupported")
        with ZipFile(self.path, "w") as out:
            out.writestr("private", "private")
        self.assertEqual(self.run_cli(code=2)["recording"]["status"], "invalid_or_unsupported")

    def test_resource_limits_abort_without_a_partial_result(self):
        for key, limit in [("MAX_ROWS", 5), ("MAX_FILES", 5), ("MAX_BYTES", 1),
                           ("MAX_SECONDS", -1), ("MAX_EXPANDED", 2)]:
            with patch.object(backup, key, limit):
                self.assertEqual(self.run_cli(code=2), {"status": "limit_reached"})
        with patch.object(backup, "check_members", side_effect=KeyboardInterrupt):
            self.run_cli(code=130)

    def test_archive_or_copy_changed_during_verification(self):
        self.copy.write_bytes(self.path.read_bytes())
        for which, expected in ((self.path, {"status": "unreadable_or_changed"}),
                                (self.copy, {"status": "unverified"})):

            def touch():
                info = which.stat()
                os.utime(which, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))

            with patch.object(backup.Progress, "check", autospec=True) as tick:
                tick.side_effect = lambda _, stage, n: touch() if stage == "Compared bytes" else None
                result = self.run_cli("--copy", self.copy, code=2)
                self.assertEqual(result.get("copy", result), expected)


if __name__ == "__main__":
    unittest.main()
