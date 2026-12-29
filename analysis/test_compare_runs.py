"""Multiple synthetic runs with local keys. No recorded personal data."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

import compare_detectors
import compare_runs as batch
import prepare_review
from test_compare_detectors import recording
from test_gravity_turns import UP, rows, signed
from test_long_turns import standard
from test_replay import make, MS, PRIVATE
from test_turn_candidates import data, STREAM


def short_recording():
    ticks = list(range(0, 1000, 20))
    return make({STREAM: data(ticks), "gravity": rows(ticks, lambda _: UP),
                 "gyroscope": rows(ticks, lambda t: (0, 0, signed(t)))}, duration_ns=1000 * MS)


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
            for name in original.namelist():
                out.writestr(name, original.read(name).replace(PRIVATE.encode(), (session or key).encode()))
        with path.open("rb") as handle:
            prepare_review.prepare(handle, review)
        for name, text in [("intervals.csv", windows), ("marks.csv", marks)]:
            with (review / name).open("a") as target:
                target.write(text)
        return key, path, review

    def invoke(self, *runs, expected=0, tuning=(), attitude=STREAM, extra=()):
        args = ["--attitude", attitude, "--timing", "zero-crossing", "--tolerance-ms", "150"]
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

    def test_single_matches_detector_scores_including_withheld_and_unknown(self):
        run = self.run_input(recording(sparse=True), marks="0.6,unknown\n1.2,left\n")
        result = self.invoke(run, expected=1)
        original = compare_detectors.compare(*run[1:], STREAM, "zero-crossing", 150)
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
        ticks = list(range(0, 2000, 20))
        def delayed(values):
            return [(t, min(t + 12 * MS, 2000 * MS), v) for t, _, v in values]

        first = self.run_input(make({STREAM: delayed(data(ticks)), "gravity": delayed(rows(ticks, lambda _: UP)),
                                     "gyroscope": rows(ticks, lambda t: (0, 0, signed(t)))}))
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
