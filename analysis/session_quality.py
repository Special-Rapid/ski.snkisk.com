"""Stream Ski Motion schema-1 ZIPs locally. Do not copy raw rows into reports."""
import argparse
import csv
import json
import math
import sys
import zlib
from datetime import datetime
from bisect import bisect_right
from dataclasses import dataclass
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

SECOND = 1_000_000_000
GAP = SECOND // 4
MAX_ROW_BYTES = 8192
MAX_COLUMNS = 32
SENSORS = (
    "accelerometer", "gyroscope", "rotation-vector", "game-rotation-vector",
    "gravity", "linear-acceleration", "magnetometer", "pressure",
)
CLEAN_ENDS = {"stopped", "time_limit"}
END_REASONS = CLEAN_ENDS | {"interrupted", "unclean", "error", "overloaded", "notifications_disabled"}
COLUMNS = {"session_id", "stream_id", "sequence", "native_timestamp_ns",
           "session_elapsed_ns", "received_elapsed_ns", "received_utc", "values_native"}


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


def read_json(archive, name):
    require(archive.getinfo(name).file_size <= 1024 * 1024)
    data = json.loads(archive.read(name))
    require(isinstance(data, dict))
    return data


def read_csv(archive, name, required):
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
                require(required.issubset(fields) and len(set(fields)) == len(fields))
                header = fields
            else:
                require(len(fields) == len(header))
                yield dict(zip(header, fields))


@dataclass(frozen=True)
class Pauses:
    """A pause includes its start. Only an explicit resume permits new rows."""
    starts: tuple = ()
    resumes: tuple = ()

    def segment(self, measured, received):
        if not self.starts:
            return 0
        index = bisect_right(self.resumes, measured)
        if ((index and received < self.resumes[index - 1]) or
                (index < len(self.starts) and max(measured, received) >= self.starts[index])):
            return None
        return index

    def span(self, before, left, now, right):
        """Longest active part of the interval between two measurements."""
        if before is None:
            return now - self.resumes[right - 1] if right else None
        if left == right:
            return now - before
        longest = max(self.starts[left] - before, now - self.resumes[right - 1])
        for i in range(left + 1, right):
            longest = max(longest, self.starts[i] - self.resumes[i - 1])
        return longest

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
    starts, resumes = [], []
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
    pauses = Pauses(tuple(starts), tuple(resumes))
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

    def sample(self, t):
        if self.count and t <= self.last:
            self.ordered = False
        self.longest = max(self.longest, t - (self.last if self.count else self.start))
        if self.count == 0:
            self.first = t
        self.last = t
        self.count += 1

    def report(self):
        longest = max(self.longest, self.end - (self.last if self.count else self.start))
        return {
            "duration_ns": self.end - self.start,
            "count": self.count,
            "max_gap_including_edges_ns": longest if self.ordered else None,
            "measured_hz": rate(self.count, self.first, self.last) if self.ordered else None,
            "within_gap_limit": (self.count > 0 and longest <= GAP) if self.ordered else None,
        }


def rate(count, first, last):
    return round((count - 1) * SECOND / (last - first), 3) if count > 1 and last > first else None


