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
from test_replay import elapsed_fixture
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
            with self.assertRaises(ValueError):
                list(replay(self.path, ["gravity"]))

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
