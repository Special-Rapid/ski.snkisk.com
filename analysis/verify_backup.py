"""Check a transferred mobile recording and an optional second copy without extracting it."""
import csv
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import NamedTuple
from zipfile import BadZipFile, ZipFile
import zlib

import ambient_archive
import iphone_recovery
import iphone_travel
from iphone_channel import gap_limit, independent_rows
import session_quality as quality
from check_attitude import FLAGS
from private_args import PrivateParser
from replay import ANDROID, IOS, RELATIVE_COLUMNS, checked_frames, checked_session, decode_stream
from session_quality import checked_members, identity, number, read_json, require, snapshot
from waveform import MAX_FILES, LimitError, check_directory, limit


MAX_BYTES = 2 * 1024**3
MAX_EXPANDED = 4 * 1024**3
MAX_ROWS = 16_000_000
MAX_SECONDS = 900
BLOCK = 1024**2
ANDROID_FILES = {
    "metadata.json", "sensor-capabilities.json", "end.json", "recording-quality.json",
    "events.csv", "device-status.csv", "time-anchors.csv",
}
TRAVEL_FILES = {"travel.csv", "travel-events.csv"}
READ_ERRORS = (ValueError, OSError, BadZipFile, RuntimeError, KeyError, TypeError,
               csv.Error, EOFError, OverflowError, zlib.error)


class Progress:
    def __init__(self, verbose):
        self.deadline = time.monotonic() + MAX_SECONDS
        self.verbose = verbose
        self.previous = None
        self.last_time = 0
        self.total_rows = 0

    def check(self, stage, count):
        now = time.monotonic()
        limit(now <= self.deadline)
        if self.verbose and (self.previous != stage or now - self.last_time >= 5):
            print(stage, count, file=sys.stderr, flush=True)
            self.previous, self.last_time = stage, now

    def motion(self, rows):
        self.total_rows += rows
        limit(self.total_rows <= MAX_ROWS)
        self.check("Motion rows", self.total_rows)


def check_members(archive, progress):
    names = set(checked_members(archive))
    limit(len(names) <= MAX_FILES)
    total = sum(info.file_size for info in archive.infolist())
    limit(total <= MAX_EXPANDED)
    read = 0
    for info in archive.infolist():
        start = read
        with archive.open(info) as entry:
            while True:
                progress.check("Expanded bytes", read)
                chunk = entry.read(BLOCK)
                if not chunk:
                    break
                read += len(chunk)
                limit(read <= MAX_EXPANDED)
        require(read - start == info.file_size)
    return names, total


def android(source, names, end, progress, *, include_quality=False, delay_distribution=False, early_receipts=False):
    if end.get("reason") not in quality.CLEAN_ENDS:
        require(end.get("reason") in quality.END_REASONS)
        return {"status": "interrupted", "reason": end["reason"]}
    missing = ANDROID_FILES - names
    travel = names & TRAVEL_FILES
    result = quality.inspect(source, progress=progress.motion, include_screen_span=include_quality,
                             delay_distribution=delay_distribution, early_receipts=early_receipts)
    streams = result["streams"]
    expected = ANDROID_FILES | TRAVEL_FILES | {"annotations.json"} | {s + ".csv" for s in streams}
    problems = set()
    if missing or "samples" not in end or number(end.get("elapsed_ns", "0")) <= 0:
        problems.add("missing_evidence")
    if names - expected:
        problems.add("unexpected_member")
    if travel and travel != TRAVEL_FILES:
        problems.add("partial_travel_files")
    problems.update(set(result["issues"]) & {
        "no_active_streams", "summary_mismatch", "selection_mismatch", "unexpected_stream",
        "pause_summary_mismatch", "invalid_segment_settings", "invalid_pause_transitions",
        "invalid_event_order",
    })
    for stream in streams.values():
        problems.update(set(stream["issues"]) & {"sequence_mismatch", "no_samples", "invalid_values"})
    warnings = set(result["issues"]) - problems - {"stream_inconsistent"}
    for stream in streams.values():
        warnings.update(set(stream["issues"]) - problems)
    return {
        "status": "review" if problems else "counts_match",
        "reason": result["end_reason"],
        "problems": sorted(problems), "quality_warnings": sorted(warnings),
        "streams": {name: item["count"] for name, item in streams.items()},
        "motion_rows": progress.total_rows,
        "travel_files": len(travel),
        **({"quality": result} if include_quality else {}),
    }


class SharedRow(NamedTuple):
    sequence: int
    measured_ns: int
    received_ns: int
    status: str


def shared_rows(archive, metadata, name, duration, checkpoint):
    """Check the projected row format even when timestamps prevent replay."""
    rows = (independent_rows(archive, name, checkpoint=checkpoint) if metadata["schema"] in (5, 6) else
            quality.read_csv(archive, name + ".csv", RELATIVE_COLUMNS))
    for row in rows:
        require(row.keys() == RELATIVE_COLUMNS and row["stream_id"] == name
                and row["session_id"] == metadata["session_id"])
        measured, received = number(row["session_elapsed_ns"]), number(row["received_elapsed_ns"])
        require(0 <= measured <= duration and 0 <= received <= duration)
        values = tuple(map(float, row["values_native"].split()))
        require(len(values) == {"attitude": 4, "altimeter": 2}.get(name, 3))
        require(all(abs(v) <= 1e12 for v in values))
        if name == "attitude":
            require(abs(math.hypot(*values) - 1) <= 0.001)
        yield SharedRow(number(row["sequence"]), measured, received, row["status"])


