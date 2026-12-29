"""Build independent evaluation inputs from elapsed seconds and reviewed marks."""
import argparse
from bisect import bisect_left
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from zipfile import BadZipFile, ZipFile
import zlib

from private_args import PrivateParser
from activity_hints import current_intervals, hints, iphone_intervals, seconds_text
from evaluate_turns import DIRECTIONS, Event, MAX_NS, MAX_ROWS, NEGATIVES, rows, Window
from replay import ANDROID, checked_session
from session_quality import identity, require, snapshot, timeline
from turn_candidates import table
from waveform import (LONG_ANDROID_BYTES, LONG_ANDROID_EXPANDED, MAX_BYTES, MAX_EXPANDED, MAX_FILES,
                      MAX_RUNTIME, LimitError, check_directory, limit, long_recording_counts, save_report, seconds)


INTERVALS = ("start_s", "end_s", "kind", "turn_count")
MARKS = ("time_s", "direction")
HINTS = ("start_s", "end_s", "reported", "confidence", "edited", "overlap", "intersects_pause")
REVIEWABLE = ("turns", "safety") + NEGATIVES


class ReviewError(ValueError):
    """Only report fixed instructions and row numbers."""


def recording(source, deadline, *, long_android=False):
    check_directory(source, deadline, max_bytes=LONG_ANDROID_BYTES if long_android else None)
    with ZipFile(source) as archive:
        limit(len(archive.infolist()) <= MAX_FILES)
        expanded = sum(member.file_size for member in archive.infolist())
        limit(expanded <= (LONG_ANDROID_EXPANDED if long_android else MAX_EXPANDED))
        metadata, end, duration, active, _ = checked_session(archive)
        require(active and duration and duration <= MAX_NS)
        require(all(name + ".csv" in archive.namelist() for name in active))
        if long_android:
            require(metadata["source"] == ANDROID and metadata["schema"] == 1)
            # Worksheets use the timeline and hints only. The detector reads the selected channels.
            long_recording_counts(archive, active, end)
        if metadata["schema"] == 8:
            entries = iphone_intervals(archive, metadata, duration)
            return duration, [], list(hints(entries, []))
        if metadata["source"] != ANDROID:
            require(metadata["schema"] == 2)
            return duration, [], []
        issues = set()
        _, pauses = timeline(archive, end, issues)
        require(not issues.intersection({"invalid_pause_transitions", "pause_summary_mismatch", "invalid_event_order"}))
        spans = [Window(a, b, "pause") for a, b in pauses.windows(duration) if a < b]
        entries = current_intervals(archive, metadata["session_id"], duration)
        return duration, spans, list(hints(entries, spans))


def binding(source, deadline, review, *, long_android=False):
    """Catch accidental mixing of sessions, including different ZIPs of equal duration."""
    if review is None:
        salt = os.urandom(16)
    else:
        with (review / "source.txt").open("rb") as saved:
            original = saved.read(100).replace(b"\r\n", b"\n")
        if not re.fullmatch(rb"[a-f0-9]{32} [a-f0-9]{64}\n", original):
            raise ReviewError("Check source.txt in the original review directory.")
        salt = bytes.fromhex(original[:32].decode("ascii"))
    source.seek(0)
    digest = hashlib.sha256(salt)
    total = 0
    while True:
        block = source.read(1024 * 1024)
        if not block:
            break
        total += len(block)
        limit(total <= (LONG_ANDROID_BYTES if long_android else MAX_BYTES) and time.monotonic() <= deadline)
        digest.update(block)
    result = f"{salt.hex()} {digest.hexdigest()}\n"
    if review is not None and original != result.encode("ascii"):
        raise ReviewError("This review belongs to a different ZIP. Use the original, unchanged export.")
    return result


def cover(duration, pauses, intervals):
    """Keep adjacent reviewed windows distinct. No match may span their boundary."""
    periods = []
    previous = 0
    for span in sorted(pauses + intervals, key=lambda w: w.start):
        if span.start < previous:
            raise ReviewError("Check for overlapping intervals or an interval crossing a recording pause.")
        if span.start > previous:
            periods.append(Window(previous, span.start, "unknown"))
        periods.append(span)
        previous = span.end
    if previous < duration:
        periods.append(Window(previous, duration, "unknown"))
    limit(len(periods) <= MAX_ROWS)
    return periods


def entries(path, columns):
    line = 1
    try:
        for data in rows(path, columns):
            line += 1
            yield line, data
    except (ValueError, csv.Error) as error:
        raise ReviewError(f"Check the header, CSV format and limits in {path.name} near line {line}.") from error


