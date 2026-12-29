"""Synthetic on-change streams. No device logs or absolute times are needed."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import ambient_archive as archive
import ambient_quality
from motion_zip import FIXED_DATE
from replay import ANDROID
from test_verify_backup import android
import verify_backup


KEY = str(uuid4())
ORIGINAL = str(uuid4())
HEADER = "received_elapsed_ns,event,sequence,measured_elapsed_ns,accuracy,status,values_lx\n"
NORMAL = ["1,registered,,,,,", "8,sample,1,6,3,ok,127.5", "9,paused,,,,,",
          "15,registered,,,,,", "16,stale,,,,,", "24,sample,2,20,3,ok,0.0", "30,stopped,,,,,"]


def fixture(path, rows=NORMAL, *, state="stopped", pair=False, edit=None):
    meta = {"schema": 10, "source": ANDROID, "clock": "sessionElapsed", "session_id": KEY}
    if pair:
        meta["pair_tag"] = archive.pairing(KEY, ORIGINAL)
    end = {"light.csv": {"state": state, "rows": len(rows), "samples": sum(",sample," in r for r in rows)}}
    files = {"metadata.json": meta, "light.csv": HEADER + "".join(r + "\n" for r in rows), "end.json": end}
    if edit:
        edit(files)
    with ZipFile(path, "w") as output:
        for name, value in files.items():
            info = ZipInfo(name, FIXED_DATE)
            output.writestr(info, json.dumps(value) if isinstance(value, dict) else value, ZIP_DEFLATED)


def standard(path, key=ORIGINAL, annotated=False):
    def edit(rows, files):
        for row in rows:
            row["session_id"] = key
        files["metadata.json"]["session_id"] = key
        if annotated:
            files["annotations.json"] = {"note": "private-comment"}
    path.write_bytes(android(change=edit).getvalue())


class AmbientTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name, "private-extra.zip")
        self.other = self.path.with_name("private-standard.zip")

    def invoke(self, code, *options):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(code, ambient_quality.main([str(self.path), *options]))
        for token in (str(self.path.parent), "private", KEY, ORIGINAL, archive.pairing(KEY, ORIGINAL), "127.5"):
            self.assertNotIn(token, stdout.getvalue() + stderr.getvalue())
        if code == 2:
            self.assertFalse(stdout.getvalue())
            self.assertTrue(stderr.getvalue())
        else:
            return json.loads(stdout.getvalue())

    def test_no_rate_or_gap_assumptions_and_unchanged_transfers(self):
        fixture(self.path, NORMAL[:2] + ["3600000000000,stopped,,,,,"])
        original = self.path.read_bytes()
        self.other.write_bytes(original)
        report = self.invoke(0, "--progress")
        self.assertEqual(report["pairing"], "not_checked")
        stream = report["streams"]["light"]
        self.assertEqual(stream["samples"], 1)
        self.assertEqual(stream["unit"], "lx")
        self.assertNotIn("gaps", stream)
        backup, code = verify_backup.verify(self.path, self.other)
        self.assertEqual(code, 0)
        self.assertEqual(backup["copy"]["status"], "identical")
        self.assertEqual(original, self.path.read_bytes())

    def test_opt_in_pairing_distinguishes_equal_duration_and_survives_annotation_edits(self):
        standard(self.other)
        args = ("--standard", str(self.other))
        fixture(self.path)
        self.invoke(2, *args)
        fixture(self.path, pair=True)
        for annotated in (False, True):
            standard(self.other, annotated=annotated)
            report = self.invoke(1, *args)
            self.assertEqual(report["pairing"], "same_recording_id")
            self.assertEqual(report["streams"]["light"]["stale"], 1)
        standard(self.other, str(uuid4()))
        self.invoke(2, *args)
        self.invoke(2, "--standard", str(self.path))
        self.assertNotEqual(archive.pairing(KEY, ORIGINAL), archive.pairing(str(uuid4()), ORIGINAL))

    def test_preserve_odd_timing_and_no_samples(self):
        rows = NORMAL[:2] + ["10,sample,2,6,2,duplicate,5.0", "11,sample,3,4,1,reversed,5.0",
                             "12,sample,4,18,-1,early_receipt,4.0", NORMAL[-1]]
        fixture(self.path, rows)
        self.assertEqual(self.invoke(1)["streams"]["light"]["timing"],
                         {"duplicate": 1, "early_receipt": 1, "reversed": 1})
        for state in ("unsupported", "registration_failed"):
            fixture(self.path, [f"0,{state},,,,,"], state=state)
            self.assertEqual(self.invoke(1)["streams"]["light"]["samples"], 0)
        fixture(self.path, NORMAL[:1] + ["2,overloaded,,,,,"], state="overloaded")
        self.assertTrue(self.invoke(1)["review"])

    def test_partial_prefix_must_be_explicit_and_keeps_independent_sensor(self):
        def edit(files):
            files["proximity.csv"] = HEADER.replace("_lx", "_cm")
            files["end.json"]["proximity.csv"] = {"state": "partial", "rows": 0, "samples": 0}
        fixture(self.path, NORMAL[:-1])
        self.invoke(2)
        fixture(self.path, NORMAL[:-1], state="partial", edit=edit)
        report = self.invoke(1)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["streams"]["proximity"]["unit"], "cm")
        self.assertEqual(report["streams"]["light"]["samples"], 2)
        self.assertEqual(verify_backup.verify(self.path)[1], 1)
        fixture(self.path, [], state="partial")
        self.invoke(2)

    def test_reject_invalid_sequence_boundaries_timing_counts_and_unrelated_content(self):
        for bad in ("24,sample,3,20,3,ok,1.0", "24,sample,2,10,3,ok,1.0", "24,sample,2,25,3,ok,1.0",
                    "24,sample,2,21,3,ok,NaN", "24,sample,2,21,3,ok,1e400", "24,stale,,,,,5",
                    "24,sample,2,21,3,ok," + "1 " * 16 + "1", "15,limit,,,,,", "1,registered,,,,,"):
            fixture(self.path, NORMAL[:-2] + [bad, NORMAL[-1]])
            self.invoke(2)
        for change in (lambda f: f.update({"travel.csv": "private"}),
                       lambda f: f["metadata.json"].update({"utc": 1}),
                       lambda f: f["metadata.json"].update({"pair_tag": "invalid"}),
                       lambda f: f["end.json"]["light.csv"].update({"samples": True}),
                       lambda f: f.update({"light.csv": f["light.csv"].rstrip()})):
            fixture(self.path, edit=change)
            self.invoke(2)

    def test_limit_applies_across_reactivation_and_counts_stale_notifications(self):
        with patch.object(archive, "MAX_EVENTS", 3):
            fixture(self.path, NORMAL[:-1] + ["24,limit,,,,,"], state="limit")
            self.assertEqual(self.invoke(1)["streams"]["light"]["state"], "limit")
            fixture(self.path)
            self.invoke(2)
        with patch.object(archive, "MAX_ROWS", 1):
            self.invoke(2)
