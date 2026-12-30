"""Run real CLI entry points with synthetic arguments. No user records are used."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_replay import single


TOOLS = {
    "session_quality": ["a.zip"],
    "compare_motion": ["a.zip", "b.zip", "--stream", "gravity", "--aligned-axes", "--android-at", "1",
                       "--iphone-at", "1", "--before", "1", "--after", "1", "--tolerance-ms", "5"],
    "check_attitude": ["a.zip"],
    "check_quarter_turn": ["a.zip", "--direction", "clockwise"],
    "prepare_review": ["a.zip", "--output", "out"],
    "replay": ["a.zip"],
    "turn_candidates": ["a.zip", "--stream", "gyroscope", "--output", "out"],
    "candidate_motion": ["a.zip", "--review", "review", "--stream", "gyroscope", "--tolerance-ms", "150"],
    "waveform": ["a.zip", "--output", "out"],
    "evaluate_turns": ["a", "b", "c", "--algorithm", "test-v1", "--tolerance-ms", "50"],
    "review_rhythm": ["a", "b"],
    "travel_quality": ["a.zip"],
    "pressure_change": ["a.zip"],
    "device_report": ["a.zip"],
    "screen_check": ["a.zip"],
    "verify_backup": ["a.zip"],
    "recover_motion": ["a.zip"],
}
ERROR = "Invalid arguments. Use --help to check the command format.\n"


class PrivateArgumentsTests(unittest.TestCase):
    def invoke(self, cwd, name, args):
        script = Path(__file__).resolve().with_name(name + ".py")
        return subprocess.run([sys.executable, "-B", str(script), *args], cwd=cwd,
                              text=True, capture_output=True, timeout=15)

    def rejected(self, cwd, name, args):
        result = self.invoke(cwd, name, args)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, ERROR)

    def test_extra_input_is_not_repeated_and_help_stays_available(self):
        with TemporaryDirectory() as tmp:
            for name, args in TOOLS.items():
                with self.subTest(name=name):
                    self.rejected(tmp, name, [*args, str(Path(tmp) / "private-trip.zip")])
                    help_result = self.invoke(tmp, name, ["--help"])
                    self.assertEqual(help_result.returncode, 0)
                    self.assertIn("--help", help_result.stdout)
                    self.assertNotIn(tmp, help_result.stdout + help_result.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_numeric_and_choice_errors_do_not_echo_values(self):
        with TemporaryDirectory() as tmp:
            for name, option in [("replay", "--order"), ("turn_candidates", "--timing"),
                                 ("waveform", "--columns"), ("session_quality", "--min-screen-off-seconds"),
                                 ("evaluate_turns", "--tolerance-ms"), ("check_quarter_turn", "--direction")]:
                with self.subTest(name=name):
                    self.rejected(tmp, name, [*TOOLS[name], option, "private-value"])

    def test_raw_output_needs_the_full_option(self):
        with TemporaryDirectory() as tmp:
            original = single("gyroscope", [1, 2, 3]).getvalue()
            path = Path(tmp) / "private.zip"
            path.write_bytes(original)
            self.rejected(tmp, "replay", [path, "--sam"])
            raw = self.invoke(tmp, "replay", [path, "--samples"])
            self.assertEqual(raw.returncode, 0)
            self.assertEqual(json.loads(raw.stdout)["values"], [1, 2, 3])
            summary = self.invoke(tmp, "replay", [path])
            self.assertEqual(json.loads(summary.stdout), json.loads(raw.stderr))
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
