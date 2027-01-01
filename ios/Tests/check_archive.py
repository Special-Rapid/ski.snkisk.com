"""Wrap the synthetic Swift output and check it against the replay contract."""
import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import zlib
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


def verify(directory):
    expected = {"gravity", "rotation-rate", "linear-acceleration", "attitude"}
    end = json.loads((directory / "end.json").read_text())
    metadata = json.loads((directory / "metadata.json").read_text())
    capabilities = json.loads((directory / "sensor-capabilities.json").read_text())
    assert capabilities == {s: "active" for s in expected}
    assert end["frames"] == 3 and end["samples"] == 12 and end["reason"] == "stopped"
    assert end["clock_shifts"] == 0 and end["timing_warnings"] == 0
    assert end["timing"]["span_ns"] == 39_999_999
    assert end["timing"]["max_interval_ns"] == 20_000_000
    assert end["timing"]["max_delay_ns"] == 2_000_000
    counts = (3, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    durations = (int(end["elapsed_ns"]), 39_999_999, 20_000_000, 2_000_000, -1)
    payload = metadata["session_id"].encode() + struct.pack("<15q", *counts, *durations)
    assert end["timing_check"] == f"v1-{zlib.crc32(payload):x}"
    for name in expected:
        with (directory / (name + ".csv")).open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert len(rows) == 3
        for seq, row in enumerate(rows, 1):
            assert row["status"] == "ok" and row["sequence"] == str(seq)
            assert int(row["native_timestamp_ns"]) == round(float(row["native_time_s"]) * 1e9)
            assert int(row["native_timestamp_ns"]) == int(metadata["start_ns"]) + int(row["session_elapsed_ns"])
    archive_path = directory.parent / "fixture.zip"
    with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
        for member in directory.iterdir():
            archive.write(member, member.name)
    root = Path(__file__).resolve().parents[2]
    for order in ("received", "measured"):
        result = subprocess.run([sys.executable, "-B", str(root / "analysis" / "replay.py"),
                                 str(archive_path), "--order", order, "--samples"],
                                check=True, capture_output=True, text=True)
        data = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(data) == 12 and set(json.loads(result.stderr)) == expected
        for i, offset in enumerate([20_000_001, 40_000_000, 60_000_000]):
            frame = data[i*4:i*4+4]
            assert all(s["measured_ns"] == offset and s["received_ns"] == offset + 2_000_000 for s in frame)
            channels = {s["stream"]: s["values"] for s in frame}
            assert channels["gravity"] == [0, 0, 9.80665]
            assert channels["linear-acceleration"] == [4.903325, 0, 0]
            assert channels["rotation-rate"] == [1, 2, 3]
            target = [0, 0, 0, 1] if i == 0 else [0, math.sqrt(0.5), 0, math.sqrt(0.5)]
            assert math.dist(channels["attitude"], target) < 1e-12
    print("Verified Swift fixture with both playback orders and all four channels.")


def verify_capture(directory):
    metadata = json.loads((directory / "metadata.json").read_text())
    assert metadata["requested_hz"] == 25 and metadata["attitude_direction"] == "unknown"
    archive_path = directory.parent / "simulated-capture.zip"
    with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
        for member in directory.iterdir():
            archive.write(member, member.name)
    command = [sys.executable, "-B", str(Path(__file__).resolve().parents[2] / "analysis" / "replay.py"),
               str(archive_path)]
    result = subprocess.run(command, text=True, capture_output=True)
    assert result.returncode == 2 and "Unverified attitude direction" in result.stderr
    result = subprocess.run(command + ["--stream", "gravity", "--stream", "rotation-rate",
                                       "--stream", "linear-acceleration", "--samples"],
                            check=True, text=True, capture_output=True)
    data = [json.loads(line) for line in result.stdout.splitlines()]
    assert [row["measured_ns"] for row in data] == [40_000_000]*3 + [80_000_000]*3
    assert [row["received_ns"] for row in data] == [42_000_000]*3 + [82_000_000]*3
    print("Verified buffered capture, terminal states and unverified attitude handling.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Tests require Python assertions.")
    ios = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="ski-recording-") as folder:
        executable = Path(folder) / "recording-tests"
        args = sys.argv[1:]
        exporter = None
        if args[:1] == ["--exporter"]:
            exporter = Path(args[1]).resolve()
            args = args[2:]
        android_pair = None
        if args[:1] == ["--android-pair"]:
            if exporter is None or len(args) < 2 or not Path(args[1]).is_file():
                raise SystemExit("Pass --exporter PROGRAM before --android-pair ANDROID_TEST_ZIP.")
            android_pair = Path(args[1]).resolve()
            args = args[2:]
        compiler = args or ["swiftc"]
        sessions = []
        recording = ios / "SkiMotion/Recording"
        for harness, sources, check in [
            ("RecordingTests.swift", ["SessionWriter.swift", "DeviceStatus.swift"], verify),
            ("CaptureTests.swift", ["SessionWriter.swift", "DeviceStatus.swift", "SessionMarkers.swift",
                                    "MotionCapture.swift", "SensorCapture.swift", "AltitudeCapture.swift",
                                    "../Export/TravelLog.swift", "TravelWriter.swift", "TravelCapture.swift"], verify_capture),
        ]:
            helpers = []
            if harness == "CaptureTests.swift":
                helpers = [ios / "Tests" / name for name in ("SensorChecks.swift", "AltitudeChecks.swift", "TravelChecks.swift")]
            subprocess.run([*compiler, "-swift-version", "6", "-warnings-as-errors",
                            *(str(recording / src) for src in sources),
                            *map(str, helpers), str(ios / "Tests" / harness), "-o", str(executable)], check=True)
            result = subprocess.run([str(executable), folder], check=True, text=True,
                                    stdout=subprocess.PIPE, timeout=60)
            paths = [Path(folder) / line for line in result.stdout.splitlines()]
            if harness == "CaptureTests.swift":
                session, acceleration, sensors, altitude, travel = paths
                if exporter:
                    from check_export import verify_acceleration_export, verify_sensor_exports, verify_altitude_exclusion
                    verify_acceleration_export(exporter, acceleration)
                    verify_sensor_exports(exporter, sensors)
                    verify_altitude_exclusion(exporter, altitude)
                    from check_altimeter import verify_altimeter_export
                    verify_altimeter_export(exporter, altitude)
                    from check_travel import verify_travel
                    verify_travel(exporter, travel)
            else:
                session, = paths
            check(session)
            sessions.append(session)
        if exporter:
            from check_export import verify_exports
            verify_exports(exporter, *sessions, android_pair=android_pair)
            from check_recovery import verify_recovery
            verify_recovery(exporter, altitude)
            from check_reported import verify_reported
            verify_reported(exporter, altitude)
