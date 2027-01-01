"""Stream Ski Motion schema-1 ZIPs locally. Do not copy raw rows into reports."""
import csv
import json
import math
import os
import stat
import sys
import zlib
from datetime import datetime
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import cached_property
from typing import Optional
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

if __package__:
    from . import android_rotation
    from .private_args import PrivateParser
else:
    import android_rotation
    from private_args import PrivateParser


SECOND = 1_000_000_000
MILLISECOND = 1_000_000
GAP = SECOND // 4
RECEIPT_REFERENCE_NS = 250_000_000
DELAY_LIMIT_MS = RECEIPT_REFERENCE_NS // MILLISECOND
EARLY_STEP_US = 100
EARLY_LIMIT_US = RECEIPT_REFERENCE_NS // 1000
MAX_ROW_BYTES = 8192
MAX_COLUMNS = 32
PRIMARY = ("accelerometer", "gyroscope")
SENSORS = PRIMARY + (
    "rotation-vector", "game-rotation-vector",
    "gravity", "linear-acceleration", "magnetometer", "pressure",
    "accelerometer-uncalibrated", "gyroscope-uncalibrated",
    "magnetometer-uncalibrated", "geomagnetic-rotation-vector",
)
CLEAN_ENDS = {"stopped", "time_limit"}
END_REASONS = CLEAN_ENDS | {"interrupted", "unclean", "error", "overloaded", "notifications_disabled"}
COLUMNS = {"session_id", "stream_id", "sequence", "native_timestamp_ns",
           "session_elapsed_ns", "received_elapsed_ns", "received_utc", "values_native"}
ACCURACY = {"-1": "no_contact", "0": "unreliable", "1": "low", "2": "medium", "3": "high", "": "blank"}


def count_accuracy(counts, level):
    # These are per-event labels. A missing column in an older archive supplies no evidence.
    if level is not None:
        counts[level] = counts.get(level, 0) + 1


def accuracy_fields(counts):
    return {"accuracy_counts": counts} if counts else {}


def require(condition):
    if not condition:
        raise ValueError("Invalid session")


def number(value):
    require(isinstance(value, str) and len(value) <= 20 and value.lstrip("-").isdigit())
    n = int(value)
    require(-(2**63) <= n < 2**63)
    return n


def instant(text):
    require(isinstance(text, str) and text.endswith("Z") and "T" in text)
    # ISO instants may use milliseconds, microseconds or nanoseconds.
    whole, point, fraction = text[:-1].partition(".")
    if point:
        require(fraction.isdigit() and len(fraction) <= 9)
        whole += "." + fraction[:6].ljust(6, "0")
    return datetime.fromisoformat(whole)


def unique_fields(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result))
    return result


def read_json(archive, name):
    require(archive.getinfo(name).file_size <= 1024 * 1024)
    data = json.loads(archive.read(name), object_pairs_hook=unique_fields)
    require(isinstance(data, dict))
    return data


def read_csv(archive, name, required, *, exact=False, layouts=None):
    # The logger always writes one physical line per sample. Bound the byte
    # count and field count before decoding or asking csv to allocate a row.
    with archive.open(name) as source:
        header = None
        while True:
            line = source.readline(MAX_ROW_BYTES + 1)
            if not line:
                require(header is not None)
                return
            require(len(line) <= MAX_ROW_BYTES and line.count(b",") < MAX_COLUMNS)
            text = line.decode("utf-8-sig" if header is None else "utf-8")
            fields = next(csv.reader([text], strict=True))
            if header is None:
                if exact:
                    require(tuple(fields) == tuple(required))
                else:
                    require(required.issubset(fields) and len(set(fields)) == len(fields))
                if layouts is not None:
                    require(set(fields) in layouts)
                header = fields
            else:
                require(len(fields) == len(header))
                yield dict(zip(header, fields))