def measure(archive, name, metadata, windows, duration, pauses):
    intervals = [Interval(start, end) for start, end in windows]
    starts = [interval.start for interval in intervals]
    anchor = number(metadata["start_ns"])
    anchor_utc = instant(metadata["start_utc"])
    anchor_elapsed = 0
    count = duplicates = reversals = gaps = breaks = 0
    early = clock_shifts = 0
    min_delay = None
    expected = 1
    last = max_delay = max_interval = None
    pairs = elapsed = segment = 0
    observed = set()
    issues = set()
    for row in read_csv(archive, name + ".csv", COLUMNS):
        require(row["session_id"] == metadata["session_id"] and row["stream_id"] == name)
        count += 1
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
        if duration is not None and max(t, received) > duration:
            issues.add("outside_session")
        if not row["values_native"].strip() or not all(
                math.isfinite(float(v)) for v in row["values_native"].split()):
            issues.add("invalid_values")
        delay = received - t
        early += delay < 0
        min_delay = delay if min_delay is None else min(delay, min_delay)
        max_delay = delay if max_delay is None else max(delay, max_delay)
        current = pauses.segment(t, received)
        if current is None:
            issues.add("sample_during_pause")
        else:
            observed.add(current)
        if last is None and current:
            max_interval = pauses.span(None, 0, t, current)
            gaps += max_interval > GAP
        if last is not None:
            delta = t - last
            duplicates += delta == 0
            reversals += delta < 0
            if current == segment:
                pairs += 1
                elapsed += delta
            elif not reversals and segment is not None and current is not None:
                delta = pauses.span(last, segment, t, current)
            gaps += delta > GAP
            max_interval = delta if max_interval is None else max(max_interval, delta)
        last, segment = t, current
        index = bisect_right(starts, t) - 1
        if index >= 0 and t < intervals[index].end:
            intervals[index].sample(t)
    if pauses.starts:
        for index, start in enumerate((0,) + pauses.resumes):
            finish = pauses.starts[index] if index < len(pauses.starts) else duration
            if start < finish and index not in observed:
                issues.add("empty_recording_interval")
        if last is not None and segment is not None and segment < len(pauses.starts):
            if pauses.starts[segment] - last > GAP:
                issues.add("gap_before_pause")
    if early:
        issues.add("negative_receipt_delay")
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
        "duplicates": duplicates, "reversals": reversals, "gaps": gaps,
        "max_interval_ns": max_interval, "max_delay_ns": max_delay, "min_delay_ns": min_delay,
        "early_receipts": early, "clock_shifts": clock_shifts,
        "measured_hz": (rate(pairs + 1, 0, elapsed) if not duplicates and not reversals
                        and "sample_during_pause" not in issues else None),
        "screen_off": [item.report() for item in intervals],
        "issues": sorted(issues),
    }


def checked_members(archive):
    names = archive.namelist()
    require(len(names) == len(set(names)))
    require(all(info.compress_type in (ZIP_STORED, ZIP_DEFLATED) and info.file_size <= 2**31
                for info in archive.infolist()))
    return names


def inspect(source, minimum_seconds=None):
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
        streams = {}
        quality = read_json(archive, "recording-quality.json") if "recording-quality.json" in names else None
        for name in SENSORS:
            if capabilities.get(name) != "active":
                if name + ".csv" in names:
                    issues.add("unexpected_stream")
                continue
            stream = measure(archive, name, metadata, windows, duration, pauses)
            streams[name] = stream
            if stream["issues"]:
                issues.add("stream_inconsistent")
            if quality is not None:
                require(isinstance(quality.get(name), dict))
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
        "gap_limit_ns": GAP, "streams": streams,
        "inactive": {name: s for name, s in capabilities.items() if s != "active"},
        "unselected": unselected,
        "issues": sorted(issues),
    }


def display(report):
    print("End:", report["end_reason"], "| Requested Hz:", report["requested_hz"] or "unknown")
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
        for i, r in enumerate(item["screen_off"], 1):
            print(f"  Off {i}: {r['duration_ns'] / SECOND:.3f} s, {r['count']} samples, "
                  f"max gap incl. edges {ms(r['max_gap_including_edges_ns'])} ms, "
                  f"within limit: {r['within_gap_limit']}")
    if report["unselected"]:
        print("Unselected:", ", ".join(report["unselected"]))
    for name, state in report["inactive"].items():
        print(name, state)
    print("Issues:", ", ".join(report["issues"]) or "none detected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--min-screen-off-seconds", type=int, metavar="SECONDS")
    args = parser.parse_args()
    if args.min_screen_off_seconds is not None and args.min_screen_off_seconds < 0:
        parser.error("Duration must be nonnegative.")
    try:
        result = inspect(args.archive, args.min_screen_off_seconds)
    except (BadZipFile, OSError, ValueError, TypeError, KeyError, csv.Error, RuntimeError, EOFError, OverflowError, zlib.error):
        print("Cannot verify this ZIP. Check the format, required streams and file integrity.", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    else:
        display(result)
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
