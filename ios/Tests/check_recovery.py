"""Exercise Swift markerless recovery and the PC verifier on the same private files."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

from check_export import CHANNELS, COLUMNS, run


def verify_recovery(exporter, recording):
    tools = Path(__file__).resolve().parents[2] / "analysis"
    with TemporaryDirectory(prefix="ski-recovery-") as folder:
        root = Path(folder)
        source, out = root / recording.name, root / "output"
        shutil.copytree(recording, source)
        out.mkdir()
        marker = source / "end.json"
        metadata = json.loads((source / "metadata.json").read_text())
        original_id = metadata["session_id"]
        ids = {original_id}

        def recover(**kwargs):
            return run(exporter, source, out, sensor="recovery", **kwargs)

        recover(status=1)
        marker.write_bytes(b"{")
        recover(status=1)
        marker.unlink()
        run(exporter, source, out, status=1)
        (source / "notes.json").write_bytes(b"PRIVATE_FIXTURE")
        (source / "markers.json").write_bytes(b"PRIVATE_FIXTURE")
        (source / "intervals.json").write_bytes(b"PRIVATE_FIXTURE")
        # Never stage in the original. An unavailable destination leaves nothing behind.
        run(exporter, source, source, sensor="recovery", status=1)
        missing = root / "missing"
        inventory = {p.name: p.read_bytes() for p in source.iterdir()}
        result = subprocess.run([str(exporter), str(source), str(missing), "--recovery"],
                                capture_output=True, timeout=20)
        assert result.returncode == 1 and not result.stdout and not missing.exists()
        assert inventory == {p.name: p.read_bytes() for p in source.iterdir()}
        for step in (1, 2, 4, 8):
            recover(cancel=step, status=3)

        def inspect(frames, reason, *, skipped=0, warnings=0):
            path = recover()
            assert path.name.startswith("SkiMotion-Recovery-")
            with ZipFile(path) as archive:
                assert archive.testzip() is None and len(archive.namelist()) == 6
                assert set(archive.namelist()) == {"metadata.json", "recovery.json"} | {s + ".csv" for s in CHANNELS}
                meta = json.loads(archive.read("metadata.json"))
                key = meta["session_id"]
                assert UUID(key).version == 4 and key not in ids
                ids.add(key)
                assert meta["schema"] == 7 and meta["start_ns"] == "0" and meta["clock"] == "sessionElapsed"
                status = json.loads(archive.read("recovery.json"))
                assert status["reason"] == "missing_end" and status["boundary"] == reason
                assert status["frames"] == frames and status["samples"] == 4 * frames
                assert status["excluded_before_start"] == skipped and status["timing_warnings"] == warnings
                assert "elapsed_ns" not in status
                for name in archive.namelist():
                    data = archive.read(name)
                    for forbidden in (original_id, metadata["start_utc"], "received_utc", "PRIVATE_FIXTURE",
                                      "start_utc", "travel", "4.01234567"):
                        assert forbidden.encode() not in data
                    if name.endswith(".csv"):
                        header, *rows = data.decode().splitlines()
                        assert header.split(",") == COLUMNS and len(rows) == frames
                        for i, row in enumerate(rows, 1):
                            assert row.startswith(f"{key},{name[:-4]},{i},")
                return path

        path = inspect(7, "available_end", warnings=6)
        copy = root / "copy.zip"
        shutil.copyfile(path, copy)
        result = subprocess.run([sys.executable, "-B", str(tools / "verify_backup.py"),
                                 str(path), "--copy", str(copy)], capture_output=True, timeout=20)
        report = json.loads(result.stdout)
        assert result.returncode == 1 and report["recording"]["status"] == "recovered_prefix"
        assert report["recording"]["motion_rows"] == 28 and report["copy"]["status"] == "identical"
        assert report["recording"]["last_observed_ns"] == "7000000000"
        result = subprocess.run([sys.executable, "-B", str(tools / "replay.py"), str(path)],
                                capture_output=True, timeout=20)
        assert result.returncode != 0 and not result.stdout
        for name in CHANNELS:
            file = source / (name + ".csv")
            saved = file.read_bytes()
            rows = saved.splitlines(keepends=True)
            file.write_bytes(saved[:-1])
            inspect(6, "partial_row", warnings=5)
            file.write_bytes(b"".join(rows[:3]))
            inspect(2, "unequal_lengths", warnings=1)
            file.write_bytes(rows[0])
            recover(status=1)
            file.write_bytes(saved)
        file = source / "attitude.csv"
        saved = file.read_text()
        for index, value in [(0, str(UUID(int=1))), (2, "9"), (4, "8"), (5, "2999999999"),
                             (6, "1970-01-01T00:00:00.000Z"), (8, "ok"),
                             (9, "0.0 0.0 0.0 0.0"), (9, "nan 1 0 0"), (10, "0")]:
            rows = saved.splitlines()
            fields = rows[3].split(",")
            fields[index] = value
            rows[3] = ",".join(fields)
            file.write_text("\n".join(rows) + "\n")
            inspect(2, "inconsistent_row", warnings=1)
        file.write_text(saved)
        # A negative initial measurement is not part of the exported timeline.
        for name in CHANNELS:
            file = source / (name + ".csv")
            rows = file.read_text().splitlines()
            fields = rows[1].split(",")
            fields[3:5] = ["99999000000", "-1000000"]
            fields[8], fields[10] = "before_start", "99.999"
            rows[1] = ",".join(fields)
            file.write_text("\n".join(rows) + "\n")
        inspect(6, "available_end", skipped=1, warnings=6)
        file.unlink()
        recover(status=1)
    print("Verified four-channel recovery, incomplete rows, marker handling, cancellation and PC transfer.")
