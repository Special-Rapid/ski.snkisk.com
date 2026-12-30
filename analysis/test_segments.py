"""Synthetic recording intervals only. Offsets in fixture arguments are milliseconds."""
import contextlib
import csv
import io
import json
import math
import unittest

from session_quality import display, inspect, COLUMNS
from test_session_quality import session, NAME, PRIVATE

MS = 1_000_000
FIRST = ((80, "pause"), (100, "resume"))
SECOND = ((145, "pause"), (200, "resume"))
RATES = FIRST + ((100, "rate_100hz"),) + SECOND + ((200, "rate_50hz"),)


def changed_rate(sensor=None):
    def update(rows, files):
        files["metadata.json"]["requested_hz"] = 25
        if sensor is not None:
            files["recording-quality.json"][NAME]["initial_sensor"] = sensor
        files["end.json"]["rate_changes"] = 2
        files["end.json"]["final_requested_hz"] = 50
    return session((0, 40, 101, 111, 121, 201, 221, 241), duration=260, events=RATES,
                   receive=(1, 42, 104, 114, 124, 210, 230, 250), change=update)


def partial_failure(*, include_failed_row=False, failures=1, sensor=None):
    def update(rows, files):
        files["sensor-capabilities.json"]["gyroscope"] = "active"
        series = rows if include_failed_row else [rows[0], rows[-1]]
        table = io.StringIO()
        writer = csv.DictWriter(table, fieldnames=sorted(COLUMNS))
        writer.writeheader()
        for number, row in enumerate(series, 1):
            writer.writerow(dict(row, stream_id="gyroscope", sequence=number))
        files["gyroscope.csv"] = table.getvalue()
        files["recording-quality.json"]["gyroscope"] = {"count": len(series), "resume_failures": failures}
        if sensor is not None:
            files["recording-quality.json"]["gyroscope"]["initial_sensor"] = sensor
        files["end.json"]["samples"] += len(series)
    return session((20, 105, 220), events=FIRST + ((100, "resume_failed_gyroscope"),) + SECOND,
                   duration=260, change=update)