class FrameTiming:
    """Accumulate once per synchronized frame, independent of transfer status."""

    def __init__(self, gap):
        self.gap = gap
        self.previous = self.first = self.max_interval = self.max_delay = None
        self.duplicates = self.reversals = self.gaps = 0
        self.early = self.late = self.receipt_reversals = 0

    def observe(self, sample):
        previous, self.previous = self.previous, sample
        delay = sample.received_ns - sample.measured_ns
        if delay < 0:
            self.early += 1
        else:
            self.late += delay > quality.RECEIPT_REFERENCE_NS
            if self.max_delay is None or delay > self.max_delay:
                self.max_delay = delay
        if previous is None:
            self.first = sample.measured_ns
            return
        delta = sample.measured_ns - previous.measured_ns
        self.duplicates += delta == 0
        self.reversals += delta < 0
        self.gaps += delta > self.gap
        if self.max_interval is None or delta > self.max_interval:
            self.max_interval = delta
        self.receipt_reversals += sample.received_ns < previous.received_ns

    def warnings(self):
        for count, warning in ((self.early, "timing"), (self.duplicates, "duplicate"),
                               (self.reversals, "reversed"), (self.gaps, "gap"),
                               (self.receipt_reversals, "receipt_reversed")):
            if count:
                yield warning

    def report(self, frames, duration):
        last = self.previous.measured_ns
        ordered = not self.duplicates and not self.reversals
        return {
            "measured_hz": quality.rate(frames, self.first, last) if ordered else None,
            "start_gap_ns": self.first if ordered else None,
            "end_gap_ns": duration - last if ordered else None,
            "max_interval_ns": self.max_interval if ordered else None,
            "gap_limit_ns": self.gap, "gaps": self.gaps if ordered else None,
            "duplicates": self.duplicates, "reversals": self.reversals,
            "receipt_reversals": self.receipt_reversals,
            "receipt_delay": {
                "maximum_ns": self.max_delay, "reference_ns": quality.RECEIPT_REFERENCE_NS,
                "above_reference": self.late, "early": self.early,
            },
        }


def iphone(archive, progress):
    metadata, end, duration, active, frames = checked_session(archive, allow_interrupted_ios=True)
    require(metadata["schema"] in (2, 3, 5, 6, 8))
    limit(frames * len(active) <= MAX_ROWS)
    sources = [shared_rows(archive, metadata, name, duration, lambda: progress.motion(0))
               for name in sorted(active)]
    excluded = end.get("excluded_before_start", 0)
    reported = end.get("timing_warnings", 0)
    require(type(excluded) is int and 0 <= excluded <= MAX_ROWS)
    require(type(reported) is int and 0 <= reported <= frames + excluded)
    warnings = set()
    if excluded:
        warnings.add("excluded_before_start")
    if reported:
        warnings.add("timing")
    timing = FrameTiming(gap_limit("altimeter" if metadata["schema"] == 6 else None))
    for frame in checked_frames(sources, frames):
        sample = frame[0]
        require(all(s.status == sample.status for s in frame))
        flags = sample.status.split("|")
        require(sample.status == "ok" or (len(flags) == len(set(flags)) and set(flags) <= FLAGS))
        if sample.status != "ok":
            warnings.add("timing")
        timing.observe(sample)
        if sample.sequence % 2048 == 0:
            progress.motion(2048 * len(active))
    progress.motion((frames % 2048) * len(active))
    warnings.update(timing.warnings())
    return {
        "status": "counts_match" if end["reason"] in quality.CLEAN_ENDS else "interrupted",
        "reason": end["reason"], "motion_rows": progress.total_rows,
        "frames": frames, "excluded_before_start": excluded, "quality_warnings": sorted(warnings),
        **({"frame_timing": timing.report(frames, duration)} if metadata["schema"] in (2, 8) else {}),
        **({"reported_intervals": metadata["reported_intervals"]} if metadata["schema"] == 8 else {}),
    }


def android_motion(archive, progress):
    meta, end, duration, active, _ = checked_session(archive)
    limit(end["samples"] <= MAX_ROWS)
    _, pauses = quality.timeline(archive, end, set())
    warnings = set()
    if any(event.startswith("resume_failed_") for _, _, event in pauses.settings):
        warnings.add("resume_failure")
    for name in sorted(active):
        for sample in decode_stream(archive, meta, name, duration, pauses=pauses):
            if sample.sequence % 2048 == 0:
                progress.motion(2048)
            if sample.received_ns < sample.measured_ns:
                warnings.add("negative_receipt_delay")
            if sample.gap:
                warnings.add("gap")
        progress.motion(end["stream_counts"][name] % 2048)
    require(progress.total_rows == end["samples"])
    return {
        "status": "counts_match", "reason": end["reason"], "motion_rows": progress.total_rows,
        "streams": end["stream_counts"], "quality_warnings": sorted(warnings),
        "pause_count": end["pause_count"], "rate_changes": end["rate_changes"],
        "travel_files": 0, "motion_only": True,
    }


