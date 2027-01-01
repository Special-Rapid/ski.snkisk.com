"""Multiple synthetic runs with local keys. No recorded personal data."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile

import compare_detectors
import compare_runs as batch
import prepare_review
from test_android_motion import motion_zip
from test_check_quarter_turn import rewrite
from test_compare_detectors import recording
from test_gravity_turns import UP, rows, signed
from test_long_turns import standard
from test_replay import make, MS, PRIVATE
from test_turn_candidates import data, STREAM


def short_recording():
    ticks = list(range(0, 1000, 20))
    return make({STREAM: data(ticks), "gravity": rows(ticks, lambda _: UP),
                 "gyroscope": rows(ticks, lambda t: (0, 0, signed(t)))}, duration_ns=1000 * MS)


def delayed_recording():
    ticks = list(range(0, 2000, 20))

    def delayed(values):
        return [(t, min(t + 12 * MS, 2000 * MS), v) for t, _, v in values]

    return make({STREAM: delayed(data(ticks)), "gravity": delayed(rows(ticks, lambda _: UP)),
                 "gyroscope": rows(ticks, lambda t: (0, 0, signed(t)))})


class Runs(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.keys = []

    def run_input(self, source, *, session=None, windows="0,2,turns,2\n", marks="0.6,right\n1.2,left\n"):
        key = f"private_{len(self.keys)}"
        self.keys.append(key)
        path, review = self.root / (key + ".zip"), self.root / key
        with ZipFile(source) as original, ZipFile(path, "x", compression=ZIP_STORED) as out:
            for member in original.infolist():
                out.writestr(member, original.read(member).replace(PRIVATE.encode(), (session or key).encode()))
        with path.open("rb") as handle:
            prepare_review.prepare(handle, review)
        for name, text in [("intervals.csv", windows), ("marks.csv", marks)]:
            with (review / name).open("a") as target:
                target.write(text)
        return key, path, review

    def invoke(self, *runs, expected=0, tuning=(), attitude=STREAM, extra=()):
        args = ["--gravity-rate-only"] if attitude is None else ["--attitude", attitude]
        args += ["--timing", "zero-crossing", "--tolerance-ms", "150"]
        for key, path, review in runs:
            args += ["--run", key, str(path), str(review)]
        for key, path in tuning:
            args += ["--tuning", key, str(path)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = batch.main(args + list(extra))
        self.assertEqual(expected, status, err.getvalue())
        for token in [PRIVATE, str(self.root), ".zip", "session_id", "source.txt", *self.keys]:
            self.assertNotIn(token, out.getvalue() + err.getvalue())
        if status > 1:
            self.assertEqual("", out.getvalue())
            self.assertNotEqual("", err.getvalue())
            return
        self.assertEqual("", err.getvalue())
        return json.loads(out.getvalue())

    def test_groups_coincide_with_separate_batches_without_rerunning_detection(self):
        full = self.run_input(recording())
        short = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        sparse = self.run_input(recording(sparse=True), windows="0.5,0.8,walking,\n", marks="")
        grouped = ["--group", short[0], full[0], "--group", sparse[0]]
        original = self.invoke(full, sparse, short, expected=1)
        self.assertNotIn("groups", original)
        with patch.object(compare_detectors, "compare", wraps=compare_detectors.compare) as detect:
            combined = self.invoke(full, sparse, short, expected=1, extra=grouped)
            self.assertEqual(detect.call_count, 3)
        first, second = combined.pop("groups")
        self.assertEqual(combined, original)
        for number, (group, expected) in enumerate([
                (first, self.invoke(short, full)), (second, self.invoke(sparse, expected=1))], 1):
            for key in ("format", "tuning_excluded", "timing", "tolerance_ms"):
                expected.pop(key)
            self.assertEqual(group, dict(expected, number=number))
        self.assertFalse(first["review"])
        self.assertTrue(second["review"])
        score = second["gravity_rate"]["score"]
        self.assertEqual(score["by_activity"]["walking"]["detector_coverage"]["fraction_abstained"], 1)
        self.assertIsNone(score["detection"]["recall"])

    def test_rate_only_groups_keep_assignment_when_run_order_changes(self):
        a = self.run_input(recording())
        b = self.run_input(short_recording(), windows="0,1,walking,\n", marks="")
        extra = ["--group", b[0], "--group", a[0]]
        result = self.invoke(a, b, attitude=None, extra=extra)
        self.assertEqual(result, self.invoke(b, a, attitude=None, extra=extra))
        first, second = result["groups"]
        self.assertEqual(first["gravity_rate"], self.invoke(b, attitude=None)["gravity_rate"])
        self.assertEqual(second["gravity_rate"], self.invoke(a, attitude=None)["gravity_rate"])
        self.assertNotIn("attitude", first)
        self.assertNotIn("reference_overlap", second)

    def test_iphone_groups_without_an_attitude_direction(self):
        def change_rate(files):
            lines = files["rotation-rate.csv"].splitlines()
            lines[-1] = lines[-1].rsplit(",", 1)[0] + ",0 0 0.01"
            files["rotation-rate.csv"] = "\n".join(lines) + "\n"

        a = self.run_input(recording(ios=True, direction="unknown"))
        b = self.run_input(rewrite(recording(ios=True), change_rate))
        output = self.invoke(a, b, attitude=None, extra=["--group", b[0], "--group", a[0]])
        self.assertEqual(output["mode"], "gravity_rate_only")
        self.assertEqual(len(output["groups"]), 2)
        for number, run in enumerate((b, a), 1):
            group = output["groups"][number - 1]
            self.assertEqual(group["number"], number)
            self.assertEqual(group["gravity_rate"], self.invoke(run, attitude=None)["gravity_rate"])
            self.assertNotIn("attitude", group)
            self.assertNotIn("reference_overlap", group)

    def test_group_assignment_must_cover_only_scored_keys_exactly_once(self):
        a = self.run_input(recording())
        b = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        tuning = self.run_input(recording(sparse=True))
        for args in ([a[0]], [a[0], a[0]], [a[0], "--group", a[0]], [a[0], "absent"],
                     [a[0], b[0], tuning[0]], [a[0], b[0], "--group", a[0]]):
            with self.subTest(args=args), patch.object(batch, "fingerprint") as read:
                self.invoke(a, b, tuning=[tuning[:2]], expected=2, extra=["--group", *args])
                read.assert_not_called()
        answer = self.invoke(a, b, tuning=[tuning[:2]], extra=["--group", a[0], b[0]])
        self.assertEqual(answer["tuning_excluded"], 1)
        self.assertEqual(answer["groups"][0]["recordings"], 2)

    def test_groups_share_duplicate_checks_and_processing_limits(self):
        a = self.run_input(recording())
        duplicate = self.run_input(recording())
        b = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        args = ["--group", a[0], "--group", b[0]]
        self.invoke(a, duplicate, expected=2, extra=["--group", a[0], "--group", duplicate[0]])
        self.invoke(a, b, expected=2, tuning=[duplicate[:2]], extra=args)
        with patch.object(batch, "MAX_RECORDINGS", 1):
            self.invoke(a, b, expected=2, extra=args)
        with patch.object(batch, "MAX_COMPRESSED", max(a[1].stat().st_size, b[1].stat().st_size)):
            self.invoke(a, b, expected=2, extra=args)

    def test_single_matches_detector_scores_including_withheld_and_unknown(self):
        run = self.run_input(recording(sparse=True), marks="0.6,unknown\n1.2,left\n")
        result = self.invoke(run, expected=1)
        original = compare_detectors.compare(*run[1:], STREAM, "zero-crossing", 150)
        self.assertEqual(original["reference_overlap"], result["reference_overlap"])
        for key in ("attitude", "gravity_rate"):
            score = original[key]["score"]
            for field in ("evaluation_version", "algorithm", "tolerance_ms"):
                del score[field]
            self.assertEqual(score, result[key]["score"])
        self.assertEqual(1, result["gravity_rate"]["recordings_needing_review"])
        self.assertEqual(0, result["attitude"]["recordings_needing_review"])

    def test_weight_counts_not_session_percentages_and_do_not_bridge_runs(self):
        first = self.run_input(recording())
        second = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.1,unknown\n")
        result = self.invoke(first, second)
        self.assertEqual(result, self.invoke(second, first))
        self.assertEqual(2, result["recordings"])
        self.assertEqual(result["reference_overlap"], {
            "both": 2, "attitude_only": 0, "gravity_rate_only": 0, "neither": 1,
            "attitude_misses_in_abstention": 0, "gravity_rate_misses_in_abstention": 0,
        })
        for method in ("attitude", "gravity_rate"):
            score = result[method]["score"]
            self.assertEqual(3_000 * MS, score["reviewed_ns"])
            self.assertEqual(2 / 3, score["detection"]["recall"])
            self.assertEqual(2 / 3, score["detection"]["precision"])
            self.assertEqual(2, score["transition_error"]["count"])
            self.assertEqual(1, score["interval_error"]["count"])
            self.assertEqual(2, score["direction"]["known_pairs"])
            self.assertEqual(1, score["detection"]["fn"])
            self.assertIsNone(score["by_activity"]["lift"]["false_positives_per_minute"])

    def test_activity_exposure_safety_and_empty_denominators(self):
        first = self.run_input(recording(pause=True),
                               windows="0,1.3,walking,\n1.3,1.6,safety,\n1.8,2,lift,\n", marks="")
        second = self.run_input(short_recording(), windows="0,0.2,walking,\n0.2,1,safety,\n", marks="")
        for key, result in self.invoke(first, second).items():
            if key not in ("attitude", "gravity_rate"):
                continue
            score = result["score"]
            self.assertEqual(1_700 * MS, score["reviewed_ns"])
            self.assertEqual(2, score["detection"]["fp"])
            self.assertEqual(80, score["by_activity"]["walking"]["false_positives_per_minute"])
            self.assertEqual(1, score["by_activity"]["safety"]["predictions"])
            self.assertEqual(200 * MS, score["by_activity"]["pause"]["duration_ns"])
            self.assertIsNone(score["detection"]["recall"])
            self.assertIsNone(score["direction"]["accuracy_including_withheld"])
            self.assertIsNone(score["interval_error"]["mean_absolute_ns"])

    def test_same_run_id_same_session_id_or_reexport_do_not_count_twice(self):
        first = self.run_input(recording())
        other = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        duplicate = self.run_input(recording())
        same_session = self.run_input(recording(sparse=True), session=first[0])
        same_run = (first[0], *other[1:])
        for repeated in (first, same_session, duplicate, same_run, ("other", *first[1:])):
            self.invoke(first, repeated, expected=2)
            self.invoke(first, expected=2, tuning=[repeated[:2]])
        result = self.invoke(first, tuning=[other[:2]])
        self.assertEqual(1, result["tuning_excluded"])
        self.assertEqual(1, result["recordings"])
        self.assertEqual(2, result["gravity_rate"]["score"]["reference_events"])

    def standard_run(self, change=None, **options):
        return self.run_input(standard(change), windows="0,1.5,turns,2\n1.5,1.6,safety,\n1.8,2,lift,\n", **options)

    @staticmethod
    def other_motion(files):
        files["gyroscope.csv"] = files["gyroscope.csv"].replace(",ok,0 0 1", ",ok,0 0 1.1", 1)

    def test_long_android_uses_same_scores_and_only_evaluates_reviewed_inputs(self):
        first, other = self.standard_run(), self.standard_run(self.other_motion)
        regular = self.invoke(first, other)
        extra = ["--long-android"]
        self.assertEqual(regular, self.invoke(first, other, extra=extra))
        with patch.object(batch.waveform, "MAX_EXPANDED", 1):
            self.invoke(first, other, expected=2)
            self.assertEqual(regular, self.invoke(first, other, extra=extra))
        single = self.invoke(first)
        trial = self.invoke(first, tuning=[other[:2]], extra=extra)
        self.assertEqual(dict(single, tuning_excluded=1), trial)
        self.assertEqual(4, regular["reference_overlap"]["both"])
        self.assertEqual(2, trial["reference_overlap"]["both"])
        for method in ("attitude", "gravity_rate"):
            self.assertEqual(4, regular[method]["score"]["detection"]["tp"])
            self.assertEqual(2, trial[method]["score"]["detection"]["tp"])

    def test_long_android_checks_reexports_and_tuning_rows_to_the_end(self):
        first = self.standard_run()
        extra = ["--long-android"]
        same_key = (first[0], *self.standard_run(self.other_motion)[1:])
        same_id = self.standard_run(self.other_motion, session=first[0])
        for repeated in (same_key, same_id, self.standard_run()):
            self.invoke(first, repeated, extra=extra, expected=2)
            self.invoke(first, tuning=[repeated[:2]], extra=extra, expected=2)
        for name in (STREAM, "gravity", "gyroscope"):
            def shorten(files):
                self.other_motion(files)
                rows = files[name + ".csv"].splitlines(keepends=True)
                files[name + ".csv"] = "".join(rows[:-1])

            short = self.standard_run(shorten)
            self.invoke(first, short, extra=extra, expected=2)
            self.invoke(first, tuning=[short[:2]], extra=extra, expected=2)
        phone = self.run_input(recording(ios=True))
        self.invoke(phone, attitude="attitude", extra=extra, expected=2)

    def test_long_limits_include_tuning_and_each_detectors_inputs(self):
        first, other = self.standard_run(), self.standard_run(self.other_motion)
        args = dict(extra=["--long-android"], tuning=[other[:2]])
        with patch.object(batch, "MAX_ROWS", 540), patch.object(batch.waveform, "MAX_ROWS", 180):
            self.invoke(first, **args)
        for module, field, size in [(batch, "MAX_ROWS", 539), (batch.waveform, "MAX_ROWS", 179),
                                    (batch, "MAX_RECORDINGS", 1), (batch, "MAX_EXPANDED", 1),
                                    (batch, "MAX_COMPRESSED", other[1].stat().st_size)]:
            with patch.object(module, field, size):
                self.invoke(first, expected=2, **args)

    def test_batch_passes_the_same_deadline_to_preparation_and_both_detectors(self):
        first = self.standard_run()
        detect = compare_detectors.turn_candidates
        with patch.object(batch.time, "monotonic", return_value=40), patch.object(batch, "MAX_SECONDS", 20), \
                patch.object(prepare_review, "prepare", wraps=prepare_review.prepare) as prepare, \
                patch.object(detect, "detect", wraps=detect.detect) as run:
            self.invoke(first, extra=["--long-android"])
        self.assertEqual([60], [call.kwargs["deadline"] for call in prepare.call_args_list])
        self.assertEqual([60, 60], [call.kwargs["deadline"] for call in run.call_args_list])

    def test_expiry_or_tuning_change_during_evaluation_cancels_the_summary(self):
        first, other = self.standard_run(), self.standard_run(self.other_motion)
        original = prepare_review.prepare
        for change in ("expire", "replace"):
            now = [0]

            def modify(*args, **kwargs):
                result = original(*args, **kwargs)
                if change == "expire":
                    now[0] = batch.MAX_SECONDS + 1
                else:
                    other[1].write_bytes(first[1].read_bytes())
                return result

            with patch.object(batch.time, "monotonic", side_effect=lambda: now[0]), \
                    patch.object(prepare_review, "prepare", side_effect=modify) as call:
                self.invoke(first, tuning=[other[:2]], extra=["--long-android"], expected=2)
                call.assert_called_once()

    def test_explicit_mode_evaluates_unknown_iphone_direction_without_changing_dual_mode(self):
        known = self.run_input(recording(ios=True))
        unknown = self.run_input(recording(ios=True, direction="unknown"))
        paired = self.invoke(known, attitude="attitude")
        self.invoke(unknown, attitude="attitude", expected=2)
        single = self.invoke(unknown, attitude=None)
        self.assertEqual(single, self.invoke(known, attitude=None))
        paired.pop("attitude")
        self.assertEqual(2, paired.pop("reference_overlap")["both"])
        self.assertNotIn("reference_overlap", single)
        self.assertEqual(dict(paired, format=2, mode="gravity_rate_only"), single)
        self.assertNotIn("attitude", single)
        self.assertEqual(2, single["gravity_rate"]["score"]["receipt_delay"]["count"])
        for args in ([], ["--gravity-rate-only", "--attitude", "attitude"]):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ex:
                batch.main(["--tolerance-ms", "150", "--run", *map(str, known), *args])
            self.assertEqual(2, ex.exception.code)
            self.assertEqual("", out.getvalue())
            self.assertNotIn(str(self.root), err.getvalue())
        with self.assertRaises(ValueError):
            batch.compare([unknown], [], None, "threshold", 150)

    def test_iphone_reported_intervals_do_not_replace_labels_or_make_a_new_run(self):
        def report(files):
            metadata = json.loads(files["metadata.json"])
            files["metadata.json"] = json.dumps(dict(metadata, schema=8, requested_hz=50, reported_intervals=1))
            end = json.loads(files["end.json"])
            files["end.json"] = json.dumps(dict(end, excluded_before_start=0, timing_warnings=0))
            files["reported-intervals.json"] = json.dumps({
                "schema": 1, "session_id": PRIVATE, "duration_ns": end["elapsed_ns"],
                "method": "self_report_after_recording",
                "current": [{"start_ns": "0", "end_ns": end["elapsed_ns"], "kind": "walking", "confidence": "low"}]})

        source = recording(ios=True, direction="unknown")
        reported = self.run_input(rewrite(source, report), session=str(uuid4()))
        original = self.run_input(recording(ios=True))
        self.assertEqual(self.invoke(original, attitude=None), self.invoke(reported, attitude=None))
        self.invoke(original, reported, attitude=None, expected=2)
        self.invoke(reported, tuning=[original[:2]], attitude=None, expected=2)
        self.invoke((reported[0], reported[1], original[2]), attitude=None, expected=2)

    def test_only_selected_streams_define_rate_overlap_and_frame_checks(self):
        def changed_attitude(files):
            lines = files["attitude.csv"].splitlines()
            lines[1] = lines[1].rsplit(",", 1)[0] + ",0.6 0 0 0.8"
            files["attitude.csv"] = "\n".join(lines) + "\n"

        first = self.run_input(recording(ios=True))
        changed = self.run_input(rewrite(recording(ios=True), changed_attitude))
        self.invoke(first, changed, expected=2, attitude=None)
        self.invoke(first, tuning=[changed[:2]], expected=2, attitude=None)
        for index in (3, 4):
            def skew(files):
                lines = files["rotation-rate.csv"].splitlines()
                fields = lines[-1].split(",")
                fields[index] = str(int(fields[index]) + 1)
                lines[-1] = ",".join(fields)
                files["rotation-rate.csv"] = "\n".join(lines) + "\n"

            bad = self.run_input(rewrite(recording(ios=True, direction="unknown"), skew))
            self.invoke(bad, attitude=None, expected=2)
            self.invoke(first, tuning=[bad[:2]], attitude=None, expected=2)
        android = self.run_input(recording())
        self.invoke(android, first, attitude=None, expected=2)
        self.invoke(self.run_input(recording(missing=True)), attitude=None, expected=2)

    def test_rate_only_uses_android_motion_without_an_attitude_and_keeps_pauses(self):
        times = list(range(0, 1600, 20)) + list(range(1800, 2000, 40))
        channels = {"gravity": rows(times, lambda _: UP), "gyroscope": rows(times, lambda t: (0, 0, signed(t)))}
        samples = {name: [(t // MS, t // MS + 4, " ".join(map(str, values))) for t, _, values in series]
                   for name, series in channels.items()}
        events = "session_elapsed_ns,event\n1600000000,pause\n1800000000,resume\n1800000000,rate_25hz\n"
        source = motion_zip(samples=samples, events=events, end={"elapsed_ns": "2000000000"})
        trial = self.run_input(source, windows="0,1.6,turns,2\n1.8,2,safety,\n")
        self.invoke(trial, expected=2)
        report = self.invoke(trial, attitude=None)
        score = report["gravity_rate"]["score"]
        self.assertEqual(200 * MS, score["by_activity"]["pause"]["duration_ns"])
        self.assertEqual(200 * MS, score["by_activity"]["safety"]["duration_ns"])
        self.assertEqual(2, score["receipt_delay"]["count"])
        self.assertEqual(4 * MS, score["receipt_delay"]["mean_signed_ns"])
        self.invoke(trial, attitude=None, extra=["--long-android"], expected=2)

    def test_rate_only_does_not_confirm_across_a_pause(self):
        times = list(range(0, 700, 20)) + list(range(900, 1000, 40))
        samples = {"gravity": [(t, t + 4, "0 0 9.8") for t in times],
                   "gyroscope": [(t, t + 4, f"0 0 {signed(t)}") for t in times]}
        trial = self.run_input(motion_zip(samples=samples), windows="0,0.7,turns,1\n0.9,1,safety,\n",
                               marks="0.6,right\n")
        score = self.invoke(trial, attitude=None)["gravity_rate"]["score"]
        self.assertEqual(1, score["detection"]["fn"])
        self.assertIsNone(score["receipt_delay"]["mean_signed_ns"])

    def test_rate_only_preserves_batch_limits_withheld_intervals_and_warnings(self):
        first = self.run_input(recording(sparse=True))
        second = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        comparison = self.invoke(first, second, expected=1)
        rate = self.invoke(first, second, attitude=None, expected=1)
        self.assertTrue(rate["review"])
        self.assertEqual(comparison["gravity_rate"], rate["gravity_rate"])
        long = self.standard_run()
        other = self.standard_run(self.other_motion)
        with patch.object(batch, "MAX_ROWS", 360):
            result = self.invoke(long, tuning=[other[:2]], attitude=None, extra=["--long-android"])
            self.assertEqual(1, result["tuning_excluded"])
            self.assertEqual(self.invoke(long, attitude=None)["gravity_rate"], result["gravity_rate"])
        with patch.object(batch, "MAX_ROWS", 359):
            self.invoke(long, tuning=[other[:2]], attitude=None, extra=["--long-android"], expected=2)

    def test_rate_only_requires_an_unchanged_review_when_scoring_finishes(self):
        trial = self.run_input(recording(ios=True, direction="unknown"))
        original = compare_detectors.score

        def change_review(*args, **kwargs):
            result = original(*args, **kwargs)
            (trial[2] / "marks.csv").write_text("time_s,direction\n")
            return result

        with patch.object(compare_detectors, "score", side_effect=change_review) as score:
            self.invoke(trial, attitude=None, expected=2)
            score.assert_called_once()
            self.assertEqual("rotation-rate", score.call_args.args[1])
            self.assertFalse(score.call_args.args[4].exists())

    def test_reissued_iphone_id_is_not_an_independent_run(self):
        first = self.run_input(recording(ios=True))
        again = self.run_input(recording(ios=True))
        unknown = self.run_input(recording(ios=True, direction="unknown"))
        self.assertEqual(1, self.invoke(first, attitude="attitude")["recordings"])
        self.invoke(first, again, attitude="attitude", expected=2)
        self.invoke(unknown, attitude="attitude", expected=2)

    def test_failure_of_one_input_or_changes_in_previous_inputs_cancel_the_batch(self):
        first = self.run_input(recording())
        second = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        self.invoke(first, (second[0], second[1], first[2]), expected=2)
        self.invoke(first, self.run_input(recording(missing=True)), expected=2)
        original = compare_detectors.compare
        for path in (first[2] / "marks.csv", first[1]):
            saved = path.read_bytes()

            def modify(*args, **kwargs):
                result = original(*args, **kwargs)
                if args[0] == second[1]:
                    path.write_bytes(saved + b"\n")
                return result

            with patch.object(batch.compare_detectors, "compare", side_effect=modify):
                self.invoke(first, second, expected=2)
            path.write_bytes(saved)

    def test_total_limits_and_invalid_keys(self):
        first = self.run_input(recording())
        second = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        for kind, bound in [("MAX_RECORDINGS", 1), ("MAX_COMPRESSED", first[1].stat().st_size),
                            ("MAX_EXPANDED", 1), ("MAX_ROWS", 300), ("MAX_SECONDS", -1)]:
            with patch.object(batch, kind, bound):
                self.invoke(first, second, expected=2)
        self.invoke(("Bad!", *first[1:]), expected=2)
        self.invoke(first, expected=2, extra=["--tolerance-ms", "5001"])
        with patch.object(batch, "fingerprint", side_effect=KeyboardInterrupt):
            self.invoke(first, expected=130)

    def test_entire_window_withheld_counts_the_missed_reference(self):
        trial = self.run_input(recording(sparse=True), windows="0.50,0.80,turns,1\n", marks="0.6,right\n")
        score = self.invoke(trial, expected=1)["gravity_rate"]["score"]
        self.assertEqual(1, score["detection"]["fn"])
        self.assertEqual(0, score["detection"]["recall"])
        self.assertEqual(1, score["detector_abstention"]["fraction_of_reviewed"])
        self.assertEqual(1, score["detector_abstention"]["reference_events_inside"])
        self.assertIsNone(score["transition_error"]["max_absolute_ns"])

    def test_activity_coverage_weights_nanoseconds_across_runs_and_keeps_detectors_separate(self):
        first = self.run_input(recording(sparse=True), windows="0.5,0.8,walking,\n", marks="")
        second = self.run_input(short_recording(), windows="0,1,walking,\n", marks="")
        batch_result = self.invoke(first, second, expected=1)
        for method in ("attitude", "gravity_rate"):
            score = batch_result[method]["score"]
            walking = score["by_activity"]["walking"]
            self.assertEqual(walking["duration_ns"], 1300 * MS)
            withheld = score["detector_abstention"]["reviewed_ns"]
            self.assertEqual(walking["detector_coverage"], {
                "abstained_ns": withheld, "non_abstained_ns": 1300 * MS - withheld,
                "fraction_abstained": withheld / (1300 * MS),
            })
            self.assertIsNone(score["by_activity"]["turns"]["detector_coverage"]["fraction_abstained"])
        self.assertGreater(batch_result["gravity_rate"]["score"]["detector_abstention"]["reviewed_ns"],
                           batch_result["attitude"]["score"]["detector_abstention"]["reviewed_ns"])

    def test_exact_timing_errors_use_matched_counts_and_only_adjacent_transitions(self):
        first = self.run_input(recording(), marks="0.565,right\n1.25,left\n")
        second = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.58,right\n")
        combined = self.invoke(first, second)
        individual = [compare_detectors.compare(*r[1:], STREAM, "zero-crossing", 150, keep_sums=True)
                      for r in (first, second)]
        for key in ("attitude", "gravity_rate"):
            score = combined[key]["score"]
            for metric in ("transition_error", "interval_error", "confirmation_offset",
                           "receipt_offset", "receipt_delay"):
                self.assertNotIn("signed_sum_ns", score[metric])
                summaries = [r[key]["score"][metric] for r in individual]
                count = sum(s["count"] for s in summaries)
                self.assertEqual(count, score[metric]["count"])
                for kind in ("absolute", "signed"):
                    total = sum(s[kind + "_sum_ns"] for s in summaries)
                    self.assertEqual(total / count, score[metric]["mean_" + kind + "_ns"])

    def test_false_positive_timing_adds_separate_recordings_without_reclassifying_events(self):
        # Both confirm at 840 ms. The first receipt is exactly on the 852 ms boundary.
        first = self.run_input(delayed_recording(), windows="0,0.852,handling,\n0.852,2,safety,\n", marks="")
        second = self.run_input(short_recording(), windows="0,0.7,handling,\n", marks="")
        both = self.invoke(first, second)
        self.assertEqual(both["gravity_rate"], self.invoke(second, first, attitude=None)["gravity_rate"])
        for method in ("attitude", "gravity_rate"):
            score = both[method]["score"]
            self.assertEqual(score["detection"]["fp"], 2)
            self.assertEqual(score["confirmation_offset"]["outside_window"], 0)
            self.assertEqual(score["by_activity"]["safety"]["predictions"], 1)
            self.assertEqual(score["false_positive_timing"]["handling"], {
                "count": 2, "confirmation_at_or_after_end": 1, "receipt_only_at_or_after_end": 1,
            })

    def test_outside_window_confirmations_stay_separate_across_runs(self):
        first = self.run_input(recording(), windows="0,0.7,turns,1\n0.7,1,safety,\n1,2,turns,1\n")
        second = self.run_input(short_recording(), windows="0,0.7,turns,1\n", marks="0.6,right\n")
        together = self.invoke(first, second)
        for method in ("attitude", "gravity_rate"):
            score = together[method]["score"]
            self.assertEqual(score["detection"]["tp"], 3)
            result = score["confirmation_offset"]
            self.assertEqual((result["count"], result["outside_window"]), (1, 2))
            self.assertEqual(result["mean_signed_ns"], result["max_absolute_ns"])
            self.assertNotIn("signed_sum_ns", result)
            self.assertEqual(score["receipt_offset"], dict(result, before_confirmation=0))
            self.assertEqual(score["receipt_delay"]["count"], 1)

    def test_delivery_averages_weight_matches_and_reset_between_recordings(self):
        first = self.run_input(delayed_recording())
        second = self.run_input(short_recording(), windows="0,1,turns,1\n", marks="0.6,right\n")
        combined = self.invoke(first, second)
        for method in ("attitude", "gravity_rate"):
            score = combined[method]["score"]
            self.assertEqual(score["receipt_delay"]["count"], 3)
            self.assertEqual(score["receipt_delay"]["mean_signed_ns"], 8 * MS)
            self.assertEqual(score["receipt_delay"]["max_absolute_ns"], 12 * MS)
            self.assertEqual(score["receipt_offset"]["mean_absolute_ns"], 248 * MS)

    def test_same_readings_with_other_id_and_reversed_quaternion_signs(self):
        first = self.run_input(recording())
        ticks = list(range(0, 2000, 20))
        changed = make({STREAM: data(ticks, flip=True), "gravity": rows(ticks, lambda _: UP),
                        "gyroscope": rows(ticks, lambda t: (0, 0, signed(t)))})
        again = self.run_input(changed)
        self.invoke(first, again, expected=2)
