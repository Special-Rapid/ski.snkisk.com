"""Summarize optional Android device snapshots without reading GPS or motion samples."""
import csv
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Optional
import sys
import time
from zipfile import BadZipFile, ZipFile
import zlib

from private_args import PrivateParser
from replay import ANDROID
from session_quality import (CLEAN_ENDS, END_REASONS, SECOND, checked_members, number, read_csv,
                             read_json, require, timeline)
from waveform import MAX_FILES, MAX_SPAN, check_directory, limit


TABLE = "device-status.csv"
BASE = {"session_elapsed_ns", "interactive", "battery_percent", "power_save"}
FULL = BASE | {"available_mib", "thermal_status"}
POWER = FULL | {"power_connected"}
CONNECTION = {"true": "connected", "false": "disconnected", "": "unknown"}
POWER_SAVE = {"true": "on", "false": "off", "": "unknown"}
LEVELS = ("none", "light", "moderate", "severe", "critical", "emergency", "shutdown")
FLAGS = ("true", "false")
MAX_ROWS = 50_000
LONG_INTERVAL = 120 * SECOND


@dataclass
class Coverage:
    count: int = 0
    first: Optional[int] = None
    last: Optional[int] = None
    longest: int = 0

    def include(self, stamp):
        if not self.count:
            self.first = stamp
        self.longest = max(self.longest, stamp - (self.last or 0))
        self.last = stamp
        self.count += 1

    def report(self, duration):
        tail = duration - (self.last or 0) if duration is not None else 0
        return {
            "observations": self.count, "first_ns": self.first, "last_ns": self.last,
            "longest_gap_ns": max(self.longest, tail) if self.count or duration is not None else None,
        }


class Meter:
    def __init__(self, ceiling):
        self.ceiling = ceiling
        self.time = Coverage()
        self.first = self.last = self.minimum = None

    def observe(self, stamp, text):
        if text:
            value = number(text)
            require(0 <= value <= self.ceiling)
            if not self.time.count:
                self.first = self.minimum = value
            self.minimum = min(self.minimum, value)
            self.last = value
            self.time.include(stamp)

    def report(self, duration):
        delta = self.last - self.first if self.time.count > 1 and self.time.last > self.time.first else None
        return dict(self.time.report(duration), first=self.first, last=self.last,
                    minimum=self.minimum, change=delta)


class States:
    def __init__(self, options):
        self.counts = dict.fromkeys(options, 0)
        self.time = Coverage()

    def observe(self, stamp, text):
        if text:
            require(text in self.counts)
            self.counts[text] += 1
            self.time.include(stamp)

    def report(self, duration):
        return dict(self.time.report(duration), counts=self.counts)


