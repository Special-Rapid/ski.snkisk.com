import contextlib
import csv
import io
import json
import math
from pathlib import Path
import tempfile
import unittest

from check_turn_timing import check_case
import evaluate_turns
from reversal_time import CrossingClock
from test_gravity_turns import android, one_switch, rows, TIMES, UP
from test_replay import MS
from test_turn_candidates import archive, data, STREAM
import turn_candidates as tc


NEW = "zero-crossing"


class CrossingTests(unittest.TestCase):
    def test_interpolate_at_interval_centers_including_a_zero_sample(self):
        clock = CrossingClock()
        clock.observe(0, 20 * MS, 2)
        clock.observe(20 * MS, 30 * MS, 0)
        clock.observe(30 * MS, 50 * MS, -1)
        self.assertEqual(clock.estimate(-1, 30 * MS, 50 * MS), (30 * MS, "interpolated"))
        self.assertEqual(clock.estimate(1, 30 * MS, 50 * MS), (30 * MS, "no_bracket"))
        self.assertEqual(clock.estimate(-1, 510 * MS, 530 * MS), (30 * MS, "interpolated"))
        self.assertEqual(clock.estimate(-1, 510 * MS, 530 * MS + 1), (510 * MS, "expired"))

    def test_multiple_crossings_and_flat_sections_fall_back(self):
        clock = CrossingClock()
        for i, rate in enumerate([1, -0.01, 0.03, -1]):
            clock.observe(i * 20 * MS, (i + 1) * 20 * MS, rate)
        self.assertEqual(clock.estimate(-1, 60 * MS, 80 * MS), (60 * MS, "multiple_crossings"))
        clock = CrossingClock()
        clock.observe(0, 20 * MS, 1)
        clock.observe(20 * MS, 200 * MS, 0)
        clock.observe(200 * MS, 220 * MS, -1)
        self.assertEqual(clock.estimate(-1, 200 * MS, 220 * MS), (200 * MS, "wide_bracket"))

    def test_both_inputs_preserve_direction_motion_and_confirmation(self):
        for hz in (25, 50, 100):
            for amplitude, period in [(1.0, 2.0), (1.2, 2.4), (0.74, 3.6)]:
                omega = 2 * math.pi / period
                times = [t + (2 if t % (2000 // hz) else 0) for t in range(0, 2001, 1000 // hz)]
                angle = lambda t: amplitude * math.sin(omega * t / 1000) / omega
                rate = lambda t: (0, 0, amplitude * math.cos(omega * t / 1000))
                rates = android(rows(times, rate), rows(times, lambda _: UP))
                for stream, source in [(STREAM, archive(data(times, angle))), ("gyroscope", rates)]:
                    with self.subTest(hz=hz, period=period, stream=stream):
                        baseline, original, gaps = tc.detect(source, stream)
                        report, revised, held = tc.detect(source, stream, NEW)
                        self.assertNotEqual(baseline["algorithm"], report["algorithm"])
                        self.assertNotIn("timing_counts", baseline)
                        self.assertEqual(gaps, held)
                        self.assertEqual(len(original), len(revised))
                        self.assertTrue(revised)
                        self.assertEqual(report["timing_counts"], {"interpolated": len(revised)})
                        for i, (before, after) in enumerate(zip(original, revised)):
                            self.assertEqual((after.threshold_ns, after.confirmed_ns,
                                              after.direction, after.rotation_rad),
                                             (before.time_ns, before.confirmed_ns,
                                              before.direction, before.rotation_rad))
                            expected = (period / 4 + i * period / 2) * 1e9
                            self.assertLess(abs(after.time_ns - expected), 2 * MS)
                            self.assertLess(after.time_ns, after.confirmed_ns)

    def test_does_not_estimate_across_a_gap_pause_or_stale_gravity(self):
        missing = [t for t in TIMES if abs(1000 - t) > 150]
        gravity = lambda times: rows(times, lambda _: UP)
        for source in [android(rows(missing, one_switch), gravity(missing)),
                       android(rows(missing, one_switch), gravity(missing), (860, 1160)),
                       android(rows(TIMES, one_switch), gravity(missing))]:
            report, candidates, held = tc.detect(source, "gyroscope", NEW)
            self.assertFalse(candidates or report["timing_counts"])
            self.assertTrue(any(a < 1000 * MS < b for a, b in held))

    def test_rest_and_noise_do_not_generate_new_candidates(self):
        for rate in [lambda t: 1 if t < 450 else 0 if t < 1400 else -1,
                     lambda t: 0.05 * math.cos(t)]:
            source = android(rows(TIMES, lambda t: (0, 0, rate(t))), rows(TIMES, lambda _: UP))
            self.assertEqual(tc.detect(source, "gyroscope", NEW)[1], [])

    def test_noisy_comparison_uses_every_reference_for_mean_error(self):
        with tempfile.TemporaryDirectory() as folder:
            results = list(check_case(Path(folder), hz=25, period=4, amplitude=0.63, seed=1277))
        self.assertEqual({name for name, _, _ in results}, {
            "vertical-v1", "vertical-crossing-v1", "gravity-rate-v1", "gravity-rate-crossing-v1"})
        for _, hits, errors in results:
            self.assertEqual(len(errors), 60)
            self.assertEqual(hits, sum(e <= 150 * MS for e in errors))

    def test_cli_default_output_is_unchanged_and_new_details_are_auditable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "example.zip"
            source.write_bytes(archive(data(TIMES)).getvalue())
            for option in [[], ["--timing", "threshold"], ["--timing", NEW]]:
                out = root / (option[-1] if option else "default")
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    rc = tc.main([str(source), "--stream", STREAM, "--output", str(out)] + option)
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(printed.getvalue()), json.loads((out / "summary.json").read_text()))
            for item in (root / "default").iterdir():
                self.assertEqual(item.read_bytes(), (root / "threshold" / item.name).read_bytes())
            with (out / "details.csv").open() as file:
                detail = list(csv.DictReader(file))
            self.assertEqual([row["threshold_ns"] for row in detail], ["640000000", "1240000000"])
            self.assertEqual([row["time_ns"] for row in detail], ["600000000", "1200000000"])
            self.assertEqual([row["timing_method"] for row in detail], ["interpolated"] * 2)
            window, marks = root / "windows.csv", root / "marks.csv"
            window.write_text("start_ns,end_ns,kind\n0,2000000000,turns\n")
            marks.write_text("time_ns,direction\n600000000,right\n1200000000,left\n")
            result = evaluate_turns.compare(window, marks, out / "predictions.csv", "vertical-crossing-v1",
                                            0, out / "unavailable.csv")
            self.assertEqual(result["detection"]["tp"], 2)
