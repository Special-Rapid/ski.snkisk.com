"""Exercise the large Android option with small synthetic recordings and reduced limits."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare_detectors
import prepare_review
from test_android_motion import motion_zip
from test_check_quarter_turn import rewrite
from test_compare_detectors import recording
from test_prepare_review import labels
from test_replay import PRIVATE
from test_turn_candidates import STREAM
import turn_candidates
import waveform


def standard(change=None):
    def fill(files):
        counts = {key: {"count": 90} for key in (STREAM, "gravity", "gyroscope")}
        files["end.json"] = json.dumps(dict(json.loads(files["end.json"]), samples=270))
        files["recording-quality.json"] = json.dumps(counts)
        files["annotations.json"] = json.dumps(labels())
        if change:
            change(files)

    return rewrite(recording(pause=True), fill)


class LongTurnTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "private-recording.zip"
        self.archive.write_bytes(standard().getvalue())
        self.draft = self.root / "review"
        self.result = self.root / "results"

    def invoke(self, module, *options, expected=0, long=True):
        args = [str(self.archive), *map(str, options)]
        if long:
            args.append("--long-android")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(module.main(args), expected, err.getvalue())
        for token in (str(self.root), self.archive.name, PRIVATE, "2026-"):
            self.assertNotIn(token, out.getvalue() + err.getvalue())
        if expected:
            self.assertEqual(out.getvalue(), "")
            self.assertTrue(err.getvalue())
            return
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def fill(self):
        with (self.draft / "intervals.csv").open("a") as file:
            file.write("0,1.5,turns,2\n1.5,1.6,safety,\n1.8,2,lift,\n")
        with (self.draft / "marks.csv").open("a") as file:
            file.write("0.6,right\n1.2,left\n")

    def test_opt_in_keeps_hints_pauses_binding_and_both_detector_results(self):
        original = self.archive.read_bytes()
        with patch.object(waveform, "MAX_BYTES", 1), patch.object(prepare_review, "MAX_BYTES", 1):
            self.invoke(prepare_review, "--output", self.draft, expected=2, long=False)
            self.assertFalse(self.draft.exists())
            draft = self.invoke(prepare_review, "--output", self.draft)
            self.assertEqual((draft["hints"], draft["pause_ns"]), (3, 200_000_000))
            self.assertEqual(len((self.draft / "marks.csv").read_text().splitlines()), 1)
            self.assertIn("lift", (self.draft / "hints.csv").read_text())
            self.fill()
            compiled = self.invoke(prepare_review, "--review", self.draft, "--output", self.result)
            self.assertEqual((compiled["reference_events"], compiled["safety_ns"]), (2, 100_000_000))
            first = self.invoke(turn_candidates, "--stream", STREAM, "--output", self.root / "single")
        args = ("--attitude", STREAM, "--review", self.draft, "--tolerance-ms", 150)
        regular = self.invoke(compare_detectors, *args, long=False)
        with patch.object(waveform, "MAX_EXPANDED", 1), patch.object(prepare_review, "MAX_EXPANDED", 1):
            self.invoke(compare_detectors, *args, long=False, expected=2)
            self.assertEqual(regular, self.invoke(compare_detectors, *args))
        self.assertEqual(regular["attitude"]["detector"], first)
        self.assertEqual(regular["gravity_rate"]["detector"]["gravity_samples"], 90)
        self.assertEqual(self.archive.read_bytes(), original)
        # Changing even a non-motion member invalidates this review.
        self.archive.write_bytes(standard(lambda f: f.pop("annotations.json")).getvalue())
        self.invoke(prepare_review, "--review", self.draft, "--output", self.root / "other", expected=1)
        self.invoke(compare_detectors, *args, expected=2)
        self.assertFalse((self.root / "other").exists())

    def test_require_complete_declarations_and_standard_android_schema(self):
        for sample in (motion_zip(), recording(ios=True), standard(lambda f: f.pop("events.csv")),
                       standard(lambda f: f.pop("recording-quality.json")),
                       standard(lambda f: f.update({"end.json": '{"reason":"stopped","samples":270}'})),
                       standard(lambda f: f.update({"recording-quality.json": "{}"}))):
            self.archive.write_bytes(sample.getvalue())
            self.invoke(prepare_review, "--output", self.draft, expected=2)
            self.invoke(turn_candidates, "--stream", STREAM, "--output", self.result, expected=2)
            self.assertFalse(self.draft.exists() or self.result.exists())

    def test_all_channels_share_the_declared_limit_but_only_selected_rows_are_read(self):
        with patch.object(waveform, "MAX_ANDROID_ROWS", 269):
            self.invoke(prepare_review, "--output", self.draft, expected=2)
            self.invoke(turn_candidates, "--stream", STREAM, "--output", self.result, expected=2)
        self.assertFalse(self.draft.exists() or self.result.exists())
        with patch.object(waveform, "MAX_ANDROID_ROWS", 270), patch.object(waveform, "MAX_ROWS", 90):
            self.invoke(prepare_review, "--output", self.draft)
            self.invoke(turn_candidates, "--stream", "gyroscope", "--output", self.result, expected=2)
            self.assertFalse(self.result.exists())
            self.invoke(turn_candidates, "--stream", STREAM, "--output", self.result)

    def test_small_zip_with_conflicting_summary_stays_available_for_diagnosis(self):
        def mismatch(files):
            counts = json.loads(files["recording-quality.json"])
            counts[STREAM]["count"] -= 2
            files["recording-quality.json"] = json.dumps(counts)

        original = standard(mismatch).getvalue()
        self.archive.write_bytes(original)
        for option in (False, True):
            self.invoke(turn_candidates, "--stream", STREAM, "--output", self.result,
                        expected=2, long=option)
            self.assertFalse(self.result.exists())
        with self.archive.open("rb") as source:
            waveform.analyze(source, [STREAM])
        self.assertEqual(self.archive.read_bytes(), original)

    def test_invalid_summary_cannot_masquerade_as_an_older_recording(self):
        cases = ({"gravity": {"count": 90.0}}, {"gravity": {"count": "90"}},
                 {"extra": {"count": 0}}, {"gravity": {}},
                 {"gravity": {"count": True}, "gyroscope": {"count": 179}},
                 {"gravity": {"count": -1}, "gyroscope": {"count": 181}})
        for i, changes in enumerate(cases):
            def damaged(files):
                counts = json.loads(files["recording-quality.json"])
                counts.update(changes)
                files["recording-quality.json"] = json.dumps(counts)

            with self.subTest(changes=changes):
                self.archive.write_bytes(standard(damaged).getvalue())
                destination = self.root / ("invalid-" + str(i))
                self.invoke(turn_candidates, "--stream", STREAM, "--output", destination,
                            expected=2, long=False)
                self.assertFalse(destination.exists())

    def test_ordinary_mode_keeps_legacy_recordings_and_does_not_inherit_long_limits(self):
        for i, missing in enumerate(("recording-quality.json", "events.csv")):
            self.archive.write_bytes(standard(lambda files: files.pop(missing)).getvalue())
            with patch.object(waveform, "MAX_ANDROID_ROWS", 1):
                report = self.invoke(turn_candidates, "--stream", STREAM, "--output",
                                     self.root / ("regular-" + str(i)), long=False)
            self.assertEqual(report["samples"], 90)

    def test_matching_row_count_does_not_hide_a_gap_or_read_an_unselected_sensor(self):
        def gap(files):
            name = STREAM + ".csv"
            files[name] = files[name].replace(f",{STREAM},90,", f",{STREAM},91,")
            files["gravity.csv"] = "unreadable"

        for option in (False, True):
            report, _, spans = turn_candidates.detect(standard(gap), STREAM, long_android=option)
            self.assertEqual((report["samples"], report["missing_sequences"]), (90, 1))
            self.assertTrue(report["review"])
            self.assertTrue(spans)

    def test_wrong_count_on_either_projection_input_discards_the_comparison(self):
        for name in ("gravity", "gyroscope"):
            def shorten(files):
                rows = files[name + ".csv"].splitlines(keepends=True)
                files[name + ".csv"] = "".join(rows[:-1])

            self.archive.write_bytes(standard(shorten).getvalue())
            self.draft = self.root / name
            self.invoke(prepare_review, "--output", self.draft)
            self.fill()
            for option in (False, True):
                self.invoke(turn_candidates, "--stream", "gyroscope", "--output", self.result,
                            expected=2, long=option)
                self.invoke(compare_detectors, "--attitude", STREAM, "--review", self.draft,
                            "--tolerance-ms", 150, expected=2, long=option)
                self.assertFalse(self.result.exists())

    def test_attitude_count_and_full_file_limits_apply_before_output(self):
        def drift(files):
            counts = json.loads(files["recording-quality.json"])
            counts[STREAM]["count"] -= 1
            counts["gravity"]["count"] += 1
            files["recording-quality.json"] = json.dumps(counts)

        for field in ("LONG_ANDROID_BYTES", "LONG_ANDROID_EXPANDED"):
            with patch.object(prepare_review, field, 1), patch.object(waveform, field, 1):
                self.invoke(prepare_review, "--output", self.draft, expected=2)
                self.invoke(turn_candidates, "--stream", STREAM, "--output", self.result, expected=2)
                self.assertFalse(self.draft.exists() or self.result.exists())
        self.archive.write_bytes(standard(drift).getvalue())
        for option in (False, True):
            self.invoke(turn_candidates, "--stream", STREAM, "--output", self.result,
                        expected=2, long=option)
            self.assertFalse(self.result.exists())

    def test_changed_recording_has_no_completed_output(self):
        for module, method, options in ((prepare_review, "binding", []),
                                        (turn_candidates, "detect", ["--stream", STREAM])):
            self.archive.write_bytes(standard().getvalue())
            actual = getattr(module, method)

            def replace_input(*args, **kwargs):
                result = actual(*args, **kwargs)
                self.archive.rename(self.root / method)
                self.archive.write_bytes(b"changed")
                return result

            with patch.object(module, method, side_effect=replace_input):
                self.invoke(module, *options, "--output", self.result, expected=2)
            self.assertTrue((self.root / method).is_file())
            self.assertFalse(self.result.exists())
