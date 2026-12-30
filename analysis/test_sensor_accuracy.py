"""Reported Android accuracy levels are independent of timing and copy checks."""
import contextlib
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import screen_check as check
import session_quality as quality
from test_screen_check import mixed_trial, trial
from test_segments import changed_rate
from test_session_quality import NAME, PRIVATE, session


def with_accuracy(source, levels):
    result = io.BytesIO()
    with ZipFile(source) as archive, ZipFile(result, "w") as output:
        for name in archive.namelist():
            data = archive.read(name)
            if name.endswith(".csv") and name[:-4] in levels:
                table = io.StringIO()
                rows = csv.reader(io.StringIO(data.decode()))
                writer = csv.writer(table)
                writer.writerow(next(rows) + ["accuracy"])
                values = levels[name[:-4]]
                for i, row in enumerate(rows):
                    writer.writerow(row + [values[i % len(values)]])
                data = table.getvalue()
            output.writestr(name, data)
    result.seek(0)
    return result


class AccuracyTests(unittest.TestCase):
    def test_optional_column_and_bounded_categories_in_recording_segments(self):
        old = quality.inspect(changed_rate())
        self.assertNotIn("accuracy_counts", json.dumps(old))
        data = with_accuracy(changed_rate(), {NAME: ["-1", "0", "1", "2", "3", "", PRIVATE, "03"]})
        result = quality.inspect(data)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            quality.display(result, segments=True)
        self.assertNotIn(PRIVATE, out.getvalue() + json.dumps(result))
        self.assertIn("unreliable 1", out.getvalue())
        self.assertIn("unknown 2", out.getvalue())
        item = result["streams"][NAME]
        self.assertEqual(item.pop("accuracy_counts"), {
            "no_contact": 1, "unreliable": 1, "low": 1, "medium": 1, "high": 1, "blank": 1, "unknown": 2})
        self.assertEqual([part.pop("accuracy_counts") for part in item["segments"]], [
            {"no_contact": 1, "unreliable": 1}, {"low": 1, "medium": 1, "high": 1},
            {"blank": 1, "unknown": 2}])
        self.assertEqual(result, old)

    def test_windows_use_measurement_time_including_start_but_excluding_end(self):
        data = session(receive=[0, 100, 200, 300, 501, 502], stream="gravity")
        item = quality.inspect(with_accuracy(data, {"gravity": [0, 1, 2, 2, 3, -1]}))["streams"]["gravity"]
        self.assertEqual(item["screen_off"][0]["accuracy_counts"], {"low": 1, "medium": 2, "high": 1})
        self.assertEqual(sum(item["accuracy_counts"].values()), 6)

    def test_paused_samples_are_retained_only_in_whole_stream(self):
        data = session(events=[(0, "screen_off"), (200, "pause"), (400, "resume")])
        item = quality.inspect(with_accuracy(data, {NAME: [3, 3, 0, 0, 2, 2]}))["streams"][NAME]
        self.assertIn("sample_during_pause", item["issues"])
        self.assertEqual(item["accuracy_counts"], {"high": 2, "unreliable": 2, "medium": 2})
        for group in ("segments", "screen_off"):
            self.assertEqual([part["accuracy_counts"] for part in item[group]], [{"high": 2}, {"medium": 2}])

    def screen(self, fixture, levels, *flags, expected=1):
        data = with_accuracy(io.BytesIO(fixture), levels).getvalue()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "private.zip"
            path.write_bytes(data)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(check.main([str(path), *flags]), expected)
            self.assertEqual(path.read_bytes(), data)
            self.assertNotIn(PRIVATE, out.getvalue())
            return out.getvalue()

    def test_first_of_equal_longest_and_both_screen_intervals_are_independent(self):
        fixture = trial(events=[(0, "screen_off"), (800, "screen_on"), (1200, "screen_off")])
        levels = {NAME: [0] * 40 + [3] * 20 + [2] * 41, "gyroscope": [PRIVATE]}
        text = self.screen(fixture, levels, "--intervals")
        self.assertIn("信頼性なし 40件　注意", text)
        self.assertIn("中 40件", text)
        self.assertNotIn("中 40件　注意", text)
        self.assertIn("不明 40件　注意", text)
        screen = json.loads(self.screen(fixture, levels, "--intervals", "--json"))["screen_off"]
        self.assertEqual(screen["streams"][NAME]["accuracy_counts"], {"unreliable": 40})
        self.assertEqual([item["streams"][NAME]["accuracy_counts"] for item in screen["intervals"]],
                         [{"unreliable": 40}, {"medium": 40}])

    def test_per_interval_sums_across_rate_changes_and_resumes(self):
        screen = json.loads(self.screen(mixed_trial(batch=True), {NAME: [2, 3]}, "--intervals", "--json"))
        for interval in screen["screen_off"]["intervals"]:
            item = interval["streams"][NAME]
            self.assertEqual(sum(item["accuracy_counts"].values()), item["samples"])
            self.assertNotIn("accuracy_counts", interval["streams"]["gyroscope"])

    @patch.object(check, "MIN_DURATION", 2 * quality.SECOND)
    @patch.object(check, "compare", return_value={"status": "identical", "filesystem": "different"})
    def test_all_unreliable_does_not_invalidate_timing_or_copy(self, _):
        fixture = trial()
        flags = "--copy", "dummy", "--json", "--intervals"
        old = json.loads(self.screen(fixture, {}, *flags, expected=0))
        result = json.loads(self.screen(fixture, {NAME: [0], "gyroscope": [2]}, *flags, expected=0))
        screen = result["screen_off"]
        for target in (screen, screen["intervals"][0]):
            self.assertEqual(target["streams"][NAME].pop("accuracy_counts"), {"unreliable": 100})
            self.assertEqual(target["streams"]["gyroscope"].pop("accuracy_counts"), {"medium": 100})
        self.assertEqual(old, result)


if __name__ == "__main__":
    unittest.main()
