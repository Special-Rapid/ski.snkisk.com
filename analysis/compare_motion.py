"""Compare a short motion window from an aligned Android phone and iPhone offline."""
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
from statistics import median
import sys
import time
from zipfile import BadZipFile, ZipFile
import zlib

from evaluate_turns import MS, fraction, match
from iphone_channel import UNITS
from private_args import PrivateParser
from replay import ANDROID, IOS, checked_session, decode_stream
from session_quality import GAP, SECOND, DelayDistribution, Pauses, require, timeline
from verify_backup import identity, snapshot
from waveform import MAX_FILES, MAX_SPAN, check_directory, limit, seconds


CHANNELS = {"gyroscope": "rotation-rate", "gravity": "gravity",
            "linear-acceleration": "linear-acceleration", "accelerometer": "accelerometer",
            "magnetometer": "magnetometer"}
MAX_SAMPLES = 20_000
MAX_ROWS = 2_000_000
MAX_CHANNEL_BYTES = 512 * 1024**2


@dataclass(frozen=True)
class Window:
    android_at: int
    iphone_at: int
    before: int
    after: int
    tolerance: int

    def __post_init__(self):
        require(0 <= self.before and 0 <= self.after and 0 < self.before + self.after <= 60 * SECOND)
        require(0 <= self.tolerance <= 20 * MS)
        for anchor in (self.android_at, self.iphone_at):
            require(self.before <= anchor <= MAX_SPAN - self.after)


class EventSpan:
    """Observe the selected channel between two user-confirmed events in constant space."""

    def __init__(self, first, second, duration, pauses, *, delay_distribution=False):
        require(type(second) is int and first < second <= duration)
        segment = pauses.segment(first, first)
        require(segment is not None and segment == pauses.segment(second, second))
        self.first, self.second = first, second
        self.segment = segment
        self.previous = None
        self.started = self.finished = False
        self.count = self.longest = self.missing = self.early = self.flagged = 0
        self.delays = DelayDistribution() if delay_distribution else None

    def observe(self, sample):
        if self.finished or sample.segment != self.segment:
            return
        stamp, previous = sample.measured_ns, self.previous
        self.previous = stamp
        if stamp < self.first:
            return
        contiguous = (previous is not None and stamp - previous <= GAP and not sample.missing)
        if not self.started:
            require(stamp == self.first or (contiguous and previous < self.first))
            self.started = True
        if stamp > self.second:
            require(contiguous and previous < self.second)
        self.finished = stamp >= self.second
        if previous is not None and stamp > self.first:
            self.longest = max(self.longest, stamp - previous)
            self.missing += sample.missing
        if stamp <= self.second:
            self.count += 1
            self.early += int(sample.received_ns < stamp)
            self.flagged += int(sample.native_warning)
            if self.delays is not None:
                self.delays.observe(sample.received_ns - stamp)

    def summary(self):
        require(self.finished and self.count >= 2)
        return {"duration_ns": self.second - self.first, "measurements": self.count,
                "longest_interval_ns": self.longest, "missing_sequences": self.missing,
                **delivery_fields(self.delays),
                "early_receipts": self.early, "native_warning_rows": self.flagged}


def delivery_fields(delays):
    return {"delay_distribution": delays.report(include_extremes=True)} if delays is not None else {}


def collect(source, platform, name, window, deadline, second=None, *, delay_distribution=False):
    """Read the entire chosen channel. Keep only measurements inside the closed window."""
    at = window.android_at if platform == ANDROID else window.iphone_at
    start, stop = at - window.before, at + window.after
    check_directory(source, deadline, max_bytes=2 * 1024**3)
    with ZipFile(source) as archive:
        limit(len(archive.infolist()) <= MAX_FILES)
        meta, end, duration, active, frames = checked_session(archive)
        require(meta["source"] == platform and name in active)
        iphone_schema = 5 if name in UNITS else (3 if name == "accelerometer" else 2)
        iphone_schemas = (2, 8) if iphone_schema == 2 else (iphone_schema,)
        require(meta["schema"] in ((1, 4) if platform == ANDROID else iphone_schemas))
        require(duration is not None and stop <= duration <= MAX_SPAN)
        limit(archive.getinfo(name + ".csv").file_size <= MAX_CHANNEL_BYTES)
        if frames is not None:
            limit(frames <= MAX_ROWS)
        pauses = Pauses()
        if platform == ANDROID:
            issues = set()
            _, pauses = timeline(archive, end, issues)
            require(not issues & {"invalid_pause_transitions", "pause_summary_mismatch", "invalid_event_order"})
            require(pauses.segment(start, start) is not None and
                    pauses.segment(start, start) == pauses.segment(stop, stop))
        span = (EventSpan(at, second, duration, pauses, delay_distribution=delay_distribution)
                if second is not None else None)
        delays = DelayDistribution() if delay_distribution else None
        stamps, vectors = [], []
        missing = early = flagged = 0
        previous, longest = start, 0
        samples = decode_stream(archive, meta, name, duration, frames, pauses,
                                checkpoint=lambda: limit(time.monotonic() <= deadline))
        for row, sample in enumerate(samples, 1):
            limit(row <= MAX_ROWS and time.monotonic() <= deadline)
            if span:
                span.observe(sample)
            stamp = sample.measured_ns
            if start <= stamp <= stop:
                limit(len(stamps) < MAX_SAMPLES)
                if delays is not None:
                    delays.observe(sample.received_ns - stamp)
                early += int(sample.received_ns < stamp)
                missing += sample.missing
                flagged += int(sample.native_warning)
                longest = max(longest, stamp - previous)
                previous = stamp
                stamps.append(stamp - at)
                vectors.append(sample.values)
        longest = max(longest, stop - previous)
        return stamps, vectors, {
            **({"event_span": span.summary()} if span else {}),
            **delivery_fields(delays),
            "stream": name, "measurements": len(stamps), "longest_interval_ns": longest,
            **({"native_warning_rows": flagged} if flagged else {}),
            "early_receipts": early, "missing_sequences_before_samples": missing,
        }