@dataclass(frozen=True)
class Pauses:
    """A pause includes its start. Only an explicit resume permits new rows."""
    starts: tuple = ()
    resumes: tuple = ()
    settings: tuple = ()

    def segment(self, measured, received):
        if not self.starts:
            return 0
        index = bisect_right(self.resumes, measured)
        if ((index and received < self.resumes[index - 1]) or
                (index < len(self.starts) and max(measured, received) >= self.starts[index])):
            return None
        return index

    @cached_property
    def _maxima(self):
        # Each level holds maxima over 1, 2, 4, ... complete active periods.
        # Build once per timeline, only if a pair spans multiple pauses.
        levels = [tuple(end - start for start, end in zip(self.resumes, self.starts[1:]))]
        width = 1
        while 2 * width <= len(levels[0]):
            row = levels[-1]
            levels.append(tuple(max(a, b) for a, b in zip(row, row[width:])))
            width *= 2
        return levels

    def span(self, before, left, now, right):
        """Longest active part of the interval between two measurements."""
        if before is None:
            return now - self.resumes[right - 1] if right else None
        if left == right:
            return now - before
        longest = max(self.starts[left] - before, now - self.resumes[right - 1])
        interior = right - left - 1
        if interior > 0:
            # Two overlapping blocks cover the interior without walking across it.
            level = interior.bit_length() - 1
            row = self._maxima[level]
            longest = max(longest, row[left], row[right - 1 - (1 << level)])
        return longest

    def active_gap(self, before, now):
        """Clip an invalid pair to the active timeline for gap diagnostics only."""
        left, right = bisect_right(self.resumes, before), bisect_right(self.resumes, now)
        if left < len(self.starts):
            before = min(before, self.starts[left])
        if right < len(self.starts):
            now = min(now, self.starts[right])
        return self.span(before, left, now, right)

    def windows(self, end):
        for i, t in enumerate(self.starts):
            yield t, self.resumes[i] if i < len(self.resumes) else end

    def duration(self, end):
        return sum(b - a for a, b in self.windows(end))


def timeline(archive, end, issues):
    """Intersect observed screen-off intervals with actual recording intervals."""
    empty = ([], Pauses())
    if end["reason"] not in CLEAN_ENDS:
        return empty
    present = "events.csv" in archive.namelist()
    if present:
        require(archive.getinfo("events.csv").file_size <= 1024 * 1024)
    if not present or "elapsed_ns" not in end:
        if present:
            issues.add("missing_end_time")
            if any(row["event"] in ("pause", "resume") for row in read_csv(archive, "events.csv", {"event"})):
                issues.add("invalid_pause_transitions")
        count = end.get("pause_count", 0)
        if type(count) is not int or count != 0 or end.get("paused_ns", "0") != "0":
            issues.add("pause_summary_mismatch")
        return empty
    duration = number(end["elapsed_ns"])
    require(duration >= 0)
    previous, off, windows = 0, None, []
    starts, resumes, settings = [], [], []
    last_screen = last_transition = None
    paused = False
    for row in read_csv(archive, "events.csv", {"session_elapsed_ns", "event"}):
        t = number(row["session_elapsed_ns"])
        if not previous <= t <= duration:
            issues.add("invalid_event_order")
            return empty
        previous = t
        event = row["event"]
        if event in ("pause", "resume"):
            if (event == "pause") == paused or (last_transition is not None and t <= last_transition):
                issues.add("invalid_pause_transitions")
                return empty
            paused = not paused
            last_transition = t
            (starts if paused else resumes).append(t)
            require(len(starts) <= 2048)
        elif event.startswith(("rate_", "resume_failed_")):
            settings.append((len(resumes), t, event))
            continue
        elif event in ("screen_off", "screen_on", "screen_unknown"):
            if last_screen == event or (off is not None and t <= off):
                issues.add("invalid_screen_transitions")
            last_screen = event
            if event == "screen_unknown":
                issues.add("unknown_screen_state")
        else:
            continue
        if last_screen == "screen_off" and not paused:
            if off is None:
                off = t
        elif off is not None:
            if t > off:
                windows.append((off, t))
            off = None
    if off is not None and duration > off:
        windows.append((off, duration))
    pauses = Pauses(tuple(starts), tuple(resumes), tuple(settings))
    count = end.get("pause_count", len(starts))
    if (type(count) is not int or count != len(starts) or
            ("paused_ns" in end and number(end["paused_ns"]) != pauses.duration(duration))):
        issues.add("pause_summary_mismatch")
        return empty
    return ([] if "invalid_screen_transitions" in issues else windows), pauses


@dataclass
class Interval:
    start: int
    end: int
    count: int = 0
    first: int = 0
    last: int = 0
    longest: int = 0
    ordered: bool = True
    maximum_delay: Optional[int] = None
    late: int = 0
    early: int = 0
    accuracy_counts: dict = field(default_factory=dict)

    def sample(self, t, accuracy=None):
        count_accuracy(self.accuracy_counts, accuracy)
        if self.count and t <= self.last:
            self.ordered = False
        self.longest = max(self.longest, t - (self.last if self.count else self.start))
        if self.count == 0:
            self.first = t
        self.last = t
        self.count += 1

    def record_delay(self, delay):
        if delay < 0:
            self.early += 1
        else:
            self.late += delay > RECEIPT_REFERENCE_NS
            if self.maximum_delay is None or delay > self.maximum_delay:
                self.maximum_delay = delay

    def receipt_delay(self):
        return {"maximum_ns": self.maximum_delay, "reference_ns": RECEIPT_REFERENCE_NS,
                "above_reference": self.late, "early": self.early}

    def report(self, *, include_span=False, include_delay=False):
        longest = max(self.longest, self.end - (self.last if self.count else self.start))
        return {
            "duration_ns": self.end - self.start,
            "count": self.count,
            **accuracy_fields(self.accuracy_counts),
            **({"sample_span_ns": self.last - self.first if self.ordered and self.count > 1 else None}
               if include_span else {}),
            **({"receipt_delay": self.receipt_delay()} if include_delay else {}),
            "max_gap_including_edges_ns": longest if self.ordered else None,
            "measured_hz": rate(self.count, self.first, self.last) if self.ordered else None,
            "within_gap_limit": (self.count > 0 and longest <= GAP) if self.ordered else None,
        }


