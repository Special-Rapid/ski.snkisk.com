"""Plot selected Ski Motion streams locally, keeping gaps and within-column peaks."""
import argparse
import csv
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import struct
import sys
import time
from zipfile import BadZipFile, ZipFile
import zlib

import android_motion
from private_args import PrivateParser
from replay import ANDROID, IOS, UNCALIBRATED, TimelineError, replay, supported_streams
from session_quality import SECOND, checked_members, identity, number, read_json, require, snapshot, timeline
from waveform_svg import render


MAX_BYTES = 512 * 1024**2
MAX_EXPANDED = 1536 * 1024**2
LONG_ANDROID_BYTES = 2 * 1024**3
LONG_ANDROID_EXPANDED = 4 * 1024**3
MAX_FILES = 64
MAX_DIRECTORY = 64 * 1024
# PKWARE APPNOTE 4.3.16, fixed part of the end of central directory record.
FOOTER = struct.Struct("<4s4H2IH")
MAX_ROWS = 5_000_000
MAX_ANDROID_ROWS = 16_000_000
MAX_RUNTIME = 180
MAX_SPAN = 3 * 3600 * SECOND
MAX_BREAKS = 2048
DEFAULTS = ("gravity", "linear-acceleration", "gyroscope", "rotation-rate")


class LimitError(ValueError):
    """Never present a partial plot as a complete scan."""


def limit(ok):
    if not ok:
        raise LimitError


def seconds(value):
    """Convert decimal seconds to integer nanoseconds without rounding."""
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,9})?", value):
        raise argparse.ArgumentTypeError("Use seconds with up to nine decimal places.")
    whole, _, fraction = value.partition(".")
    return int(whole) * SECOND + int(fraction.ljust(9, "0"))


@dataclass
class Column:
    """Keep first, low, high and last in measurement order for a contiguous run."""
    index: int
    cut: bool
    first: tuple
    low: tuple
    high: tuple
    last: tuple
    warning: bool

    def add(self, point):
        self.last = point
        if point[1] < self.low[1]:
            self.low = point
        if point[1] > self.high[1]:
            self.high = point

    def points(self):
        return sorted({self.first, self.low, self.high, self.last})


