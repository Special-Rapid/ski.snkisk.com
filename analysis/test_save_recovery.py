"""Recover one explicitly chosen sensor to a new file and preserve incomplete status."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from motion_zip import FIXED_DATE
import recover_motion as recovery
from replay import replay
from test_recover_motion import GYRO, HEADER, ID, PRESSURE, UTC, files, pack, row
from verify_backup import verify


class RecoveryCopy(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "private-original.zip"
        self.original = pack(files())
        self.source.write_bytes(self.original)
        self.output = self.root / "new.zip"

    def check_clean(self):
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), self.original)

    def save(self, stream=GYRO):
        return recovery.inspect(self.source, stream=stream, output=self.output)

    def test_only_validated_prefix_and_one_report_are_saved(self):
        data = files()
        data[GYRO + ".csv"] = (HEADER + row(1, measured=-50, status="before_start") + row(2) +
                              row(3, measured=100, status="reversed") + row(8) + row(4))
        original = pack(data)
        self.source.write_bytes(original)
        result, code = self.save()
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["recovery"], {"status": "saved", "stream": GYRO})
        self.assertEqual(set(result["streams"]), {GYRO})
        self.assertEqual(result["motion_rows"], 3)
        self.assertEqual(self.source.read_bytes(), original)
        with ZipFile(self.output) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), ["interrupted.csv", "recovery.json"])
            self.assertTrue(all(info.date_time == FIXED_DATE for info in archive.infolist()))
            payload = archive.read("interrupted.csv").decode()
            self.assertEqual(payload.splitlines(), [
                "sequence,session_elapsed_ns,received_elapsed_ns,accuracy,status,values_native",
                "1,-50,150,3,before_start,-1 2.0 0.03125",
                "2,20000000,20000200,3,ok,-1 2.0 0.03125",
                "3,100,300,3,reversed,-1 2.0 0.03125",
            ])
            details = json.loads(archive.read("recovery.json"))
            self.assertEqual(details["format"], "interrupted-android-motion")
            self.assertEqual((details["status"], details["stream"], details["reason"]),
                             ("interrupted", GYRO, "unclean"))
            self.assertEqual((details["rows"], details["boundary"], details["timing_warnings"]),
                             (3, "sequence_mismatch", 2))
            for private in [ID, UTC, PRESSURE, "private", "GPS", "native_timestamp", "990.0", "start_ns"]:
                self.assertNotIn(private, payload + json.dumps(details))
        self.assertNotEqual(verify(self.output)[1], 0)
        with self.assertRaises((KeyError, ValueError)):
            list(replay(self.output))
        if os.name == "posix":
            self.assertEqual(self.output.stat().st_mode & 0o077, 0)

    def test_tail_is_excluded_and_report_matches_default_inspection(self):
        data = files()
        data[PRESSURE + ".csv"] += row(3, PRESSURE)[:-1]
        self.source.write_bytes(pack(data))
        full, _ = recovery.inspect(self.source)
        saved, code = self.save(PRESSURE)
        self.assertEqual(code, 1)
        self.assertEqual(saved["streams"][PRESSURE], full["streams"][PRESSURE])
        with ZipFile(self.output) as archive:
            self.assertEqual(len(archive.read("interrupted.csv").splitlines()), 3)
            info = json.loads(archive.read("recovery.json"))
            self.assertEqual(info["boundary"], "unfinished_line")
            self.assertEqual(info["last_measured_ns"], 20_000_000)

    def test_missing_selection_zero_rows_and_clean_end_have_no_output(self):
        for contents in (HEADER, b"", HEADER + row(1)[:-1]):
            data = files()
            data[GYRO + ".csv"] = contents
            self.source.write_bytes(pack(data))
            self.assertEqual(self.save(), ({"status": "no_recoverable_rows"}, 2))
            self.assertFalse(self.output.exists())
        self.source.write_bytes(pack(files()))
        self.assertEqual(self.save("gravity"), ({"status": "no_recoverable_rows"}, 2))
        data = files()
        data["end.json"]["reason"] = "stopped"
        self.source.write_bytes(pack(data))
        self.assertEqual(self.save()[1], 2)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_existing_destination_same_source_and_racing_creators(self):
        result, code = recovery.inspect(self.source, stream=GYRO, output=self.source)
        self.assertEqual((code, result["status"]), (2, "destination_exists"))
        self.check_clean()
        # Both writers reach the commit point. Only one can claim the new name.
        barrier = Barrier(2)
        link = os.link

        def publish(source, output):
            barrier.wait(timeout=10)
            link(source, output)

        with patch("recover_motion.os.link", side_effect=publish), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.save, [GYRO, PRESSURE]))
        self.assertEqual(sorted(code for _, code in results), [1, 2])
        winner, = [r["recovery"]["stream"] for r, code in results if code == 1]
        self.assertIn(({"status": "destination_exists"}, 2), results)
        with ZipFile(self.output) as archive:
            self.assertEqual(json.loads(archive.read("recovery.json"))["stream"], winner)
        original = self.output.read_bytes()
        self.assertEqual(self.save(), ({"status": "destination_exists"}, 2))
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.output})

    def test_failed_write_cancellation_and_limits_leave_no_copy(self):
        for operation in ["fsync", "link"]:
            with patch("recover_motion.os." + operation, side_effect=OSError):
                self.assertEqual(self.save(), ({"status": "cannot_recover"}, 2))
            self.check_clean()
        with patch("verify_backup.MAX_ROWS", 1):
            self.assertEqual(self.save(), ({"status": "limit_reached"}, 2))
        self.check_clean()
        with patch("recover_motion.inspect_line", side_effect=KeyboardInterrupt), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            self.assertEqual(recovery.main([str(self.source), "--stream", GYRO, "--output", str(self.output)]), 130)
            self.assertEqual(out.getvalue(), "")
        self.check_clean()

    def test_changed_input_after_staging_and_failed_crc_have_no_copy(self):
        def swap(_):
            other = self.root / "replacement.zip"
            other.write_bytes(self.original)
            other.replace(self.source)

        with patch("recover_motion.os.fsync", side_effect=swap):
            self.assertEqual(self.save()[1], 2)
        self.check_clean()
        self.source.write_bytes(pack(files(), ZIP_STORED).replace(b"private GPS", b"altered GPS"))
        self.assertEqual(self.save()[1], 2)
        self.assertFalse(self.output.exists())

    def test_cli_requires_both_options_once_and_never_echoes_paths(self):
        output = ["--output", str(self.output)]
        stream = ["--stream", GYRO]
        for args in [output, stream, stream + stream + output, stream + output + output,
                     ["--out", str(self.output)] + stream, ["--stream", "private-unknown"] + output]:
            with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit) as stop:
                recovery.main([str(self.source), *args])
            self.assertEqual(stop.exception.code, 2)
            self.assertNotIn("private", errors.getvalue())
            self.assertNotIn(str(self.root), errors.getvalue())
            self.check_clean()
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(recovery.main([str(self.source), *stream, *output]), 1)
        self.assertEqual(json.loads(out.getvalue())["recovery"]["status"], "saved")
        self.assertNotIn(str(self.root), out.getvalue())
        self.assertNotIn("0.03125", out.getvalue())
