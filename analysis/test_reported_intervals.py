from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4
from zipfile import ZipFile

from prepare_review import prepare
from replay import replay
from test_replay import elapsed_fixture
from verify_backup import verify


def reported(*, metadata=None, terminal=None, document=None, values=None, omit=False, extra=False):
    output = BytesIO()
    token = str(uuid4())
    rows = values if values is not None else [
        {"start_ns": "1", "end_ns": "90", "kind": "skiing", "confidence": "low"},
        {"start_ns": "2", "end_ns": "3", "kind": "walking", "confidence": "unknown"},
        {"start_ns": "90", "end_ns": "100", "kind": "stopped", "confidence": "high"},
    ]
    report = {"schema": 1, "session_id": token, "duration_ns": "100",
              "method": "self_report_after_recording", "current": rows}
    with ZipFile(elapsed_fixture()) as src, ZipFile(output, "w") as dest:
        for name in src.namelist():
            content = src.read(name)
            if name == "metadata.json":
                meta = json.loads(content)
                meta.update(session_id=token, schema=8, requested_hz=50, reported_intervals=len(rows))
                content = json.dumps({**meta, **(metadata or {})})
            elif name == "end.json":
                end = json.loads(content)
                end.update(excluded_before_start=0, timing_warnings=0)
                content = json.dumps({**end, **(terminal or {})})
            elif name.endswith(".csv"):
                content = content.replace(b"\nid,", ("\n" + token + ",").encode())
            dest.writestr(name, content)
        if not omit:
            dest.writestr("reported-intervals.json", json.dumps({**report, **(document or {})}))
        if extra:
            dest.writestr("intervals.json", "{}")
    output.seek(0)
    return output


class ReportedTests(unittest.TestCase):
    def test_elapsed_time_is_exact_and_independent_targets_stay_empty(self):
        self.assertEqual(len(list(replay(reported()))), 4)
        with tempfile.TemporaryDirectory() as root:
            draft = Path(root) / "draft"
            meta = prepare(reported(), draft)
            self.assertEqual(meta["hints"], 3)
            for name in ("intervals", "marks"):
                self.assertEqual(len((draft / (name + ".csv")).read_text().splitlines()), 1)
            self.assertEqual((draft / "hints.csv").read_text().splitlines()[1:], [
                "0.000000001,0.00000009,skiing,low,,1,0",
                "0.000000002,0.000000003,walking,unknown,,1,0",
                "0.00000009,0.0000001,stopped,high,,0,0",
            ])

    def test_strict_members_identity_and_count(self):
        for args in [dict(document={"session_id": str(uuid4())}), dict(document={"history": []}),
                     dict(document={"duration_ns": "99"}), dict(document={"schema": True}),
                     dict(metadata={"schema": 2}), dict(metadata={"reported_intervals": True}),
                     dict(metadata={"reported_intervals": 4}), dict(metadata={"start_utc": "private"}),
                     dict(document={"method": "estimated"}), dict(terminal={"reason": "interrupted"}),
                     dict(terminal={"elapsed_ns": "0100"}), dict(terminal={"timing_warnings": 2}),
                     dict(terminal={"device": {}}), dict(omit=True), dict(extra=True), dict(values=[])]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                list(replay(reported(**args)))

    def test_order_bounds_and_omissions(self):
        row = {"start_ns": "1", "end_ns": "3", "kind": "skiing", "confidence": "high"}
        for change in [{"start_ns": "-1"}, {"start_ns": "01"}, {"end_ns": "101"}, {"end_ns": "1"},
                       {"start_ns": 0}, {"end_ns": False}, {"memo": "private"}, {"revision": 2},
                       {"kind": "turn"}, {"confidence": "certain"}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                list(replay(reported(values=[{**row, **change}])))
        with self.assertRaises(ValueError):
            list(replay(reported(values=[row, {**row, "start_ns": "0"}])))
        self.assertEqual(len(list(replay(reported(values=[row] * 512)))), 4)
        with self.assertRaises(ValueError):
            list(replay(reported(values=[row] * 513)))

    def test_verifier_checks_intervals_before_reporting_a_match(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "session.zip"
            path.write_bytes(reported().getvalue())
            status, code = verify(path)
            self.assertEqual(code, 0)
            self.assertEqual(status["recording"]["reported_intervals"], 3)
            path.write_bytes(reported(document={"current": []}).getvalue())
            self.assertEqual(verify(path)[1], 2)

    def test_review_binding_rejects_another_export_of_the_same_duration(self):
        with tempfile.TemporaryDirectory() as root:
            draft = Path(root) / "draft"
            prepare(reported(), draft)
            (draft / "intervals.csv").write_text("start_s,end_s,kind,turn_count\n0,0.0000001,walking,0\n")
            with self.assertRaisesRegex(ValueError, "ZIP|recording"):
                prepare(reported(), Path(root) / "result", draft)
