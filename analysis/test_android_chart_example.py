"""Prevent drift between the example in the Android picker and the PC editor."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

import ski_chart


ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "app/src/main/res/raw/practice_chart.json"
DATA = ROOT / "analysis/examples/chart"


class AndroidChartExampleTests(unittest.TestCase):
    def test_android_preview_bundles_the_same_example_as_the_pc_editor(self):
        sample = ski_chart.read(CHART)
        self.assertEqual(ski_chart.validate(ski_chart.EXAMPLE), sample)
        self.assertEqual(12, ski_chart.preview(sample)["targets"])

    def score(self, *options):
        inputs = [DATA / (name + ".csv.example") for name in ("windows", "reference", "anchors")]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(0, ski_chart.main(["score", str(CHART), *map(str, inputs), *options]))
        return output.getvalue()

    def test_sample_distinguishes_missing_input_from_unscored_targets(self):
        result = json.loads(self.score())
        self.assertEqual((result["scored"], result["score_percent"], result["max_combo"]), (10, 76, 4))
        first, rest, last = result["sections"]
        self.assertEqual(rest["status"], "rest")
        self.assertEqual(last["judgements"][0]["target_ns"], 18_125_000_000)
        self.assertEqual([first["max_combo"], last["max_combo"]], [3, 4])
        hits = first["judgements"]
        self.assertEqual([item["error_ns"] for item in hits[:2]], [-40_000_000, 80_000_000])
        self.assertEqual([(hits[i]["grade"], hits[i]["reason"]) for i in (3, 5, 6)],
                         [("SKIP", "safety"), ("UNKNOWN", "unknown"), ("MISS", "no_match")])

    def test_sample_explains_the_same_timings_in_text_and_in_the_first_plot(self):
        report = self.score("--text")
        plot = ET.fromstring(self.score("--svg", "1", "1"))
        self.assertEqual(plot.tag, "{http://www.w3.org/2000/svg}svg")
        labels = " ".join(plot.itertext())
        for item in ("40 ms 早い", "80 ms 遅い", "安全のための中断", "未確認", "範囲内の切り替えなし"):
            self.assertIn(item, report)
            self.assertIn(item, labels)
