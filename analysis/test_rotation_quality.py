"""Use synthetic Android values, including recordings that cannot be replayed."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import replay
import session_quality as quality
from test_replay import single
from test_session_quality import ANCHOR, PRIVATE, session


GAME = "game-rotation-vector"
ZERO = "0 0 0 0"
VALID = "0 0 0"


def recording(values, *, stream=GAME, change=None, **kwargs):
    def write(rows, files):
        for row, raw in zip(rows, values):
            row["values_native"] = raw
        if change:
            change(rows, files)
    times = kwargs.pop("times", range(0, len(values) * 20, 20))
    return session(times, change=write, stream=stream, **kwargs)


def diagnosis(source, stream=GAME):
    return quality.inspect(source, rotation_quality=True)["streams"][stream]["rotation_quality"]


class RotationQualityTests(unittest.TestCase):
    def test_rotation_components_match_replay(self):
        cases = [(VALID, None), ("0 0 0 -1", None), ("0 0 1 0 -1", None),
                 ("0 0 0 1 1000000000000", None), ("1.00099 0 0", None),
                 ("0 0 0 0.99901", None), (ZERO, "zero_quaternion"),
                 ("0 -0 0 0 1", "zero_quaternion"), ("0 0 0 0.99899", "non_unit"),
                 ("1.00101 0 0", "non_unit"), ("0 0", "component_count"),
                 ("0 0 0 1 0 0", "component_count"), ("0 0 0 1 nan", "non_finite"),
                 ("0 inf 0", "non_finite"), ("0 0 0 1 1.1e12", "out_of_range")]
        for name in ("rotation-vector", GAME, "geomagnetic-rotation-vector"):
            for value, error in cases:
                with self.subTest(stream=name, error=error, value=value):
                    stats = diagnosis(recording([value], stream=name), name)
                    self.assertEqual(stats["reasons"], {error: 1} if error else {})
                    self.assertEqual(stats["invalid_rows"], int(bool(error)))
                    data = single(name, tuple(map(float, value.split())))
                    if error:
                        with self.assertRaises(ValueError):
                            list(replay.replay(data, streams=[name]))
                    else:
                        self.assertEqual(len(list(replay.replay(data, streams=[name]))), 1)

    def test_first_observed_after_each_resume_and_later(self):
        data = recording([ZERO, VALID, ZERO, "0 0 0.5 0", VALID, ZERO],
                         times=[10, 20, 120, 140, 270, 300],
                         events=[(40, "pause"), (100, "resume"), (160, "pause"), (240, "resume")])
        plain = quality.inspect(data)
        with patch.object(quality, "read_csv", wraps=quality.read_csv) as reader:
            report = quality.inspect(data, rotation_quality=True)
        self.assertEqual([c.args[1] for c in reader.call_args_list], ["events.csv", GAME + ".csv"])
        counts = report["streams"][GAME].pop("rotation_quality")
        self.assertEqual(report, plain)
        self.assertEqual(counts, {"invalid_rows": 4, "reasons": {"zero_quaternion": 3, "non_unit": 1},
                                  "first_at_start": 1, "first_after_resume": 1, "later": 2, "unassigned": 0})

    def test_late_damage_leaves_counts_without_claiming_when(self):
        cases = [dict(events=None), dict(reason="interrupted"), dict(times=[50, 40]),
                 dict(receive=[10, 9]), dict(events=[(10, "pause"), (30, "resume")]),
                 dict(change=lambda rows, _: rows[1].update(sequence=3)),
                 dict(change=lambda rows, _: rows[1].update(native_timestamp_ns=100)),
                 dict(change=lambda _, files: files["end.json"].update(samples=7))]
        for options in cases:
            with self.subTest(options=options):
                data = recording([ZERO, ZERO], **options)
                result = diagnosis(data)
                self.assertEqual(result["invalid_rows"], 2)
                self.assertEqual(result["unassigned"], 2)
                self.assertEqual(result["first_at_start"] + result["first_after_resume"] + result["later"], 0)

    def test_empty_and_other_streams(self):
        self.assertEqual(diagnosis(recording([]))["invalid_rows"], 0)
        data = recording([ZERO], stream="gyroscope")
        self.assertEqual(quality.inspect(data), quality.inspect(data, rotation_quality=True))

    def test_first_after_resume_even_when_initial_interval_was_empty(self):
        data = recording([ZERO, VALID, ZERO], times=[130, 150, 160],
                         events=[(40, "pause"), (100, "resume")])
        counts = diagnosis(data)
        self.assertEqual((counts["first_at_start"], counts["first_after_resume"], counts["later"]), (0, 1, 1))

    def test_cli_omits_raw_data_and_keeps_exits(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sensitive.zip"
            def run(*args):
                result = subprocess.run([sys.executable, "-B", quality.__file__, str(path), *args],
                                        text=True, capture_output=True)
                for token in (PRIVATE, str(ANCHOR), "2026-", "0.123456", str(path)):
                    self.assertNotIn(token, result.stdout + result.stderr)
                return result
            for value, expected in (("0 0 0 0.123456", 0), ("NaN 0 0", 1), ("broken", 2)):
                path.write_bytes(recording([value], events=[]).getvalue())
                old = run("--json")
                new = run("--rotation-quality", "--json")
                self.assertEqual((old.returncode, new.returncode), (expected, expected))
                if expected == 2:
                    self.assertEqual((new.stderr, new.stdout), (old.stderr, ""))
                else:
                    report = json.loads(new.stdout)
                    stats = report["streams"][GAME].pop("rotation_quality")
                    self.assertEqual(stats["invalid_rows"], 1)
                    self.assertEqual(report, json.loads(old.stdout))
                    text = run("--rotation-quality", "--segments").stdout
                    self.assertIn("Invalid rotation values: 1 of 1", text)
                    self.assertIn("do not change the exit code", text)
