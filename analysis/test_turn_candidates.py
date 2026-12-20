import contextlib
import csv
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import evaluate_turns
import replay
from test_replay import make, MS, PRIVATE
import turn_candidates as tc


STREAM = "game-rotation-vector"
IDENTITY = (0, 0, 0, 1)


def z_rotation(angle):
    return (0, 0, math.sin(angle / 2), math.cos(angle / 2))


def movement(ms):
    # Cross the +/- pi wrap, then change direction twice.
    return 3 + (ms if ms < 600 else 1200 - ms if ms < 1200 else ms - 1200) / 1000


def data(times, angle=movement, mount=IDENTITY, flip=False, inverse=False):
    result = []
    for i, ms in enumerate(times):
        q = replay.multiply(z_rotation(angle(ms)), mount)
        if inverse:
            q = replay.inverse(q)
        if flip and i % 2:
            q = tuple(-v for v in q)
        result.append((ms * MS, ms * MS, q))
    return result


def archive(rows, stream=STREAM, pause=None, **options):
    source = make({stream: rows}, **options)
    if pause:
        start, end = pause
        with ZipFile(source, "a") as logs:
            logs.writestr("events.csv", f"session_elapsed_ns,event\n{start * MS},pause\n{end * MS},resume\n")
        source.seek(0)
    return source


def relative_ios(rows, direction, channels=None):
    """Synthetic schema-2 analog. Actual phone exports use unknown direction."""
    source = io.BytesIO()
    names = ("gravity", "attitude", "rotation-rate", "linear-acceleration")
    with ZipFile(source, "w") as files:
        files.writestr("metadata.json", json.dumps({
            "schema": 2, "session_id": PRIVATE, "source": replay.IOS, "clock": "sessionElapsed",
            "start_ns": "0", "attitude_frame": "xArbitraryZVertical", "attitude_direction": direction,
        }))
        files.writestr("sensor-capabilities.json", json.dumps({name: "active" for name in names}))
        files.writestr("end.json", json.dumps({
            "reason": "stopped", "elapsed_ns": "2000000000", "frames": len(rows), "samples": len(rows) * 4,
        }))
        for name in names:
            text = io.StringIO()
            output = csv.writer(text)
            output.writerow("session_id stream_id sequence session_elapsed_ns received_elapsed_ns status values_native".split())
            for seq, (t, receipt, q) in enumerate(rows, 1):
                values = q if name == "attitude" else (0, 0, 0)
                if channels and name in channels:
                    values = channels[name][seq - 1]
                output.writerow([PRIVATE, name, seq, t, receipt, "ok", " ".join(map(str, values))])
            files.writestr(name + ".csv", text.getvalue())
    source.seek(0)
    return source


