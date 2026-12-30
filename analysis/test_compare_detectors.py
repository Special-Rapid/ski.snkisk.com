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
from test_android_motion import motion_zip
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
                self.assertEqual(result["reference_overlap"], {
                    "both": 2, "attitude_only": 0, "gravity_rate_only": 0, "neither": 0,
                    "attitude_misses_in_abstention": 0, "gravity_rate_misses_in_abstention": 0,
                })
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
                    expected["receipt_offset"] = dict(expected["confirmation_offset"], before_confirmation=0)
                    expected["receipt_delay"] = evaluate_turns.errors([0, 0])
                    expected["false_positive_timing"] = {
                        kind: dict(count=0, confirmation_at_or_after_end=0, receipt_only_at_or_after_end=0)
                        for kind in ("turns", "stationary", "walking", "lift", "handling")
                    }
                    self.assertEqual(result[name], {"detector": raw[0], "score": expected})
                    self.assertEqual(expected["detection"]["tp"], 2)
                    self.assertEqual(expected["reviewed_ns"], 1700 * MS)
        self.assertEqual(files, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_two_android_methods_and_both_timing_options(self):
        self.setup_record(recording())
        self.match_standalone(STREAM, "gyroscope")

    def test_equal_hit_counts_on_different_marks_in_separate_windows(self):
        times = list(range(0, 2000, 20))
        # Attitude reverses at 600 ms, rate at 1200 ms. Neither reverses at 1800 ms.
        sample = make({
            STREAM: data(times, angle=lambda t: -abs(t - 600) / 1000),
            "gravity": rows(times, lambda _: UP),
            "gyroscope": rows(times, lambda t: (0, 0, 1 if t < 1200 else -1)),
        })
        self.setup_record(sample, "0,1,turns,1\n1,2,turns,2\n", "0.6,left\n1.2,unknown\n1.8,right\n")
        result = self.invoke(timing="zero-crossing")
        self.assertEqual(result["reference_overlap"], {
            "both": 0, "attitude_only": 1, "gravity_rate_only": 1, "neither": 1,
            "attitude_misses_in_abstention": 0, "gravity_rate_misses_in_abstention": 0,
        })
        self.assertEqual(result["attitude"]["score"]["direction"]["accuracy_known_pairs"], 0)
        for method in ("attitude", "gravity_rate"):
            self.assertEqual(result[method]["score"]["detection"]["tp"], 1)

    def test_attitude_reversal_after_rate_stops_is_only_an_extra_prediction(self):
        times = list(range(0, 2000, 20))
        sample = make({
            STREAM: data(times),
            "gravity": rows(times, lambda _: UP),
            "gyroscope": rows(times, lambda t: (0, 0, signed(t) if t < 1200 else 0)),
        })
        self.setup_record(sample, "0,2,turns,1\n", "0.6,right\n")
        result = self.invoke()
        self.assertEqual(result["attitude"]["score"]["detection"]["fp"], 1)
        self.assertEqual(result["gravity_rate"]["score"]["detection"]["fp"], 0)
        self.assertEqual(result["reference_overlap"]["both"], 1)
        self.assertEqual(sum(result["reference_overlap"].values()), 1)

    def test_marks_during_abstention_can_match_nearby_predictions_in_the_same_window(self):
        event, window = evaluate_turns.Event, evaluate_turns.Window
        windows = [window(0, 100, "turns"), window(100, 200, "turns")]
        marks = [event(t, "left") for t in (25, 65, 100, 125)]
        withheld = [window(25, 65, "abstained"), window(100, 130, "abstained")]
        a, b = [], []
        # 20 can match 25. 99 cannot match 100 across a boundary. 65 is outside [25, 65).
        score = evaluate_turns.evaluate(windows, marks, [event(20, "left"), event(99, "right")],
                                        5, withheld, outcomes=a)
        evaluate_turns.evaluate(windows, marks, [], 5, withheld, outcomes=b)
        self.assertEqual(score["detector_abstention"]["reference_events_inside"], 3)
        self.assertEqual(score["detection"], evaluate_turns.detection(1, 1, 3))
        self.assertEqual(paired.reference_overlap(a, b), {
            "both": 0, "attitude_only": 1, "gravity_rate_only": 0, "neither": 3,
            "attitude_misses_in_abstention": 2, "gravity_rate_misses_in_abstention": 3,
        })
        for inconsistent in (b[:-1], b[::-1]):
            with self.assertRaises(ValueError):
                paired.reference_overlap(a, inconsistent)

    def test_motion_only_receipts_match_standard_across_a_pause_and_rate_change(self):
        times = list(range(0, 1600, 20)) + list(range(1800, 2000, 40))
        channels = {STREAM: data(times), "gravity": rows(times, lambda _: UP),
                    "gyroscope": rows(times, lambda t: (0, 0, signed(t)))}
        samples = {name: [(t // MS, t // MS + 4, " ".join(map(str, values))) for t, _, values in series]
                   for name, series in channels.items()}
        events = ("session_elapsed_ns,event\n1600000000,pause\n1800000000,resume\n"
                  "1800000000,rate_25hz\n")
        projection = motion_zip(samples=samples, events=events, end={"elapsed_ns": "2000000000"})
        self.setup_record(projection)
        standard = make({name: [(t, t + 4 * MS, values) for t, _, values in series]
                         for name, series in channels.items()})
        with ZipFile(standard, "a") as files:
            files.writestr("events.csv", events)
        original, labels = self.root / "standard.zip", self.root / "standard-review"
        original.write_bytes(standard.getvalue())
        with original.open("rb") as source:
            prepare_review.prepare(source, labels)
        for name in ("intervals.csv", "marks.csv"):
            (labels / name).write_bytes((self.review / name).read_bytes())
        with self.assertRaises(prepare_review.ReviewError):
            paired.compare(original, self.review, STREAM, "threshold", 150)
        for timing in ("threshold", "zero-crossing"):
            result = self.invoke(timing=timing)
            self.assertEqual(result, paired.compare(original, labels, STREAM, timing, 150))
            for method in ("attitude", "gravity_rate"):
                self.assertEqual(result[method]["score"]["receipt_delay"], evaluate_turns.errors([4 * MS] * 2))

    def test_verified_iphone_fixture(self):
        self.setup_record(recording(ios=True))
        self.match_standalone("attitude", "rotation-rate")

    def test_equal_time_gravity_and_later_gyro_delivery_without_future_lookahead(self):
        times = list(range(0, 2000, 20))
        gravity = [(t, t if t < 840 * MS else 34840 * MS, v) for t, _, v in rows(times, lambda _: UP)]
        rates = [(t, t if t <= 840 * MS else 36000 * MS, v)
                 for t, _, v in rows(times, lambda ms: (0, 0, signed(ms)))]
        attitude = [(t, t + 7 * MS, q) for t, _, q in data(times)]
        self.setup_record(make({STREAM: attitude, "gravity": gravity, "gyroscope": rates},
                               duration_ns=40000 * MS), intervals="0,40,turns,2\n")
        for timing in ("threshold", "zero-crossing"):
            # The 40 s recording ends with over 38 s without measurements.
            result = self.invoke(1, timing=timing)
            for key, delays in (("attitude", [7, 7]), ("gravity_rate", [34000, 34560])):
                self.assertEqual(result[key]["detector"]["gaps"], 1)
                score = result[key]["score"]
                self.assertEqual(score["detection"]["tp"], 2)
                self.assertEqual(score["confirmation_offset"]["mean_signed_ns"], 240 * MS)
                self.assertEqual(score["receipt_delay"], evaluate_turns.errors([x * MS for x in delays]))
                self.assertEqual(score["receipt_offset"], dict(
                    evaluate_turns.errors([(x + 240) * MS for x in delays]), outside_window=0, before_confirmation=0))

    def test_late_gravity_does_not_move_a_match_to_the_safety_stop(self):
        times = list(range(0, 2000, 20))
        gravity = [(t, max(t, 1500 * MS), v) for t, _, v in rows(times, lambda _: UP)]
        self.setup_record(make({STREAM: data(times), "gravity": gravity,
                                "gyroscope": rows(times, lambda t: (0, 0, signed(t)))}))
        result = self.invoke()
        score = result["gravity_rate"]["score"]
        self.assertEqual(score["confirmation_offset"]["count"], 2)
        self.assertEqual(score["receipt_offset"], dict(evaluate_turns.errors([]),
                                                      outside_window=2, before_confirmation=0))
        self.assertEqual(score["receipt_delay"], evaluate_turns.errors([]))
        self.assertEqual(result["attitude"]["score"]["receipt_offset"]["count"], 2)

    def test_early_attitude_receipt_preserves_the_detector_warning_and_matched_score(self):
        times = list(range(0, 2000, 20))
        attitude = [(t, max(0, t - MS), q) for t, _, q in data(times)]
        self.setup_record(make({STREAM: attitude, "gravity": rows(times, lambda _: UP),
                                "gyroscope": rows(times, lambda t: (0, 0, signed(t)))}))
        report = self.invoke(1)["attitude"]
        self.assertEqual(report["detector"]["early_receipts"], 99)
        score = report["score"]
        self.assertEqual(score["detection"]["tp"], 2)
        self.assertEqual(score["receipt_offset"], dict(evaluate_turns.errors([]),
                                                      outside_window=0, before_confirmation=2))
        self.assertEqual(score["receipt_delay"], evaluate_turns.errors([]))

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
        self.assertEqual(result["reference_overlap"], {
            "both": 1, "attitude_only": 1, "gravity_rate_only": 0, "neither": 0,
            "attitude_misses_in_abstention": 0, "gravity_rate_misses_in_abstention": 1,
        })
        self.assertEqual((a["receipt_delay"]["count"], b["receipt_delay"]["count"]), (2, 1))

    def test_negatives_exclusions_and_no_reference_events(self):
        self.setup_record(recording(pause=True), "0,1,walking,\n1,1.6,safety,\n", "")
        result = self.invoke()
        self.assertEqual(result["labels"]["pause_ns"], 200 * MS)
        self.assertEqual(set(result["reference_overlap"].values()), {0})
        for name in ("attitude", "gravity_rate"):
            score = result[name]["score"]
            self.assertEqual(score["reviewed_ns"], 1000 * MS)
            self.assertEqual(score["by_activity"]["walking"]["predictions"], 1)
            self.assertEqual(score["detection"]["fp"], 1)
            self.assertIsNone(score["detection"]["recall"])
            self.assertEqual(score["receipt_delay"], evaluate_turns.errors([]))
            self.assertEqual(score["receipt_offset"]["outside_window"], 0)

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
            def modify(*args, **kwargs):
                result = actual(*args, **kwargs)
                if args[1] == "gyroscope":
                    path.write_bytes(path.read_bytes() + b"\n")
                return result

            original = path.read_bytes()
            with patch.object(paired, "score", side_effect=modify):
                self.invoke(2)
            self.assertNotEqual(path.read_bytes(), original)
            path.write_bytes(original)
