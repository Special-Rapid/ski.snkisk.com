"""Android pressure stays scalar and can be explicitly inspected in hPa."""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import replay
from test_replay import make, MS, single, XYZ
from test_waveform import paths
from waveform import analyze


def fixture(*values):
    return make({"pressure": [(n * MS, n * MS, (v,)) for n, v in enumerate(values)]})


class PressureTests(unittest.TestCase):
    def test_replay_and_exact_time_comparison(self):
        readings = list(replay.replay(fixture(981.25, 981.5), ["pressure"]))
        self.assertEqual([s.unit for s in readings], ["hPa", "hPa"])
        self.assertEqual([s.values for s in readings], [(981.25,), (981.5,)])
        output = []
        replay.summarize(readings, output.append)
        self.assertEqual(json.loads(output[1])["values"], [981.5])
        result = replay.compare(fixture(981.25, 980), fixture(981.5, 981.25), "pressure", "pressure")
        self.assertEqual((result["matched_times"], result["unit"], result["max_difference"]), (2, "hPa", 1.25))
        with self.assertRaises(ValueError):
            replay.compare(fixture(981), single("gravity", XYZ), "pressure", "gravity")

    def test_explicit_only_in_both_tools(self):
        source = make({"gravity": [(0, 0, XYZ)], "pressure": [(0, 0, (999.0,))]})
        self.assertEqual([s.stream for s in replay.replay(source)], ["gravity"])
        self.assertEqual(set(analyze(source)[0]["streams"]), {"gravity"})
        for names in [None, ["gravity"]]:
            with self.assertRaises(ValueError):
                list(replay.replay(fixture(1000), names))
        with self.assertRaises(ValueError):
            list(replay.replay(single("pressure", (999,), ios=True), ["pressure"]))

    def test_a_missing_or_invalid_value_is_never_filled(self):
        for raw in [(), (10, 20), (0,), (-5,), (float("nan"),), (float("inf"),)]:
            with self.assertRaises(ValueError):
                analyze(single("pressure", raw), ["pressure"])

    def test_small_variation_retains_both_peaks_and_absolute_scale(self):
        result, svg = analyze(fixture(1013.25, 1013.30, 1013.20, 1013.25), ["pressure"], width=1)
        window = result["streams"]["pressure"]["window"]
        self.assertEqual(window["axes"], {"pressure": {"min": 1013.2, "max": 1013.3}})
        self.assertIn("気圧   hPa", svg)
        labels = [elem.text for elem in ET.fromstring(svg).iter() if elem.tag.endswith("text")]
        self.assertFalse(set("XYZW").intersection(labels))
        self.assertIn("1013.250", labels)
        line, = paths(svg)
        y = [float(v) for v in re.findall(r"[ML][0-9.]+ ([0-9.]+)", line)]
        self.assertEqual(len(y), 4)
        self.assertGreater(y[2] - y[1], 40)
        self.assertEqual(y[0], y[3])

    def test_flat_and_zoomed_windows_keep_their_absolute_value(self):
        report, svg = analyze(fixture(970, 985, 985, 999), ["pressure"], start=MS, span=MS)
        self.assertEqual(report["streams"]["pressure"]["window"]["axes"]["pressure"], {"min": 985, "max": 985})
        for tick in ["984.995", "985.000", "985.005"]:
            self.assertIn(tick, svg)
        self.assertEqual(paths(svg)[0].count("L"), 1)

    def test_sequence_gap_pause_and_measurement_gap_each_cut_the_line(self):
        rows = [(0, 0, (980,)), (MS, MS, (981,), 3), (80 * MS, 80 * MS, (980,), 4),
                (500 * MS, 500 * MS, (979,), 5)]
        source = make({"pressure": rows})
        with ZipFile(source, "a") as archive:
            archive.writestr("events.csv", "session_elapsed_ns,event\n2000000,pause\n70000000,resume\n")
        result, svg = analyze(source, ["pressure"], width=1)
        stats = result["streams"]["pressure"]
        self.assertEqual((stats["missing_sequences"], stats["gaps"], stats["window"]["breaks"]), (1, 1, 3))
        self.assertEqual(paths(svg)[0].count("M"), 4)
        self.assertEqual(result["visible_pauses_ns"], [[2 * MS, 70 * MS]])


if __name__ == "__main__":
    unittest.main()