def rate(count, first, last):
    return round((count - 1) * SECOND / (last - first), 3) if count > 1 and last > first else None


@dataclass(frozen=True)
class Plan:
    start: int
    end: int
    requested: int
    failed: frozenset


def recording_plan(pauses, duration, requested, active, end, issues, *, projected=False):
    """Bind changes only to their resume instant. Never guess settings after a broken event."""
    if (not duration or end["reason"] not in CLEAN_ENDS or
            issues & {"invalid_pause_transitions", "invalid_event_order", "pause_summary_mismatch"}):
        return []
    changes = {}
    failed = {}
    targets = {"rate_25hz": 25, "rate_50hz": 50, "rate_100hz": 100}
    for index, t, event in pauses.settings:
        valid = 0 < index <= len(pauses.resumes) and t == pauses.resumes[index - 1]
        if event.startswith("rate_"):
            valid = valid and event in targets and index not in changes
            if valid:
                changes[index] = targets[event]
        else:
            name = event[len("resume_failed_"):]
            group = failed.setdefault(index, set())
            valid = valid and name in active and name not in group
            if valid:
                group.add(name)
        if not valid:
            issues.add("invalid_segment_settings")
            return []
    result = []
    for index, start in enumerate((0,) + pauses.resumes):
        stop = pauses.starts[index] if index < len(pauses.starts) else duration
        missing = frozenset(failed.get(index, ()))
        # A subset may lose every included channel while an omitted sensor keeps recording.
        if (not projected and missing and missing == active) or (index in changes and
                (requested not in targets.values() or requested == changes[index])):
            issues.add("invalid_segment_settings")
            return []
        requested = changes.get(index, requested)
        result.append(Plan(start, stop, requested, missing))
    declared = end.get("rate_changes", len(changes))
    final = end.get("final_requested_hz", requested)
    if (type(declared) is not int or declared != len(changes) or
            ("final_requested_hz" in end and (type(final) is not int or final != requested))):
        issues.add("rate_summary_mismatch")
        return []
    return result


class RecordingInterval:
    def __init__(self, plan, name):
        self.plan = plan
        self.failed = name in plan.failed
        self.window = Interval(plan.start, plan.end)
        self.first_receipt = self.last_receipt = None
        self.invalid = False

    def sample(self, t, received, accuracy):
        self.window.sample(t, accuracy)
        if self.first_receipt is None:
            self.first_receipt = received
        if (not self.plan.start <= t <= self.plan.end or not self.plan.start <= received <= self.plan.end
                or (self.last_receipt is not None and received < self.last_receipt) or self.failed):
            self.invalid = True
        self.last_receipt = received

    def report(self, index):
        window = self.window
        invalid = self.invalid or not window.ordered
        if invalid:
            state = "inconsistent"
        elif self.failed:
            state = "registration_failed"
        else:
            state = "observed" if window.count else "empty"
        delay = None if self.first_receipt is None or invalid else self.first_receipt - window.start
        metrics = window.report()
        return {"segment": index, "start_ns": window.start, "end_ns": window.end,
                "requested_hz": self.plan.requested, "state": state, "count": window.count,
                **accuracy_fields(window.accuracy_counts),
                "first_receipt_after_start_ns": delay,
                "measured_hz": None if invalid else metrics["measured_hz"],
                "max_gap_including_edges_ns": None if invalid else metrics["max_gap_including_edges_ns"]}


def boundary_counts():
    return {kind: {"count": 0, "max_ns": None} for kind in ("measurement", "receipt")}


def count_excess(boundary, measured, received):
    for kind, excess in (("measurement", measured), ("receipt", received)):
        if excess > 0:
            item = boundary[kind]
            item["count"] += 1
            item["max_ns"] = max(item["max_ns"] or 0, excess)


