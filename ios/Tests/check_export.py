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


def run(exporter, session, output, *, cancel=None, status=0, acceleration=False, sensor=None):
    before = set(output.iterdir())
    original = {p.name: p.read_bytes() for p in session.iterdir()}
    args = [str(exporter), str(session), str(output)]
    if cancel is not None:
        args.append(str(cancel))
    if acceleration:
        args.append("--acceleration")
    if sensor is not None:
        args.append("--" + sensor)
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


def verify_pair(android, iphone):
    """Compare the two real test exports at measurement time, independent of delivery."""
    tool = Path(__file__).resolve().parents[2] / "analysis" / "compare_motion.py"
    rows = replay(android)
    assert len(rows) == 9
    for stream, unit in (("gyroscope", "rad/s"), ("gravity", "m/s^2"), ("linear-acceleration", "m/s^2")):
        times = [(row["measured_ns"], row["received_ns"]) for row in rows if row["stream"] == stream]
        assert times == [(t, 71_000_000) for t in (27_000_001, 47_000_000, 67_000_000)], stream
        # The Android fixture starts 7 ms earlier. Include both endpoints without rounding.
        result = subprocess.run([
            sys.executable, "-B", str(tool), str(android), str(iphone), "--aligned-axes", "--stream", stream,
            "--android-at", "0.027000001", "--iphone-at", "0.020000001", "--before", "0",
            "--after", "0.039999999", "--tolerance-ms", "0", "--delay-distribution",
        ], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (stream, result.returncode)
        report = json.loads(result.stdout)
        assert report["unit"] == unit and report["matched"] == 3 and not report["issues"], stream
        assert report["max_absolute_offset_ns"] == 0, stream
        for side, delay in (("android", 43_999_999), ("iphone", 2_000_000)):
            data = report[side]
            assert data["measurements"] == 3 and data["unmatched"] == 0, (stream, side)
            assert data["delay_distribution"]["maximum_ns"] == delay, (stream, side)
        for axis in "xyz":
            assert report["android_minus_iphone"][axis]["rmse"] <= 1e-6, (stream, axis)
    print("Matched Android and Swift exports on three axes at all three measurement times.")


def verify_exports(exporter, synthetic, captured, *, android_pair=None):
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
        if android_pair is not None:
            verify_pair(android_pair, first)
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


def verify_acceleration_export(exporter, recording):
    """Export real writer output with an independent three-sample accelerometer."""
    with TemporaryDirectory(prefix="ski-acceleration-export-") as folder:
        root = Path(folder)
        session = root / recording.name
        shutil.copytree(recording, session)
        out = root / "output"
        out.mkdir()
        meta = json.loads((session / "metadata.json").read_text())
        assert meta["record_acceleration"] is True
        meta["placement"] = {"position": "PRIVATE_FIXTURE"}
        (session / "metadata.json").write_text(json.dumps(meta))
        (session / "notes.json").write_text("PRIVATE_FIXTURE")
        main, _ = read_export(run(exporter, session, out), session, 2)
        assert "record_acceleration" not in main["metadata.json"]
        first = run(exporter, session, out, acceleration=True)
        second = run(exporter, session, out, acceleration=True)
        assert first.name.startswith("SkiMotion-Acceleration-")
        with ZipFile(first) as archive, ZipFile(second) as repeat:
            assert archive.testzip() is None and len(archive.namelist()) == 4
            assert set(archive.namelist()) == {"accelerometer.csv", "metadata.json",
                                             "sensor-capabilities.json", "end.json"}
            exported = json.loads(archive.read("metadata.json"))
            identity = exported["session_id"]
            assert UUID(identity).version == 4 and identity != meta["session_id"]
            assert json.loads(repeat.read("metadata.json"))["session_id"] != identity
            for member in archive.infolist():
                assert member.date_time[0] == 2000
                content = archive.read(member).decode()
                assert meta["session_id"] not in content and "PRIVATE_FIXTURE" not in content
                assert "2023-" not in content
            rows = csv.DictReader(archive.read("accelerometer.csv").decode().splitlines())
            assert rows.fieldnames == COLUMNS
            assert [r["values_native"] for r in rows] == ["0.25 -0.5 -1.0"] * 3
        samples = replay(first)
        assert [s["measured_ns"] for s in samples] == [10_000_000, 30_000_000, 50_000_000]
        assert [s["received_ns"] for s in samples] == [11_000_000, 31_000_000, 51_000_000]
        assert all(s["values"] == [-0.25 * 9.80665, 0.5 * 9.80665, 9.80665] for s in samples)
        check = Path(__file__).resolve().parents[2] / "analysis" / "verify_backup.py"
        report = subprocess.run([sys.executable, "-B", str(check), str(first)], check=True,
                                text=True, capture_output=True)
        assert json.loads(report.stdout)["recording"]["motion_rows"] == 3
        for cancel in (1, 2, 5):
            run(exporter, session, out, acceleration=True, cancel=cancel, status=3)

        for name, changes in [
                ("metadata", [{"record_acceleration": False}]),
                ("end", [{"reason": "interrupted"}, {"samples": 9}, {"elapsed_ns": "50000000"}]),
                ("acceleration", [{"status": reason} for reason in ("notStarted", "silent", "lowStorage", "overloaded",
                                                                    "unsupported", "sensorError", "writeFailed")]
                 + [{"schema": 2}, {"sessionID": "other"}, {"requestedHz": 100},
                    {"timing": {"frames": 1, "warnings": 0}},
                    {"timing": {"frames": 3, "warnings": 1}}])]:
            file = session / (name + ".json")
            saved = file.read_bytes()
            for change in changes:
                file.write_text(json.dumps({**json.loads(saved), **change}))
                run(exporter, session, out, acceleration=True, status=1)
            file.write_bytes(saved)
        stream = session / "accelerometer.csv"
        original = stream.read_text()
        for damaged in [original[:-2], original.replace(",1,", ",2,", 1),
                        original.replace(",10000000,", ",9999999,", 1),
                        original.replace(",ok,", ",gap,", 1),
                        original.replace("0.25 ", "NaN ", 1)]:
            assert original != damaged
            stream.write_text(damaged)
            run(exporter, session, out, acceleration=True, status=1)
        lines = original.splitlines()
        fields = lines[1].split(",")
        fields[3:5] = [str(int(meta["start_ns"]) - 1), "-1"]
        fields[8] = "before_start"
        lines[1] = ",".join(fields)
        stream.write_text("\n".join(lines) + "\n")
        summary = session / "acceleration.json"
        changed = json.loads(summary.read_text())
        changed["timing"]["warnings"] = 1
        summary.write_text(json.dumps(changed))
        trimmed = run(exporter, session, out, acceleration=True)
        assert [sample["measured_ns"] for sample in replay(trimmed)] == [30_000_000, 50_000_000]
        with ZipFile(trimmed) as archive:
            assert json.loads(archive.read("end.json"))["excluded_before_start"] == 1
        summary.unlink()
        run(exporter, session, out, acceleration=True, status=1)
        read_export(run(exporter, session, out), session, 2)
    print("Verified independent accelerometer export, alignment, private projection and backup checks.")


def verify_sensor_exports(exporter, recording):
    """Run both independent phone streams through the offline tools."""
    tools = Path(__file__).resolve().parents[2] / "analysis"
    with TemporaryDirectory(prefix="ski-channel-") as folder:
        root = Path(folder)
        session = root / recording.name
        shutil.copytree(recording, session)
        out = root / "output"
        out.mkdir()
        meta = json.loads((session / "metadata.json").read_text())
        (session / "notes.json").write_text("PRIVATE_FIXTURE")
        main, main_id = read_export(run(exporter, session, out), session, 2)
        assert "record_gyroscope" not in main["metadata.json"]
        assert "record_magnetometer" not in main["metadata.json"]
        ids = {meta["session_id"], main_id}
        with ZipFile(run(exporter, session, out, acceleration=True)) as archive:
            assert set(archive.namelist()) == {"accelerometer.csv", "metadata.json",
                                               "sensor-capabilities.json", "end.json"}
            legacy = json.loads(archive.read("metadata.json"))
            assert legacy["schema"] == 3 and legacy["stream"] == "accelerometer"
            ids.add(legacy["session_id"])
        for name, unit, count, value in [("gyroscope", "rad/s", 4, 2), ("magnetometer", "uT", 5, 3)]:
            other = "magnetometer" if name == "gyroscope" else "gyroscope"
            raw_path = session / (name + ".csv")
            with raw_path.open(newline="") as f:
                rows = list(csv.DictReader(f))
            assert len(rows) == count
            first = run(exporter, session, out, sensor=name)
            assert first.name.startswith("SkiMotion-" + name.capitalize() + "-")
            for path in (first, run(exporter, session, out, sensor=name)):
                with ZipFile(path) as archive:
                    assert archive.testzip() is None and len(archive.namelist()) == 4
                    assert set(archive.namelist()) == {name + ".csv", "metadata.json",
                                                       "sensor-capabilities.json", "end.json"}
                    exported = json.loads(archive.read("metadata.json"))
                    identity = exported["session_id"]
                    assert UUID(identity).version == 4 and identity not in ids
                    ids.add(identity)
                    assert exported["schema"] == 5 and exported["unit"] == unit and exported["stream"] == name
                    assert json.loads(archive.read("sensor-capabilities.json")) == {name: "active"}
                    assert json.loads(archive.read("end.json"))["samples"] == count
                    for member in archive.infolist():
                        assert member.date_time == (2000, 1, 1, 12, 0, 0)
                        content = archive.read(member).decode()
                        assert meta["session_id"] not in content and "PRIVATE_FIXTURE" not in content
                        assert "2023-" not in content and other not in content
                    csv_rows = csv.DictReader(archive.read(name + ".csv").decode().splitlines())
                    assert csv_rows.fieldnames == COLUMNS
                    assert list(csv_rows) == [{k: identity if k == "session_id" else row[k] for k in COLUMNS}
                                              for row in rows]
            samples = replay(first)
            assert len(samples) == count and all(s["unit"] == unit for s in samples)
            assert samples[0]["values"] == [value, -0.5, -1]
            assert samples[-1]["received_ns"] == 61_000_000
            for script, options in [("verify_backup", []), ("waveform", ["--output", root / name])]:
                result = subprocess.run([sys.executable, "-B", tools / (script + ".py"), first, *options],
                                        check=True, capture_output=True, text=True, timeout=30)
                if script == "verify_backup":
                    report = json.loads(result.stdout)["recording"]
                    assert report["status"] == "counts_match" and report["motion_rows"] == count
                else:
                    assert (root / name / "waveform.svg").is_file()
            for step in [1, 3, 5]:
                run(exporter, session, out, sensor=name, cancel=step, status=3)
            for stem, changes in [
                    ("metadata", [{"record_" + name: False}, {"record_" + name: 1}, {"record_" + name: "true"}]),
                    ("end", [{"reason": "interrupted"}, {"elapsed_ns": "10800000000001"}]),
                    (name, [{"sensor": other}, {"unit": "g"}, {"status": "silent"},
                            {"sessionID": main_id}, {"requestedHz": 100},
                            {"timing": {"frames": count, "warnings": 1}}])]:
                marker = session / (stem + ".json")
                original = marker.read_bytes()
                for change in changes:
                    marker.write_text(json.dumps({**json.loads(original), **change}))
                    run(exporter, session, out, sensor=name, status=1)
                    if stem == "metadata":
                        run(exporter, session, out, sensor=other)
                marker.write_bytes(original)
            raw = raw_path.read_text()
            for bad in [raw.replace("," + name + ",", "," + other + ",", 1),
                        raw.replace(",ok,", ",reversed,", 1), raw + raw.splitlines()[-1] + "\n"]:
                assert bad != raw
                raw_path.write_text(bad)
                run(exporter, session, out, sensor=name, status=1)
            # A failed channel must not prevent access to other intact recordings.
            run(exporter, session, out, sensor=other)
            read_export(run(exporter, session, out), session, 2)
            raw_path.write_text(raw)
    print("Verified separate Swift gyroscope and magnetometer exports, replay, waveforms and transfer counts.")


def verify_altitude_exclusion(exporter, session):
    (session / "intervals.json").write_bytes(b"PRIVATE_INTERVAL")
    assert json.loads((session / "markers.json").read_text())["elapsed_ns"] == ["7000000000"]
    assert json.loads((session / "end.json").read_text())["device"]["first"]["percent"] == 76
    assert (session / "altimeter.csv").stat().st_size > 0
    assert json.loads((session / "travel.json").read_text())["speeds"] == 1
    assert json.loads((session / "travel.jsonl").read_text())["speed"] == 4.01234567
    assert json.loads((session / "altimeter.json").read_text())["timing"]["frames"] == 2
    with TemporaryDirectory() as folder:
        output = Path(folder)
        normal = run(exporter, session, output)
        read_export(normal, session, 7)
        exports = [normal, run(exporter, session, output, acceleration=True)]
        exports += [run(exporter, session, output, sensor=s) for s in ("gyroscope", "magnetometer")]
        for path in exports:
            with ZipFile(path) as archive:
                for name in archive.namelist():
                    assert "altimeter" not in name
                    body = archive.read(name)
                    assert b"altimeter" not in body and b"101.356" not in body
        exports.append(run(exporter, session, output, sensor="altimeter"))
        for path in exports:
            with ZipFile(path) as archive:
                for name in archive.namelist():
                    data = archive.read(name)
                    assert "travel" not in name and b"travel" not in data and b"4.01234567" not in data
                    assert "markers" not in name and "intervals" not in name and b"PRIVATE_INTERVAL" not in data
                    for field in (b'"markers"', b'"device"', b'"minimum_mib"', b'"low_power"', b'"charging"', b'"max_gap_ns"'):
                        assert field not in data
    print("Verified that the four existing ZIPs exclude altitude and all five exclude markers and device status.")
