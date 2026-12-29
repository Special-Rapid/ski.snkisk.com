"""Use independent turning times to check paired offline evaluations."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import compare_detectors as paired
import evaluate_turns
import prepare_review
from replay import TimelineError
from test_gravity_turns import UP, rows, signed
from test_replay import make, MS, PRIVATE
from test_turn_candidates import STREAM, data, relative_ios
import turn_candidates


def recording(*, ios=False, direction="device_to_reference", sparse=False, missing=False, pause=False):
    times = [ms for ms in range(0, 2000, 20) if not (pause and 1600 <= ms < 1800)]
    rates = rows(times, lambda t: (0, 0, signed(t)))
    if ios:
        return relative_ios(data(times, flip=True), direction, {
            "rotation-rate": [v for _, _, v in rates], "gravity": [(0, 0, -1)] * len(times),
        })
    if sparse:
        rates = [row for row in rates if not 400 * MS <= row[0] < 900 * MS]
    channels = {STREAM: data(times), "gyroscope": rates}
    if not missing:
        channels["gravity"] = rows(times, lambda t: UP)
    result = make(channels)
    if pause:
        with ZipFile(result, "a") as logs:
            logs.writestr("events.csv", "session_elapsed_ns,event\n1600000000,pause\n1800000000,resume\n")
        result.seek(0)
    return result


class DetectorComparison(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive, self.review = self.root / "private.zip", self.root / "personal"

    def setup_record(self, sample, intervals="0,1.5,turns,2\n1.5,1.6,safety,\n1.8,2,lift,\n",
                     marks="0.6,right\n1.2,left\n"):
        self.archive.write_bytes(sample.getvalue())
        prepare_review.prepare(sample, self.review)
        for file, content in [("intervals.csv", intervals), ("marks.csv", marks)]:
            with (self.review / file).open("a") as target:
                target.write(content)

    def invoke(self, expected=0, stream=STREAM, timing="threshold", tolerance="150"):
        args = [str(self.archive), "--review", str(self.review), "--attitude", stream,
                "--timing", timing, "--tolerance-ms", tolerance]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(paired.main(args), expected, err.getvalue())
        for token in (str(self.root), "private.zip", "personal", PRIVATE):
            self.assertNotIn(token, out.getvalue() + err.getvalue())
        if expected == 2:
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue())
            return
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def match_standalone(self, stream, rate):
        files = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with TemporaryDirectory() as temp, self.archive.open("rb") as source:
            work = Path(temp)
            verified = work / "verified"
            labels = prepare_review.prepare(source, verified, self.review)
            for timing in ("threshold", "zero-crossing"):
                result = self.invoke(stream=stream, timing=timing)
                self.assertEqual(result["labels"], labels)
                self.assertEqual(labels["safety_ns"], 100 * MS)
                for name, channel in (("attitude", stream), ("gravity_rate", rate)):
                    raw = turn_candidates.detect(source, channel, timing)
                    output = work / (name + timing)
                    turn_candidates.save(output, *raw)
                    expected = evaluate_turns.compare(
                        verified / "windows.csv", verified / "reference.csv", output / "predictions.csv",
                        raw[0]["algorithm"], 150, output / "unavailable.csv",
                    )
                    self.assertNotIn("confirmation_offset", expected)
                    offsets = [event.confirmed_ns - reference * MS
                               for event, reference in zip(raw[1], (600, 1200))]
                    expected["confirmation_offset"] = dict(evaluate_turns.errors(offsets), outside_window=0)
                    self.assertEqual(result[name], {"detector": raw[0], "score": expected})
                    self.assertEqual(expected["detection"]["tp"], 2)
                    self.assertEqual(expected["reviewed_ns"], 1700 * MS)
        self.assertEqual(files, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_two_android_methods_and_both_timing_options(self):
        self.setup_record(recording())
        self.match_standalone(STREAM, "gyroscope")

    def test_verified_iphone_fixture(self):
        self.setup_record(recording(ios=True))
        self.match_standalone("attitude", "rotation-rate")

    def test_gap_keeps_reference_events_in_both_denominators(self):
        self.setup_record(recording(sparse=True))
        result = self.invoke(1)
        a, b = (result[k]["score"] for k in ("attitude", "gravity_rate"))
        self.assertEqual((a["reference_events"], b["reference_events"]), (2, 2))
        # Both streams end one step before the stop. Only the rate has a 380–900 ms gap.
        self.assertEqual(a["detector_abstention"]["reviewed_ns"], 20 * MS)
        self.assertEqual(b["detector_abstention"]["reviewed_ns"], 540 * MS)
        self.assertEqual(b["detector_abstention"]["reference_events_inside"], 1)
        self.assertEqual(b["detection"]["fn"], 1)

    def test_negatives_exclusions_and_no_reference_events(self):
        self.setup_record(recording(pause=True), "0,1,walking,\n1,1.6,safety,\n", "")
        result = self.invoke()
        self.assertEqual(result["labels"]["pause_ns"], 200 * MS)
        for name in ("attitude", "gravity_rate"):
            score = result[name]["score"]
            self.assertEqual(score["reviewed_ns"], 1000 * MS)
            self.assertEqual(score["by_activity"]["walking"]["predictions"], 1)
            self.assertEqual(score["detection"]["fp"], 1)
            self.assertIsNone(score["detection"]["recall"])

    def test_unknown_iphone_attitude_and_unavailable_rate_input(self):
        self.setup_record(recording(ios=True, direction="unknown"))
        self.invoke(2, stream="attitude")
        self.review = self.root / "second"
        self.setup_record(recording(missing=True))
        self.invoke(2)

    def test_unconfirmed_labels_or_same_duration_other_bytes_do_not_compare(self):
        self.setup_record(recording(), "", "")
        self.invoke(2)
        (self.review / "intervals.csv").write_text("start_s,end_s,kind,turn_count\n0,2,turns,0\n")
        self.archive.write_bytes(recording(sparse=True).getvalue())
        self.invoke(2)

    def test_failed_second_detector_or_changed_inputs_emit_no_partial_result(self):
        self.setup_record(recording())
        self.invoke(2, tolerance="5001")
        with patch.object(paired, "score", side_effect=[{"detector": {"platform": "Android SensorEvent"}},
                                                       TimelineError("personal")]):
            self.invoke(2)
        actual = paired.score
        for path in (self.review / "marks.csv", self.archive):
            def modify(*args):
                result = actual(*args)
                if args[1] == "gyroscope":
                    path.write_bytes(path.read_bytes() + b"\n")
                return result

            original = path.read_bytes()
            with patch.object(paired, "score", side_effect=modify):
                self.invoke(2)
            path.write_bytes(original)
