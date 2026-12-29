"""Validate Android schema 10 without assuming a periodic sensor or inferring phone placement."""
import hashlib
import math
import re
from uuid import UUID

from motion_zip import VALUE, check_deflate, check_member_headers, elapsed
from replay import ANDROID
from session_quality import read_json, require
from waveform import MAX_SPAN, limit


UNITS = {"light.csv": "lx", "proximity.csv": "cm"}
MAX_EVENTS = 100_000
MAX_ROWS = 110_000
OPEN = {"new", "registered", "paused"}
FIRST = {"registered", "unsupported", "registration_failed"}


def identifier(value):
    require(isinstance(value, str) and len(value) == 36)
    key = UUID(value)
    require(str(key) == value and key.version == 4)
    return value


def pairing(export_id, source_id):
    """Match recording identities only. This never attests to the other file's content."""
    text = f"ski-ambient-v1\n{identifier(export_id)}\n{identifier(source_id)}"
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def events(archive, name, progress):
    header = "received_elapsed_ns,event,sequence,measured_elapsed_ns,accuracy,status,values_" + UNITS[name]
    with archive.open(name) as source:
        require(source.readline(1025) == (header + "\n").encode("ascii"))
        for index in range(MAX_ROWS + 1):
            line = source.readline(1025)
            if not line:
                return
            limit(index < MAX_ROWS)
            if index % 256 == 0:
                progress.check("Ambient events", index)
            require(len(line) <= 1024 and line.endswith(b"\n") and line.count(b",") == 6)
            yield line[:-1].decode("ascii").split(",")


def channel(archive, name, summary, progress):
    require(isinstance(summary, dict) and set(summary) == {"rows", "samples", "state"})
    require(type(summary["rows"]) is int and type(summary["samples"]) is int)
    state = "new"
    since = receipt = rows = samples = stale = 0
    last = None
    issues = {"duplicate": 0, "reversed": 0, "early_receipt": 0}
    for fields in events(archive, name, progress):
        rows += 1
        now = elapsed(fields[0])
        event = fields[1]
        require(state in OPEN and receipt <= now <= MAX_SPAN)
        if samples + stale == MAX_EVENTS:
            require(event == "limit")
        if event != "sample":
            require(not any(fields[2:]))
        if event in FIRST:
            require(state in ("new", "paused"))
            since, last, state = now, None, event
        elif event == "sample":
            samples += 1
            require(state == "registered" and fields[2] == str(samples))
            measured = elapsed(fields[3])
            require(since <= measured <= MAX_SPAN)
            accuracy = int(fields[4])
            require(str(accuracy) == fields[4] and -(2**31) <= accuracy < 2**31)
            expected = ("early_receipt" if measured > now else "duplicate" if measured == last else
                        "reversed" if last is not None and measured < last else "ok")
            require(fields[5] == expected)
            if expected != "ok":
                issues[expected] += 1
            values = fields[6].split(" ")
            require(1 <= len(values) <= 16)
            for value in values:
                require(len(value) <= 24 and VALUE.fullmatch(value))
                n = float(value)
                require(math.isfinite(n) and abs(n) <= 3.4028235e38)
            last = measured
        elif event == "stale":
            require(state == "registered")
            stale += 1
        elif event in ("paused", "invalid", "overloaded", "limit"):
            require(state == "registered")
            if event == "limit":
                require(samples + stale == MAX_EVENTS and now == receipt)
            state = event
        elif event == "stopped":
            require(state in ("registered", "paused"))
            state = event
        else:
            raise ValueError("Unknown ambient event")
        receipt = now
    require(summary["rows"] == rows and summary["samples"] == samples)
    # A torn suffix can also follow an otherwise valid stop row.
    partial = summary["state"] == "partial"
    require(partial or (state not in OPEN and state == summary["state"]))
    return {"state": summary["state"], "unit": UNITS[name], "events": rows, "samples": samples,
            "stale": stale, "timing": issues, "last_receipt_ns": receipt if rows else None,
            "review": partial or state != "stopped" or samples == 0 or stale > 0 or any(issues.values())}


def inspect(archive, names, meta, progress):
    base = {"schema", "source", "clock", "session_id"}
    require(set(meta) in (base, base | {"pair_tag"}))
    require(type(meta["schema"]) is int and meta["schema"] == 10 and meta["source"] == ANDROID)
    require(meta["clock"] == "sessionElapsed")
    identifier(meta["session_id"])
    if "pair_tag" in meta:
        tag = meta["pair_tag"]
        require(isinstance(tag, str) and re.fullmatch("[0-9a-f]{64}", tag))
    files = names & set(UNITS)
    require(files and names == files | {"metadata.json", "end.json"})
    check_member_headers(archive)
    for info in archive.infolist():
        limit(info.file_size <= (48 * 1024**2 if info.filename in files else 65536))
        check_deflate(archive, info, checkpoint=lambda: progress.check("Checking members", 0))
    end = read_json(archive, "end.json")
    require(set(end) == files)
    streams = {name[:-4]: channel(archive, name, end[name], progress) for name in sorted(files)}
    require(any(stream["events"] for stream in streams.values()))
    partial = any(stream["state"] == "partial" for stream in streams.values())
    return {"status": "partial" if partial else "counts_match", "format": "android_ambient",
            "pairable": "pair_tag" in meta, "streams": streams,
            "review": any(stream["review"] for stream in streams.values())}
