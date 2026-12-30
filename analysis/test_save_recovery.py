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

    def check(self, stream=GYRO):
        return recovery.inspect(self.source, stream=stream, check=self.output)

    def members(self):
        with ZipFile(self.output) as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def test_compare_repacked_prefix_with_source_without_producing_a_recording(self):
        data = files()
        data[GYRO + ".csv"] = HEADER + row(1, measured=-5) + row(2) + row(3)[:-1]
        self.source.write_bytes(pack(data))
        saved, _ = self.save()
        members = self.members()
        self.output.write_bytes(pack(dict(reversed(list(members.items()))), ZIP_STORED))
        originals = {p: p.read_bytes() for p in self.root.iterdir()}
        checked, code = self.check()
        self.assertEqual((code, checked["status"]), (1, "interrupted"))
        self.assertEqual(checked["recovery"], {"stream": GYRO, "status": "prefix_matches"})
        self.assertEqual(checked["streams"], saved["streams"])
        self.assertEqual(checked["motion_rows"], 2)
        self.assertEqual(checked["streams"][GYRO]["boundary"], "unfinished_line")
        self.assertEqual(checked["streams"][GYRO]["timing_warnings"], 1)
        self.assertEqual(originals, {p: p.read_bytes() for p in self.root.iterdir()})
        self.assertNotEqual(verify(self.output)[1], 0)
        with self.assertRaises((KeyError, ValueError)):
            list(replay(self.output))

    def test_compare_rejects_other_sensor_or_different_rows_even_with_valid_crc(self):
        self.save()
        mismatch = ({"status": "recovery_mismatch"}, 2)
        self.assertEqual(self.check(PRESSURE), mismatch)
        members = self.members()
        csv = members["interrupted.csv"]
        rows = csv.splitlines(keepends=True)
        for changed in (b"".join(rows[:-1]), csv + rows[-1], csv.replace(b"2.0", b"2.1", 1),
                        csv.replace(b"sequence", b"extra"), csv[:-1]):
            with self.subTest(size=len(changed)):
                self.output.write_bytes(pack({**members, "interrupted.csv": changed}))
                self.assertEqual(self.check(), mismatch)
        for field, value in [("rows", 2), ("stream", PRESSURE), ("boundary", "unfinished_line"),
                             ("timing_warnings", 1), ("last_received_ns", 1), ("reason", "error")]:
            with self.subTest(field=field):
                details = json.loads(members["recovery.json"])
                details[field] = value
                changed = json.dumps(details, sort_keys=True) + "\n"
                self.output.write_bytes(pack({**members, "recovery.json": changed}))
                self.assertEqual(self.check(), mismatch)

    def test_compare_recomputes_the_source_boundary_and_never_accepts_a_changed_input(self):
        self.save()
        data = files()
        data[GYRO + ".csv"] += row(4)[:-1]
        self.source.write_bytes(pack(data))
        self.assertEqual(self.check(), ({"status": "recovery_mismatch"}, 2))
        self.source.write_bytes(self.original)
        for path in (self.source, self.output):
            def replace(*args, **kwargs):
                alternate = self.root / "replacement.zip"
                alternate.write_bytes(path.read_bytes())
                alternate.replace(path)
                return inspect_stream(*args, **kwargs)

            inspect_stream = recovery.inspect_stream
            with patch.object(recovery, "inspect_stream", side_effect=replace):
                self.assertEqual(self.check(), ({"status": "cannot_check_recovery"}, 2))

    def test_bad_archive_missing_file_and_limits_do_not_claim_a_match(self):
        invalid = ({"status": "cannot_check_recovery"}, 2)
        self.assertEqual(self.check(), invalid)
        self.save()
        with patch.object(recovery.backup, "MAX_ROWS", 1):
            self.assertEqual(self.check(), ({"status": "limit_reached"}, 2))
        members = self.members()
        for body in (pack({**members, "extra": b""}), pack({"recovery.json": b"{}"}),
                     pack(members, ZIP_STORED).replace(b"2.0", b"2.2"), self.original):
            self.output.write_bytes(body)
            self.assertEqual(self.check(), invalid)

    def test_check_cli_is_read_only_exclusive_and_omits_private_values(self):
        self.save()
        check, stream = ["--check", str(self.output)], ["--stream", GYRO]
        for args in (check, check + stream + check, check + stream * 2,
                     check + stream + ["--output", str(self.root / "other.zip")]):
            with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as stop:
                recovery.main([str(self.source), *args])
            self.assertEqual(stop.exception.code, 2)
            self.assertNotIn(str(self.root), err.getvalue())
        args = [str(self.source), *stream, *check, "--progress"]
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            self.assertEqual(recovery.main(args), 1)
        self.assertEqual(json.loads(out.getvalue())["recovery"]["status"], "prefix_matches")
        for private in (str(self.root), ID, UTC, "0.03125", "private"):
            self.assertNotIn(private, out.getvalue() + err.getvalue())
        with patch.object(recovery, "inspect_line", side_effect=KeyboardInterrupt), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            self.assertEqual(recovery.main(args), 130)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.output})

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