class SegmentTests(unittest.TestCase):
    def test_axis_peaks_count_either_sign_once_per_row_only_until_the_first_pause(self):
        for stream, unit in [(NAME, "m/s²"), ("gyroscope", "rad/s")]:
            def update(rows, files):
                sensor = dict(maximum_range=10.1, resolution=0.001, vendor=PRIVATE)
                files["recording-quality.json"][stream]["initial_sensor"] = sensor
                for row, vector in zip(rows, ("-10.09999 10 0", "10.1 -10.1 0", "0 0 -10.10001",
                                              "0 -10.1 3", "50 60 70")):
                    row["values_native"] = vector

            report = inspect(session((5, 25, 45, 65, 110), duration=130, events=FIRST,
                                     change=update, stream=stream))
            self.assertFalse(report["issues"])
            result = report["streams"][stream]
            first, after = result["segments"]
            self.assertEqual(first["max_abs_by_axis"], [10.1, 10.1, 10.10001])
            self.assertEqual(first["at_or_above_range"], 3)
            self.assertNotIn("at_or_above_range", after)
            self.assertNotIn("max_abs_by_axis", after)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                display(report, segments=True)
            self.assertIn(unit, output.getvalue())
            self.assertIn("resolution 0.001", output.getvalue())
            self.assertEqual(output.getvalue().count("samples at or above the initial range 3"), 1)
            self.assertNotIn(PRIVATE, output.getvalue() + json.dumps(report))

    def test_unknown_declarations_are_independent_and_old_reports_are_unchanged(self):
        timing = dict(reporting_mode=0, min_delay_us=10000, max_delay_us=200000)
        baseline = inspect(changed_rate(timing))
        for bad in (None, True, -1, 0, "10", {}, [], 1e-50, 1e39, math.inf, math.nan):
            report = inspect(changed_rate(dict(timing, maximum_range=bad, resolution=bad)))
            self.assertEqual(report, baseline)
        only_range = inspect(changed_rate(dict(maximum_range=2, resolution=-1)))["streams"][NAME]
        self.assertEqual(only_range["segments"][0]["at_or_above_range"], 0)
        self.assertNotIn("resolution", only_range["initial_sensor"])
        only_step = inspect(changed_rate(dict(maximum_range=0, resolution=0.01)))["streams"][NAME]
        self.assertEqual(only_step["initial_sensor"]["resolution"], 0.01)
        self.assertNotIn("at_or_above_range", only_step["segments"][0])

    def test_shape_nonfinite_and_inconsistent_rows_cannot_give_partial_peaks(self):
        for first, times, events in [("1 2", (25, 50), ()), ("1 2 3 4", (25, 50), ()),
                                     ("1 nan 3", (25, 50), ()), ("1 2 3", (25, 25), ()),
                                     ("1 2 3", (25, 90, 120), FIRST)]:
            def update(rows, files):
                rows[0]["values_native"] = first
                files["recording-quality.json"][NAME]["initial_sensor"] = {"maximum_range": 1}

            item = inspect(session(times, events=events, change=update))["streams"][NAME]
            self.assertNotIn("max_abs_by_axis", item["segments"][0])
            self.assertNotIn("at_or_above_range", item["segments"][0])
            if "nan" in first:
                self.assertIn("invalid_values", item["issues"])

    def test_range_comparison_is_limited_to_the_two_primary_streams(self):
        for name in ("gravity", "gyroscope-uncalibrated", "magnetometer", "rotation-vector"):
            def update(rows, files):
                files["recording-quality.json"][name]["initial_sensor"] = dict(maximum_range=1, resolution=1)

            item = inspect(session(change=update, stream=name))["streams"][name]
            self.assertNotIn("maximum_range", item["initial_sensor"])
            self.assertNotIn("resolution", item["initial_sensor"])
            self.assertNotIn("at_or_above_range", item["segments"][0])

    def test_targets_use_initial_reported_limits_not_observed_frequency(self):
        sensor = dict(reporting_mode=0, min_delay_us=20_000, max_delay_us=30_000,
                      fifo_reserved_events=0, fifo_max_events=120, vendor=PRIVATE)
        report = inspect(changed_rate(sensor))
        stream = report["streams"][NAME]
        self.assertEqual(stream["initial_sensor"], {k: v for k, v in sensor.items() if k != "vendor"})
        self.assertEqual([s["target_vs_initial_sensor"] for s in stream["segments"]],
                         ["below_min_hz", "above_max_hz", "within_range"])
        self.assertEqual([s["measured_hz"] for s in stream["segments"]], [25, 100, 50])
        self.assertFalse(report["issues"])
        self.assertNotIn(PRIVATE, repr(report))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            display(report, segments=True)
        self.assertIn("initial sensor", output.getvalue())
        self.assertIn("above_max_hz", output.getvalue())
        self.assertIn("target 100 Hz, measured 100.0 Hz", output.getvalue())

    def test_incomplete_or_contradictory_limits_never_imply_support(self):
        for mode, low, high in [(1, 20000, 30000), (True, 20000, 30000), (0, 0, -1),
                                (None, 1, 80000), (0, 40001, 40000), (0, True, 2 ** 31),
                                (0, PRIVATE, []), (0, 10000, 0)]:
            with self.subTest(mode=mode, low=low, high=high):
                sensor = dict(reporting_mode=mode, min_delay_us=low, max_delay_us=high,
                              fifo_reserved_events=False, fifo_max_events=PRIVATE)
                result = inspect(changed_rate(sensor))
                self.assertFalse(result["issues"])
                self.assertNotIn(PRIVATE, repr(result))
                stream = result["streams"][NAME]
                self.assertIsNone(stream["initial_sensor"]["fifo_reserved_events"])
                self.assertIsNone(stream["initial_sensor"]["fifo_max_events"])
                self.assertEqual([s["target_vs_initial_sensor"] for s in stream["segments"]], ["unknown"] * 3)

    def test_one_limit_can_exclude_a_target_but_cannot_confirm_support(self):
        for bounds, expected in [
                (dict(min_delay_us=10001), ["unknown", "above_max_hz", "unknown"]),
                (dict(max_delay_us=39999), ["below_min_hz", "unknown", "unknown"]),
                (dict(min_delay_us=10000, max_delay_us=40000), ["within_range"] * 3)]:
            stream = inspect(changed_rate(dict(reporting_mode=0, **bounds)))["streams"][NAME]
            self.assertEqual([s["target_vs_initial_sensor"] for s in stream["segments"]], expected)

    def test_registration_failure_and_legacy_summary_get_no_comparison(self):
        sensor = dict(reporting_mode=0, min_delay_us=10000, max_delay_us=40000)
        streams = inspect(partial_failure(sensor=sensor))["streams"]
        self.assertNotIn("initial_sensor", streams[NAME])
        self.assertNotIn("target_vs_initial_sensor", streams[NAME]["segments"][0])
        self.assertEqual([s["target_vs_initial_sensor"] for s in streams["gyroscope"]["segments"]],
                         ["within_range", "unknown", "within_range"])
        self.assertNotIn("initial_sensor", inspect(changed_rate(PRIVATE))["streams"][NAME])

    def test_rate_and_receipt_origin_follow_each_resume(self):
        report = inspect(changed_rate())
        self.assertEqual(report["requested_hz"], 25)
        self.assertFalse(report["issues"])
        segments = report["streams"][NAME]["segments"]
        self.assertEqual([part["segment"] for part in segments], [0, 1, 2])
        self.assertEqual([p["count"] for p in segments], [2, 3, 3])
        self.assertEqual([p["first_receipt_after_start_ns"] for p in segments], [MS, 4 * MS, 10 * MS])
        self.assertEqual([p["start_ns"] for p in segments], [0, 100 * MS, 200 * MS])
        self.assertEqual([p["end_ns"] for p in segments], [80 * MS, 145 * MS, 260 * MS])
        for part, hz in zip(segments, [25, 100, 50]):
            self.assertEqual(part["state"], "observed")
            self.assertEqual(part["requested_hz"], hz)
            self.assertEqual(part["measured_hz"], hz)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            display(report, segments=True)
        self.assertIn("target 100 Hz, measured 100.0 Hz", output.getvalue())
        self.assertNotIn(PRIVATE, output.getvalue())

    def test_empty_and_single_sample_intervals_never_imply_a_rate(self):
        result = inspect(session((40, 220), duration=255, events=FIRST + SECOND + ((240, "pause"),)))
        segments = result["streams"][NAME]["segments"]
        self.assertEqual([s["state"] for s in segments], ["observed", "empty", "observed"])
        self.assertEqual([s["measured_hz"] for s in segments], [None, None, None])
        self.assertEqual([s["requested_hz"] for s in segments], [50, 50, 50])
        self.assertIsNone(segments[1]["first_receipt_after_start_ns"])
        self.assertEqual(segments[1]["max_gap_including_edges_ns"], 45 * MS)
        self.assertEqual(segments[2]["end_ns"], 240 * MS)

    def test_one_failed_registration_is_distinct_from_an_empty_segment(self):
        report = inspect(partial_failure())
        failed = report["streams"]["gyroscope"]
        self.assertEqual([s["state"] for s in failed["segments"]],
                         ["observed", "registration_failed", "observed"])
        self.assertIn("resume_registration_failed", failed["issues"])
        self.assertNotIn("summary_mismatch", report["issues"])
        self.assertTrue(all(s["state"] == "observed" for s in report["streams"][NAME]["segments"]))
        self.assertIn("summary_mismatch", inspect(partial_failure(failures=2))["issues"])
        failed = inspect(partial_failure(include_failed_row=True))["streams"]["gyroscope"]
        self.assertEqual(failed["segments"][1]["state"], "inconsistent")
        self.assertIn("inconsistent_segment", failed["issues"])

    def test_invalid_changes_cannot_grant_screen_off_coverage(self):
        for bad in [((100, "rate_25hz"),), ((80, "pause"), (100, "rate_25hz"), (100, "resume")),
                    FIRST + ((101, "rate_25hz"),), FIRST + ((100, "rate_25hz"), (100, "rate_100hz")),
                    FIRST + ((100, "rate_50hz"),), FIRST + ((100, "rate_80hz"),),
                    FIRST + ((100, "resume_failed_unknown"),), FIRST + ((100, "resume_failed_accelerometer"),)]:
            with self.subTest(events=bad):
                report = inspect(session((10, 110), duration=150, events=((0, "screen_off"),) + bad))
                self.assertIn("invalid_segment_settings", report["issues"])
                self.assertEqual(report["screen_off_status"], "unknown")
                self.assertEqual(report["streams"][NAME]["segments"], [])

    def test_final_request_must_agree_with_resume_markers(self):
        for final in (100, "50", None):
            def mismatch(rows, files):
                files["end.json"]["final_requested_hz"] = final
            report = inspect(session((0, 205), events=RATES, change=mismatch))
            self.assertIn("rate_summary_mismatch", report["issues"])
            self.assertEqual(report["streams"][NAME]["segments"], [])

    def test_missing_or_extra_changes_are_reported(self):
        def mismatch(rows, files):
            files["end.json"]["rate_changes"] = 1
        for events in [None, RATES]:
            report = inspect(session((0, 205), events=events, change=mismatch))
            self.assertIn("rate_summary_mismatch", report["issues"])
            self.assertEqual(report["streams"][NAME]["segments"], [])

    def test_contradictory_receipt_order_does_not_invent_first_receipt(self):
        report = inspect(session((0, 10), receive=(25, 20), events=None))
        interval = report["streams"][NAME]["segments"][0]
        self.assertEqual(interval["state"], "inconsistent")
        self.assertIsNone(interval["first_receipt_after_start_ns"])
        self.assertIsNone(interval["measured_hz"])

    def test_unknown_end_or_interruption_does_not_infer_an_active_interval(self):
        def legacy(rows, files):
            del files["end.json"]["elapsed_ns"]
        for archive in [session(events=None, change=legacy), session(reason="interrupted")]:
            self.assertEqual(inspect(archive)["streams"][NAME]["segments"], [])
        report = inspect(session(events=None))
        self.assertEqual(len(report["streams"][NAME]["segments"]), 1)
