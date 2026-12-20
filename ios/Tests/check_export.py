"""Export synthetic recordings through the same Swift package as the app."""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile


CHANNELS = ("attitude", "gravity", "linear-acceleration", "rotation-rate")
COLUMNS = ["session_id", "stream_id", "sequence", "session_elapsed_ns",
           "received_elapsed_ns", "status", "values_native"]


def run(exporter, session, output, *, cancel=None, status=0):
    before = set(output.iterdir())
    original = {p.name: p.read_bytes() for p in session.iterdir()}
    args = [str(exporter), str(session), str(output)]
    if cancel is not None:
        args.append(str(cancel))
    result = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert result.returncode == status, (result.returncode, result.stderr[:150])
    assert original == {p.name: p.read_bytes() for p in session.iterdir()}
    if status:
        assert set(output.iterdir()) == before and not result.stdout
        return
    path = output / result.stdout.strip()
    assert path.suffix == ".zip" and set(output.iterdir()) - before == {path}
    return path


def read_export(path, source, expected):
    original = json.loads((source / "metadata.json").read_text())
    with ZipFile(path) as zip_file:
        assert zip_file.testzip() is None
        assert len(zip_file.namelist()) == 7
        assert set(zip_file.namelist()) == {s + ".csv" for s in CHANNELS} | {
            "metadata.json", "sensor-capabilities.json", "end.json"}
        assert all(entry.date_time[0] == 2000 for entry in zip_file.infolist())
        metadata = json.loads(zip_file.read("metadata.json"))
        assert set(metadata) == {"schema", "clock", "start_ns", "requested_hz", "attitude_frame",
                                 "attitude_direction", "session_id", "source"}
        assert metadata["schema"] == 2 and metadata["clock"] == "sessionElapsed"
        assert metadata["start_ns"] == "0" and metadata["requested_hz"] == original["requested_hz"]
        ident = metadata["session_id"]
        assert UUID(ident).version == 4 and ident != original["session_id"]
        end = json.loads(zip_file.read("end.json"))
        assert end["frames"] == expected and end["samples"] == expected * 4
        assert "end_utc" not in end and "timing" not in end and "timing_check" not in end
        normalized = {}
        for member in zip_file.namelist():
            text = zip_file.read(member).decode()
            assert original["session_id"] not in text and "PRIVATE_FIXTURE" not in text
            normalized[member] = text.replace(ident, "ID")
            if not member.endswith(".csv"):
                continue
            data = csv.DictReader(text.splitlines())
            assert data.fieldnames == COLUMNS
            rows = list(data)
            assert len(rows) == expected
            assert all(row["session_id"] == ident and row["sequence"] == str(i)
                       for i, row in enumerate(rows, 1))
    return normalized, ident


def replay(path, *, unknown=False):
    tool = Path(__file__).resolve().parents[2] / "analysis" / "replay.py"
    command = [sys.executable, "-B", str(tool), str(path), "--samples"]
    if unknown:
        result = subprocess.run(command, text=True, capture_output=True)
        assert result.returncode == 2 and not result.stdout
        for name in CHANNELS[1:]:
            command.extend(["--stream", name])
    result = subprocess.run(command, capture_output=True, check=True, text=True)
    return [json.loads(line) for line in result.stdout.splitlines()]


