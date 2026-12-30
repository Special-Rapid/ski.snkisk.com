"""Synthetic Android and relative Core Motion exports with independent clocks."""
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare_motion as pair
from replay import ANDROID, G, TimelineError, replay
from test_replay import make, MS, PRIVATE
from test_session_quality import session
from test_turn_candidates import relative_ios


RATE = "gyroscope"
WINDOW = pair.Window(500 * MS, 800 * MS, 100 * MS, 100 * MS, 5 * MS)
AXIS = (1, 2, -1)


def android(times, vectors=None, name=RATE):
    vectors = vectors or [AXIS] * len(times)
    return make({name: [(t * MS, t * MS, v) for t, v in zip(times, vectors)]})


def iphone(times, vectors=None, name="rotation-rate"):
    return relative_ios([(t * MS, t * MS, (0, 0, 0, 1)) for t in times],
                        "unknown", {name: vectors or [AXIS] * len(times)})


class ComparisonTests(unittest.TestCase):
    def test_delay_distribution_keeps_matches_and_elapsed_difference(self):
        def compare(delay, enabled):
            times = [700, 800, 900, 1000, 1130]
            b = relative_ios([(t * MS, t * MS + delay, (0, 0, 0, 1)) for t in times],
                             "unknown", {"rotation-rate": [AXIS] * len(times)})
            return pair.compare(android([400, 500, 600, 700, 800]), b, RATE, WINDOW,
                                check_at=(800 * MS, 1130 * MS), delay_distribution=enabled)

        baseline = compare(3 * MS, False)
        self.assertEqual(baseline["matched"], 3)
        self.assertEqual(baseline["iphone_minus_android_elapsed_ns"], 30 * MS)
        self.assertNotIn("delay_distribution", json.dumps(baseline))
        for delay in (3 * MS, 250 * MS, 250 * MS + 1):
            with patch.object(pair, "decode_stream", wraps=pair.decode_stream) as decoder:
                report = compare(delay, True)
            self.assertEqual(decoder.call_count, 2)
            for phone, ns in (("android", 0), ("iphone", delay)):
                side = report[phone]
                for item, n in [(side, 3), (side["event_span"], 4)]:
                    bound = ns // MS if ns <= 250 * MS else None
                    self.assertEqual(item.pop("delay_distribution"), {
                        "samples": n, "excluded_early": 0, "limit_ms": 250, "maximum_ns": ns,
                        "above_reference": n if ns > 250 * MS else 0,
                        "upper_ms": dict.fromkeys(("p50", "p95", "p99"), bound),
                    })
            self.assertEqual(report, baseline)

    def test_delays_include_unmatched_samples_and_exclude_bracketing_rows(self):
        # The short window includes 450 ms even though it has no match. The
        # longer span ends between 700 and 710 ms. Neither uses the receipt as a boundary.
        times = [399, 400, 450, 500, 600, 700, 710]
        receipts = [399 * MS, 400 * MS, 700 * MS + 1, 750 * MS, 800 * MS, 820 * MS, 1100 * MS]
        a = make({RATE: [(t * MS, r, AXIS) for t, r in zip(times, receipts)]})
        report = pair.compare(a, iphone([700, 800, 900, 1000, 1010]), RATE, WINDOW,
                              check_at=(705 * MS, 1005 * MS), delay_distribution=True)
        self.assertEqual(report["issues"], ["android_unmatched"])
        side = report["android"]
        self.assertEqual(side["delay_distribution"], {
            "samples": 4, "excluded_early": 0, "limit_ms": 250, "maximum_ns": 250 * MS + 1,
            "above_reference": 1, "upper_ms": {"p50": 200, "p95": None, "p99": None},
        })
        self.assertEqual(side["event_span"]["delay_distribution"], {
            "samples": 3, "excluded_early": 0, "limit_ms": 250, "maximum_ns": 250 * MS,
            "above_reference": 0, "upper_ms": {"p50": 200, "p95": 250, "p99": 250},
        })

    def test_delay_distribution_distinguishes_empty_early_and_mixed(self):
        raw = [(t * MS, t * MS - 1, AXIS) for t in (400, 500, 600)]
        empty = pair.compare(make({RATE: raw}), iphone([650, 950]), RATE, WINDOW, delay_distribution=True)
        self.assertIn("android_timing", empty["issues"])
        for name, early in (("android", 3), ("iphone", 0)):
            self.assertNotIn("event_span", empty[name])
            self.assertEqual(empty[name]["delay_distribution"], {
                "samples": 0, "excluded_early": early, "limit_ms": 250,
                "maximum_ns": None, "above_reference": 0, "upper_ms": {},
            })
        raw.append((700 * MS, 700 * MS + 1, AXIS))
        mixed = pair.compare(make({RATE: raw}), iphone([700, 800, 900, 1000]), RATE, WINDOW,
                             check_at=(700 * MS, 1000 * MS), delay_distribution=True)
        self.assertIn("android_event_span_timing", mixed["issues"])
        self.assertEqual(mixed["android"]["event_span"]["delay_distribution"], {
            "samples": 1, "excluded_early": 2, "limit_ms": 250, "maximum_ns": 1,
            "above_reference": 0, "upper_ms": {"p50": 1, "p95": 1, "p99": 1},
        })

    def test_second_event_reports_signed_intervals_without_changing_matches(self):
        def compare(offset, extra):
            a = android(list(range(400, 1300, 50)))
            b = iphone([700, 750, 800, 850, 900, 975, 1020, 1101, 1200, 1350, 1500 + offset])
            return pair.compare(a, b, RATE, WINDOW, **extra)

        for delta in (-57, 0, 23):
            original = compare(delta, {})
            report = compare(delta, {"check_at": (1200 * MS, (1500 + delta) * MS)})
            self.assertEqual(delta * MS, report.pop("iphone_minus_android_elapsed_ns"))
            for side, interval in [("android", 700), ("iphone", 700 + delta)]:
                details = report[side].pop("event_span")
                self.assertEqual(interval * MS, details["duration_ns"])
            self.assertEqual(original, report)
            self.assertEqual([], report["issues"])

    def test_interpolated_event_times_need_coverage_without_inventing_samples(self):
        a = android([400, 490, 510, 600, 710, 890, 990, 1010])
        b = iphone([700, 790, 810, 900, 1010, 1190, 1290, 1310])
        report = pair.compare(a, b, RATE, WINDOW, check_at=(1000 * MS + 2, 1300 * MS + 1))
        self.assertEqual(-1, report["iphone_minus_android_elapsed_ns"])
        self.assertEqual(5, report["android"]["event_span"]["measurements"])
        self.assertEqual([], report["issues"])

    def test_receipt_after_second_event_is_only_used_for_coverage(self):
        raw = [(t * MS, (t - int(t >= 1020)) * MS, AXIS)
               for t in (400, 500, 600, 800, 1000, 1020)]
        for end, expected in ((1010, 0), (1020, 1)):
            result = pair.compare(make({RATE: raw}), iphone([700, 800, 900, 1100, 1300, 1320]),
                                  RATE, WINDOW, check_at=(end * MS, (end + 300) * MS))
            self.assertEqual(expected, result["android"]["event_span"]["early_receipts"])
            self.assertEqual(["android_event_span_timing"] if expected else [], result["issues"])

    def test_no_samples_after_failed_channel_registration(self):
        def compare(failed):
            def metadata(rows, files):
                files["metadata.json"]["source"] = ANDROID
                files["sensor-capabilities.json"]["gravity"] = "active"
                files["recording-quality.json"]["gravity"] = {"count": 1}
                files["end.json"]["samples"] += 1
                first = dict(rows[0], stream_id="gravity")
                files["gravity.csv"] = ",".join(first) + "\n" + ",".join(map(str, first.values())) + "\n"
            source = session(times=(100, 400, 500, 600, 700), duration=800, stream=RATE,
                             events=((200, "pause"), (300, "resume"), (300, "resume_failed_" + failed)),
                             change=metadata)
            return pair.compare(source, iphone([700, 800, 900, 1000]), RATE, WINDOW,
                                check_at=(700 * MS, 1000 * MS))
        with self.assertRaises(ValueError):
            compare(RATE)
        self.assertEqual([], compare("gravity")["issues"])

    def test_no_second_check_across_a_pause_or_using_a_sample_from_before_it(self):
        def paused():
            def metadata(rows, files):
                files["metadata.json"]["source"] = ANDROID
            return session(times=(300, 400, 560, 580, 600, 700), duration=800, stream=RATE,
                           events=((450, "pause"), (550, "resume")), change=metadata)

        for start in (300, 550):
            window = pair.Window(start * MS, 700 * MS, 0, 50 * MS, 0)
            with self.assertRaises(ValueError):
                pair.compare(paused(), iphone([700, 720, 760]), RATE, window,
                             check_at=(600 * MS, 760 * MS))
        valid = pair.Window(560 * MS, 700 * MS, 0, 40 * MS, 0)
        self.assertEqual([], pair.compare(paused(), iphone([700, 720, 740]), RATE, valid,
                                          check_at=(600 * MS, 740 * MS))["issues"])

    def test_reject_out_of_range_repeated_reversed_and_unsupported_events(self):
        for second in [(500, 801), (501, 800), (499, 899), (600, 700), (600, 2100),
                       (600, 1200), (601, 900), (510, 810)]:
            with self.assertRaises(ValueError):
                pair.compare(android([400, 500, 600]), iphone([700, 800, 900, 1400]), RATE, WINDOW,
                             check_at=tuple(t * MS for t in second))
        for invalid in [(900 * MS,), (None, 901 * MS), (True, 901 * MS)]:
            with self.assertRaises(ValueError):
                pair.compare(android([400, 500, 600]), iphone([700, 800, 900]), RATE, WINDOW,
                             check_at=invalid)

    def test_anomaly_between_events_keeps_original_warning_and_interval(self):
        raw = [(v * MS, (v - (v == 1000)) * MS, AXIS, i + int(v >= 1000))
               for i, v in enumerate([400, 500, 600, 1000, 1100], 1)]
        result = pair.compare(make({RATE: raw}), iphone([700, 801, 900, 1100, 1300, 1400]),
                              RATE, WINDOW, check_at=(1100 * MS, 1400 * MS))
        self.assertEqual(0, result["iphone_minus_android_elapsed_ns"])
        self.assertEqual(["android_event_span_timing"], result["issues"])
        span = result["android"]["event_span"]
        self.assertEqual((400 * MS, 1, 1), (span["longest_interval_ns"], span["early_receipts"],
                                           span["missing_sequences"]))

    def test_check_at_cli_rejects_changed_files_and_does_not_print_the_anchors(self):
        with TemporaryDirectory() as temp:
            a, b = Path(temp) / "trip-a.zip", Path(temp) / "trip-b.zip"
            a.write_bytes(android([400, 500, 600, 700, 900]).getvalue())
            b.write_bytes(iphone([700, 800, 900, 1000, 1200]).getvalue())
            args = [str(a), str(b), "--stream", RATE, "--android-at", "0.5", "--iphone-at", "0.8",
                    "--before", "0.1", "--after", "0.1", "--aligned-axes", "--tolerance-ms", "0",
                    "--check-at", "0.84213579", "1.14213579"]
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(0, pair.main(args))
            self.assertEqual(0, json.loads(out.getvalue())["iphone_minus_android_elapsed_ns"])
            actual = pair.compare

            def changed(*args, **kwargs):
                result = actual(*args, **kwargs)
                a.write_bytes(b"changed")
                return result
            with patch.object(pair, "compare", side_effect=changed):
                failed = io.StringIO()
                with contextlib.redirect_stdout(failed), contextlib.redirect_stderr(err):
                    self.assertEqual(2, pair.main(args))
            self.assertFalse(failed.getvalue())
            for private in (temp, PRIVATE, "trip-a", "trip-b", "84213579", "114213579"):
                self.assertNotIn(private, out.getvalue() + err.getvalue())

    def test_manual_offset_and_inclusive_edges(self):
        report = pair.compare(android([399, 400, 500, 600, 601]), iphone([700, 805, 900]), RATE, WINDOW)
        self.assertEqual(report["matched"], 3)
        self.assertEqual(report["android"]["measurements"], 3)
        self.assertEqual(report["iphone"]["stream"], "rotation-rate")
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["unit"], "rad/s")
        self.assertEqual(report["p95_absolute_offset_ns"], 5 * MS)
        self.assertEqual(report["median_absolute_offset_ns"], 0)
        self.assertEqual(report["android_minus_iphone"]["x"]["rmse"], 0)

    def test_25_hz_against_100_hz_without_reuse_or_interpolation(self):
        slow = list(range(400, 601, 40))
        fast = list(range(700, 901, 10))
        report = pair.compare(android(slow), iphone(fast), RATE, WINDOW)
        self.assertEqual(report["matched"], len(slow))
        self.assertEqual(report["android"]["unmatched"], 0)
        self.assertEqual(report["iphone"]["unmatched_fraction"], 15 / 21)
        self.assertEqual(report["issues"], ["iphone_unmatched"])
        self.assertEqual(report["max_absolute_offset_ns"], 0)

    def test_nearest_only_if_it_preserves_the_number_of_matches(self):
        report = pair.compare(android([500, 504]), iphone([796, 801, 890]), RATE, WINDOW)
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["max_absolute_offset_ns"], 4 * MS)
        self.assertEqual(report["median_absolute_offset_ns"], 3.5 * MS)
        subset = pair.compare(android([500, 509, 550]), iphone([804, 808, 854, 855]), RATE, WINDOW)
        self.assertEqual(subset["matched"], 3)
        self.assertEqual(subset["max_absolute_offset_ns"], 4 * MS)

    def test_axis_reversal_and_common_units(self):
        for name in ["gravity", "linear-acceleration"]:
            a = android([500, 550], [(0, 0, G), (0, 0, G)], name)
            b = iphone([800, 850], [(0, 0, -1), (0, 0, 1)], name)
            report = pair.compare(a, b, name, WINDOW)
            self.assertEqual(report["issues"], [])
            self.assertEqual(report["unit"], "m/s^2")
            delta = report["android_minus_iphone"]
            self.assertEqual(delta["z"]["mean"], G)
            self.assertAlmostEqual(delta["z"]["rmse"], G * 2**0.5)
            self.assertEqual(delta["x"]["rmse"], 0)
            with self.assertRaises(TimelineError):
                list(replay(b, ["attitude"]))

    def test_clock_drift_unmatched_and_insufficient_coverage(self):
        a = android([410, 450, 490, 530, 570])
        b = iphone([710, 752, 794, 836, 878])
        report = pair.compare(a, b, RATE, WINDOW)
        self.assertEqual(report["matched"], 3)
        self.assertEqual(report["p95_absolute_offset_ns"], 4 * MS)
        self.assertEqual(report["issues"], ["android_unmatched", "iphone_unmatched"])
        for times, issue in [([830], "no_matches"), ([800], "single_match"), ([950], "no_matches")]:
            r = pair.compare(android([500]), iphone(times), RATE, WINDOW)
            self.assertIn(issue, r["issues"])
            self.assertIsNone(r["android_minus_iphone"])
        self.assertIsNone(r["iphone"]["unmatched_fraction"])
        self.assertIsNone(r["max_absolute_offset_ns"])

    def test_timing_faults_gaps_and_limits(self):
        wide = pair.Window(500 * MS, 800 * MS, 500 * MS, 500 * MS, 0)
        a = make({RATE: [(0, 0, AXIS), (1000 * MS, 999 * MS, AXIS, 3)]})
        report = pair.compare(a, iphone([300, 1300]), RATE, wide)
        self.assertEqual(report["issues"], ["android_timing", "iphone_timing"])
        self.assertEqual(report["android"]["missing_sequences_before_samples"], 1)
        self.assertEqual(report["android"]["early_receipts"], 1)
        self.assertEqual(report["iphone"]["longest_interval_ns"], 1000 * MS)
        for values in [(0, 0, 0, 0, 0), (10, 0, 1, 1, 0), (0, 0, 0, 61 * pair.SECOND, 0),
                       (1, 1, 0, 1, 21 * MS)]:
            with self.assertRaises(ValueError):
                pair.Window(*values)
        for key in ["MAX_SAMPLES", "MAX_ROWS"]:
            with patch.object(pair, key, 1), self.assertRaises(ValueError):
                pair.compare(android([410, 520]), iphone([710, 820]), RATE, WINDOW)

    def test_pause_crossing_is_rejected_but_resumed_segment_is_valid(self):
        def source():
            def metadata(rows, files):
                files["metadata.json"]["source"] = ANDROID
            return session(times=(400, 449, 550, 570, 600), duration=800, stream=RATE,
                           events=((450, "pause"), (550, "resume")), change=metadata)
        with self.assertRaises(ValueError):
            pair.compare(source(), iphone([700, 800, 900]), RATE, WINDOW)
        with self.assertRaises(ValueError):
            pair.compare(source(), iphone([700, 800, 900]), RATE, WINDOW, delay_distribution=True)
        active = pair.Window(550 * MS, 700 * MS, 0, 50 * MS, 0)
        report = pair.compare(source(), iphone([700, 720, 750]), RATE, active)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["matched"], 3)

    def test_invalid_channels_reversal_and_broken_tail_outside_window(self):
        for a, b in [(iphone([810]), android([510])), (android([510]), iphone([810, 810])),
                     (android([510, 970, 940]), iphone([810])),
                     (android([510], name="gravity"), iphone([810])),
                     (android([510]), make({"rotation-rate": [(810 * MS, 810 * MS, AXIS)]}, ios=True)),
                     (android([510]), iphone([810, 2100]))]:
            with self.assertRaises(ValueError):
                pair.compare(a, b, RATE, WINDOW)
        with self.assertRaises(ValueError):
            pair.compare(android([500]), iphone([800]), "attitude", WINDOW)

    def test_local_cli_prints_only_a_complete_aggregate(self):
        with TemporaryDirectory() as temp:
            a, b = Path(temp) / "trip-a.zip", Path(temp) / "trip-b.zip"
            first, second = android([450, 550]).getvalue(), iphone([750, 850]).getvalue()
            a.write_bytes(first)
            b.write_bytes(second)
            args = [str(a), str(b), "--stream", RATE, "--android-at", "0.5", "--iphone-at", "0.800000000",
                    "--before", "0.1", "--after", "0.1", "--tolerance-ms", "0", "--aligned-axes"]

            def invoke(expected):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(pair.main(args), expected)
                for token in [temp, PRIVATE, "trip-a", "trip-b", "values_native"]:
                    self.assertNotIn(token, out.getvalue() + err.getvalue())
                if expected == 2:
                    self.assertEqual(out.getvalue(), "")
                    self.assertTrue(err.getvalue())
                    return
                self.assertFalse(err.getvalue())
                return json.loads(out.getvalue())
            original = invoke(0)
            self.assertEqual(original["matched"], 2)
            args.insert(2, "--delay-distribution")
            extra = invoke(0)
            for side in ("android", "iphone"):
                self.assertEqual(extra[side].pop("delay_distribution")["samples"], 2)
            self.assertEqual(extra, original)
            self.assertEqual(a.read_bytes(), first)
            self.assertEqual(b.read_bytes(), second)
            b.write_bytes(iphone([751, 851]).getvalue())
            self.assertEqual(invoke(1)["matched"], 0)
            b.write_bytes(b"invalid")
            invoke(2)
            args.pop()
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                pair.main(args)


if __name__ == "__main__":
    unittest.main()
