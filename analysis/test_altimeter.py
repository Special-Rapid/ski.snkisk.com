"""The iPhone altimeter provides a pair per event and no sampling-rate setting."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from replay import compare, replay, summarize, TimelineError
from test_iphone_channel import IDENTIFIER, single
from verify_backup import verify
from waveform import analyze


FIRST = "1,100000000,102000000,ok,0.125 101.325"
SECOND = "2,1100000000,1101000000,ok,-2.75 101.356"


def altitude(rows=(FIRST, SECOND), end=None, **kwargs):
    fields = {"schema": 6, "units": ["m", "kPa"], "reference": "first_event",
              "reference_elapsed_ns": "100000000"}
    terminal = {"frames": len(rows), "samples": len(rows), "elapsed_ns": "18000000000", **(end or {})}
    return single("altimeter", fields=fields, end=terminal, rows=rows, swift=True, **kwargs)


def backup(data):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "trial.zip"
        path.write_bytes(data.getvalue())
        return verify(path)[0]["recording"]


class AltimeterTests(unittest.TestCase):
    def test_shared_event_keeps_reference_and_native_cadence(self):
        for order in ("measured", "received"):
            source = altitude()
            values = list(replay(source, order=order))
            self.assertEqual([s.sequence for s in values], [1, 2])
            self.assertEqual([s.unit for s in values], [("m", "hPa")] * 2)
            self.assertEqual([s.values[0] for s in values], [0.125, -2.75])
            self.assertAlmostEqual(values[0].values[1], 1013.25)
            self.assertAlmostEqual(values[1].values[1], 1013.56)
            self.assertEqual([s.gap for s in values], [False, False])
            lines = []
            record = summarize(values, lines.append)["altimeter"]
            self.assertEqual((record["count"], record["first_ns"]), (2, 100_000_000))
            self.assertEqual(json.loads(lines[1])["unit"], ["m", "hPa"])
            self.assertNotIn(IDENTIFIER, "".join(lines))
            report = backup(source)
            self.assertEqual((report["status"], report["motion_rows"]), ("counts_match", 2))
            self.assertEqual(report["quality_warnings"], [])
        # Meters and hPa have no common scalar norm.
        with self.assertRaises(ValueError):
            compare(altitude(), altitude(), "altimeter", "altimeter")

    def test_window_keeps_original_reference_and_separate_scales(self):
        report, svg = analyze(altitude(), ["altimeter"], start=1_000_000_000)
        self.assertEqual(report["reference_elapsed_ns"], 100_000_000)
        self.assertFalse(report["review"])
        height, pressure = report["streams"]["relative-altitude"], report["streams"]["pressure"]
        self.assertEqual((height["unit"], pressure["unit"]), ("m", "hPa"))
        self.assertEqual(height["window"]["axes"]["relative_altitude"], {"min": -2.75, "max": -2.75})
        self.assertAlmostEqual(pressure["window"]["axes"]["pressure"]["min"], 1013.56)
        self.assertNotIn(IDENTIFIER, svg)
        self.assertIn("初回からの相対高度", svg)
        self.assertNotIn("250 ms", svg)
        self.assertIn("10 秒超", svg)
        self.assertEqual(backup(altitude((FIRST,)))["motion_rows"], 1)
        self.assertEqual(analyze(altitude((FIRST,)))[0]["streams"]["pressure"]["samples"], 1)

    def test_gap_threshold_and_warnings_apply_to_both_panels(self):
        exact = altitude((FIRST, "2,10100000000,10100000000,ok,-1 100"))
        report, svg = analyze(exact)
        self.assertFalse(report["review"])
        self.assertEqual(svg.count("測定間隔 10 秒超 0 回"), 2)
        for status, measured, received in (("gap", 10_100_000_001, 10_100_000_001),
                                            ("early_receipt", 120_000_000, 110_000_000)):
            data = altitude((FIRST, f"2,{measured},{received},{status},-1 101"), end={"timing_warnings": 1})
            wave, svg = analyze(data, width=1)
            self.assertTrue(wave["review"])
            self.assertEqual(svg.count(f"測定間隔 10 秒超 {int(status == 'gap')} 回"), 2)
            for trace in wave["streams"].values():
                self.assertEqual(trace["window"]["breaks"], 1)
                self.assertEqual(trace["gaps"], int(status == "gap"))
            self.assertEqual(backup(data)["quality_warnings"], ["gap", "timing"] if status == "gap" else ["timing"])
        duplicate = altitude((FIRST, "2,100000000,102000000,duplicate,0 101"), end={"timing_warnings": 1})
        self.assertIn("duplicate", backup(duplicate)["quality_warnings"])
        with self.assertRaises(TimelineError):
            list(replay(duplicate))

    def assert_rejected(self, **options):
        source = altitude(**options)
        with self.assertRaises((ValueError, KeyError)):
            list(replay(source))
        self.assertNotEqual(backup(source)["status"], "counts_match")

    def test_require_precise_projection(self):
        for change in ({"units": ["m", "hPa"]}, {"units": ["kPa", "m"]}, {"requested_hz": 1},
                       {"reference": "sea_level"}, {"reference_elapsed_ns": "-1"},
                       {"reference_elapsed_ns": "1100000000"}, {"reference_elapsed_ns": "0100000000"},
                       {"unit": "m"}, {"stream": "pressure"}, {"schema": 5}, {"start_ns": "100"}):
            with self.subTest(meta=change):
                self.assert_rejected(meta=change)
        for change in ({"frames": 1}, {"samples": 3}, {"reason": "interrupted"}, {"stream_status": "silent"},
                       {"timing_warnings": 1}, {"elapsed_ns": "10800000000001"},
                       {"excluded_before_start": 1, "timing_warnings": 1}):
            with self.subTest(end=change):
                self.assert_rejected(end=change)
        self.assert_rejected(extra={"gyroscope.csv": "other"})
        self.assert_rejected(streams={"altimeter": "active", "pressure": "active"})
        self.assert_rejected(rows=())

    def test_no_missing_half_or_silent_timing_repair(self):
        for values in ("1", "1 0", "0 -100", "0 NaN", "0 1e309", "0 1e-500", "1e15 0.1", "0 1 2", "1  2"):
            self.assert_rejected(rows=(FIRST, SECOND.replace("-2.75 101.356", values)))
        for row in (SECOND.replace("ok", "gap"), SECOND.replace("2,", "3,"),
                    SECOND.replace("1100000000", "-1"), SECOND.replace("1101000000", "18000000001")):
            self.assert_rejected(rows=(FIRST, row))