def verify_exports(exporter, synthetic, captured):
    with TemporaryDirectory(prefix="ski-share-test-") as folder:
        root = Path(folder)
        out = root / "output"
        out.mkdir()
        first = run(exporter, synthetic, out)
        contents, identity = read_export(first, synthetic, 3)
        frames = replay(first)
        assert len(frames) == 12
        assert [r["measured_ns"] for r in frames[::4]] == [20_000_001, 40_000_000, 60_000_000]
        assert all(r["received_ns"] == r["measured_ns"] + 2_000_000 for r in frames)
        assert all(r["values"] == [0, 0, 9.80665] for r in frames if r["stream"] == "gravity")
        second = run(exporter, captured, out)
        read_export(second, captured, 2)
        assert len(replay(second, unknown=True)) == 6

        # Change the device clock and add private extension fields. Only the new ID may change.
        altered = root / synthetic.name
        shutil.copytree(synthetic, altered)
        meta = json.loads((altered / "metadata.json").read_text())
        meta["start_ns"] = str(int(meta["start_ns"]) + 10_000_000_000)
        meta["start_utc"] = meta["extra"] = "PRIVATE_FIXTURE"
        meta["placement"] = {"source": "self_reported", "position": "chest",
                             "top_edge": "down", "attachment": "fixed"}
        meta["app_version"], meta["app_build"] = "1.2.3", "27"
        (altered / "metadata.json").write_text(json.dumps(meta))
        (altered / "extra.json").write_text("PRIVATE_FIXTURE")
        for channel in CHANNELS:
            file = altered / (channel + ".csv")
            rows = list(csv.reader(file.read_text().splitlines()))
            rows[0].append("extra")
            for row in rows[1:]:
                row[3] = str(int(row[3]) + 10_000_000_000)
                row[6] = row[10] = "PRIVATE_FIXTURE"
                row.append("PRIVATE_FIXTURE")
            with file.open("w") as stream:
                csv.writer(stream, lineterminator="\n").writerows(rows)
        redacted, new_id = read_export(run(exporter, altered, out), altered, 3)
        assert redacted == contents and new_id != identity

        # A local storage stop and a normal interruption share the same public form.
        marker = altered / "end.json"
        saved_marker = marker.read_bytes()
        interrupted = dict(json.loads(saved_marker), reason="interrupted")
        marker.write_text(json.dumps(interrupted))
        ordinary, _ = read_export(run(exporter, altered, out), altered, 3)
        interrupted["stop_detail"] = "low_storage"
        marker.write_text(json.dumps(interrupted))
        limited, _ = read_export(run(exporter, altered, out), altered, 3)
        assert ordinary == limited and json.loads(limited["end.json"])["reason"] == "interrupted"
        assert all("low_storage" not in data and "stop_detail" not in data for data in limited.values())
        marker.write_bytes(saved_marker)

        # Cancellation during compression must leave no partial ZIP or scratch directory.
        for step in [1, 5]:
            run(exporter, altered, out, cancel=step, status=3)
        run(exporter, altered, altered, status=1)
        stream = altered / "gravity.csv"
        saved = stream.read_text()
        for invalid in (saved[:-1], saved.splitlines(keepends=True)[0],
                        saved + saved.splitlines(keepends=True)[1],
                        saved.replace(",22000001,", ",22000002,", 1)):
            assert invalid != saved
            stream.write_text(invalid)
            run(exporter, altered, out, status=1)
        stream.write_text(saved)
        # Exercise chunk boundaries, multi-buffer output and a full pre-start frame.
        total = 4097
        for channel in CHANNELS:
            file = altered / (channel + ".csv")
            header, example, *_ = file.read_text().splitlines()
            fields = example.split(",")
            with file.open("w") as handle:
                print(header, file=handle)
                for index in range(total):
                    elapsed = index * 20_000_000 - 1
                    fields[2:6] = [str(index + 1), str(int(meta["start_ns"]) + elapsed),
                                   str(elapsed), str(elapsed + 1)]
                    fields[8] = "before_start" if index == 0 else "ok"
                    print(",".join(fields), file=handle)
        end = json.loads((altered / "end.json").read_text())
        end.update(frames=total, samples=total * 4, elapsed_ns=str(total * 20_000_000), timing_warnings=1)
        (altered / "end.json").write_text(json.dumps(end))
        run(exporter, altered, out, cancel=10, status=3)
        large = run(exporter, altered, out)
        contents, _ = read_export(large, altered, total - 1)
        assert json.loads(contents["end.json"])["excluded_before_start"] == 1
        assert len(replay(large)) == (total - 1) * 4
        (altered / "end.json").unlink()
        run(exporter, altered, out, status=1)
    print("Verified private projection, relative replay, mismatches, cancellation and unchanged originals.")
