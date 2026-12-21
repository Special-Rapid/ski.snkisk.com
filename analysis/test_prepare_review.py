"""Private review worksheets from synthetic Android and iPhone exports."""
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import evaluate_turns as scoring
import prepare_review as review
from test_replay import elapsed_fixture, MS, PRIVATE
from test_turn_candidates import archive, data, relative_ios
import turn_candidates as candidates


STAMP = "2026-01-17T10:23:50.931277117Z"
DURATION = 2000 * MS


def change(index, key, start, end, kind="skiing"):
    row = {"revision": index, "id": key, "at_utc": STAMP,
           "action": "create" if index == key else "update"}
    if start is None:
        row["action"] = "delete"
    else:
        row.update(start_ns=str(start * MS), end_ns=str(end * MS), kind=kind, confidence="high")
    return row


def labels():
    first = change(1, 1, 100, 300, "walking")
    second = change(2, 2, 50, 150, "handling")
    third = change(3, 1, 50, 600, "lift")
    fourth = change(4, 4, 90, 120, "long_turns")
    fifth = change(5, 2, None, None)
    sixth = change(6, 6, 600, 800, "stopped")
    return {"schema": 1, "session_id": PRIVATE, "duration_ns": str(DURATION),
            "author": "self", "method": "manual_after_session", "revision": 6,
            "history": [first, second, third, fourth, fifth, sixth],
            "current": copy.deepcopy([third, fourth, sixth])}


def session(notes=None, events=None, **kwargs):
    source = archive(data(range(0, 2000, 20)), **kwargs)
    with ZipFile(source, "a") as z:
        if events is not None:
            z.writestr("events.csv", "session_elapsed_ns,event\n" + events)
        if notes is not None:
            z.writestr("annotations.json", json.dumps(notes))
    source.seek(0)
    return source


class ReviewTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.draft, self.ready = self.root / "draft", self.root / "ready"

    def fill(self, intervals, marks=""):
        for name, header, text in (("intervals", review.INTERVALS, intervals), ("marks", review.MARKS, marks)):
            (self.draft / (name + ".csv")).write_text(",".join(header) + "\n" + text)

    def test_changed_deleted_nested_adjacent_and_paused_hints_do_not_become_truth(self):
        source = session(labels(), "120000000,pause\n600000000,resume\n")
        original = source.getvalue()
        report = review.prepare(source, self.draft)
        self.assertEqual(report["status"], "awaiting_review")
        self.assertEqual(report["hints"], 3)
        self.assertEqual(report["pause_ns"], 480 * MS)
        self.assertEqual((self.draft / "hints.csv").read_text().splitlines()[1:], [
            "0.05,0.6,lift,high,1,1,1", "0.09,0.12,long_turns,high,0,1,0",
            "0.6,0.8,stopped,high,0,0,0"])
        self.assertEqual((self.draft / "timeline.csv").read_text().splitlines()[1:], [
            "0,0.12,unknown", "0.12,0.6,pause", "0.6,2,unknown"])
        for name in ["intervals.csv", "marks.csv"]:
            self.assertEqual(len((self.draft / name).read_text().splitlines()), 1)
        for path in self.draft.iterdir():
            for token in [PRIVATE, STAMP, "handling", "walking"]:
                self.assertNotIn(token, path.read_text())
        self.assertFalse((self.draft / "reference.csv").exists())
        with self.assertRaises(review.ReviewError):
            review.prepare(source, self.ready, self.draft)
        self.assertFalse(self.ready.exists())
        self.assertEqual(original, source.getvalue())

    def test_medium_turns_are_context_and_do_not_create_truth(self):
        notes = labels()
        for row in (notes["history"][3], notes["current"][1]):
            row["kind"] = "medium_turns"
        report = review.prepare(session(notes), self.draft)
        self.assertEqual(report["hints"], 3)
        self.assertIn("0.09,0.12,medium_turns,high,0,1,0", (self.draft / "hints.csv").read_text())
        for name in ["intervals.csv", "marks.csv"]:
            self.assertEqual(len((self.draft / name).read_text().splitlines()), 1)

    def test_summary_and_full_history_are_checked(self):
        for change_data in [
            lambda d: d.update(session_id="different"), lambda d: d.update(duration_ns="2000"),
            lambda d: d.update(method="automatic"), lambda d: d.update(revision=4),
            lambda d: d["history"][0].update(action="update"),
            lambda d: d["current"][0].update(kind="skiing"),
            lambda d: d["current"][0].update(id=True),
            lambda d: d["history"][3].update(at_utc="invalid"),
            lambda d: d["history"][4].update(id=3),
            lambda d: d["history"][1].update(start_ns="03"),
            lambda d: d["history"][1].update(confidence="false"),
            lambda d: d["current"].reverse(),
        ]:
            invalid = labels()
            change_data(invalid)
            with self.assertRaises(ValueError):
                review.prepare(session(invalid), self.draft)
            self.assertFalse(self.draft.exists())

    def test_durations_at_nanosecond_precision_and_final_pause(self):
        source = session(events="500000000,pause\n600000000,resume\n1700000000,pause\n")
        review.prepare(source, self.draft)
        self.fill("0,0.5,walking,\n0.6,1.000000001,turns,1\n1.000000001,1.1,turns,1\n"
                  "1.5,1.7,safety,\n", "0.6,left\n1.000000001,unknown\n")
        report = review.prepare(source, self.ready, self.draft)
        self.assertEqual(report["reviewed_ns"], 1000 * MS)
        self.assertEqual(report["unknown_ns"], 400 * MS)
        self.assertEqual(report["pause_ns"], 400 * MS)
        self.assertEqual(report["safety_ns"], 200 * MS)
        windows = scoring.timeline(self.ready / "windows.csv")
        self.assertEqual([w.kind for w in windows],
                         ["walking", "pause", "turns", "turns", "unknown", "safety", "pause"])
        self.assertEqual(windows[3].start, 1000000001)
        self.assertEqual(windows[-1].end, DURATION)
        marks = scoring.events(self.ready / "reference.csv", DURATION)
        self.assertEqual(marks, [scoring.Event(600 * MS, "left"), scoring.Event(1000000001, "unknown")])

    def test_complete_handoff_from_both_formats_through_detection_and_scoring(self):
        for name, source, stream in [
            ("android", session(), "game-rotation-vector"),
            ("ios", relative_ios(data(range(0, 2000, 20)), "device_to_reference"), "attitude"),
        ]:
            draft, ready, estimates = [self.root / (name + tag) for tag in ("entry", "export", "estimates")]
            review.prepare(source, draft)
            self.assertEqual(len((draft / "hints.csv").read_text().splitlines()), 1)
            with (draft / "intervals.csv").open("a") as target:
                target.write("0,2,turns,2\n")
            with (draft / "marks.csv").open("a") as target:
                target.write("0.6,right\n1.2,left\n")
            review.prepare(source, ready, draft)
            report, transitions, unavailable = candidates.detect(source, stream, "zero-crossing")
            candidates.save(estimates, report, transitions, unavailable)
            result = scoring.compare(ready / "windows.csv", ready / "reference.csv",
                                     estimates / "predictions.csv", report["algorithm"], 150,
                                     estimates / "unavailable.csv")
            self.assertEqual(result["reference_events"], 2)
            self.assertEqual(result["detection"]["tp"], 2)
            self.assertEqual(result["unreviewed_fraction"], 0)

    def test_unverified_ios_attitude_needs_no_conversion_and_explicit_zero_is_valid(self):
        source = relative_ios(data(range(0, 2000, 20)), "unknown")
        review.prepare(source, self.draft)
        self.fill("0,2,turns,0\n")
        report = review.prepare(source, self.ready, self.draft)
        self.assertEqual(report["reference_events"], 0)
        self.assertEqual(scoring.events(self.ready / "reference.csv", DURATION), [])

    def test_bad_pause_and_nonfinal_recordings_are_rejected_before_output(self):
        for source in [session(events="0,resume\n"), session(events="1,pause\n2,pause\n"),
                       session(events="4000000000,pause\n"), session(reason="interrupted"),
                       session(legacy=True), elapsed_fixture(omit="gravity")]:
            with self.assertRaises(ValueError):
                review.prepare(source, self.draft)
            self.assertFalse(self.draft.exists())

    def test_overlaps_pause_and_mark_errors_leave_the_worksheet_and_no_output(self):
        source = session(events="1500000000,pause\n")
        review.prepare(source, self.draft)
        for intervals, marks in [
            ("0,1,safety,\n", ""), ("0,1,turns,\n", ""), ("0,1,turns,1\n", ""),
            ("0,1,turns,1\n", "1,left\n"), ("0,1,turns,1\n", "0.4,both\n"),
            ("0,1,turns,2\n", "0.4,left\n0.4,right\n"),
            ("0,1,turns,2\n", "0.5,left\n0.2,right\n"),
            ("0,1,walking,\n", "0.1,left\n"), ("0,1,walking,0\n", ""),
            ("0,1,walking,\n0.9,1.2,lift,\n", ""), ("0,1.6,turns,0\n", ""),
            ("0,1,unknown,\n", ""), ("0,1,pause,\n", ""), ("1,1,walking,\n", ""),
            ("0,1,walking,\n0.8,0.85,stationary,\n", ""), ("0,3,handling,\n", ""),
            ("-1,1,walking,\n", ""), ("0,0.0123456789,turns,0\n", ""),
        ]:
            with self.subTest(intervals=intervals, marks=marks):
                self.fill(intervals, marks)
                with self.assertRaises(review.ReviewError):
                    review.prepare(source, self.ready, self.draft)
                self.assertFalse(self.ready.exists())
                self.assertTrue((self.draft / "source.txt").is_file())

    def test_same_duration_different_archive_and_overwrite_are_refused(self):
        source = session()
        review.prepare(source, self.draft)
        self.fill("0,2,stationary,\n")
        with self.assertRaisesRegex(review.ReviewError, "different ZIP"):
            review.prepare(session(labels()), self.ready, self.draft)
        with self.assertRaises(FileExistsError):
            review.prepare(source, self.draft)
        with self.assertRaises(FileExistsError):
            review.prepare(source, self.draft, self.draft)
        self.assertIn("stationary", (self.draft / "intervals.csv").read_text())

    def test_cli_uses_only_fixed_messages_and_aggregate_counts(self):
        source = self.root / f"{PRIVATE}.zip"
        source.write_bytes(session(labels()).getvalue())
        draft = [str(source), "--output", str(self.draft)]
        compile_args = [str(source), "--review", str(self.draft), "--output", str(self.ready)]
        out, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
            self.assertEqual(review.main(draft), 0)
            self.assertEqual(review.main(draft), 2)
            self.fill(f"0,1,{PRIVATE},\n")
            self.assertEqual(review.main(compile_args), 1)
            self.fill("0.01,1,handling,\n")
            self.assertEqual(review.main(compile_args), 0)
        self.assertNotIn(PRIVATE, out.getvalue() + errors.getvalue())
        self.assertIn("line 2", errors.getvalue())
        self.assertEqual(json.loads(out.getvalue().splitlines()[1])["reviewed_ns"], 990 * MS)


if __name__ == "__main__":
    unittest.main()
