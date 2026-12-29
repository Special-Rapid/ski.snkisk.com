"""Inspect the optional Android travel pair or iPhone travel ZIP locally, reporting counts and durations only."""
import csv
import json
import math
from pathlib import Path
import sys
import time
from zipfile import BadZipFile, ZipFile
import zlib

import iphone_travel
from private_args import PrivateParser
from replay import ANDROID
from session_quality import (CLEAN_ENDS, SECOND, checked_members, number, read_csv,
                             read_json, require, timeline)
from waveform import MAX_FILES, MAX_SPAN, check_directory, limit


NAMES = {"travel.csv", "travel-events.csv"}
FIELDS = ("speed_mps", "speed_accuracy_mps", "bearing_deg", "bearing_accuracy_deg")
COLUMNS = {"sequence", "measured_elapsed_ns", "received_elapsed_ns", "status", *FIELDS}
EVENTS = {"session_elapsed_ns", "state", "requested_interval_ms"}
TERMINAL = {"stopped", "denied", "approximate", "disabled", "unavailable", "failed"}
NEXT = {
    "waiting": {"receiving", "silent", "paused"} | TERMINAL,
    "receiving": {"silent", "paused"} | TERMINAL,
    "silent": {"receiving", "paused"} | TERMINAL,
    "paused": {"waiting", "stopped"},
}
SILENCE = 5 * SECOND
MAX_ROWS = 100_000


def records(archive, name, columns, deadline):
    limit(archive.getinfo(name).file_size <= 32 * 1024**2)
    for i, row in enumerate(read_csv(archive, name, columns), 1):
        limit(i <= MAX_ROWS and time.monotonic() <= deadline)
        require(row.keys() == columns)
        yield row


def states(archive, deadline, duration, pauses):
    events = []
    for row in records(archive, "travel-events.csv", EVENTS, deadline):
        t, state = number(row["session_elapsed_ns"]), row["state"]
        require(0 <= t <= duration and row["requested_interval_ms"] == "1000")
        if events:
            last, previous = events[-1]
            require(last <= t and state in NEXT.get(previous, set()))
        else:
            require(t == 0 and state == "waiting")
        events.append((t, state))
    require(events and events[-1][1] in TERMINAL)
    stop = events[-1][0]
    actual = [(t, s) for t, s in events[1:] if s in ("paused", "waiting")]
    expected = sorted([(t, "paused") for t in pauses.starts if t <= stop] +
                      [(t, "waiting") for t in pauses.resumes if t <= stop])
    # A concurrent subscription stop may come just before or just after a transition.
    require(actual == expected or (expected and expected[-1][0] == stop and actual == expected[:-1]))
    return events


def available(row):
    values = {key: float(row[key]) if row[key] else None for key in FIELDS}
    require(all(v is None or math.isfinite(v) and v >= 0 for v in values.values()))
    require(values["bearing_deg"] is None or values["bearing_deg"] < 360)
    require(values["speed_mps"] is not None or values["speed_accuracy_mps"] is None)
    require(values["bearing_deg"] is not None or values["bearing_accuracy_deg"] is None)
    return [key for key, value in values.items() if value is not None]


