"""Prevent drift between the example in the Android picker and the PC editor."""
from pathlib import Path
import unittest

import ski_chart


class AndroidChartExampleTests(unittest.TestCase):
    def test_android_preview_bundles_the_same_example_as_the_pc_editor(self):
        root = Path(__file__).resolve().parents[1]
        sample = ski_chart.read(root / "app/src/main/res/raw/practice_chart.json")
        self.assertEqual(ski_chart.validate(ski_chart.EXAMPLE), sample)
        self.assertEqual(12, ski_chart.preview(sample)["targets"])
