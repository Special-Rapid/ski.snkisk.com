"""Synthetic paired sessions. No field recordings or personally identifying data."""
import csv
import io
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

import replay


BASE = 9_900_000_000_000_001
PRIVATE = "synthetic-private-identifier"
MS = 1_000_000
XYZ = (0, 0, 0)
U = math.sqrt(0.5)


def make(streams, *, ios=False, direction="device_to_reference",
         frame="xArbitraryZVertical", reason="stopped", legacy=False, duration_ns=2 * replay.SECOND):
    metadata = {
        "schema": 1, "session_id": PRIVATE, "start_ns": str(BASE),
        "source": replay.IOS if ios else replay.ANDROID,
        "clock": "systemUptime" if ios else "elapsedRealtimeNanos",
        "start_utc": "2026-01-01T00:00:00Z",
    }
    if ios:
        metadata.update(attitude_frame=frame, attitude_direction=direction)
    end = {"reason": reason}
    if not legacy:
        end["elapsed_ns"] = str(duration_ns)
    result = io.BytesIO()
    with ZipFile(result, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("metadata.json", json.dumps(metadata))
        archive.writestr("sensor-capabilities.json", json.dumps({s: "active" for s in streams}))
        archive.writestr("end.json", json.dumps(end))
        for name, data in streams.items():
            csv_file = io.StringIO()
            writer = csv.writer(csv_file)
            writer.writerow("session_id stream_id sequence native_timestamp_ns session_elapsed_ns "
                            "received_elapsed_ns received_utc accuracy status values_native".split())
            for n, row in enumerate(data, 1):
                t, received, values = row[:3]
                writer.writerow([PRIVATE, name, row[3] if len(row) > 3 else n, BASE + t, t,
                                 received, metadata["start_utc"], 3, "ok", " ".join(map(str, values))])
            archive.writestr(name + ".csv", csv_file.getvalue())
    result.seek(0)
    return result


def single(name, values, **options):
    return make({name: [(1, 2, values)]}, **options)


def elapsed_fixture(*, start="0", clock="sessionElapsed", frames=1, omit=None, skew=0, extra=False):
    names = ["attitude", "gravity", "linear-acceleration", "rotation-rate"]
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("metadata.json", json.dumps({
            "schema": 2, "clock": clock, "source": replay.IOS, "start_ns": start, "session_id": "id",
            "attitude_direction": "device_to_reference", "attitude_frame": "xArbitraryZVertical",
        }))
        archive.writestr("end.json", json.dumps({
            "reason": "stopped", "elapsed_ns": "100", "frames": frames, "samples": 4 * frames,
        }))
        archive.writestr("sensor-capabilities.json", json.dumps({n: "active" for n in names}))
        for name in names:
            if name == omit:
                continue
            fields = "session_id,stream_id,sequence,session_elapsed_ns,received_elapsed_ns,status,values_native"
            values = "0 0 0 1" if name == "attitude" else "0 0 -1"
            tick = 10 + (skew if name == "gravity" else 0)
            row = f"id,{name},1,{tick},22,ok,{values}"
            if extra:
                fields += ",received_utc"
                row += ",2026-01-01T00:00:00Z"
            archive.writestr(name + ".csv", fields + "\n" + row + "\n")
    output.seek(0)
    return output


class ReplayTests(unittest.TestCase):
    def test_elapsed_channels_use_a_shared_clock_and_require_no_native_time(self):
        for order in ["measured", "received"]:
            samples = list(replay.replay(elapsed_fixture(), order=order))
            self.assertEqual(len(samples), 4)
            self.assertEqual({(s.measured_ns, s.received_ns) for s in samples}, {(10, 22)})

    def test_inconsistent_relative_formats_do_not_fall_back_to_local_ones(self):
        for changes in [{"start": "1"}, {"clock": "systemUptime"}, {"frames": 2},
                        {"skew": 1}, {"omit": "gravity"}, {"extra": True}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                list(replay.replay(elapsed_fixture(**changes)))

    def test_independent_starts_and_receipt_order_are_preserved(self):
        archive = make({"gravity": [(11, 25, XYZ), (19, 25, XYZ)],
                        "gyroscope": [(12, 15, XYZ)]}, legacy=True)
        self.assertEqual([s.measured_ns for s in replay.replay(archive)], [11, 12, 19])
        self.assertEqual([s.measured_ns for s in replay.replay(archive, order="received")], [12, 11, 19])
        self.assertEqual([s.measured_ns for s in replay.replay(archive, ["gyroscope"])], [12])

    def test_deterministic_ties_use_stream_then_sequence(self):
        events = list(replay.replay(make({"gyroscope": [(5, 6, XYZ)], "gravity": [(5, 6, XYZ)]})))
        self.assertEqual([e.stream for e in events], ["gravity", "gyroscope"])

    def test_missing_samples_are_reported_without_interpolation(self):
        source = make({"gravity": [(1, 10, XYZ), (301 * MS, 301 * MS - 1, XYZ, 4)]})
        report = replay.summarize(replay.replay(source))["gravity"]
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["gaps"], 1)
        self.assertEqual(report["early_receipts"], 1)
        self.assertEqual(report["missing_sequences"], 2)
        both = replay.compare(source, make({"gravity": [(1, 10, XYZ), (301 * MS, 301 * MS, XYZ)]}),
                              "gravity", "gravity")
        self.assertTrue(both["timing_warning"])

    def test_rejects_invalid_timelines_instead_of_silently_sorting(self):
        for bad in [(11, 20, XYZ), (10, 20, XYZ), (15, 12, XYZ), (15, 22, XYZ, 1),
                    (3 * replay.SECOND, 22, XYZ)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(replay.replay(make({"gravity": [(11, 15, XYZ), bad]})))

    def test_gravity_linear_acceleration_and_gyro_have_known_units(self):
        for name, native, expected, unit in [
            ("gravity", (0, 0, -1), (0, 0, 9.80665), "m/s^2"),
            ("linear-acceleration", (-0.5, 0, 0), (4.903325, 0, 0), "m/s^2"),
            ("gyroscope", (1, 2, 3), (1, 2, 3), "rad/s")
        ]:
            with self.subTest(name=name):
                result = replay.compare(single(name, expected), single(name, native, ios=True), name, name)
                self.assertEqual(result["unit"], unit)
                self.assertEqual(result["max_difference"], 0)

    def test_unknown_attitude_does_not_block_explicit_inertial_streams(self):
        source = make({"attitude": [(1, 2, (0, 0, 0, 1))], "gravity": [(1, 2, (0, 0, -1))]},
                      ios=True, direction="unknown")
        with self.assertRaisesRegex(replay.TimelineError, "Unverified attitude"):
            list(replay.replay(source))
        self.assertEqual(list(replay.replay(source, ["gravity"]))[0].values, (0, 0, replay.G))

    def test_tilted_origin_and_two_non_commuting_rotations(self):
        # Start at Rx(90), then rotate locally about Y, then Z. Analytic
        # Hamilton products Rx*Ry and Rx*Ry*Rz avoid using the production math.
        first = (U, 0, 0, U)
        second = (0.5, 0.5, 0.5, 0.5)
        third = (U, 0, U, 0)
        android = make({"game-rotation-vector": [
            (1, 2, first), (3, 4, second), (5, 6, third)
        ]})
        ios = make({"attitude": [
            (1, 2, (-U, 0, 0, U)), (3, 4, (0.5, 0.5, 0.5, -0.5)), (5, 6, (-U, 0, -U, 0))
        ]}, ios=True, direction="reference_to_device")
        samples = list(replay.replay(android))
        for sample, expected in zip(samples, [(0, 0, 0, 1), (0, U, 0, U), (0.5, 0.5, 0.5, 0.5)]):
            for value, target in zip(sample.values, expected):
                self.assertAlmostEqual(value, target)
        result = replay.compare(android, ios, "game-rotation-vector", "attitude")
        self.assertEqual(result["matched_times"], 3)
        self.assertAlmostEqual(result["max_difference"], 0)
        self.assertEqual(result["unit"], "rad")

    def test_android_optional_scalar_heading_accuracy_and_wrap(self):
        for raw in [(0, U, 0), (0, U, 0, U), (0, U, 0, U, -1)]:
            q = replay.device_to_reference(raw, {"source": replay.ANDROID})
            self.assertAlmostEqual(q[3], U)
        samples = list(replay.replay(make({"rotation-vector": [
            (1, 1, (0, 0, 0, 1)), (2, 2, (0, U, 0, U)), (3, 3, (0, -U, 0, -U))
        ]})))
        self.assertEqual(samples[1].values, samples[2].values)

    def test_invalid_signal_or_coordinate_convention_is_rejected(self):
        for source in (single("rotation-vector", (0, 0, 0, 0)),
                       single("game-rotation-vector", (2, 0, 0)),
                       single("attitude", (0, 0, 0, 1), ios=True, direction="unknown"),
                       single("attitude", (0, 0, 0, 1), ios=True, frame="unknown"),
                       single("gravity", (1, 2)), single("gravity", (1, math.nan, 3)),
                       single("gravity", XYZ, reason="unclean"), make({"gravity": []})):
            with self.assertRaises(ValueError):
                list(replay.replay(source))

    def test_unmatched_times_and_different_attitude_origins_are_not_equal(self):
        a = make({"game-rotation-vector": [(1, 1, (0, 0, 0, 1)), (2, 2, (0, 0, 0, 1))]})
        b = make({"attitude": [(2, 2, (0, 0, 0, 1))]}, ios=True)
        result = replay.compare(a, b, "game-rotation-vector", "attitude")
        self.assertFalse(result["same_reference_time"])
        self.assertEqual(result["only_left"], 1)
        self.assertIsNone(result["max_difference"])
        result = replay.compare(single("gravity", XYZ), make({"gravity": [(2, 2, XYZ)]}),
                                "gravity", "gravity")
        self.assertEqual(result["matched_times"], 0)
        self.assertEqual(result["only_right"], 1)
        self.assertIsNone(result["max_difference"])

    def test_difference_is_shortest_angle_at_the_pi_boundary(self):
        def turn(degrees):
            angle = math.radians(degrees) / 2
            return make({"game-rotation-vector": [(1, 2, (0, 0, 0, 1)),
                                                  (2, 3, (0, 0, math.sin(angle), math.cos(angle)))]})
        result = replay.compare(turn(179), turn(-179), "game-rotation-vector", "game-rotation-vector")
        self.assertAlmostEqual(result["max_difference"], math.radians(2))

    def test_incompatible_or_missing_channels_are_not_compared(self):
        with self.assertRaises(ValueError):
            replay.compare(single("gravity", XYZ), single("linear-acceleration", XYZ),
                           "gravity", "linear-acceleration")
        with self.assertRaises(ValueError):
            list(replay.replay(single("gravity", XYZ), ["gyroscope"]))

    def test_paced_playback_uses_absolute_targets(self):
        source = make({"gravity": [(20 * MS, 25 * MS, XYZ), (40 * MS, 45 * MS, XYZ)]})
        now = iter([0, 0, 16 * MS])
        waits = []
        events = list(replay.paced(replay.replay(source), "measured", 2, lambda: next(now), waits.append))
        self.assertEqual(waits, [0.010, 0.004])
        self.assertEqual(events[1].measured_ns, 40 * MS)
        waits.clear()
        list(replay.paced(replay.replay(source), "received", 0, wait=waits.append))
        self.assertEqual(waits, [])

    def test_cli_preserves_privacy_and_separates_diagnostics(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / (PRIVATE + ".zip")

            def run(archive, *flags):
                path.write_bytes(archive.getvalue())
                result = subprocess.run([sys.executable, "-B", replay.__file__, str(path), *flags],
                                        text=True, capture_output=True)
                for private in (PRIVATE, folder, "2026-01-01", "Traceback"):
                    self.assertNotIn(private, result.stdout + result.stderr)
                return result

            result = run(single("gravity", (1, 2, 3)))
            self.assertEqual(result.returncode, 0)
            self.assertNotIn("values", result.stdout)
            result = run(single("gravity", (1, 2, 3)), "--samples")
            self.assertEqual(json.loads(result.stdout)["values"], [1, 2, 3])
            self.assertEqual(json.loads(result.stderr)["gravity"]["count"], 1)
            result = run(make({"gravity": [(1, 1, XYZ), (400 * MS, 400 * MS, XYZ)]}),
                         "--compare", str(path), "--stream", "gravity", "--against", "gravity")
            self.assertEqual(result.returncode, 1)
            self.assertTrue(json.loads(result.stdout)["timing_warning"])
            result = run(single("gravity", (1, 2, 3)), "--stream", "pressure")
            self.assertEqual(result.returncode, 2)
            self.assertIn("Cannot replay", result.stderr)
            result = run(make({"gravity": [(11, 15, XYZ), (11, 20, XYZ)]}))
            self.assertEqual(result.returncode, 2)
            self.assertIn("Duplicate measurement", result.stderr)


if __name__ == "__main__":
    unittest.main()