class Trace:
    def __init__(self, bias=False):
        self.bias = bias
        self.unavailable = 0
        self.pending_break = False
        self.columns = []
        self.unit = None
        self.samples = self.in_view = self.gaps = self.missing = self.early = self.cuts = self.flagged = 0
        self.first = self.last = None
        self.segment = 0
        self.max_interval = self.min_delay = self.max_delay = None

    def add(self, sample, start, end, width):
        self.unit = sample.unit
        values = sample.bias if self.bias else sample.values
        if values is None:
            self.unavailable += 1
            self.pending_break = True
            return
        self.samples += 1
        self.gaps += int(sample.gap)
        self.flagged += int(sample.native_warning)
        self.missing += sample.missing
        self.early += int(sample.received_ns < sample.measured_ns)
        t = sample.measured_ns
        delay = sample.received_ns - t
        if sample.interval_ns is not None:
            self.max_interval = max(self.max_interval or 0, sample.interval_ns)
        resumed = sample.segment != self.segment
        self.segment = sample.segment
        self.min_delay = delay if self.min_delay is None else min(self.min_delay, delay)
        self.max_delay = delay if self.max_delay is None else max(self.max_delay, delay)
        # Consume the first available estimate even when recovery precedes the display.
        warning = sample.native_warning or sample.gap or sample.missing > 0 or self.pending_break
        self.pending_break = False
        if not start <= t <= end:
            return
        # Do not merge either side of a discontinuity, even within one display column.
        cut = self.in_view > 0 and (warning or resumed)
        if cut:
            self.cuts += 1
            limit(self.cuts <= MAX_BREAKS)
        if self.first is None:
            self.first = t
            self.columns = [[] for _ in values]
        self.last = t
        self.in_view += 1
        index = min(width - 1, (t - start) * width // (end - start))
        for axis, value in zip(self.columns, values):
            point = (t, value)
            if cut or not axis or axis[-1].index != index:
                axis.append(Column(index, cut, point, point, point, point, warning))
            else:
                axis[-1].add(point)

    def summary(self):
        labels = {"hPa": ("pressure",), "m": ("relative_altitude",)}.get(self.unit, "xyzw")
        extrema = {name: {"min": min(c.low[1] for c in axis),
                          "max": max(c.high[1] for c in axis)}
                   for name, axis in zip(labels, self.columns)}
        return {"unit": self.unit, "samples": self.samples, "gaps": self.gaps,
                "missing_sequences": self.missing, "early_receipts": self.early,
                "segment": self.segment,
                **({"native_warning_rows": self.flagged} if self.flagged else {}),
                "min_delay_ns": self.min_delay, "max_delay_ns": self.max_delay,
                "max_interval_ns": self.max_interval,
                "window": {"samples": self.in_view, "first_ns": self.first,
                           "last_ns": self.last, "breaks": self.cuts, "axes": extrema}}


def check_directory(source, deadline, *, max_bytes=None):
    """Read a bounded suffix before ZipFile allocates an entry for every member."""
    limit(time.monotonic() <= deadline)
    size = source.seek(0, os.SEEK_END)
    limit(size <= (MAX_BYTES if max_bytes is None else max_bytes))
    offset = max(0, size - (FOOTER.size + 65535 + 20))
    source.seek(offset)
    tail = source.read(size - offset)
    pos = tail.rfind(b"PK\x05\x06")
    require(pos >= 0 and pos + FOOTER.size <= len(tail))
    _, disk, first, local, total, length, start, comment = FOOTER.unpack_from(tail, pos)
    # Mobile exports are ordinary single-volume archives with no ZIP64 locator.
    require(disk == first == 0 and local == total)
    require(pos + FOOTER.size + comment == len(tail) and start + length == offset + pos)
    require(pos < 20 or tail[pos - 20:pos - 16] != b"PK\x06\x07")
    limit(total <= MAX_FILES and length <= MAX_DIRECTORY)
    limit(time.monotonic() <= deadline)


def select(source, requested, deadline):
    """Select an ordinary recording without opting into the larger file limits."""
    return select_with_counts(source, requested, deadline, long_android=False)[:4]


def android_recording_counts(archive, active, end):
    """Validate the declared total without reading sensor rows."""
    quality = read_json(archive, "recording-quality.json")
    require(set(quality) == active)
    counts = {name: quality[name]["count"] for name in active}
    require(all(type(n) is int and n >= 0 for n in counts.values()))
    require(type(end["samples"]) is int and sum(counts.values()) == end["samples"])
    return counts


def long_recording_counts(archive, active, end):
    require("events.csv" in archive.namelist())
    counts = android_recording_counts(archive, active, end)
    limit(end["samples"] <= MAX_ANDROID_ROWS)
    return counts


def selected_counts(counts, names):
    """Callers must verify the selected counts while reading."""
    limit(sum(counts[name] for name in names) <= MAX_ROWS)
    return {name: counts[name] for name in names}


def select_with_counts(source, requested, deadline, *, long_android, check_summary=False):
    check_directory(source, deadline, max_bytes=LONG_ANDROID_BYTES if long_android else None)
    with ZipFile(source) as archive:
        limit(len(checked_members(archive)) <= MAX_FILES)
        expanded = sum(i.file_size for i in archive.infolist())
        limit(expanded <= (LONG_ANDROID_EXPANDED if long_android else MAX_EXPANDED))
        metadata = read_json(archive, "metadata.json")
        platform = metadata["source"]
        require(platform in (ANDROID, IOS))
        states = read_json(archive, "sensor-capabilities.json")
        allowed = supported_streams(metadata)
        active = {name for name in allowed if states.get(name) == "active"}
        defaults = active if metadata["schema"] in (3, 5, 6) else DEFAULTS
        if metadata["schema"] == 4:
            defaults = android_motion.CHANNELS
        names = requested if requested is not None else [n for n in defaults if n in active]
        require(names and set(names) <= active and len(names) == len(set(names)))
        end = read_json(archive, "end.json")
        duration = number(end["elapsed_ns"]) if "elapsed_ns" in end else None
        counts = {}
        if long_android:
            require(platform == ANDROID and metadata["schema"] == 1)
            require(duration is not None and 0 < duration <= MAX_SPAN)
            counts = selected_counts(long_recording_counts(archive, active, end), names)
        elif (check_summary and platform == ANDROID and metadata["schema"] == 1
              and "recording-quality.json" in archive.namelist()):
            # Old Android recordings can lack the summary. Keep raw plots available for diagnosis.
            counts = selected_counts(android_recording_counts(archive, active, end), names)
        windows = []
        if platform == ANDROID:
            _, pauses = timeline(archive, end, set())
            windows = list(pauses.windows(duration))
        return platform, names, duration, windows, counts


def analyze(source, streams=None, start=0, span=None, width=1000, *, long_android=False):
    """Read through the end, including timing checks outside the requested view."""
    deadline = time.monotonic() + MAX_RUNTIME
    require(0 <= start < MAX_SPAN and 1 <= width <= 2048)
    require(span is None or 0 < span <= MAX_SPAN)
    platform, names, duration, windows, expected = select_with_counts(
        source, streams, deadline, long_android=long_android)
    if span is None and duration is None:
        raise TimelineError("The recording has no duration. Provide --seconds.")
    end = duration if span is None else start + span
    if duration is not None:
        end = min(end, duration)
    require(start < end <= MAX_SPAN)
    panels = ["relative-altitude", "pressure"] if "altimeter" in names else names
    traces = {}
    for name in panels:
        traces[name] = Trace()
        if name in UNCALIBRATED:
            traces[name + "-bias"] = Trace(bias=True)
    check_directory(source, deadline, max_bytes=LONG_ANDROID_BYTES if long_android else None)
    samples = replay(source, names, checkpoint=lambda: limit(time.monotonic() <= deadline))
    for row_number, sample in enumerate(samples, 1):
        limit(row_number <= MAX_ROWS)
        if row_number % 1024 == 0:
            limit(time.monotonic() <= deadline)
        if sample.stream == "altimeter":
            if row_number == 1:
                first_measured = sample.measured_ns
            for panel, value, unit in zip(panels, sample.values, sample.unit):
                traces[panel].add(replace(sample, values=(value,), unit=unit), start, end, width)
            continue
        traces[sample.stream].add(sample, start, end, width)
        if sample.stream in UNCALIBRATED:
            traces[sample.stream + "-bias"].add(sample, start, end, width)
    require(all(traces[name].samples == count for name, count in expected.items()))
    if not any(trace.in_view for trace in traces.values()):
        raise TimelineError("No measurements in this window.")
    report = {"format": 1, "platform": "Android" if platform == ANDROID else "iOS",
              "start_ns": start, "end_ns": end, "columns": width,
              "visible_pauses_ns": [[max(a, start), min(b, end)] for a, b in windows
                                    if max(a, start) < min(b, end)],
              "streams": {name: traces[name].summary() for name in panels},
              "review": any(t.flagged or t.gaps or t.early or t.missing or t.unavailable or not t.in_view
                            for t in traces.values())}
    if "altimeter" in names:
        report["reference_elapsed_ns"] = first_measured
    for name in names:
        if name in UNCALIBRATED:
            trace = traces[name + "-bias"]
            report["streams"][name]["bias"] = {
                "samples": trace.samples, "unavailable": trace.unavailable, "window": trace.summary()["window"]
            }
    svg = render(report, traces)
    limit(time.monotonic() <= deadline)
    return report, svg


def save(directory, report, svg):
    save_report(directory, report, (("waveform.svg", svg),))


def save_report(directory, report, files):
    """Use a fresh private directory. Publish the summary last."""
    directory.mkdir(mode=0o700)
    created = []
    try:
        for name, data in (*files, ("summary.json", report + "\n")):
            path = directory / name
            with path.open("x", encoding="utf-8") as target:
                created.append(path)
                target.write(data)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        directory.rmdir()
        raise


def main():
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New private directory for SVG and JSON")
    parser.add_argument("--start", type=seconds, default=0, help="First elapsed second to show")
    parser.add_argument("--seconds", type=seconds, help="Window length, through the last sample by default")
    parser.add_argument("--columns", type=int, default=1000, help="Display columns per axis, 1 to 2048")
    parser.add_argument("--stream", action="append", help="Repeat to select sensor channels")
    parser.add_argument("--long-android", action="store_true",
                        help="Allow a larger standard Android recording. Selected channels still share a 5M row cap.")
    args = parser.parse_args()
    try:
        if args.long_android:
            require(args.archive.is_file())
        with args.archive.open("rb") as source:
            if args.long_android:
                before = identity(snapshot(args.archive, source))
            report, svg = analyze(source, args.stream, args.start, args.seconds, args.columns,
                                  long_android=args.long_android)
            if args.long_android:
                require(identity(snapshot(args.archive, source)) == before)
        payload = json.dumps(report, allow_nan=False, sort_keys=True)
        save(args.output, payload, svg)
        print(payload)
        return int(report["review"])
    except TimelineError as error:
        print("No waveform.", error, file=sys.stderr)
    except LimitError:
        print("No waveform. Input or processing limit exceeded.", file=sys.stderr)
    except FileExistsError:
        print("No waveform. Choose a new output directory.", file=sys.stderr)
    except (BadZipFile, OSError, ValueError, TypeError, KeyError, csv.Error, RuntimeError,
            EOFError, OverflowError, zlib.error):
        print("No waveform. Check the archive, selection and output location.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