class OrientationTests(unittest.TestCase):
    def test_mounting_angle_sign_wrap_and_frequency(self):
        tilt = math.sqrt(0.5)
        for hz in [25, 50, 100]:
            for mount in [IDENTITY, (tilt, 0, 0, tilt), (0, 1, 0, 0)]:
                with self.subTest(hz=hz, mount=mount):
                    rows = data(range(0, 2001, 1000 // hz), mount=mount, flip=True)
                    report, events, unavailable = tc.detect(archive(rows), STREAM)
                    self.assertEqual([(e.time_ns, e.direction) for e in events],
                                     [(640 * MS, "right"), (1240 * MS, "left")])
                    self.assertEqual([e.confirmed_ns for e in events], [840 * MS, 1440 * MS])
                    self.assertLess(events[0].rotation_rad, -0.12)
                    self.assertGreater(events[1].rotation_rad, 0.12)
                    self.assertEqual(unavailable, [])
                    self.assertFalse(report["review"])

    def test_irregular_intervals_and_attitude_conventions(self):
        times = [t + (5 if t % 40 else 0) for t in range(0, 2001, 20)]
        source = archive(data(times))
        expected = tc.detect(source, STREAM)[1]
        self.assertEqual([e.direction for e in expected], ["right", "left"])
        for e, time in zip(expected, (600, 1200)):
            self.assertLessEqual(abs(e.time_ns - time * MS), 70 * MS)
        for opposite in [False, True]:
            direction = "reference_to_device" if opposite else "device_to_reference"
            ios = archive(data(times, inverse=opposite), "attitude", ios=True, direction=direction)
            self.assertEqual(tc.detect(ios, "attitude")[1], expected)
            version_two = relative_ios(data(times, inverse=opposite), direction)
            self.assertEqual(tc.detect(version_two, "attitude")[1], expected)
        with self.assertRaises(replay.TimelineError):
            tc.detect(relative_ios(data(times), "unknown"), "attitude")
        with self.assertRaises(replay.TimelineError):
            tc.detect(archive(data(times), "attitude", ios=True, direction="unknown"), "attitude")

    def test_sign_change_and_horizontal_rotation_are_not_yaw(self):
        self.assertEqual(tc.vertical_step(IDENTITY, (0, 0, 0, -1), 0.02), 0)
        self.assertAlmostEqual(tc.vertical_step(IDENTITY, z_rotation(-0.04), 0.01), -0.04)
        self.assertIsNone(tc.vertical_step(IDENTITY, z_rotation(2.7), 0.1))
        self.assertIsNone(tc.vertical_step(IDENTITY, z_rotation(0.1), 0.01))
        rows = [(t, r, (z, y, x, w)) for t, r, (x, y, z, w) in data(range(0, 2001, 20))]
        self.assertFalse(tc.detect(archive(rows), STREAM)[1])

    def test_stationary_noise_one_way_short_return_and_rest(self):
        for fn in (lambda _: 1, lambda t: 0.002 * math.sin(t / 30), lambda t: t * 0.001,
                   lambda t: (t if t < 1900 else 3800 - t) / 1000,
                   lambda t: min(t, 400, 2000 - t) / 1000):
            result = tc.detect(archive(data(range(0, 2001, 20), fn)), STREAM)
            self.assertFalse(result[1])
            self.assertFalse(result[0]["review"])

    def test_reset_on_pause_gap_sequence_and_jump(self):
        times = list(range(0, 2001, 20))
        reverse = lambda ms: min(ms, 2000 - ms) / 1000
        paused = archive(data([t for t in times if t < 900 or t >= 1100], reverse), pause=(900, 1100))
        report, events, withheld = tc.detect(paused, STREAM)
        self.assertEqual((report["gaps"], report["pauses"], events), (0, 1, []))
        self.assertEqual(withheld, [(880 * MS, 1100 * MS)])
        skipped = data(times, reverse)
        skipped = [row + (i + 1 + int(t >= 1000),) for i, (row, t) in enumerate(zip(skipped, times))]
        jumped = data(times, lambda ms: reverse(ms) + (1.8 if ms >= 1000 else 0))
        broken = data([t for t in times if abs(t - 1000) > 150], reverse)
        for rows, warning in [(skipped, "missing_sequences"), (jumped, "jumps"), (broken, "gaps")]:
            report, events, withheld = tc.detect(archive(rows), STREAM)
            self.assertEqual(report[warning], 1)
            self.assertTrue(report["review"])
            self.assertEqual(events, [])
            self.assertEqual(len(withheld), 1)

    def test_long_missing_edges_and_early_receipts(self):
        self.assertTrue(tc.edge_gap(0, 900 * MS, [(300 * MS, 800 * MS)]))
        self.assertFalse(tc.edge_gap(0, 900 * MS, [(200 * MS, 700 * MS)]))
        rows = [(400 * MS, 390 * MS, IDENTITY), (450 * MS, 450 * MS, IDENTITY)]
        report, _, gaps = tc.detect(archive(rows), STREAM)
        self.assertTrue(report["review"])
        self.assertEqual(report["gaps"], 2)
        self.assertEqual(report["early_receipts"], 1)
        self.assertEqual(gaps, [(0, 400 * MS), (450 * MS, 2000 * MS)])

    def test_normal_replay_stays_relative_and_other_streams_are_refused(self):
        rows = data(range(0, 2001, 20))
        normal = next(replay.replay(archive(rows), [STREAM]))
        self.assertEqual(normal.unit, "relative_xyzw")
        self.assertAlmostEqual(normal.values[2], 0)
        self.assertAlmostEqual(normal.values[3], 1)
        attitude = next(replay.attitude_samples(archive(rows), STREAM))
        self.assertEqual(attitude.unit, "device_to_reference_xyzw")
        self.assertAlmostEqual(attitude.values[2], math.sin(1.5))
        for stream in ("gyroscope", "gravity", "unavailable"):
            with self.assertRaises(ValueError):
                tc.detect(archive(rows), stream)

    def test_selection_rejects_bad_timeline_or_unusable_archive(self):
        rows = data(range(0, 2001, 20))
        for source in [archive(rows, reason="interrupted"), archive(rows, legacy=True),
                       archive(rows, pause=(300, 700)), archive(rows[::-1])]:
            with self.assertRaises(ValueError):
                tc.detect(source, STREAM)
        for key in ("MAX_EVENTS", "MAX_RUNTIME", "MAX_ROWS"):
            with patch.object(tc, key, 0), self.assertRaises(tc.LimitError):
                tc.detect(archive(rows), STREAM)

    def test_cli_outputs_only_local_candidates_and_respects_existing_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            file = root / "private-source.zip"
            output = root / "results"
            args = [str(file), "--output", str(output), "--stream", STREAM]
            file.write_bytes(archive(data(range(0, 2001, 20))).getvalue())
            first, second, error = io.StringIO(), io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(first):
                self.assertEqual(tc.main(args), 0)
            payload = json.loads(first.getvalue())
            self.assertEqual(payload["algorithm"], "vertical-v1")
            self.assertEqual(payload["candidates"], 2)
            self.assertEqual(payload, json.loads((output / "summary.json").read_text()))
            self.assertEqual((output / "unavailable.csv").read_text(), "start_ns,end_ns\n")
            self.assertEqual((output / "predictions.csv").read_text(),
                             "time_ns,direction\n640000000,right\n1240000000,left\n")
            windows, reference = root / "windows.csv", root / "manual.csv"
            windows.write_text("start_ns,end_ns,kind\n0,2000000000,turns\n")
            reference.write_text("time_ns,direction\n600000000,right\n1200000000,left\n")
            for tolerance, hits in [(40, 2), (39, 0)]:
                evaluation = evaluate_turns.compare(windows, reference, output / "predictions.csv",
                                                    payload["algorithm"], tolerance, output / "unavailable.csv")
                self.assertEqual(evaluation["detection"]["tp"], hits)
            contents = {p: p.read_text() for p in output.iterdir()}
            file.write_bytes(archive(data(range(0, 2001, 20), lambda _: 0)).getvalue())
            with contextlib.redirect_stdout(second), contextlib.redirect_stderr(error):
                self.assertEqual(tc.main(args), 2)
                file.write_bytes(b"no data")
                self.assertEqual(tc.main(args), 2)
            self.assertEqual(second.getvalue(), "")
            self.assertEqual(contents, {p: p.read_text() for p in output.iterdir()})
            for token in (PRIVATE, file.name, temp, "start_utc", "device_to_reference_xyzw"):
                self.assertNotIn(token, "".join(contents.values()) + error.getvalue())


if __name__ == "__main__":
    unittest.main()
