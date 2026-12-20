"""Wrap the synthetic Swift output and check it against the replay contract."""
import csv
import json
import math
from pathlib import Path
import subprocess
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


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Tests require Python assertions.")
    ios = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="ski-recording-") as folder:
        executable = Path(folder) / "recording-tests"
        compiler = sys.argv[1:] or ["swiftc"]
        subprocess.run([*compiler, "-warnings-as-errors",
                        str(ios / "SkiMotion/Recording/SessionWriter.swift"),
                        str(ios / "Tests/RecordingTests.swift"), "-o", str(executable)], check=True)
        result = subprocess.run([str(executable), folder], check=True, text=True, stdout=subprocess.PIPE)
        verify(Path(folder) / result.stdout.strip())
