"""Estimate short-term height changes from one Android barometer without extracting the ZIP."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys
import time
from zipfile import ZipFile

from motion_zip import VALUE
from private_args import PrivateParser
from replay import ANDROID, checked_session
from session_quality import (COLUMNS, SECOND, number, read_csv, read_json, recording_plan,
                             require, timeline)
from verify_backup import MAX_BYTES, MAX_EXPANDED, READ_ERRORS, identity, snapshot
from waveform import MAX_FILES, MAX_SPAN, check_directory, limit


WINDOW = 2 * SECOND
MAX_GAP = 2 * SECOND
MAX_REFERENCE = 300 * SECOND
MAX_READINGS = 1024
MAX_ROWS = 2_000_000
MAX_INTERVALS = 4096
MAX_RUNTIME = 180


def height_change(reference, current):
    """Difference of Android's standard-atmosphere estimates, using double precision."""
    return 44330.0 * ((reference / 1013.25) ** (1 / 5.255) - (current / 1013.25) ** (1 / 5.255))


class Estimate:
    """Use nonoverlapping medians and never compare across a break in coverage."""

    def __init__(self):
        self.intervals = []
        self.breaks = Counter()
        self.pending = []
        self.last = self.reference = self.current = None
        self.accepted = 0

    def reset(self, reason):
        self.breaks[reason] += 1
        self.pending.clear()
        self.last = self.reference = self.current = None

    def observe(self, measured, received, pressure, accuracy):
        if received < measured or received - measured > MAX_GAP:
            self.reset("receipt_time")
            return
        if accuracy not in (1, 2, 3) or not 300 <= pressure <= 1100:
            self.reset("unusable_reading")
            return
        if self.last is not None:
            t, delivery = self.last
            if measured <= t or received < delivery:
                self.reset("time_order")
                return
            if max(measured - t, received - delivery) > MAX_GAP:
                self.reset("gap")
            elif measured - self.start >= MAX_REFERENCE:
                self.reset("reference_age")
        if self.last is None:
            self.start = measured
        self.last = measured, received
        self.accepted += 1
        if not self.pending:
            self.window_start = measured
        limit(len(self.pending) < MAX_READINGS)
        self.pending.append(pressure)
        if measured - self.window_start < WINDOW or len(self.pending) < 3:
            return
        pressure = median(self.pending)
        self.pending.clear()
        if self.reference is None:
            self.reference = pressure
            self.reference_end = measured
            return
        delta = round(height_change(self.reference, pressure), 2)
        if self.current is None:
            limit(len(self.intervals) < MAX_INTERVALS)
            self.current = {
                "reference_start_ns": self.start, "reference_end_ns": self.reference_end,
                "comparisons": 0, "minimum_m": delta, "maximum_m": delta,
            }
            self.intervals.append(self.current)
        row = self.current
        row["comparisons"] += 1
        row["last_start_ns"] = self.window_start
        row["last_end_ns"] = measured
        row["last_m"] = delta
        row["minimum_m"] = min(row["minimum_m"], delta)
        row["maximum_m"] = max(row["maximum_m"], delta)


def analyze(source):
    deadline = time.monotonic() + MAX_RUNTIME
    check_directory(source, deadline, max_bytes=MAX_BYTES)
    with ZipFile(source) as archive:
        limit(len(archive.infolist()) <= MAX_FILES)
        limit(sum(entry.file_size for entry in archive.infolist()) <= MAX_EXPANDED)
        require(read_json(archive, "metadata.json")["schema"] == 1)
        meta, end, duration, active, _ = checked_session(archive)
        require(meta["source"] == ANDROID and duration is not None and duration <= MAX_SPAN)
        requested = meta.get("requested_streams")
        if requested is not None:
            require(isinstance(requested, list) and len(requested) == len(set(requested)))
            require(active <= set(requested))
        if "pressure" not in active:
            require("pressure.csv" not in archive.namelist())
            return {"status": "not_recorded"}
        require("events.csv" in archive.namelist())
        issues = set()
        _, pauses = timeline(archive, end, issues)
        plan = recording_plan(pauses, duration, meta["requested_hz"], active, end, issues)
        require(plan)
        count = read_json(archive, "recording-quality.json")["pressure"]["count"]
        require(type(count) is int and type(end["samples"]) is int and 0 <= count <= end["samples"])
        limit(count <= MAX_ROWS)
        origin = number(meta["start_ns"])
        require(origin >= 0)
        estimate = Estimate()
        previous = rows = 0
        columns = COLUMNS | {"status", "accuracy"}
        for rows, row in enumerate(read_csv(archive, "pressure.csv", columns), 1):
            require(rows <= count and number(row["sequence"]) == rows)
            if rows % 1024 == 0:
                limit(time.monotonic() <= deadline)
            require(row["session_id"] == meta["session_id"] and row["stream_id"] == "pressure")
            measured = number(row["session_elapsed_ns"])
            received = number(row["received_elapsed_ns"])
            require(number(row["native_timestamp_ns"]) == origin + measured)
            require(max(measured, received) <= duration)
            require(row["status"] in {"ok", "gap", "before_start", "clock_mismatch", "reversed", "duplicate"})
            # Reject inconsistent recording periods even when a sample cannot inform the estimate.
            index = pauses.segment(measured, received)
            require(index is not None and index >= previous and "pressure" not in plan[index].failed)
            if index != previous:
                estimate.reset("resume")
                previous = index
            if min(measured, received) < 0 or row["status"] not in ("ok", "gap"):
                estimate.reset("timing_warning")
                continue
            parts = row["values_native"].split()
            require(len(parts) == 1 and
                    (VALUE.fullmatch(parts[0]) or parts[0] in ("NaN", "Infinity", "-Infinity")))
            estimate.observe(measured, received, float(parts[0]), number(row["accuracy"]))
        require(rows == count)
        limit(time.monotonic() <= deadline)
    return {
        "method": "pressure-change-v1", "status": "estimated" if estimate.intervals else "insufficient",
        "samples": rows, "accepted": estimate.accepted, "rejected": rows - estimate.accepted,
        "resume_failures": sum("pressure" in segment.failed for segment in plan),
        "breaks": dict(estimate.breaks), "intervals": estimate.intervals,
    }


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path, help="Completed Android standard ZIP")
    path = parser.parse_args(argv).archive
    try:
        require(path.is_file())
        with path.open("rb") as source:
            before = identity(snapshot(path, source))
            report = analyze(source)
            require(identity(snapshot(path, source)) == before)
    except READ_ERRORS:
        print("Cannot estimate pressure changes. Check the Android recording and its timeline.", file=sys.stderr)
        return 2
    print(json.dumps(report, allow_nan=False, indent=2, sort_keys=True))
    return 0 if report["status"] == "estimated" else 1


if __name__ == "__main__":
    sys.exit(main())