def read_review(directory, duration):
    marks = []
    for line, (stamp, side) in entries(directory / "marks.csv", MARKS):
        try:
            t = seconds(stamp)
            require(t < duration and side in DIRECTIONS and (not marks or t > marks[-1].time))
        except (ValueError, argparse.ArgumentTypeError) as error:
            raise ReviewError(f"Check time, order and direction in marks.csv at line {line}.") from error
        marks.append(Event(t, side))
    times = [e.time for e in marks]
    intervals = []
    used = 0
    for line, (a, b, kind, count) in entries(directory / "intervals.csv", INTERVALS):
        try:
            start, end = seconds(a), seconds(b)
            require(start < end <= duration and kind in REVIEWABLE)
            require(not intervals or start >= intervals[-1].end)
        except (ValueError, argparse.ArgumentTypeError) as error:
            raise ReviewError(f"Check time, order and kind in intervals.csv at line {line}.") from error
        if kind == "turns":
            first, last = bisect_left(times, start), bisect_left(times, end)
            if str(last - first) != count:
                raise ReviewError(f"Enter the exact reviewed turn count in intervals.csv at line {line}, even if zero.")
            used += last - first
        elif count:
            raise ReviewError(f"Leave turn_count blank for non-turn intervals in intervals.csv at line {line}.")
        intervals.append(Window(start, end, kind))
    if used != len(marks):
        raise ReviewError("Every mark must belong to a reviewed turns interval. Its end is excluded.")
    return intervals, marks


def prepare(source, output, review=None, *, long_android=False, archive_path=None, deadline=float("inf")):
    deadline = min(deadline, time.monotonic() + MAX_RUNTIME)
    if long_android and archive_path is not None:
        before = identity(snapshot(archive_path, source))
    duration, pauses, context = recording(source, deadline, long_android=long_android)
    source_check = binding(source, deadline, review, long_android=long_android)
    report = {"format": 1, "duration_ns": duration, "pause_ns": sum(w.end - w.start for w in pauses)}
    if review is None:
        periods = cover(duration, pauses, [])
        report.update(status="awaiting_review", hints=len(context))
        times = ((seconds_text(w.start), seconds_text(w.end), w.kind) for w in periods)
        files = [("source.txt", source_check), ("timeline.csv", table(("start_s", "end_s", "kind"), times)),
                 ("hints.csv", table(HINTS, context)), ("intervals.csv", table(INTERVALS, ())),
                 ("marks.csv", table(MARKS, ()))]
    else:
        intervals, marks = read_review(review, duration)
        periods = cover(duration, pauses, intervals)
        reviewed = sum(w.end - w.start for w in intervals if w.kind != "safety")
        if not reviewed:
            raise ReviewError("No reviewed time to score. Fill intervals.csv from independent observations.")
        report.update(status="reviewed", reviewed_ns=reviewed, reference_events=len(marks),
                      unknown_ns=sum(w.end - w.start for w in periods if w.kind == "unknown"),
                      safety_ns=sum(w.end - w.start for w in intervals if w.kind == "safety"))
        windows = ((w.start, w.end, w.kind) for w in periods)
        events = ((e.time, e.direction) for e in marks)
        files = [("windows.csv", table(("start_ns", "end_ns", "kind"), windows)),
                 ("reference.csv", table(("time_ns", "direction"), events))]
    limit(time.monotonic() <= deadline)
    if long_android and archive_path is not None:
        require(identity(snapshot(archive_path, source)) == before)
    save_report(output, json.dumps(report, sort_keys=True), files)
    return report


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New private directory")
    parser.add_argument("--review", type=Path, help="Compile an existing review with the same ZIP")
    parser.add_argument("--long-android", action="store_true", help="Allow a larger standard Android ZIP")
    args = parser.parse_args(argv)
    try:
        if args.long_android:
            require(args.archive.is_file())
        with args.archive.open("rb") as source:
            report = prepare(source, args.output, args.review, long_android=args.long_android,
                             archive_path=args.archive)
        print(json.dumps(report, sort_keys=True))
        return 0
    except ReviewError as error:
        print(error, file=sys.stderr)
        return 1
    except LimitError:
        print("The input exceeds a processing limit.", file=sys.stderr)
    except FileExistsError:
        print("Choose a new output directory.", file=sys.stderr)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, RuntimeError,
            EOFError, OverflowError, zlib.error, csv.Error):
        print("Check the recording, annotations, review files and directory permissions.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
