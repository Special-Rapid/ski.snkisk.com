"""Synthetic angular-rate and gravity pairs, including off-axis phone mounts."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import evaluate_turns
from replay import G, TimelineError
from test_replay import make, MS, PRIVATE
from test_turn_candidates import data, relative_ios
import turn_candidates as tc


TIMES = list(range(0, 2001, 20))
UP = (0, 0, G)


def signed(ms):
    return 0 if ms in (600, 1200) else -1 if 600 < ms < 1200 else 1


def scale(vector, factor):
    return tuple(value * factor for value in vector)


def rows(times, values):
    return [(ms * MS, ms * MS, values(ms)) for ms in times]


def android(rates, gravity, pause=None):
    archive = make({"gyroscope": rates, "gravity": gravity})
    if pause:
        start, end = pause
        with ZipFile(archive, "a") as logs:
            logs.writestr("events.csv", f"session_elapsed_ns,event\n{start * MS},pause\n{end * MS},resume\n")
        archive.seek(0)
    return archive


def one_switch(t):
    return (0, 0, 1 if t < 1000 else -1)


class GravityTests(unittest.TestCase):
    def test_frequency_tilt_and_shared_ios_frame_with_unverified_attitude(self):
        for hz in (25, 50, 100):
            times = range(0, 2001, 1000 // hz)
            for up in [(0, 0, 1), (1, 0, 0), (0, 0, -1), (0.6, 0, 0.8)]:
                with self.subTest(hz=hz, up=up):
                    rates = rows(times, lambda t: scale(up, signed(t)))
                    droid = android(rates, rows(times, lambda t: scale(up, G)))
                    apple = relative_ios(data(times), "unknown", {
                        "rotation-rate": [v for _, _, v in rates],
                        "gravity": [scale(up, -1)] * len(times),
                    })
                    a, first, withheld = tc.detect(droid, "gyroscope")
                    b, second, unavailable = tc.detect(apple, "rotation-rate")
                    self.assertFalse(a["review"] or b["review"] or withheld or unavailable)
                    self.assertEqual(a["unpaired_rate_reasons"], b["unpaired_rate_reasons"])
                    self.assertEqual(sum(b["unpaired_rate_reasons"].values()), 0)
                    self.assertEqual(a["algorithm"], "gravity-rate-v1")
                    self.assertEqual(a["samples"], a["gravity_samples"])
                    self.assertEqual(b["oldest_gravity_ns"], 0)
                    self.assertEqual(first, second)
                    self.assertEqual([e.direction for e in first], ["right", "left"])
                    for event, change in zip(first, [600, 1200]):
                        self.assertLessEqual(abs(event.time_ns - change * MS), 80 * MS)
                        self.assertGreaterEqual(event.confirmed_ns - event.time_ns, tc.MIN_HOLD)
                    with self.assertRaises(TimelineError):
                        tc.detect(apple, "attitude")

    def test_horizontal_rotation_static_and_measurement_order(self):
        for axis in [(1, 0, 0), (0, 0, 0)]:
            archive = android(rows(TIMES, lambda t: scale(axis, signed(t))), rows(TIMES, lambda t: UP))
            self.assertEqual(tc.detect(archive, "gyroscope")[1:], ([], []))
        # A late callback cannot change a measured-time projection in an offline replay.
        times = [t + (3 if t % 40 else 0) for t in TIMES]
        g = [(t * MS, (t + 9) * MS, UP) for t in range(0, 2000, 40)]
        report, events, withheld = tc.detect(android(rows(times, one_switch), g), "gyroscope")
        self.assertEqual([e.direction for e in events], ["right"])
        self.assertEqual(report["oldest_gravity_ns"], 40 * MS)
        self.assertFalse(withheld or report["review"])

    def test_no_future_or_expired_gravity_and_exact_pairing_on_ios(self):
        g = rows([10, 50, 100, 151, 200], lambda t: UP)
        r = rows([0, 10, 50, 100, 150, 151, 200], one_switch)
        report, _, held = tc.detect(android(r, g), "gyroscope")
        self.assertEqual(report["unpaired_rates"], 1)
        self.assertEqual(report["oldest_gravity_ns"], 50 * MS)
        self.assertEqual(held, [(0, 10 * MS), (200 * MS, 2000 * MS)])
        r = rows([0, 50, 51], one_switch)
        archive = android(r, rows([0], lambda t: UP))
        report, _, held = tc.detect(archive, "gyroscope")
        self.assertEqual((report["unpaired_rates"], held), (1, [(50 * MS, 2000 * MS)]))
        apple = make({"rotation-rate": r, "gravity": [(0, 0, (0, 0, -1))]}, ios=True)
        report, _, held = tc.detect(apple, "rotation-rate")
        self.assertEqual((report["unpaired_rates"], held), (2, [(0, 2000 * MS)]))
        self.assertEqual(report["unpaired_rate_reasons"]["age_out_of_range"], 2)

    def test_unpaired_reasons_count_rates_once_and_respect_pause_and_measurement_order(self):
        # At 10 ms the gravity callback arrives after the gyro but has the same measurement time.
        gravity = [(10 * MS, 15 * MS, UP), (70 * MS, 70 * MS, (0, 0, 0)), (210 * MS, 210 * MS, UP)]
        rates = rows([0, 10, 60, 70, 135, 200, 202, 210, 230], one_switch)
        rates.insert(3, (60 * MS + 1, 60 * MS + 1, one_switch(60)))
        report, _, _ = tc.detect(android(rates, gravity, (140, 200)), "gyroscope")
        self.assertEqual(report["unpaired_rate_reasons"], {
            "awaiting_initial_gravity": 1, "awaiting_resumed_gravity": 2,
            "invalid_magnitude": 2, "age_out_of_range": 1,
        })
        self.assertEqual(report["unpaired_rates"], 6)
        self.assertEqual(report["invalid_gravity"], 1)
        self.assertEqual(report["oldest_gravity_ns"], 50 * MS)
        self.assertTrue(report["review"])

    def test_reset_at_pause_missing_sequence_and_faults_in_either_stream(self):
        r, g = rows(TIMES, one_switch), rows(TIMES, lambda t: UP)
        skip = lambda group: [v for i, v in enumerate(group) if not 45 <= i < 55]
        report, events, held = tc.detect(android(skip(r), skip(g), (900, 1100)), "gyroscope")
        self.assertEqual((events, held), ([], [(880 * MS, 1100 * MS)]))
        self.assertFalse(report["review"])
        missing = lambda group: [v + (i + 1 + int(i >= 50),) for i, v in enumerate(group)]
        for rate, axis, field in [
            (missing(r), g, "missing_sequences"), (r, missing(g), "missing_sequences"),
            (r, skip(g), "unpaired_rates"),
            (r, rows(TIMES, lambda t: UP if t != 1000 else (0, 0, 0)), "invalid_gravity"),
            (r, rows(TIMES, lambda t: UP if t != 1000 else (0, 0, 2 * G)), "invalid_gravity"),
            (rows(TIMES, lambda t: one_switch(t) if t != 1000 else (9, 0, 0)), g, "jumps"),
        ]:
            with self.subTest(field=field):
                report, events, held = tc.detect(android(rate, axis), "gyroscope")
                self.assertTrue(report["review"] and report[field] > 0)
                self.assertFalse(events)
                self.assertEqual(len(held), 1)
                self.assertLessEqual(held[0][0], 1000 * MS)
                self.assertGreaterEqual(held[0][1], 1000 * MS)

    def test_pair_age_does_not_limit_the_cadence_of_synchronized_readings(self):
        times = [t + (11 if t % 80 else 0) for t in range(0, 2001, 40)]
        for samples in (times, [t for t in times if abs(t - 1000) > 135]):
            archive = android(rows(samples, one_switch), rows(samples, lambda t: UP))
            report, events, held = tc.detect(archive, "gyroscope")
            self.assertEqual(report["oldest_gravity_ns"], 0)
            if samples == times:
                self.assertFalse(held or report["review"])
                self.assertEqual([e.direction for e in events], ["right"])
            else:
                self.assertEqual((report["gaps"], len(held), events), (2, 1, []))

    def test_invalid_intermediate_reading_cuts_even_when_both_endpoint_axes_are_valid(self):
        rates = rows(TIMES, one_switch)
        axes = rows(range(0, 2001, 10), lambda t: (0, 0, 0) if t == 990 else UP)
        report, events, held = tc.detect(android(rates, axes), "gyroscope")
        self.assertEqual((report["invalid_gravity"], report["unpaired_rates"]), (1, 0))
        self.assertEqual(sum(report["unpaired_rate_reasons"].values()), 0)
        self.assertEqual((events, held), ([], [(980 * MS, 1000 * MS)]))
        self.assertTrue(report["review"])

    def test_excessive_step_row_limit_and_missing_stream(self):
        r = rows([0, 200], lambda t: (0, 0, 7))
        report, _, held = tc.detect(android(r, rows(TIMES, lambda t: UP)), "gyroscope")
        self.assertEqual((report["jumps"], held), (1, [(0, 2000 * MS)]))
        with patch.object(tc, "MAX_ROWS", 102), self.assertRaises(tc.LimitError):
            tc.detect(android(r, rows(TIMES, lambda t: UP)), "gyroscope")
        with self.assertRaises(ValueError):
            tc.detect(make({"gyroscope": r}), "gyroscope")

    def test_saved_predictions_feed_evaluation_without_raw_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file, output = root / "local.zip", root / "new"
            file.write_bytes(android(rows(TIMES, one_switch), rows(TIMES, lambda t: UP)).getvalue())
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                self.assertEqual(tc.main([str(file), "--stream", "gyroscope", "--output", str(output)]), 0)
            self.assertEqual(json.loads(printed.getvalue())["candidates"], 1)
            for path in output.iterdir():
                self.assertNotIn(PRIVATE, path.read_text())
                self.assertNotIn("values_native", path.read_text())
            window, reference = root / "windows.csv", root / "manual.csv"
            window.write_text("start_ns,end_ns,kind\n0,2000000000,turns\n")
            reference.write_text("time_ns,direction\n1000000000,right\n")
            result = evaluate_turns.compare(window, reference, output / "predictions.csv",
                                            tc.GYRO_VERSION, 150, output / "unavailable.csv")
            self.assertEqual(result["detection"]["tp"], 1)
            self.assertEqual(result["direction"]["accuracy_known_pairs"], 1)
