"""Exercise actual optional travel recordings and their elapsed-time ZIPs."""
import csv
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from check_export import run


def verify_travel(exporter, original):
    tools = Path(__file__).resolve().parents[2] / "analysis"
    with TemporaryDirectory(prefix="ski-travel-") as folder:
        root = Path(folder)
        session = root / original.name
        shutil.copytree(original, session)
        output = root / "private-folder"
        output.mkdir()
        (session / "intervals.json").write_bytes(b"PRIVATE_INTERVAL")
        (session / "notes.json").write_bytes(b"PRIVATE_NOTE")
        meta = json.loads((session / "metadata.json").read_text())
        report = json.loads((session / "travel.json").read_text())

        def export(**kw):
            return run(exporter, session, output, sensor="travel", **kw)

        def inspect(path, terminal):
            assert path.name.startswith("SkiMotion-Travel-")
            with ZipFile(path) as archive:
                assert archive.testzip() is None
                assert set(archive.namelist()) == {"metadata.json", "travel.csv", "end.json"}
                header = json.loads(archive.read("metadata.json"))
                assert header["schema"] == 9 and header["source"] == "iOS Core Location"
                assert header["start_ns"] == "0" and header["session_id"] != meta["session_id"]
                end = json.loads(archive.read("end.json"))
                assert end["travel_status"] == terminal and end["samples"] == 11
                text = archive.read("travel.csv").decode()
                rows = list(csv.DictReader(io.StringIO(text)))
                assert len(rows) == 11 and all(r["session_id"] == header["session_id"] for r in rows)
                assert rows[0]["estimated_elapsed_ns"] == "0" and rows[0]["course_valid"] == "true"
                assert rows[0]["speed_valid"] == "true" and rows[1]["speed_valid"] == "false"
                assert rows[1]["course_valid"] == "true" and rows[2]["course_valid"] == "false"
                assert [r["timing"] for r in rows[5:9]] == ["duplicate", "reversed", "future", "stale"]
                assert all(not row["estimated_elapsed_ns"] for row in rows[5:9])
                assert rows[9]["estimated_elapsed_ns"] == "1500000000"
                for name in archive.namelist():
                    data = archive.read(name)
                    for private in (meta["start_utc"], meta["session_id"], "PRIVATE", "UTC", "1700000000",
                                    "longitude", "latitude", "markers", "intervals", "device"):
                        assert private.encode() not in data
                return header["session_id"]

        def tool(name, path, code):
            result = subprocess.run([sys.executable, "-B", str(tools / name), str(path)],
                                    capture_output=True, text=True, timeout=30)
            assert result.returncode == code, (result.returncode, result.stderr[:128])
            assert not result.stderr and str(output) not in result.stdout and "359.9" not in result.stdout
            return json.loads(result.stdout)

        first = export()
        token = inspect(first, "finished")
        second = export()
        assert token != inspect(second, "finished")
        backup = tool("verify_backup.py", first, 0)
        assert backup["platform"] == "ios" and backup["recording"]["status"] == "counts_match"
        assert backup["recording"]["travel_rows"] == 11 and backup["recording"]["motion_rows"] == 0
        quality = tool("travel_quality.py", first, 1)
        assert quality["held"] == 4 and quality["valid_speed"] == quality["valid_course"] == 4
        assert quality["sources"]["simulated"] == {"true": 11}
        assert quality["max_age_ns"] == 5_000_000_000 and token not in str(quality)
        assert quality["issues"] == ["held_measurements", "missing_fields", "simulated"]
        for step in (1, 2, 4, 8):
            export(cancel=step, status=3)
        run(exporter, session, session, sensor="travel", status=1)

        summary = session / "travel.json"
        summary.write_text(json.dumps({**report, "status": "silent"}))
        partial = export()
        inspect(partial, "silent")
        assert "no_recent_reading" in tool("travel_quality.py", partial, 1)["issues"]
        # The shared members must be identical for the same readings regardless
        # of the local cause, apart from the independent ID on each export.
        interrupted = None
        for cause in ("lowStorage", "sensorError", "overloaded", "notAuthorized",
                      "reducedAccuracy", "unavailable", "clockChanged"):
            summary.write_text(json.dumps({**report, "status": cause}))
            saved = export()
            fresh = inspect(saved, "interrupted")
            assert json.loads(summary.read_text())["status"] == cause
            with ZipFile(saved) as archive:
                members = {name: archive.read(name).replace(fresh.encode(), b"ID")
                           for name in archive.namelist()}
            if interrupted is None:
                interrupted = members
            assert members == interrupted
            assert all(cause.encode() not in data for data in members.values())
            quality = tool("travel_quality.py", saved, 1)
            assert quality["terminal"] == "interrupted" and "subscription_ended" in quality["issues"]
            assert cause not in json.dumps(quality) and cause not in json.dumps(tool("verify_backup.py", saved, 0))
        summary.write_text(json.dumps(report))

        def reject(name, changes):
            file = session / (name + ".json")
            data = file.read_bytes()
            for change in changes:
                file.write_text(json.dumps({**json.loads(data), **change}))
                export(status=1)
            file.write_bytes(data)

        reject("metadata", [{"record_travel": False}, {"record_travel": 1}, {"start_utc": "1970-01-01T00:00:00.000Z"}])
        reject("travel", [{"sessionID": "other"}, {"source": "GPS"}, {"rows": 0}, {"speeds": 5},
                          {"held": 3}, {"courses": -1}, {"status": "writeFailed"}, {"status": "receiving"},
                          {"status": "limitReached"}])
        reject("end", [{"elapsed_ns": "7099999999"}, {"reason": "interrupted"}])
        file = session / "travel.jsonl"
        data = file.read_bytes()
        for change in [{"measuredUTC": 0}, {"receivedUTC": 1}, {"estimatedNs": 1}, {"speedValid": False},
                       {"course": -1}, {"sequence": 2}, {"timing": "future"}, {"sessionID": "other"}]:
            lines = data.splitlines(keepends=True)
            lines[0] = json.dumps({**json.loads(lines[0]), **change}).encode() + b"\n"
            file.write_bytes(b"".join(lines))
            export(status=1)
        for invalid in (data[:-1], data + b"\n", data + data, b"x" * 65536):
            file.write_bytes(invalid)
            export(status=1)
        file.write_bytes(data)
        run(exporter, session, output)
    print("Verified separate iPhone travel ZIPs, private fields, held observations and PC quality checks.")
