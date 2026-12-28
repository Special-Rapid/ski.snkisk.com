"""Verify a deliberately selected activity export with Swift and the offline tools."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

from check_export import CHANNELS, run


def verify_reported(exporter, recording):
    tools = Path(__file__).resolve().parents[2] / "analysis"
    with TemporaryDirectory(prefix="ski-reports-") as folder:
        root = Path(folder)
        session, output = root / recording.name, root / "exports"
        shutil.copytree(recording, session)
        output.mkdir()
        meta = json.loads((session / "metadata.json").read_text())
        end = json.loads((session / "end.json").read_text())
        duration = int(end["elapsed_ns"])
        log = session / "intervals.json"

        def change(rev, key, activity=None, start=0):
            item = {"revision": rev, "intervalID": key, "atMs": 1800000000000 + rev,
                    "action": "delete" if not activity else "create" if key == rev else "update"}
            if activity:
                item["value"] = {"startNs": start, "endNs": duration, "kind": activity,
                                 "confidence": "medium", "memo": "PRIVATE_INTERVAL"}
            return item

        rows = [change(1, 1, "transit"), change(2, 2, "lift"), change(3, 1, "long_turns", 432109876),
                change(4, 2), change(5, 5, "walking", 1)]
        original = {"schema": 1, "method": "self_report_after_recording", "sessionID": meta["session_id"],
                    "durationNs": duration, "history": rows, "revision": len(rows)}
        ids = {meta["session_id"]}

        def project(**options):
            return run(exporter, session, output, sensor="reported", **options)

        for update in [{"sessionID": "other"}, {"durationNs": duration + 1}, {"revision": 3},
                       {"method": "inferred"}, {"history": [rows[0], change(2, 1)], "revision": 2}]:
            log.write_text(json.dumps({**original, **update}))
            project(status=1)
        log.unlink()
        project(status=1)
        log.write_text(json.dumps(original))
        (session / "end.json").write_text(json.dumps({**end, "reason": "interrupted"}))
        project(status=1)
        (session / "end.json").write_text(json.dumps(end))
        project(cancel=4, status=3)
        for size in ("long_turns", "short_turns", "medium_turns"):
            rows[2] = change(3, 1, size, 432109876)
            log.write_text(json.dumps(original))
            path = project()
            assert path.name.startswith("SkiMotion-Reported-")
            with ZipFile(path) as archive:
                assert archive.testzip() is None and len(archive.namelist()) == 8
                data = json.loads(archive.read("metadata.json"))
                token = data["session_id"]
                assert data["schema"] == 8 and UUID(token).version == 4 and token not in ids
                ids.add(token)
                assert data["reported_intervals"] == 2
                report = json.loads(archive.read("reported-intervals.json"))
                assert report == {"schema": 1, "session_id": token, "duration_ns": str(duration),
                                  "method": original["method"], "current": [
                                      {"start_ns": "1", "end_ns": str(duration),
                                       "kind": "walking", "confidence": "medium"},
                                      {"start_ns": "432109876", "end_ns": str(duration),
                                       "kind": size, "confidence": "medium"}]}
                for channel in CHANNELS:
                    assert archive.read(channel + ".csv").splitlines()[1].startswith((token + ",").encode())
                for name in archive.namelist():
                    member = archive.read(name)
                    for forbidden in (meta["session_id"], meta["start_utc"], "PRIVATE_INTERVAL", "180000000000",
                                      "lift", "transit", "history", "revision", "device", "markers", "atMs",
                                      "travel", "4.01234567"):
                        assert forbidden.encode() not in member

        def invoke(tool, *args):
            result = subprocess.run([sys.executable, "-B", str(tools / tool), str(path), *args],
                                    text=True, capture_output=True, timeout=30)
            # The fixture emits one frame per second. Each of its six gaps requires review.
            expected = 1 if tool in ("replay.py", "waveform.py") else 0
            assert result.returncode == expected, result.stderr[:160]
            if tool == "replay.py":
                assert json.loads(result.stderr)["gravity"]["gaps"] == 6
            if tool == "waveform.py":
                assert json.loads(result.stdout)["review"]
            return result.stdout

        checked = json.loads(invoke("verify_backup.py"))["recording"]
        assert checked["status"] == "counts_match" and checked["reported_intervals"] == 2
        assert checked["motion_rows"] == 28
        for order in ("received", "measured"):
            samples = invoke("replay.py", "--samples", "--stream", "gravity", "--order", order)
            assert len(samples.splitlines()) == 7
        draft = root / "draft"
        prepared = json.loads(invoke("prepare_review.py", "--output", draft))
        assert prepared["hints"] == 2 and prepared["status"] == "awaiting_review"
        hint = (draft / "hints.csv").read_text().splitlines()[2]
        assert hint.startswith("0.432109876,") and ",medium_turns,medium," in hint
        assert all(len((draft / file).read_text().splitlines()) == 1 for file in ["marks.csv", "intervals.csv"])
        wave = root / "wave"
        invoke("waveform.py", "--output", wave, "--stream", "gravity")
        assert len(list(wave.glob("*.svg"))) == 1
        print("Verified independent four-channel review hints, optional disclosure, replay and transfer.")
