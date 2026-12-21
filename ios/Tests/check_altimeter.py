"""Export the paired iPhone fixture, then verify it with the offline reader."""
import csv
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

from check_export import COLUMNS, run


def verify_altimeter_export(exporter, source):
    tools = Path(__file__).resolve().parents[2] / "analysis"
    with TemporaryDirectory(prefix="ski-altimeter-") as folder:
        root = Path(folder)
        session = root / source.name
        shutil.copytree(source, session)
        out = root / "output"
        out.mkdir()
        (session / "notes.json").write_text("PRIVATE_FIXTURE")
        meta = json.loads((session / "metadata.json").read_text())
        terminal = json.loads((session / "end.json").read_text())
        summary = json.loads((session / "altimeter.json").read_text())
        raw = (session / "altimeter.csv").read_text()

        def project(**kwargs):
            return run(exporter, session, out, sensor="altimeter", **kwargs)

        ids = {meta["session_id"]}
        for _ in range(2):
            path = project()
            assert path.name.startswith("SkiMotion-Altimeter-")
            with ZipFile(path) as archive:
                assert archive.testzip() is None and len(archive.namelist()) == 4
                assert set(archive.namelist()) == {"metadata.json", "end.json", "altimeter.csv",
                                                   "sensor-capabilities.json"}
                exported = json.loads(archive.read("metadata.json"))
                token = exported["session_id"]
                assert UUID(token).version == 4 and token not in ids
                ids.add(token)
                assert exported == {"schema": 6, "session_id": token, "source": "iOS Core Motion",
                                    "clock": "sessionElapsed", "start_ns": "0", "stream": "altimeter",
                                    "units": ["m", "kPa"], "reference": "first_event",
                                    "reference_elapsed_ns": "3960000000"}
                assert json.loads(archive.read("sensor-capabilities.json")) == {"altimeter": "active"}
                assert json.loads(archive.read("end.json")) == {
                    "reason": "stopped", "elapsed_ns": "7200000000", "stream_status": "finished",
                    "frames": 2, "samples": 2, "timing_warnings": 0, "excluded_before_start": 0}
                reader = csv.DictReader(io.StringIO(archive.read("altimeter.csv").decode()))
                assert reader.fieldnames == COLUMNS
                assert list(reader) == [{k: (token if k == "session_id" else row[k]) for k in COLUMNS}
                                        for row in csv.DictReader(io.StringIO(raw))]
                for name in archive.namelist():
                    data = archive.read(name)
                    assert meta["session_id"].encode() not in data and b"PRIVATE_FIXTURE" not in data
                    assert b"received_utc" not in data and b"native_timestamp" not in data

        def invoke(tool, *flags):
            result = subprocess.run([sys.executable, "-B", str(tools / tool), str(path), *flags],
                                    text=True, capture_output=True, check=True, timeout=30)
            return [json.loads(line) for line in result.stdout.splitlines()] if "--samples" in flags else json.loads(result.stdout)

        transfer = invoke("verify_backup.py")["recording"]
        assert transfer["status"] == "counts_match" and transfer["motion_rows"] == 2
        assert transfer["quality_warnings"] == []
        for order in ("measured", "received"):
            samples = invoke("replay.py", "--samples", "--order", order)
            assert [s["measured_ns"] for s in samples] == [3_960_000_000, 7_100_000_000]
            assert all(s["unit"] == ["m", "hPa"] and not s["gap"] for s in samples)
            assert [s["values"][0] for s in samples] == [0, -2.75]
            assert abs(samples[1]["values"][1] - 1013.56) < 1e-9
        plot = invoke("waveform.py", "--output", str(root / "plot"))
        assert plot["reference_elapsed_ns"] == 3_960_000_000 and not plot["review"]
        assert set(plot["streams"]) == {"relative-altitude", "pressure"}
        project(cancel=2, status=3)
        project(cancel=5, status=3)

        def mismatch(name, original, changes):
            location = session / (name + ".json")
            for change in changes:
                location.write_text(json.dumps({**original, **change}))
                project(status=1)
            location.write_text(json.dumps(original))

        mismatch("end", terminal, [{"reason": "interrupted"}, {"elapsed_ns": "7100000000"}])
        mismatch("metadata", meta, [{"record_altimeter": v} for v in (False, 1, "true", None)])
        mismatch("altimeter", summary, [
            {"sessionID": token}, {"sensor": "pressure"}, {"units": ["m", "hPa"]}, {"reference": "reset"},
            {"status": "silent"}, {"referenceElapsedNs": 0}, {"firstRelativeMeters": 10},
            {"timing": {"frames": 0, "warnings": 0}}, {"timing": {"frames": 1, "warnings": 0}},
            {"timing": {"frames": 2, "warnings": 1}}, {"timing": {"frames": 3, "warnings": 0}},
        ])
        raw_path = session / "altimeter.csv"
        for old, replacement in (("-2.75 101.356", "0 0"), ("-2.75 101.356", "2.2"),
                                 ("-2.75 101.356", "nan 100.2"), ("-2.75 101.356", "0 100.2 4"),
                                 (",ok,-2.75", ",gap,-2.75"), (",altimeter,2,", ",altimeter,3,")):
            changed = raw.replace(old, replacement)
            assert changed != raw
            raw_path.write_text(changed)
            project(status=1)
        # A coherent, pre-start reference cannot simply be excluded from this stream.
        lines = raw.splitlines()
        fields = lines[1].split(",")
        fields[3], fields[4], fields[8] = str(int(meta["start_ns"]) - 1), "-1", "before_start"
        lines[1] = ",".join(fields)
        raw_path.write_text("\n".join(lines) + "\n")
        (session / "altimeter.json").write_text(json.dumps(
            {**summary, "referenceElapsedNs": -1, "timing": {"frames": 2, "warnings": 1}}))
        project(status=1)
        run(exporter, session, out)
    print("Verified separate paired altitude exports, cancellation, timing reference and offline playback.")