def differences(pairs, left, right):
    if len(pairs) < 2:
        return None
    result = {}
    for k, axis in enumerate("xyz"):
        errors = [left[i][k] - right[j][k] for i, j in pairs]
        result[axis] = {
            "mean": math.fsum(errors) / len(errors),
            "rmse": math.sqrt(math.fsum(value * value for value in errors) / len(errors)),
        }
    return result


def compare(android, iphone, name, window, *, iphone_stream=None, check_at=None, delay_distribution=False):
    require(name in CHANNELS)
    if iphone_stream is None:
        iphone_stream = CHANNELS[name]
    require(iphone_stream == CHANNELS[name] or name == iphone_stream == "gyroscope")
    deadline = time.monotonic() + 120
    second = (None, None)
    if check_at is not None:
        require(len(check_at) == 2 and all(type(n) is int for n in check_at))
        second = check_at
    left, av, a = collect(android, ANDROID, name, window, deadline, second[0],
                          delay_distribution=delay_distribution)
    right, iv, b = collect(iphone, IOS, iphone_stream, window, deadline, second[1],
                          delay_distribution=delay_distribution)
    pairs, _ = match(left, right, window.tolerance)
    offsets = sorted(abs(left[i] - right[j]) for i, j in pairs)
    issues = []
    if not pairs:
        issues.append("no_matches")
    elif len(pairs) == 1:
        issues.append("single_match")
    for key, side in (("android", a), ("iphone", b)):
        count = side["measurements"]
        side["unmatched"] = count - len(pairs)
        side["unmatched_fraction"] = fraction(side["unmatched"], count)
        if side["unmatched"]:
            issues.append(key + "_unmatched")
        if (side["longest_interval_ns"] > GAP or side["missing_sequences_before_samples"]
                or side["early_receipts"] or side.get("native_warning_rows")):
            issues.append(key + "_timing")
    report = {
        "format": 1, "android": a, "iphone": b, "matched": len(pairs), "issues": issues,
        "unit": UNITS.get(name, "m/s^2"),
        "tolerance_ns": window.tolerance, "before_ns": window.before, "after_ns": window.after,
        "median_absolute_offset_ns": median(offsets) if pairs else None,
        "p95_absolute_offset_ns": offsets[(95 * len(pairs) + 99) // 100 - 1] if pairs else None,
        "max_absolute_offset_ns": max(offsets, default=None),
        "android_minus_iphone": differences(pairs, av, iv),
    }
    if check_at is not None:
        for key, side in (("android", a), ("iphone", b)):
            span = side["event_span"]
            if (span["longest_interval_ns"] > GAP or span["missing_sequences"] or
                    span["early_receipts"] or span["native_warning_rows"]):
                issues.append(key + "_event_span_timing")
        report["iphone_minus_android_elapsed_ns"] = b["event_span"]["duration_ns"] - a["event_span"]["duration_ns"]
    limit(time.monotonic() <= deadline)
    return report


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("android", type=Path, help="Android session ZIP")
    parser.add_argument("iphone", type=Path, help="iPhone session ZIP")
    parser.add_argument("--stream", required=True, choices=tuple(CHANNELS))
    parser.add_argument("--iphone-stream", choices=("gyroscope", "rotation-rate"),
                        help="For --stream gyroscope only. Defaults to the processed rotation-rate.")
    parser.add_argument("--aligned-axes", required=True, action="store_true",
                        help="Confirm both phones were fixed with the same physical orientation")
    parser.add_argument("--android-at", type=seconds, required=True, help="Android anchor in elapsed seconds")
    parser.add_argument("--iphone-at", type=seconds, required=True, help="iPhone anchor in elapsed seconds")
    parser.add_argument("--check-at", nargs=2, type=seconds, metavar=("ANDROID_S", "IPHONE_S"),
                        help="Elapsed seconds of the same later action on each phone. No time correction.")
    parser.add_argument("--delay-distribution", action="store_true",
                        help="Summarize each phone's delivery delays separately for the comparison window "
                             "and the optional span between events")
    parser.add_argument("--before", type=seconds, required=True, help="Seconds before the anchor")
    parser.add_argument("--after", type=seconds, required=True, help="Seconds after the anchor")
    parser.add_argument("--tolerance-ms", type=int, required=True, help="0 to 20 milliseconds, inclusive")
    args = parser.parse_args(argv)
    try:
        window = Window(args.android_at, args.iphone_at, args.before, args.after, args.tolerance_ms * MS)
        require(args.android.is_file() and args.iphone.is_file())
        with args.android.open("rb") as android, args.iphone.open("rb") as iphone:
            def inputs():
                return identity(snapshot(args.android, android)), identity(snapshot(args.iphone, iphone))

            saved = inputs()
            report = compare(android, iphone, args.stream, window, iphone_stream=args.iphone_stream,
                             check_at=args.check_at, delay_distribution=args.delay_distribution)
            require(inputs() == saved)
    except (ValueError, OSError, BadZipFile, RuntimeError, TypeError, KeyError, csv.Error,
            EOFError, OverflowError, zlib.error):
        print("Cannot compare. Check the ZIPs, selected streams, anchors and uninterrupted window.", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