def android_stop_source(metadata, end):
    """Describe only the recorded route. Never echo unrecognized archive contents."""
    stopped = end["reason"] == "stopped"
    if "stop_source" not in end:
        return "missing" if stopped else "not_applicable"
    if not stopped or "stop_detail" in end:
        return "inconsistent"
    route = end["stop_source"]
    if route not in ("app", "notification_action", "notification_delete"):
        return "unrecognized"
    if route != "app" and metadata.get("screen_off_enabled") is not True:
        return "inconsistent"
    return route


def recording(source, progress, report, *, include_android_quality=False, delay_distribution=False, early_receipts=False):
    check_directory(source, progress.deadline, max_bytes=MAX_BYTES)
    with ZipFile(source) as archive:
        names, total = check_members(archive, progress)
        report["archive"] = {"status": "crc_checked", "members": len(names), "expanded_bytes": total}
        meta = read_json(archive, "metadata.json")
        platform = meta["source"]
        if platform == iphone_travel.SOURCE:
            report["platform"] = "ios"
            info = iphone_travel.inspect(archive, names, meta, progress.deadline)
            return {"status": "counts_match", "reason": info["reason"], "motion_rows": 0,
                    "travel_rows": info["samples"], "travel_status": info["terminal"],
                    "quality_warnings": info["issues"]}
        require(platform in (ANDROID, IOS))
        report["platform"] = "android" if platform == ANDROID else "ios"
        progress.motion(0)
        if platform == IOS:
            if meta["schema"] == 7:
                return iphone_recovery.inspect(archive, names, meta, progress)
            return iphone(archive, progress)
        if meta["schema"] == 10:
            return ambient_archive.inspect(archive, names, meta, progress)
        if meta["schema"] == 4:
            return android_motion(archive, progress)
        end = read_json(archive, "end.json")
    result = android(source, names, end, progress, include_quality=include_android_quality,
                     delay_distribution=delay_distribution, early_receipts=early_receipts)
    if include_android_quality:
        result["stop_source"] = android_stop_source(meta, end)
    return result


def compare(original, before, path, progress):
    require(path.is_file())
    with path.open("rb") as copy:
        other = snapshot(path, copy)
        filesystem = "same" if before.st_dev == other.st_dev else "different"
        if os.path.samestat(before, other):
            return {"status": "same_file", "filesystem": filesystem}
        equal = before.st_size == other.st_size
        original.seek(0)
        compared = 0
        while equal and compared < before.st_size:
            progress.check("Compared bytes", compared)
            chunk = original.read(min(BLOCK, before.st_size - compared))
            require(chunk)
            equal = chunk == copy.read(len(chunk))
            compared += len(chunk)
        require(identity(snapshot(path, copy)) == identity(other))
        return {"status": "identical" if equal else "different", "filesystem": filesystem}


def verify(path, copy=None, verbose=False, *, deadline=None):
    progress = Progress(verbose)
    if deadline is not None:
        progress.deadline = min(progress.deadline, deadline)
    report = {
        "archive": {"status": "unverified"},
        "recording": {"status": "unverified"},
        "copy": {"status": "not_requested" if copy is None else "unverified"},
    }
    try:
        require(path.is_file())
        with path.open("rb") as source:
            before = snapshot(path, source)
            limit(before.st_size <= MAX_BYTES)
            try:
                report["recording"] = recording(source, progress, report)
            except LimitError:
                raise
            except READ_ERRORS:
                if report["archive"]["status"] == "crc_checked":
                    report["recording"] = {"status": "invalid_or_unsupported"}
                else:
                    report["archive"] = {"status": "unreadable_or_unsupported"}
            if copy is not None:
                try:
                    report["copy"] = compare(source, before, copy, progress)
                except LimitError:
                    raise
                except READ_ERRORS:
                    report["copy"] = {"status": "unverified"}
            require(identity(snapshot(path, source)) == identity(before))
            progress.check("Finished", 1)
    except LimitError:
        return {"status": "limit_reached"}, 2
    except READ_ERRORS:
        return {"status": "unreadable_or_changed"}, 2
    stored = report["recording"]["status"]
    copied = report["copy"]["status"]
    if stored in ("unverified", "invalid_or_unsupported") or copied == "unverified":
        return report, 2
    if stored != "counts_match" or copied not in ("not_requested", "identical"):
        return report, 1
    return report, 0


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("recording", type=Path, help="private Android ZIP or iPhone share ZIP")
    parser.add_argument("--copy", type=Path, help="compare a separate copy byte for byte")
    parser.add_argument("--progress", action="store_true", help="report progress to stderr")
    args = parser.parse_args(argv)
    try:
        report, code = verify(args.recording, args.copy, args.progress)
    except KeyboardInterrupt:
        print("Verification cancelled. No result.", file=sys.stderr)
        return 130
    print(json.dumps(report, sort_keys=True, allow_nan=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
