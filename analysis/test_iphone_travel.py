"""Round trips of elapsed iPhone travel data without a motion recording."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from iphone_travel import COLUMNS, SOURCE
import travel_quality
import verify_backup


TOKEN = "2a113035-36a8-4911-a79a-760adb19bc77"
META = dict(schema=9, source=SOURCE, clock="sessionElapsed", session_id=TOKEN, start_ns="0")
END = dict(reason="time_limit", elapsed_ns="6000000000", samples=2, travel_status="finished",
           held=0, valid_speed=2, valid_course=2)
ROW = [TOKEN, "1", "0", "5000000000", "estimated", "0.0", "0", "true", "0",
       "0.0", "true", "3.0", "false", "unknown"]


def sample(**changes):
    values = dict(zip(COLUMNS, ROW))
    values.update(changes)
    return [values[key] for key in COLUMNS]


SECOND = sample(sequence="2", estimated_elapsed_ns="1", course_deg="359.91", speed_mps="4.01234567")


def make(first=ROW, second=SECOND, *, columns=COLUMNS, metadata=META, end=END, extra=False):
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("metadata.json", json.dumps(metadata))
        archive.writestr("end.json", json.dumps(end))
        archive.writestr("travel.csv", "".join(",".join(row) + "\n" for row in (columns, first, second)))
        if extra:
            archive.writestr("markers.json", "{}")
    data.seek(0)
    return data


class IPhoneTravelTests(unittest.TestCase):
    def test_same_receipt_independent_monotonic_estimates(self):
        result = travel_quality.inspect(make())
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["max_age_ns"], 5_000_000_000)
        self.assertEqual(result["timing"], {"estimated": 2})
        self.assertEqual(result["valid_course"], 2)
        self.assertEqual(result["sources"]["accessory"], {"unknown": 2})
        for text in [TOKEN, "359.91", "4.01234567"]:
            self.assertNotIn(text, json.dumps(result))

    def test_validity_is_per_field_and_timing(self):
        first = sample(speed_accuracy_mps="-1", speed_valid="false", simulated="true")
        second = sample(sequence="2", timing="duplicate", estimated_elapsed_ns="",
                        course_valid="false", speed_valid="false")
        end = dict(END, valid_speed=0, valid_course=1, held=1, travel_status="interrupted")
        report = travel_quality.inspect(make(first, second, end=end))
        self.assertEqual(report["timing"], {"estimated": 1, "duplicate": 1})
        self.assertEqual(report["issues"], ["subscription_ended", "held_measurements", "missing_fields", "simulated"])
        self.assertEqual(report["valid_course"], 1)
        self.assertEqual(report["valid_speed"], 0)

    def test_invalid_observations_are_not_stationary(self):
        first = sample(estimated_elapsed_ns="", timing="future", speed_valid="false", course_valid="false")
        second = first.copy()
        second[1] = "2"
        end = dict(END, elapsed_ns="41000000000", held=2, valid_speed=0, valid_course=0, travel_status="silent")
        report = travel_quality.inspect(make(first, second, end=end))
        self.assertIsNone(report["max_age_ns"])
        self.assertEqual(report["estimated_max_gap_including_edges_ns"], 41_000_000_000)
        self.assertIn("measurement_gap", report["issues"])
        self.assertIn("no_recent_reading", report["issues"])

    def test_mismatched_values_or_timelines_do_not_pass(self):
        for change in [dict(estimated_elapsed_ns="0"), dict(sequence="1"), dict(sequence="3"),
                       dict(session_id=TOKEN[::-1]), dict(received_elapsed_ns="4999999999"),
                       dict(received_elapsed_ns="5000000002"), dict(received_elapsed_ns="6000000001"),
                       dict(estimated_elapsed_ns="5000000001"), dict(timing="reversed"),
                       dict(timing="estimated", estimated_elapsed_ns=""), dict(course_deg="-1"),
                       dict(speed_accuracy_mps="-1"), dict(course_accuracy_deg="-1"),
                       dict(horizontal_accuracy_m="-1"), dict(speed_mps="nan"), dict(course_deg="360"),
                       dict(simulated="maybe"), dict(accessory="1"), dict(speed_valid="false")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                travel_quality.inspect(make(second=sample(**{"sequence": "2", "estimated_elapsed_ns": "1", **change})))

    def test_extra_data_identity_and_summary_must_match(self):
        for data in [make(columns=COLUMNS[::-1]), make(extra=True), make(metadata=dict(META, schema=True)),
                     make(metadata=dict(META, start_utc="private")), make(metadata=dict(META, session_id="bad")),
                     make(end=dict(END, samples=3)), make(end=dict(END, reason="interrupted")),
                     make(end=dict(END, travel_status="writeFailed")), make(end=dict(END, held=True)),
                     make(end=dict(END, travel_status="limitReached")),
                     make(end=dict(END, valid_course=0)), make(end=dict(END, valid_speed=0))]:
            with self.assertRaises(ValueError):
                travel_quality.inspect(data)

    def test_device_stop_details_are_not_export_states(self):
        for detail in ("lowStorage", "notAuthorized", "reducedAccuracy", "unavailable",
                       "sensorError", "overloaded", "clockChanged"):
            with self.subTest(detail=detail), self.assertRaises(ValueError):
                travel_quality.inspect(make(end=dict(END, travel_status=detail)))

    def test_copy_check_separates_quality_from_transfer(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "private-trip.zip"
            copy = path.with_name("second.zip")
            path.write_bytes(make(end=dict(END, travel_status="interrupted")).getvalue())
            copy.write_bytes(path.read_bytes())
            result, code = verify_backup.verify(path, copy)
            self.assertEqual(code, 0)
            self.assertEqual(result["copy"]["status"], "identical")
            self.assertEqual(result["recording"]["travel_rows"], 2)
            self.assertEqual(result["recording"]["quality_warnings"], ["subscription_ended"])
            copy.write_bytes(make().getvalue())
            self.assertEqual(verify_backup.verify(path, copy)[1], 1)
            path.write_bytes(make(extra=True).getvalue())
            self.assertEqual(verify_backup.verify(path)[1], 2)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stderr(err), redirect_stdout(out):
                self.assertEqual(travel_quality.main([str(path)]), 2)
            self.assertEqual(out.getvalue(), "")
            self.assertNotIn("private-trip", err.getvalue())


if __name__ == "__main__":
    unittest.main()