def measurements(archive, deadline, events, pauses):
    """Merge state changes and receipts. A new subscription resets both clocks."""
    counts = dict.fromkeys(FIELDS, 0)
    issues = set()
    maximum = {"measurement_interval_ns": None, "receipt_interval_ns": None,
               "delay_ns": None, "lead_ns": None, "first_receipt_wait_ns": None}
    anomalies = dict.fromkeys(("sequence", "duplicate", "reversed", "early_receipt",
                               "receipt_reversed", "measurement_gap", "receipt_gap"), 0)

    def observe(key, value):
        maximum[key] = max(value, maximum[key] or 0)

    count = index = 0
    previous_time = previous_receipt = None
    start = 0

    def transition():
        nonlocal index, start, previous_time, previous_receipt
        index += 1
        stamp, state = events[index]
        if state == "receiving":
            raise ValueError  # A receiving event needs a matching first row.
        if state == "waiting":
            start = stamp
            previous_time = previous_receipt = None
        elif events[index - 1][1] != "paused":
            elapsed = stamp - (previous_receipt if previous_receipt is not None else start)
            if state == "silent":
                require(elapsed >= SILENCE)
            elif elapsed >= SILENCE:
                anomalies["receipt_gap"] += 1

    for row in records(archive, "travel.csv", COLUMNS, deadline):
        count += 1
        measured, received = number(row["measured_elapsed_ns"]), number(row["received_elapsed_ns"])
        require(0 <= received <= events[-1][0])
        while index + 1 < len(events) and events[index + 1][0] <= received:
            stamp, state = events[index + 1]
            if stamp == received and state in TERMINAL:
                break  # The last receipt may share the stop time.
            if state == "receiving":
                require(stamp == received)
                index += 1
                break
            transition()
        require(events[index][1] == "receiving" and received >= start and start <= measured <= events[-1][0])
        if pauses.segment(measured, received) is None:
            issues.add("pause_conflict")
        if number(row["sequence"]) != count:
            anomalies["sequence"] += 1
        expected = "ok"
        if previous_time is None:
            observe("first_receipt_wait_ns", received - start)
        else:
            interval = measured - previous_time
            if interval <= 0:
                expected = "duplicate" if interval == 0 else "reversed"
                anomalies[expected] += 1
            else:
                observe("measurement_interval_ns", interval)
                anomalies["measurement_gap"] += int(interval >= SILENCE)
            delivery = received - previous_receipt
            if delivery < 0:
                anomalies["receipt_reversed"] += 1
            else:
                observe("receipt_interval_ns", delivery)
        if received - (previous_receipt if previous_receipt is not None else start) >= SILENCE:
            anomalies["receipt_gap"] += 1
        if measured > received:
            expected = "early_receipt"
            anomalies[expected] += 1
            observe("lead_ns", measured - received)
        else:
            observe("delay_ns", received - measured)
        if row["status"] != expected:
            issues.add("status_mismatch")
        for field in available(row):
            counts[field] += 1
        previous_time, previous_receipt = measured, received
    while index + 1 < len(events):
        transition()
    issues.update(key for key, value in anomalies.items() if value)
    if not count:
        issues.add("no_receipts")
    if events[-1][1] != "stopped":
        issues.add("subscription_ended")
    if count and any(n < count for n in counts.values()):
        issues.add("missing_fields")
    return {
        "status": "recorded" if count else "no_receipts", "terminal": events[-1][1],
        "requested_interval_ms": 1000, "silence_threshold_ns": SILENCE,
        "samples": count, "pauses": sum(state == "paused" for _, state in events),
        "silent_events": sum(state == "silent" for _, state in events),
        "maximum": maximum, "anomalies": anomalies,
        "fields": {key: {"present": n, "missing": count - n,
                         "missing_fraction": (count - n) / count if count else None}
                   for key, n in counts.items()},
        "issues": sorted(issues),
    }


def inspect(source):
    deadline = time.monotonic() + 60
    check_directory(source, deadline, max_bytes=2 * 1024**3)
    with ZipFile(source) as archive:
        names = set(checked_members(archive))
        limit(len(names) <= MAX_FILES)
        meta = read_json(archive, "metadata.json")
        if meta.get("source") == iphone_travel.SOURCE:
            return iphone_travel.inspect(archive, names, meta, deadline)
        require(type(meta["schema"]) is int and meta["schema"] == 1
                and meta["source"] == ANDROID and meta["clock"] == "elapsedRealtimeNanos")
        if not names & NAMES:
            return {"status": "not_included", "issues": []}
        if not NAMES <= names:
            return {"status": "incomplete_pair", "issues": ["missing_file"]}
        end = read_json(archive, "end.json")
        require(end["reason"] in CLEAN_ENDS and "events.csv" in names)
        duration = number(end["elapsed_ns"])
        require(0 < duration <= MAX_SPAN)
        issues = set()
        _, pauses = timeline(archive, end, issues)
        require(not issues & {"invalid_pause_transitions", "pause_summary_mismatch", "invalid_event_order"})
        events = states(archive, deadline, duration, pauses)
        result = measurements(archive, deadline, events, pauses)
        limit(time.monotonic() <= deadline)
        return result


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path, help="Android session ZIP or iPhone travel ZIP")
    args = parser.parse_args(argv)
    try:
        with args.archive.open("rb") as source:
            report = inspect(source)
    except (ValueError, OSError, BadZipFile, RuntimeError, TypeError, KeyError, csv.Error,
            EOFError, OverflowError, zlib.error):
        print("Cannot check travel data. Check the session ZIP, recording end and travel files.", file=sys.stderr)
        return 2
    print(json.dumps(report, allow_nan=False, indent=2, sort_keys=True))
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