class DelayDistribution:
    """Fixed-size receipt delay counts for one window of one sensor."""

    def __init__(self):
        self.counts = [0] * (DELAY_LIMIT_MS + 2)
        self.maximum = None
        self.early = 0

    def observe(self, delay):
        if delay < 0:
            self.early += 1
            return
        ceiling = (delay + MILLISECOND - 1) // MILLISECOND
        self.counts[min(ceiling, DELAY_LIMIT_MS + 1)] += 1
        if self.maximum is None or delay > self.maximum:
            self.maximum = delay

    def report(self, *, include_extremes=False):
        result = delay_bounds(self.counts, self.early)
        if include_extremes:
            result.update(maximum_ns=self.maximum, above_reference=self.counts[-1])
        return result


class EarlyReceipts:
    """Positive magnitudes of negative delays in a single screen-off interval."""

    def __init__(self):
        self.counts = [0] * (EARLY_LIMIT_US // EARLY_STEP_US + 2)
        self.maximum = None

    def observe(self, delay):
        if delay >= 0:
            return
        lead = -delay
        step = EARLY_STEP_US * 1000
        index = (lead + step - 1) // step
        self.counts[min(index, len(self.counts) - 1)] += 1
        if self.maximum is None or lead > self.maximum:
            self.maximum = lead

    def report(self):
        total, upper = percentile_bounds(self.counts, EARLY_STEP_US)
        return {"samples": total, "step_us": EARLY_STEP_US, "limit_us": EARLY_LIMIT_US,
                "above_limit": self.counts[-1], "maximum_ns": self.maximum, "upper_us": upper}


def percentile_bounds(counts, step):
    """Nearest ranks for equal increments starting at zero, with a final overflow bin."""
    total = sum(counts)
    upper = {}
    if total:
        cumulative = 0
        for index, count in enumerate(counts):
            cumulative += count
            for percent in (50, 95, 99):
                if 100 * cumulative >= percent * total:
                    upper.setdefault(f"p{percent}", index * step if index < len(counts) - 1 else None)
            if len(upper) == 3:
                break
    return total, upper


def delay_bounds(counts, early):
    total, upper = percentile_bounds(counts, 1)
    return {"samples": total, "excluded_early": early, "limit_ms": DELAY_LIMIT_MS, "upper_ms": upper}


class AxisRange:
    """Compare calibrated axes with their initial declaration only until the first pause."""

    def __init__(self, maximum):
        self.maximum = maximum
        self.peaks = [0.0, 0.0, 0.0]
        self.hits = 0
        self.count = 0

    def observe(self, values):
        if len(values) != 3:
            return
        reached = False
        for i, value in enumerate(values):
            magnitude = abs(float(value))
            self.peaks[i] = max(self.peaks[i], magnitude)
            reached |= magnitude >= self.maximum
        self.hits += reached
        self.count += 1

    def add_to(self, part):
        if part["state"] == "observed" and part["count"] == self.count:
            part["max_abs_by_axis"] = self.peaks
            part["at_or_above_range"] = self.hits


def measure(archive, name, metadata, windows, duration, pauses, plan, progress=None, *,
            include_span=False, delay_distribution=False, early_receipts=False, maximum_range=None, rotations=None):
    recording = [RecordingInterval(item, name) for item in plan]
    axes = AxisRange(maximum_range) if maximum_range is not None and recording else None
    intervals = [Interval(start, end) for start, end in windows]
    starts = [interval.start for interval in intervals]
    # Use the same first longest window as the checklist. Membership follows
    # measurement time even if the callback arrives after the screen wakes.
    selected = max(intervals, key=lambda part: part.end - part.start, default=None) if include_span else None
    all_delays = include_span and name in PRIMARY
    delays = DelayDistribution() if delay_distribution and all_delays and selected is not None else None
    leads = EarlyReceipts() if early_receipts and all_delays and selected is not None else None
    anchor = number(metadata["start_ns"])
    anchor_utc = instant(metadata["start_utc"])
    anchor_elapsed = 0
    count = duplicates = reversals = gaps = breaks = 0
    early = clock_shifts = 0
    outside_rows = 0
    before_start = boundary_counts()
    after_end = boundary_counts() if duration is not None else None
    min_delay = None
    expected = 1
    last = max_delay = max_interval = None
    pairs = elapsed = segment = 0
    observed = set()
    accuracy_counts = {}
    issues = set()
    for row in read_csv(archive, name + ".csv", COLUMNS):
        require(row["session_id"] == metadata["session_id"] and row["stream_id"] == name)
        count += 1
        level = ACCURACY.get(row["accuracy"], "unknown") if "accuracy" in row else None
        count_accuracy(accuracy_counts, level)
        if progress is not None and count % 8192 == 0:
            progress(8192)
        sequence = number(row["sequence"])
        if sequence != expected:
            breaks += 1
        expected = sequence + 1
        t = number(row["session_elapsed_ns"])
        received = number(row["received_elapsed_ns"])
        if t + anchor != number(row["native_timestamp_ns"]) or t < 0 or received < 0:
            issues.add("clock_inconsistent")
        utc = instant(row["received_utc"])
        wall_delta = (utc - anchor_utc).total_seconds()
        if abs(wall_delta - (received - anchor_elapsed) / SECOND) > 1:
            clock_shifts += 1
            anchor_utc, anchor_elapsed = utc, received
        before = t < 0 or received < 0
        after = duration is not None and (t > duration or received > duration)
        if before or after:
            outside_rows += 1
            if before:
                count_excess(before_start, -t, -received)
            if after:
                count_excess(after_end, t - duration, received - duration)
        delay = received - t
        early += delay < 0
        min_delay = delay if min_delay is None else min(delay, min_delay)
        max_delay = delay if max_delay is None else max(delay, max_delay)
        current = pauses.segment(t, received)
        values = row["values_native"].split()
        finite = all(math.isfinite(float(v)) for v in values)
        if not values or not finite:
            issues.add("invalid_values")
        elif axes is not None and current == 0:
            axes.observe(values)
        if rotations is not None:
            rotations.observe(values, finite, current, current not in observed)
        if current is None:
            issues.add("sample_during_pause")
        else:
            observed.add(current)
            if recording:
                recording[current].sample(t, received, level)
        if last is None and current:
            max_interval = pauses.span(None, 0, t, current)
            gaps += max_interval > GAP
        if last is not None:
            delta = t - last
            duplicates += delta == 0
            reversals += delta < 0
            if current is not None and current == segment:
                pairs += 1
                elapsed += delta
            elif delta > 0:
                # A conflicting timestamp still invalidates the rate and is never
                # reassigned to a segment. Pause time cannot count as a dropout.
                delta = pauses.active_gap(last, t)
            gaps += delta > GAP
            max_interval = delta if max_interval is None else max(max_interval, delta)
        last, segment = t, current
        index = bisect_right(starts, t) - 1
        if index >= 0 and t < intervals[index].end:
            interval = intervals[index]
            interval.sample(t, level)
            if all_delays or interval is selected:
                interval.record_delay(delay)
            if interval is selected:
                if delays is not None:
                    delays.observe(delay)
                if leads is not None:
                    leads.observe(delay)
    if progress is not None:
        progress(count % 8192)
    if pauses.starts:
        for index, start in enumerate((0,) + pauses.resumes):
            finish = pauses.starts[index] if index < len(pauses.starts) else duration
            if start < finish and index not in observed:
                issues.add("empty_recording_interval")
        if last is not None and segment is not None and segment < len(pauses.starts):
            if pauses.starts[segment] - last > GAP:
                issues.add("gap_before_pause")
    segments = [part.report(i) for i, part in enumerate(recording)]
    if axes is not None and "sample_during_pause" not in issues:
        axes.add_to(segments[0])
    if any(part["state"] == "inconsistent" for part in segments):
        issues.add("inconsistent_segment")
    if any(part.failed for part in recording):
        issues.add("resume_registration_failed")
    if early:
        issues.add("negative_receipt_delay")
    if outside_rows:
        issues.add("outside_session")
    if clock_shifts:
        issues.add("utc_clock_shift")
    if not count:
        issues.add("no_samples")
    if breaks:
        issues.add("sequence_mismatch")
    if duplicates or reversals:
        issues.add("non_increasing_time")
    return {
        "count": count, "sequence_mismatches": breaks,
        **accuracy_fields(accuracy_counts),
        "duplicates": duplicates, "reversals": reversals, "gaps": gaps,
        "max_interval_ns": max_interval, "max_delay_ns": max_delay, "min_delay_ns": min_delay,
        "early_receipts": early, "clock_shifts": clock_shifts,
        "outside_times": {"rows": outside_rows, "before_start": before_start, "after_end": after_end},
        "measured_hz": (rate(pairs + 1, 0, elapsed) if not duplicates and not reversals
                        and not {"outside_session", "sample_during_pause"} & issues else None),
        "segments": segments,
        "screen_off": [item.report(include_span=include_span, include_delay=all_delays) for item in intervals],
        **({"screen_receipt_delay": selected.receipt_delay()} if selected is not None else {}),
        **({"screen_delay_distribution": delays.report()} if delays is not None else {}),
        **({"screen_early_receipts": leads.report()} if leads is not None else {}),
        "issues": sorted(issues),
    }


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def snapshot(path, source):
    info = os.fstat(source.fileno())
    require(stat.S_ISREG(info.st_mode) and identity(info) == identity(path.stat()))
    return info


def checked_members(archive):
    names = archive.namelist()
    require(len(names) == len(set(names)))
    require(all(info.compress_type in (ZIP_STORED, ZIP_DEFLATED) and info.file_size <= 2**31
                for info in archive.infolist()))
    return names


def screen_segments(windows, pauses, plan):
    """Associate active screen-off windows with settings at start or resume."""
    for start, stop in windows:
        # Both ends of the half-open window must belong to the same recording.
        index = pauses.segment(start, stop - 1) if plan else None
        requested = plan[index].requested if index is not None else None
        yield {"duration_ns": stop - start, "segment": index,
               "requested_hz": requested if requested in (25, 50, 100) else None}


REPORTING_MODES = {0: "continuous", 1: "on change", 2: "one shot", 3: "special trigger"}


def initial_sensor(raw, *, calibrated=False):
    """Keep only supported declarations. Optional diagnostics cannot invalidate measured rows."""
    if not isinstance(raw, dict):
        return None

    def field(name, minimum=0, maximum=2 ** 31 - 1):
        value = raw.get(name)
        return value if type(value) is int and minimum <= value <= maximum else None

    result = {
        "reporting_mode": field("reporting_mode", maximum=3),
        "min_delay_us": field("min_delay_us", minimum=1),
        "max_delay_us": field("max_delay_us", minimum=1),
        "fifo_reserved_events": field("fifo_reserved_events"),
        "fifo_max_events": field("fifo_max_events"),
    }
    if calibrated:
        for key in ("maximum_range", "resolution"):
            value = raw.get(key)
            # Decimal bounds emitted by Float.toString for positive finite Android values.
            if type(value) in (int, float) and 1.4e-45 <= value <= 3.4028235e38:
                result[key] = value
    return result


def compare_target(part, sensor):
    """Use exact period bounds, including when only one side can exclude the target."""
    hz = part["requested_hz"]
    fastest, slowest = sensor["min_delay_us"], sensor["max_delay_us"]
    if (sensor["reporting_mode"] != 0 or hz is None or part["state"] != "observed"
            or (fastest and slowest and fastest > slowest)):
        return "unknown"
    if fastest and fastest * hz > 1_000_000:
        return "above_max_hz"
    if slowest and slowest * hz < 1_000_000:
        return "below_min_hz"
    return "within_range" if fastest and slowest else "unknown"


def inspect(source, minimum_seconds=None, *, progress=None, include_screen_span=False, delay_distribution=False,
            early_receipts=False, rotation_quality=False):
    issues = set()
    with ZipFile(source) as archive:
        names = checked_members(archive)
        metadata = read_json(archive, "metadata.json")
        require(type(metadata["schema"]) is int and metadata["schema"] == 1 and metadata["clock"] == "elapsedRealtimeNanos")
        require(isinstance(metadata["session_id"], str) and metadata["session_id"])
        requested = metadata.get("requested_hz")
        require(requested is None or (type(requested) is int and 0 < requested <= 10000))
        capabilities = read_json(archive, "sensor-capabilities.json")
        require(set(capabilities).issubset(SENSORS))
        require(all(state in ("active", "failed", "unsupported") for state in capabilities.values()))
        unselected = None
        if "requested_streams" in metadata:
            selection = metadata["requested_streams"]
            if (isinstance(selection, list) and selection and len(selection) == len(capabilities)
                    and all(isinstance(n, str) for n in selection) and set(selection) == set(capabilities)):
                unselected = [name for name in SENSORS if name not in capabilities]
            else:
                issues.add("selection_mismatch")
        end = read_json(archive, "end.json") if "end.json" in names else {"reason": "unclean"}
        require(end["reason"] in END_REASONS)
        if end["reason"] not in CLEAN_ENDS:
            issues.add("incomplete_session")
        duration = number(end["elapsed_ns"]) if "elapsed_ns" in end else None
        require(duration is None or duration >= 0)
        windows, pauses = timeline(archive, end, issues)
        if windows and metadata.get("screen_off_enabled") is False:
            issues.add("screen_mode_inconsistent")
        active = {key for key, state in capabilities.items() if state == "active"}
        plan = recording_plan(pauses, duration, requested, active, end, issues)
        streams = {}
        rotations = {name: android_rotation.RotationQuality() for name in android_rotation.STREAMS
                     if rotation_quality and name in active}
        quality = read_json(archive, "recording-quality.json") if "recording-quality.json" in names else None
        for name in SENSORS:
            if capabilities.get(name) != "active":
                if name + ".csv" in names:
                    issues.add("unexpected_stream")
                continue
            sensor = None
            if quality is not None:
                require(isinstance(quality.get(name), dict))
                sensor = initial_sensor(quality[name].get("initial_sensor"), calibrated=name in PRIMARY)
            stream = measure(archive, name, metadata, windows, duration, pauses, plan, progress,
                             include_span=include_screen_span, delay_distribution=delay_distribution,
                             early_receipts=early_receipts,
                             maximum_range=sensor.get("maximum_range") if sensor else None,
                             rotations=rotations.get(name))
            streams[name] = stream
            if stream["issues"]:
                issues.add("stream_inconsistent")
            if quality is not None:
                if sensor is not None:
                    stream["initial_sensor"] = sensor
                    for part in stream["segments"]:
                        part["target_vs_initial_sensor"] = compare_target(part, sensor)
                if duration is not None and "outside_session" in quality[name]:
                    outside = quality[name]["outside_session"]
                    if type(outside) is not bool or outside != ("outside_session" in stream["issues"]):
                        issues.add("summary_mismatch")
                if plan and "resume_failures" in quality[name]:
                    failed = quality[name]["resume_failures"]
                    if type(failed) is not int or failed != sum(name in item.failed for item in plan):
                        issues.add("summary_mismatch")
                if type(quality[name]["count"]) is not int or quality[name]["count"] != stream["count"]:
                    issues.add("summary_mismatch")
        if end.get("clock_shifts", 0):
            issues.add("utc_clock_shift")
        if not streams:
            issues.add("no_active_streams")
        if "samples" in end and (type(end["samples"]) is not int
                                 or end["samples"] != sum(s["count"] for s in streams.values())):
            issues.add("summary_mismatch")
        if quality is not None and set(quality) != set(streams):
            issues.add("summary_mismatch")
        for name, counts in rotations.items():
            # A late contradiction can invalidate even the apparent first sample.
            uncertain = {"sequence_mismatch", "clock_inconsistent", "outside_session",
                         "non_increasing_time", "inconsistent_segment", "sample_during_pause"}
            assigned = (bool(plan) and "events.csv" in names and "summary_mismatch" not in issues
                        and uncertain.isdisjoint(streams[name]["issues"]))
            streams[name]["rotation_quality"] = counts.report(assigned)

    status = "unknown"
    if windows and not issues:
        covered = all(interval["within_gap_limit"] for s in streams.values() for interval in s["screen_off"])
        status = "within_gap_limit" if covered else "insufficient_coverage"
        if not covered:
            issues.add("screen_off_gap_or_empty")
    if any(s["gaps"] for s in streams.values()):
        issues.add("measurement_gap")
    longest = max((end_ns - start for start, end_ns in windows), default=0)
    if minimum_seconds is not None and (not windows or longest < minimum_seconds * SECOND):
        issues.add("screen_off_duration_unverified")
    return {
        "end_reason": end["reason"], "requested_hz": requested,
        "pause_count": len(pauses.starts), "paused_ns": pauses.duration(duration),
        "screen_off_status": status, "longest_screen_off_ns": longest,
        **({"screen_segments": list(screen_segments(windows, pauses, plan))} if include_screen_span else {}),
        "gap_limit_ns": GAP, "streams": streams,
        "inactive": {name: s for name, s in capabilities.items() if s != "active"},
        "unselected": unselected,
        "issues": sorted(issues),
    }


def excess_ms(ns):
    whole, part = divmod(ns, 1_000_000)
    return f"{whole}.{part:06d}".rstrip("0").rstrip(".")


def display_outside_times(outside):
    if not outside["rows"] and outside["after_end"] is not None:
        return
    print(f"  Rows outside known session bounds: {outside['rows']}")
    for key, label in (("before_start", "Before start"), ("after_end", "After end")):
        side = outside[key]
        if side is None:
            print("    After end unknown (no duration)")
        elif any(v["count"] for v in side.values()):
            parts = []
            for kind, entry in side.items():
                maximum = f" (max {excess_ms(entry['max_ns'])} ms)" if entry["count"] else ""
                parts.append(f"{kind} {entry['count']}{maximum}")
            print(f"    {label}  " + ", ".join(parts))


def display_accuracy(item, indent):
    counts = item.get("accuracy_counts")
    if counts:
        detail = ", ".join(f"{name} {counts[name]}" for name in (*ACCURACY.values(), "unknown")
                           if name in counts)
        print(f"{indent}Reported accuracy (rows): {detail}")


def display(report, segments=False):
    print("End:", report["end_reason"], "| Initial requested Hz:", report["requested_hz"] or "unknown")
    if report["pause_count"]:
        print("Pauses:", report["pause_count"], "| Total paused (s):", report["paused_ns"] / SECOND)
    print("Screen off:", report["screen_off_status"],
          "| Longest observed interval (s):", report["longest_screen_off_ns"] / SECOND,
          "| Gap limit (ms):", report["gap_limit_ns"] // 1_000_000)
    print("Stream                   Samples       Hz   Max gap ms   Max lag ms    Gaps   Dup   Rev")
    def ms(value):
        return "-" if value is None else f"{value / 1e6:.2f}"

    for name, item in report["streams"].items():
        hz = item["measured_hz"]
        print(f"{name:24} {item['count']:7} {hz if hz is not None else '-':>8} "
              f"{ms(item['max_interval_ns']):>12} {ms(item['max_delay_ns']):>12} "
              f"{item['gaps']:7} {item['duplicates']:5} {item['reversals']:5}")
        if item["issues"]:
            print("  Review:", ", ".join(item["issues"]),
                  "| early receipts:", item["early_receipts"], "| min lag (ms):", ms(item["min_delay_ns"]),
                  "| UTC shifts:", item["clock_shifts"])
        display_outside_times(item["outside_times"])
        display_accuracy(item, "  ")
        if "rotation_quality" in item:
            rotation = item["rotation_quality"]
            print(f"  Invalid rotation values: {rotation['invalid_rows']} of {item['count']} samples")
            if rotation["invalid_rows"]:
                print("    Reasons:", ", ".join(f"{key} {n}" for key, n in sorted(rotation["reasons"].items())))
                print(f"    First at start {rotation['first_at_start']}, first after resume "
                      f"{rotation['first_after_resume']}, later {rotation['later']}, "
                      f"unassigned {rotation['unassigned']}")
        if segments:
            sensor = item.get("initial_sensor")
            if sensor:
                mode = REPORTING_MODES.get(sensor["reporting_mode"], "unknown")
                values = {k: v if v is not None else "?" for k, v in sensor.items()}
                print(f"  Initial sensor: {mode}, min/max period (us) "
                      f"{values['min_delay_us']}/{values['max_delay_us']}, FIFO reserved/max events "
                      f"{values['fifo_reserved_events']}/{values['fifo_max_events']}")
                if "maximum_range" in sensor or "resolution" in sensor:
                    unit = "m/s²" if name == "accelerometer" else "rad/s"
                    print(f"  Initial sensor ({unit}), maximum range {values.get('maximum_range', '?')}, "
                          f"resolution {values.get('resolution', '?')}")
            for part in item["segments"]:
                hz = part["measured_hz"]
                target = part["requested_hz"] or "unknown"
                comparison = f"target vs initial sensor: {part['target_vs_initial_sensor']}, " if sensor else ""
                print(f"  Segment {part['segment']} ({part['start_ns'] / SECOND:.3f}–"
                      f"{part['end_ns'] / SECOND:.3f} s): {part['state']}, {part['count']} samples, "
                      f"target {target} Hz, measured {hz if hz is not None else 'unknown'} Hz, {comparison}"
                      f"first receipt after {ms(part['first_receipt_after_start_ns'])} ms, "
                      f"max gap incl. edges {ms(part['max_gap_including_edges_ns'])} ms")
                display_accuracy(part, "    ")
                if "max_abs_by_axis" in part:
                    peaks = ", ".join(map(str, part["max_abs_by_axis"]))
                    print(f"    Absolute peaks (X, Y, Z) {peaks}, "
                          f"samples at or above the initial range {part['at_or_above_range']}")
        for i, r in enumerate(item["screen_off"], 1):
            print(f"  Off {i}: {r['duration_ns'] / SECOND:.3f} s, {r['count']} samples, "
                  f"max gap incl. edges {ms(r['max_gap_including_edges_ns'])} ms, "
                  f"within limit: {r['within_gap_limit']}")
            display_accuracy(r, "    ")
    if report["unselected"]:
        print("Unselected:", ", ".join(report["unselected"]))
    for name, state in report["inactive"].items():
        print(name, state)
    rejected = sum(s.get("rotation_quality", {}).get("invalid_rows", 0) for s in report["streams"].values())
    print("Session issues:" if rejected else "Issues:", ", ".join(report["issues"]) or "none detected")
    if rejected:
        print(f"Rotation samples outside replay limits: {rejected}. Rotation counts do not change the exit code.")


def main():
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--segments", action="store_true", help="Show the initial interval and each resume in text output.")
    parser.add_argument("--rotation-quality", action="store_true",
                        help="Count rotation samples with unusable orientation values without changing the exit code.")
    parser.add_argument("--min-screen-off-seconds", type=int, metavar="SECONDS")
    args = parser.parse_args()
    if args.min_screen_off_seconds is not None and args.min_screen_off_seconds < 0:
        parser.error("Duration must be nonnegative.")
    try:
        result = inspect(args.archive, args.min_screen_off_seconds, rotation_quality=args.rotation_quality)
    except (BadZipFile, OSError, ValueError, TypeError, KeyError, csv.Error, RuntimeError, EOFError, OverflowError, zlib.error):
        print("Cannot verify this ZIP. Check the format, required streams and file integrity.", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    else:
        display(result, args.segments)
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
