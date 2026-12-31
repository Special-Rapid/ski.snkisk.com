"""Synthetic motion and timing fixtures only."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from replay import G, TimelineError
from test_android_motion import motion_zip
from test_check_quarter_turn import android
from test_replay import BASE, MS, PRIVATE, XYZ, elapsed_fixture, make, single
import waveform
from waveform_svg import tick_labels


def paths(svg):
    return [node.get("d") for node in ET.fromstring(svg).iter()
            if node.get("stroke-linecap") == "round"]


def remap(source):
    """Change identifiers, clock anchors and optional data while preserving motion."""
    other = io.BytesIO()
    with ZipFile(source) as old, ZipFile(other, "w") as new:
        for name in old.namelist():
            text = old.read(name).decode().replace(PRIVATE, "another-private-id")
            text = text.replace(str(BASE), str(BASE + 1000)).replace(str(BASE + 1), str(BASE + 1001))
            new.writestr(name, text.replace("2026-01-01", "2027-02-03"))
        new.writestr("travel.csv", "optional-private-fields")
        new.writestr("notes.json", "private-path")
    return other


class WaveformTests(unittest.TestCase):
    def test_measurement_gap_counts_are_independent_of_receipt_delay(self):
        for interval, delay, gaps in ((20 * MS, 500 * MS, 0), (250 * MS, 0, 0), (250 * MS + 1, 0, 1)):
            with self.subTest(interval=interval, delay=delay):
                rows = [(0, 0, XYZ), (interval, interval + delay, XYZ)]
                report, svg = waveform.analyze(make({"gyroscope": rows}))
                channel = report["streams"]["gyroscope"]
                self.assertEqual(channel["max_delay_ns"], delay)
                self.assertEqual(channel["gaps"], gaps)
                self.assertEqual(report["review"], bool(gaps))
                self.assertIn(f"測定間隔 250 ms超 {gaps} 回", svg)
                labels = [node.text for node in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")]
                self.assertTrue(any("受信の遅れ" in text and "summary.json" in text for text in labels))

    def test_extrema_and_original_order_survive_one_column(self):
        rows = [(i * MS, i * MS, (x, -x, 1)) for i, x in enumerate((0, 9, 2, -7, 1))]
        report, svg = waveform.analyze(make({"gravity": rows}), width=1)
        summary = report["streams"]["gravity"]
        self.assertEqual(summary["window"]["axes"]["x"], {"min": -7, "max": 9})
        self.assertEqual(summary["window"]["axes"]["y"], {"min": -9, "max": 7})
        self.assertEqual(summary["window"]["samples"], 5)
        self.assertEqual(summary["max_interval_ns"], MS)
        self.assertFalse(report["review"])
        self.assertEqual(paths(svg)[0].count("L"), 3)
        self.assertLess(paths(svg)[0].index("130.546"), paths(svg)[0].index("131.638"))

    def test_gaps_and_missing_numbers_split_inside_a_single_display_column(self):
        rows = [(0, 0, XYZ), (250 * MS, 250 * MS, XYZ),
                (501 * MS, 502 * MS, XYZ), (502 * MS, 503 * MS, XYZ, 5)]
        report, svg = waveform.analyze(make({"gyroscope": rows}), width=1)
        channel = report["streams"]["gyroscope"]
        self.assertEqual((channel["gaps"], channel["missing_sequences"], channel["window"]["breaks"]),
                         (1, 1, 2))
        self.assertEqual(channel["max_delay_ns"], MS)
        self.assertTrue(report["review"])
        for line in paths(svg):
            self.assertEqual(line.count("M"), 3)
            self.assertEqual(line.count("l0 0"), 2)

    def test_warning_outside_the_view_and_channel_with_no_visible_samples(self):
        data = {"gravity": [(1, 1, XYZ), (500 * MS, 499 * MS, XYZ)],
                "gyroscope": [(MS, MS, XYZ)]}
        report, svg = waveform.analyze(make(data), start=1, span=1)
        self.assertTrue(report["review"])
        summary = report["streams"]["gravity"]
        self.assertEqual(summary["early_receipts"], 1)
        self.assertEqual((summary["min_delay_ns"], summary["max_delay_ns"]), (-MS, 0))
        self.assertEqual(summary["window"]["samples"], 1)
        self.assertEqual(report["streams"]["gyroscope"]["window"]["axes"], {})
        self.assertIn("表示区間 1 件", svg)
        self.assertIn("表示区間 0 件", svg)
        self.assertRegex(svg, r"記録全体 2 件\s+測定間隔 250 ms超 1 回")
        self.assertIn("この時間帯には測定値がありません", svg)
        with self.assertRaises(TimelineError):
            waveform.analyze(make(data), start=2, span=1)

    def test_short_windows_keep_space_for_long_elapsed_tick_labels(self):
        end = waveform.MAX_SPAN
        for span in (1, 4, 950, MS, 999 * MS):
            ticks = list(tick_labels(end - span, end))
            self.assertLessEqual(len(ticks), 4)
            self.assertEqual(len({text for _, text in ticks}), len(ticks))
            self.assertGreaterEqual(min(b[0] - a[0] for a, b in zip(ticks, ticks[1:])), 270)

    def test_bad_timestamps_outside_view_do_not_produce_a_chart(self):
        for t in (MS, MS - 1):
            damaged = {"gravity": [(0, 0, XYZ), (MS, MS, XYZ), (t, 2 * MS, XYZ)]}
            with self.assertRaises(TimelineError):
                waveform.analyze(make(damaged), span=1)

    def test_device_coordinates_and_unverified_ios_direction(self):
        streams = {"attitude": [(0, 1, (0, 0, 0, 1))],
                   "gravity": [(0, 1, (0, 0, -1))], "rotation-rate": [(0, 1, XYZ)]}
        fixture = make(streams, ios=True, direction="unknown")
        report, svg = waveform.analyze(fixture)
        self.assertNotIn("attitude", report["streams"])
        self.assertIn("処理済み", svg)
        self.assertEqual(report["streams"]["gravity"]["window"]["axes"]["z"]["min"], G)
        with self.assertRaises(TimelineError):
            waveform.analyze(fixture, ["attitude"])
        actual, _ = waveform.analyze(elapsed_fixture())
        self.assertEqual(len(actual["streams"]), 3)
        self.assertEqual(actual["platform"], "iOS")

    def test_relative_orientation_preserves_equivalent_signs(self):
        rows = [(0, 0, (0, 0, 0, 1)), (MS, MS, (0, 0, 0, -1))]
        name = "game-rotation-vector"
        report, svg = waveform.analyze(make({name: rows}), [name])
        self.assertEqual(report["streams"][name]["window"]["axes"]["w"], {"min": 1, "max": 1})
        self.assertEqual(len(paths(svg)), 4)

    def test_identity_utc_and_unselected_data_do_not_change_outputs(self):
        source = single("gravity", XYZ)
        other = remap(source)
        before = waveform.analyze(source)
        self.assertEqual(waveform.analyze(other), before)
        for secret in (PRIVATE, str(BASE), "2026-01-01", "private-path", "optional-private"):
            self.assertNotIn(secret, str(before))

    def test_long_recording_limits_are_opt_in_and_android_only(self):
        source = android()
        expected = waveform.analyze(source)
        for name in ("MAX_BYTES", "MAX_EXPANDED"):
            with patch.object(waveform, name, 1):
                with self.assertRaises(waveform.LimitError):
                    waveform.analyze(source)
                with self.assertRaises(waveform.LimitError):
                    waveform.select(source, None, float("inf"))
                self.assertEqual(expected, waveform.analyze(source, long_android=True))
        for key in ("LONG_ANDROID_BYTES", "LONG_ANDROID_EXPANDED",
                    "MAX_FILES", "MAX_DIRECTORY", "MAX_RUNTIME"):
            with patch.object(waveform, key, 0), self.assertRaises(waveform.LimitError):
                waveform.analyze(source, long_android=True)
        for other in (elapsed_fixture(), motion_zip(), make({"gravity": [(0, 0, XYZ)]}, legacy=True)):
            with self.assertRaises(ValueError):
                waveform.analyze(other, long_android=True)

    def test_long_recording_keeps_the_shared_one_mib_event_limit(self):
        def events(size):
            def fill(files):
                header = files["events.csv"]
                count, tail = divmod(size - len(header), 2048)
                files["events.csv"] = header + ("0," + "x" * 2045 + "\n") * count + "0," + "y" * (tail - 3) + "\n"
                self.assertEqual(len(files["events.csv"]), size)
            return android(change=fill)
        self.assertEqual(waveform.analyze(android()), waveform.analyze(events(2**20), long_android=True))
        with self.assertRaises(ValueError):
            waveform.analyze(events(2**20 + 1), long_android=True)
        with self.assertRaises(ValueError):
            waveform.analyze(android(change=lambda files: files.pop("events.csv")), long_android=True)

    def test_long_recording_counts_cover_the_entire_selected_stream(self):
        def alter(files):
            quality = json.loads(files["recording-quality.json"])
            quality["gyroscope"]["count"] += 1
            quality["gravity"]["count"] -= 1
            files["recording-quality.json"] = json.dumps(quality)
        for source in (android(samples=401), android(change=alter), android(samples=402.0)):
            with self.assertRaises(ValueError):
                waveform.analyze(source, ["gyroscope"], start=3900 * MS, long_android=True)
        with patch.object(waveform, "MAX_ROWS", 201):
            report, _ = waveform.analyze(android(), ["gyroscope"], start=3900 * MS, long_android=True)
            stream = report["streams"]["gyroscope"]
            self.assertEqual((stream["samples"], stream["window"]["samples"]), (201, 6))
            with self.assertRaises(waveform.LimitError), patch.object(waveform, "replay") as decoder:
                waveform.analyze(android(), start=3900 * MS, long_android=True)
            decoder.assert_not_called()

    def test_long_recording_splits_pauses_and_gaps_and_checks_hidden_rows(self):
        def paused(files):
            files["events.csv"] += "200000000,pause\n400000000,resume\n"
        data = {"gyroscope": [(t, t, XYZ) for t in (0, 100, 400, 480, 800, 820)]}
        source = android(data, change=paused, pause_count=1, paused_ns=str(200 * MS))
        report, svg = waveform.analyze(source, width=1, long_android=True)
        self.assertEqual(report["visible_pauses_ns"], [[200 * MS, 400 * MS]])
        self.assertEqual(report["streams"]["gyroscope"]["window"]["breaks"], 2)
        self.assertEqual([path.count("M") for path in paths(svg)], [3] * 3)
        self.assertEqual((report, svg), waveform.analyze(source, width=1))
        for bad in (1, -1):
            invalid = list(data["gyroscope"])
            invalid[bad] = (0, 0, XYZ)
            with self.assertRaises(ValueError):
                waveform.analyze(android({"gyroscope": invalid}), start=400 * MS, span=100 * MS,
                                 long_android=True)

    def test_long_cli_writes_nothing_on_limit_or_changed_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "private.zip"
            folder = path.parent / "view"
            path.write_bytes(android().getvalue())

            def run():
                out, err = io.StringIO(), io.StringIO()
                args = ["waveform", str(path), "--long-android", "--output", str(folder)]
                with patch.object(sys, "argv", args), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    status = waveform.main()
                self.assertNotIn(path.name, err.getvalue() + out.getvalue())
                if status == 2:
                    self.assertEqual("", out.getvalue())
                    self.assertFalse(folder.exists())
                return status
            with patch.object(waveform, "MAX_ROWS", 1):
                self.assertEqual(run(), 2)

            original = waveform.analyze

            def replace_input(*args, **kwargs):
                result = original(*args, **kwargs)
                path.write_bytes(b"truncated")
                return result
            with patch.object(waveform, "analyze", side_effect=replace_input):
                self.assertEqual(run(), 2)
            self.assertEqual(run(), 2)
            path.write_bytes(android().getvalue())
            self.assertEqual(run(), 0)
            self.assertTrue((folder / "waveform.svg").is_file())

    def test_initial_directory_limits_precede_opening_zip(self):
        source = single("gravity", XYZ)
        for key in ("MAX_FILES", "MAX_DIRECTORY", "MAX_BYTES"):
            with patch.object(waveform, key, 1), patch.object(waveform, "ZipFile") as reader:
                with self.assertRaises(waveform.LimitError):
                    waveform.analyze(source)
                reader.assert_not_called()
        with patch.object(waveform, "MAX_RUNTIME", -1), patch.object(waveform, "ZipFile") as reader:
            with self.assertRaises(waveform.LimitError):
                waveform.analyze(source)
            reader.assert_not_called()

    def test_standard_zip_comment_and_replay_share_the_same_bounded_reader(self):
        source = single("gravity", XYZ)
        original = waveform.analyze(source)
        with ZipFile(source, "a") as archive:
            archive.comment = b"local test note"
        self.assertEqual(original, waveform.analyze(source))

    def test_limits_and_legacy_inputs(self):
        rows = [(0, 0, XYZ), (500 * MS, 501 * MS, XYZ)]
        source = make({"gravity": rows}, legacy=True)
        with self.assertRaises(TimelineError):
            waveform.analyze(source)
        for arg, value in (("MAX_ROWS", 1), ("MAX_BREAKS", 0), ("MAX_BYTES", 5),
                           ("MAX_EXPANDED", 10), ("MAX_RUNTIME", -1)):
            with patch.object(waveform, arg, value), self.assertRaises(waveform.LimitError):
                waveform.analyze(source, span=MS * 550)
        for invalid in ({"start": -1}, {"span": 0}, {"width": 2049}, {"width": 0},
                        {"streams": ["gravity", "gravity"]}, {"streams": ["travel"]}):
            with self.assertRaises(ValueError):
                waveform.analyze(single("gravity", XYZ), **invalid)
        self.assertEqual(waveform.seconds("1.000000001"), 1_000_000_001)

    def test_cli_report_is_the_saved_json_and_existing_output_is_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "result"
            archive = Path(root) / "private.zip"
            archive.write_bytes(single("gyroscope", XYZ).getvalue())
            command = [sys.executable, "-B", str(Path(waveform.__file__)), str(archive),
                       "--output", str(folder)]

            def run():
                return subprocess.run(command, capture_output=True, text=True)

            ok = run()
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(ok.stdout, (folder / "summary.json").read_text())
            self.assertEqual(json.loads(ok.stdout)["streams"]["gyroscope"]["unit"], "rad/s")
            chart = (folder / "waveform.svg").read_bytes()
            existing = run()
            self.assertEqual(existing.returncode, 2)
            self.assertNotIn(str(archive), existing.stderr)
            self.assertEqual((folder / "waveform.svg").read_bytes(), chart)
            archive.write_bytes(make({"gyroscope": [(2, 1, XYZ)]}).getvalue())
            command[-1] = str(Path(root) / "timing")
            self.assertEqual(run().returncode, 1)
            archive.write_bytes(b"truncated")
            command[-1] = str(Path(root) / "failed")
            failed = run()
            self.assertEqual(failed.returncode, 2)
            self.assertNotIn("private.zip", failed.stderr)
            self.assertFalse(Path(command[-1]).exists())


if __name__ == "__main__":
    unittest.main()