def read_status(archive, deadline, duration, pauses, issues, windows=None):
    limit(archive.getinfo(TABLE).file_size <= 8 * 1024**2)
    coverage = Coverage()
    fields = {
        "interactive": States(FLAGS), "battery_percent": Meter(100), "power_save": States(FLAGS),
        "available_mib": Meter((2**63 - 1) // 1024**2), "thermal_status": States(LEVELS),
    }
    paused = unsupported = 0
    columns = set()
    power = dict.fromkeys(CONNECTION.values(), 0)
    index = 0
    intervals = [{"duration_ns": end - start, "device_observation": "unknown",
                  "power_save": dict.fromkeys(POWER_SAVE.values(), 0),
                  "power_connected": power.copy()} for start, end in windows or ()]
    for row in read_csv(archive, TABLE, BASE, layouts=(BASE, FULL, POWER)):
        limit(coverage.count < MAX_ROWS and time.monotonic() <= deadline)
        if not columns:
            columns = set(row)
        t = number(row["session_elapsed_ns"])
        require(0 <= t <= (duration if duration is not None else MAX_SPAN))
        if coverage.last is not None:
            if t < coverage.last:
                raise ObservationOrderError
            if t == coverage.last:
                issues.add("duplicate_time")
        coverage.include(t)
        if pauses is not None and pauses.segment(t, t) is None:
            paused += 1
        for key, metric in fields.items():
            value = row.get(key)
            if key == "thermal_status" and value == "unsupported":
                unsupported += 1
            else:
                metric.observe(t, value)
        connection = row.get("power_connected")
        if connection is not None:
            require(connection in CONNECTION)
            power[CONNECTION[connection]] += 1
        # Both timelines are ordered. Never carry a reading across a gap or pause.
        while index < len(intervals) and t >= windows[index][1]:
            index += 1
        if index < len(intervals) and t >= windows[index][0]:
            interval = intervals[index]
            interval["power_save"][POWER_SAVE[row["power_save"]]] += 1
            if row["interactive"] == "true":
                interval["device_observation"] = "conflict"
            elif row["interactive"] == "false" and interval["device_observation"] == "unknown":
                interval["device_observation"] = "observed"
            if connection is not None:
                interval["power_connected"][CONNECTION[connection]] += 1

    result = coverage.report(duration)
    if not coverage.count:
        issues.add("no_observations")
        return result
    if duration is not None and coverage.last != duration:
        issues.add("missing_final_observation")
    if result["longest_gap_ns"] >= LONG_INTERVAL:
        issues.add("long_gap")
    result["paused_observations"] = paused if pauses is not None else None
    for key, field in fields.items():
        if key not in columns:
            continue
        summary = field.report(duration)
        summary["missing"] = coverage.count - field.time.count
        if key == "thermal_status":
            summary["unsupported"] = unsupported
            summary["missing"] -= unsupported
            summary["highest"] = next((s for s in reversed(LEVELS) if field.counts[s]), None)
        if summary["missing"]:
            issues.add("missing_fields")
        result[key] = summary
    if columns == POWER:
        result["power_connected"] = power
        if power["unknown"]:
            issues.add("missing_fields")
    if windows is not None:
        if columns != POWER:
            for interval in intervals:
                del interval["power_connected"]
        result["screen_intervals"] = intervals
    return result


class ObservationOrderError(ValueError):
    """No time-based claims are available for out-of-order snapshots."""


def inspect(source, *, include_screen=False):
    deadline = time.monotonic() + 30
    check_directory(source, deadline, max_bytes=2 * 1024**3)
    with ZipFile(source) as archive:
        names = set(checked_members(archive))
        limit(len(names) <= MAX_FILES)
        meta = read_json(archive, "metadata.json")
        require(type(meta["schema"]) is int and meta["schema"] == 1
                and meta["source"] == ANDROID and meta["clock"] == "elapsedRealtimeNanos")
        if TABLE not in names:
            return {"status": "not_included", "issues": []}
        end = read_json(archive, "end.json") if "end.json" in names else {"reason": "unclean"}
        reason = end["reason"]
        require(reason in END_REASONS)
        duration = number(end["elapsed_ns"]) if "elapsed_ns" in end else None
        require((duration is None and reason not in CLEAN_ENDS) or
                (duration is not None and 0 <= duration <= MAX_SPAN))
        issues = set()
        pauses = None
        windows = []
        if reason not in CLEAN_ENDS:
            issues.add("incomplete_recording")
            if reason == "interrupted" and end.get("stop_detail") == "low_storage":
                issues.add("low_storage_stop")
        elif "events.csv" in names:
            problems = set()
            windows, periods = timeline(archive, end, problems)
            if not problems & {"invalid_event_order", "invalid_pause_transitions", "pause_summary_mismatch"}:
                pauses = periods
        if pauses is None:
            issues.add("pause_history_unavailable")
        report = read_status(archive, deadline, duration, pauses, issues, windows if include_screen else None)
        limit(time.monotonic() <= deadline)
        return dict(report, status="recorded" if report["observations"] else "empty",
                    end=reason, duration_ns=duration, issues=sorted(issues))


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path, help="Android session ZIP")
    args = parser.parse_args(argv)
    try:
        with args.archive.open("rb") as source:
            report = inspect(source)
    except ObservationOrderError:
        print("Device status times run backwards. Cannot summarize observations.", file=sys.stderr)
        return 2
    except (ValueError, OSError, BadZipFile, RuntimeError, TypeError, KeyError, csv.Error,
            EOFError, OverflowError, zlib.error):
        print("Cannot check device status. Check the Android ZIP, timing and status fields.", file=sys.stderr)
        return 2
    print(json.dumps(report, allow_nan=False, indent=2, sort_keys=True))
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
