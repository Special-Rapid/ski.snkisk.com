"""Run the recording-free walkthrough through the public analysis tools."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import compare_detectors
import compare_motion
import compare_runs
import example_motion
from prepare_review import ReviewError
from replay import TimelineError
from verify_backup import verify
import waveform


class MotionExampleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "Example motion"
        self.android = self.out / "android-example.zip"
        self.iphone = self.out / "iphone-example.zip"
        self.android_review = self.out / "android-review"
        self.iphone_review = self.out / "iphone-review"

    def test_two_archives_and_waveform(self):
        with contextlib.redirect_stdout(io.StringIO()) as result:
            self.assertEqual(example_motion.main(["--output", str(self.out)]), 0)
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(summary, json.loads(result.getvalue()))
        self.assertIs(summary["synthetic"], True)
        for archive, os_name, channel in ((self.android, "android", "gyroscope"),
                                          (self.iphone, "ios", "rotation-rate")):
            report, status = verify(archive)
            self.assertEqual(status, 0)
            self.assertEqual(report["platform"], os_name)
            self.assertEqual(report["archive"]["status"], "crc_checked")
            self.assertEqual(report["recording"]["status"], "counts_match")
            self.assertEqual(report["recording"]["motion_rows"], 2400)
            with archive.open("rb") as source:
                wave, svg = waveform.analyze(source, [channel])
            self.assertFalse(wave["review"])
            self.assertEqual(wave["streams"][channel]["samples"], 600)
            self.assertEqual(wave["streams"][channel]["unit"], "rad/s")
            self.assertEqual(ElementTree.fromstring(svg).tag, "{http://www.w3.org/2000/svg}svg")

    def test_compatible_axes_and_different_delivery_clocks(self):
        example_motion.generate(self.out)
        middle = 6_000_000_000
        window = compare_motion.Window(middle, middle, middle, middle, 0)
        with self.android.open("rb") as a, self.iphone.open("rb") as b:
            for channel in ("gyroscope", "gravity", "linear-acceleration"):
                result = compare_motion.compare(a, b, channel, window, delay_distribution=True)
                self.assertEqual(result["issues"], [])
                self.assertEqual(result["unit"], "rad/s" if channel == "gyroscope" else "m/s^2")
                self.assertEqual(result["matched"], 600)
                self.assertEqual(result["max_absolute_offset_ns"], 0)
                for axis in "xyz":
                    self.assertEqual(result["android_minus_iphone"][axis]["rmse"], 0)
                for platform, delay in (("android", 4), ("iphone", 2)):
                    self.assertEqual(result[platform]["unmatched"], 0)
                    self.assertEqual(result[platform]["delay_distribution"]["upper_ms"]["p50"], delay)

    def test_two_safety_events_do_not_count_as_misses_or_extra_detections(self):
        example_motion.generate(self.out)
        paired = compare_detectors.compare(self.android, self.android_review, "game-rotation-vector",
                                           "zero-crossing", 150)
        self.assertEqual(paired["reference_overlap"]["both"], 10)
        for detector in ("attitude", "gravity_rate"):
            score = paired[detector]["score"]
            self.assertEqual(score["transition_error"]["max_absolute_ns"], 0)
            self.assertEqual(score["confirmation_offset"]["mean_signed_ns"], 320_000_000)
        iphone = compare_runs.compare([("example", self.iphone, self.iphone_review)], [], None,
                                      "zero-crossing", 150, gravity_rate_only=True)
        for result in (paired["attitude"], paired["gravity_rate"], iphone["gravity_rate"]):
            score = result["score"]
            self.assertEqual(score["predicted_events"], 12)
            self.assertEqual(score["reference_events"], 10)
            self.assertEqual(score["by_activity"]["safety"], dict(windows=1, duration_ns=2_000_000_000,
                                                                   predictions=2))
            for key, count in (("tp", 10), ("fn", 0), ("fp", 0)):
                self.assertEqual(score["detection"][key], count)
            counts = score["direction"]["matched_by_reference_then_prediction"]
            for side in ("left", "right"):
                self.assertEqual(counts[side][side], 5)

    def test_keep_the_two_views_separate(self):
        example_motion.generate(self.out)
        with self.assertRaises(ReviewError):
            compare_detectors.compare(self.android, self.iphone_review, "game-rotation-vector",
                                      "zero-crossing", 150)
        with self.assertRaises(TimelineError):
            compare_detectors.compare(self.iphone, self.iphone_review, "attitude", "zero-crossing", 150)
        with self.assertRaises(ValueError):
            compare_runs.compare([("a", self.android, self.android_review), ("b", self.iphone, self.iphone_review)],
                                 [], None, "zero-crossing", 150, gravity_rate_only=True)

    def test_never_replace_existing_files_or_directories(self):
        self.out.mkdir()
        self.android.write_bytes(b"existing")
        for occupied in (self.out, self.android, self.out / "absent" / "example"):
            with contextlib.redirect_stderr(io.StringIO()) as errors, contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(example_motion.main(["--output", str(occupied)]), 2)
            self.assertNotIn(str(self.out), errors.getvalue())
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(list(self.out.iterdir()), [self.android])
            self.assertEqual(self.android.read_bytes(), b"existing")

    def test_interrupted_output_has_no_completion_summary(self):
        with patch.object(example_motion, "binding", side_effect=OSError), self.assertRaises(OSError):
            example_motion.generate(self.out)
        self.assertFalse((self.out / "summary.json").exists())
        with self.assertRaises(FileExistsError):
            example_motion.generate(self.out)


if __name__ == "__main__":
    unittest.main()
