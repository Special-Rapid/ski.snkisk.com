"""Replay selected motion streams without resampling or exposing device identifiers."""
import csv
from dataclasses import dataclass
import heapq
import json
import math
import sys
import time
from typing import Union
from zipfile import BadZipFile, ZipFile
import zlib

from activity_hints import iphone_intervals
import android_motion
import iphone_channel
import motion_zip
from private_args import PrivateParser
from session_quality import (CLEAN_ENDS, COLUMNS, SECOND, checked_members,
                             Pauses, number, read_csv, read_json, require, timeline)


G = 9.80665
ANDROID = "Android SensorEvent"
IOS = "iOS Core Motion"
ELAPSED = "sessionElapsed"
RELATIVE_COLUMNS = COLUMNS - {"native_timestamp_ns", "received_utc"} | {"status"}
GEOMAGNETIC = "geomagnetic-rotation-vector"
UNCALIBRATED = {"accelerometer-uncalibrated": "m/s^2", "gyroscope-uncalibrated": "rad/s",
                "magnetometer-uncalibrated": "uT"}
EXTRA = set(UNCALIBRATED) | {"magnetometer", GEOMAGNETIC, "pressure"}
ATTITUDES = {"rotation-vector", "game-rotation-vector", "attitude", GEOMAGNETIC}
COMMON = {"gravity", "linear-acceleration", "gyroscope", "accelerometer"}
SUPPORTED = {ANDROID: COMMON | EXTRA | {"rotation-vector", "game-rotation-vector"},
             IOS: COMMON | {"attitude", "rotation-rate"}}


class TimelineError(ValueError):
    """Report a fixed diagnostic without logging device data."""


def multiply(a, b):
    x, y, z, w = a
    i, j, k, r = b
    return (w*i + x*r + y*k - z*j, w*j - x*k + y*r + z*i,
            w*k + x*j - y*i + z*r, w*r - x*i - y*j - z*k)


def inverse(q):
    x, y, z, w = q
    return (-x, -y, -z, w)


def device_to_reference(values, metadata):
    """Use xyzw. Android may omit w or append heading accuracy after it."""
    if metadata["source"] == ANDROID:
        require(3 <= len(values) <= 5)
        q = values[:4]
        if len(q) == 3:
            q += (math.sqrt(max(0, 1 - math.fsum(v*v for v in q))),)
    else:
        require(len(values) == 4)
        require(metadata.get("attitude_frame") == "xArbitraryZVertical")
        direction = metadata.get("attitude_direction")
        if direction == "unknown":
            raise TimelineError("Unverified attitude direction. Select non-attitude streams explicitly.")
        require(direction in ("device_to_reference", "reference_to_device"))
        q = values if direction == "device_to_reference" else inverse(values)
    norm = math.hypot(*q)
    require(abs(norm - 1) <= 0.001)
    return tuple(v / norm for v in q)


@dataclass(frozen=True)
class Sample:
    stream: str
    measured_ns: int
    received_ns: int
    sequence: int
    values: tuple
    unit: Union[str, tuple[str, str]]
    missing: int
    gap: bool
    segment: int = 0
    interval_ns: int = None

    @property
    def native_warning(self):
        return False


@dataclass(frozen=True)
class UncalibratedSample(Sample):
    bias: tuple = None


@dataclass(frozen=True)
class GeomagneticSample(Sample):
    heading_accuracy_rad: float = None


@dataclass(frozen=True)
class NativeMotionSample(Sample):
    status: str = ""

    @property
    def native_warning(self):
        return self.status != "ok"


def decode_stream(archive, metadata, name, duration, frames=None, pauses=Pauses(), *,
                  keep_reference=False, diagnose_ios=False, checkpoint=None):
    start = number(metadata["start_ns"])
    require(start >= 0)
    previous, sequence, origin, last_rotation = None, 0, None, None
    relative = metadata["clock"] == ELAPSED
    projected = metadata["schema"] == 4
    columns = RELATIVE_COLUMNS if relative else COLUMNS
    if projected:
        motion_zip.check_deflate(archive, archive.getinfo(name + ".csv"), checkpoint=checkpoint)
        columns = android_motion.COLUMNS
        frames = read_json(archive, "end.json")["stream_counts"][name]
    failed = {i for i, _, event in pauses.settings if event == "resume_failed_" + name}
    rows = (iphone_channel.independent_rows(archive, name, checkpoint=checkpoint) if metadata["schema"] in (5, 6) else
            read_csv(archive, name + ".csv", columns, exact=projected))
    for row in rows:
        require(row["session_id"] == metadata["session_id"] and row["stream_id"] == name)
        sample = number(row["sequence"])
        t = number(row["session_elapsed_ns"])
        receipt = number(row["received_elapsed_ns"])
        require(t >= 0 and receipt >= 0)
        if duration is not None:
            require(max(t, receipt) <= duration)
        if projected:
            require(sample == sequence + 1 and sample <= frames)
            android_motion.check_row(row, sample, t, receipt)
        elif relative:
            require(sample == sequence + 1 and set(row) == RELATIVE_COLUMNS)
        else:
            require(number(row["native_timestamp_ns"]) == start + t)
        if sample <= sequence:
            raise TimelineError("Sequence repeated or reversed.")
        if previous is not None:
            # Never sort away a broken device timeline or duplicate a value to cover a hole.
            if t == previous.measured_ns:
                raise TimelineError("Duplicate measurement timestamp.")
            if t < previous.measured_ns:
                raise TimelineError("Reversed measurement timestamps.")
            if receipt < previous.received_ns:
                raise TimelineError("Reversed receipt timestamps.")
        raw = tuple(float(v) for v in row["values_native"].split())
        require(all(math.isfinite(v) and abs(v) <= 1e12 for v in raw))
        kind, extra = Sample, ()
        if diagnose_ios and name == "attitude":
            # Only for comparing both hypotheses. Replay always requires a known direction.
            require(relative and metadata["source"] == IOS and len(raw) == 4)
            norm = math.hypot(*raw)
            require(abs(norm - 1) <= 0.001)
            values, unit = tuple(v / norm for v in raw), "native_xyzw"
        elif name in ATTITUDES:
            q = device_to_reference(raw, metadata)
            if keep_reference:
                # Vertical rotation requires the platform's up axis even when the phone starts tilted.
                values, unit = q, "device_to_reference_xyzw"
            else:
                if origin is None:
                    origin = inverse(q)
                values, unit = multiply(origin, q), "relative_xyzw"
            if last_rotation and sum(a*b for a, b in zip(last_rotation, values)) < 0:
                values = tuple(-v for v in values)
            last_rotation = values
            if name == GEOMAGNETIC:
                # The optional fifth value describes heading accuracy, not orientation.
                accuracy = raw[4] if len(raw) == 5 and raw[4] >= 0 else None
                kind, extra = GeomagneticSample, (accuracy,)
        elif name in UNCALIBRATED:
            require(len(raw) in (3, 6))
            values, unit = raw[:3], UNCALIBRATED[name]
            kind, extra = UncalibratedSample, (raw[3:] or None,)
        elif name == "altimeter":
            # One native event, two dimensions. Preserve the phone's first-event reference.
            require(len(raw) == 2 and raw[1] > 0)
            values, unit = (raw[0], raw[1] * 10), ("m", "hPa")
        elif name == "pressure":
            require(len(raw) == 1 and raw[0] > 0)
            values, unit = raw, "hPa"
        elif name == "magnetometer":
            require(len(raw) == 3)
            values, unit = raw, "uT"
        else:
            require(len(raw) == 3)
            if name in ("gyroscope", "rotation-rate"):
                values, unit = raw, "rad/s"
            else:
                # Common device convention: positive Z for a stationary face-up phone.
                factor = -G if metadata["source"] == IOS else 1
                values, unit = tuple(v * factor for v in raw), "m/s^2"
        segment = pauses.segment(t, receipt)
        if segment is None:
            raise TimelineError("A measurement or its delivery conflicts with a pause.")
        require(segment not in failed)
        interval = (pauses.span(None, 0, t, segment) if previous is None else
                    pauses.span(previous.measured_ns, previous.segment, t, segment))
        gap = interval is not None and interval > iphone_channel.gap_limit(name)
        if diagnose_ios or metadata["schema"] in (5, 6):
            require(relative and metadata["source"] == IOS)
            kind, extra = NativeMotionSample, (row["status"],)
            if metadata["schema"] in (5, 6):
                gap = gap or "gap" in row["status"].split("|")
        previous = kind(name, t, receipt, sample, values, unit, sample - sequence - 1,
                        gap, segment, interval, *extra)
        sequence = sample
        yield previous
    require(previous is not None and (frames is None or sequence == frames))


def replay(source, streams=None, order="measured", *, checkpoint=None):
    """Keep one pending sample per stream, preserving session-relative time."""
    yield from _replay(source, streams, order, keep_reference=False, checkpoint=checkpoint)


def attitude_samples(source, stream, *, checkpoint=None):
    """Internal samples for the vertical rotation detector. Never serialize absolute attitude."""
    require(stream in ATTITUDES)
    yield from _replay(source, [stream], "measured", keep_reference=True, checkpoint=checkpoint)


def supported_streams(metadata):
    if metadata["schema"] == 6:
        return {"altimeter"}
    return set(iphone_channel.UNITS) if metadata["schema"] == 5 else SUPPORTED[metadata["source"]]


def checked_session(archive, *, allow_interrupted_ios=False):
    """Validate the shared mobile archive contract before selecting streams."""
    members = checked_members(archive)
    metadata = read_json(archive, "metadata.json")
    schema = metadata["schema"]
    require(type(schema) is int and schema in (1, 2, 3, 4, 5, 6, 8))
    platform = metadata["source"]
    require(platform in SUPPORTED and isinstance(metadata["session_id"], str) and metadata["session_id"])
    if schema == 4:
        require(platform == ANDROID and metadata["clock"] == ELAPSED)
    elif schema in (2, 3, 5, 6, 8):
        require(platform == IOS and metadata["clock"] == ELAPSED and metadata["start_ns"] == "0")
    else:
        require(metadata["clock"] == ("elapsedRealtimeNanos" if platform == ANDROID else "systemUptime"))
    end = read_json(archive, "end.json")
    # A transfer check can inspect a partial iPhone share. Normal replay stays strict.
    require(end["reason"] in CLEAN_ENDS or (allow_interrupted_ios and schema == 2 and
            end["reason"] in ("interrupted", "overloaded", "error")))
    # Early Android schema-1 archives only carry a terminal reason.
    duration = number(end["elapsed_ns"]) if "elapsed_ns" in end else None
    require(duration is None or duration > 0)
    capabilities = read_json(archive, "sensor-capabilities.json")
    active = {k for k, v in capabilities.items() if v == "active"} & supported_streams(metadata)
    frames = None
    if schema == 4:
        android_motion.validate(archive, metadata, end, capabilities, active, duration)
    elif schema in (2, 3, 5, 6, 8):
        frames = end["frames"]
        require(duration is not None and type(frames) is int and frames > 0)
        if schema in (2, 8):
            require(active == {"gravity", "linear-acceleration", "attitude", "rotation-rate"})
        else:
            iphone_channel.validate(archive, metadata, end, active)
        require(type(end["samples"]) is int and end["samples"] == len(active) * frames)
        require(set(capabilities) == active)
        expected = {"metadata.json", "sensor-capabilities.json", "end.json"}
        if schema == 8:
            require(set(end) == {"reason", "elapsed_ns", "frames", "samples", "excluded_before_start", "timing_warnings"})
            require(end["elapsed_ns"] == str(duration))
            excluded, warnings = end["excluded_before_start"], end["timing_warnings"]
            require(type(excluded) is int and 0 <= excluded <= 2_000_000 - frames)
            require(type(warnings) is int and 0 <= warnings <= frames + excluded)
            expected.add("reported-intervals.json")
        require(set(members) == {name + ".csv" for name in active} | expected)
        if schema == 8:
            iphone_intervals(archive, metadata, duration)
    return metadata, end, duration, active, frames


def checked_frames(sources, frames):
    # A processed frame has a shared sequence and both timestamps across channels.
    for index in range(1, frames + 1):
        frame = [next(source, None) for source in sources]
        require(all(item is not None and item.sequence == index for item in frame))
        require(all(item.measured_ns == frame[0].measured_ns and
                    item.received_ns == frame[0].received_ns for item in frame))
        yield frame
    require(all(next(source, None) is None for source in sources))


def _replay(source, streams, order, *, keep_reference, checkpoint=None):
    require(order in ("measured", "received"))
    with ZipFile(source) as archive:
        metadata, end, duration, active, frames = checked_session(archive)
        platform = metadata["source"]
        # Preserve existing output for a default replay, including eight-channel Android logs.
        defaults = active if metadata["schema"] in (5, 6) else active - EXTRA
        selected = set(streams) if streams is not None else defaults
        require(selected and selected <= active)
        pauses = Pauses()
        if platform == ANDROID:
            issues = set()
            _, pauses = timeline(archive, end, issues)
            if issues & {"invalid_pause_transitions", "pause_summary_mismatch", "invalid_event_order"}:
                raise TimelineError("Invalid recording timeline.")
        sources = [decode_stream(archive, metadata, name, duration, frames, pauses, keep_reference=keep_reference,
                                 checkpoint=checkpoint)
                   for name in sorted(selected)]
        if frames is not None:
            for frame in checked_frames(sources, frames):
                yield from frame
        else:
            yield from heapq.merge(*sources, key=lambda s: timestamp(s, order))


def timestamp(sample, order):
    return sample.measured_ns if order == "measured" else sample.received_ns


def paced(events, order, speed, now=time.monotonic_ns, wait=time.sleep):
    """Use absolute targets from the common session origin, including startup delay."""
    require(order in ("measured", "received") and (speed == 0 or 0.1 <= speed <= 1000))
    origin = now()
    for event in events:
        if speed:
            target = timestamp(event, order)
            require(target <= 3 * 3600 * SECOND)
            remaining = target / speed - (now() - origin)
            if remaining > 0:
                wait(remaining / SECOND)
        yield event


def compare(first, second, left_name, right_name):
    """Compare exact measurement times only. No inferred time alignment or success threshold."""
    rotation = left_name in ATTITUDES and right_name in ATTITUDES
    # No common distance metric exists for a pair of meters and hPa.
    require(rotation or (left_name == right_name and left_name != "altimeter"))
    left = replay(first, [left_name])
    right = replay(second, [right_name])
    a, b = next(left), next(right)
    same_reference_time = not rotation or a.measured_ns == b.measured_ns
    unit = "rad" if rotation else a.unit
    matched = missing_left = missing_right = 0
    maximum = bias_maximum = None
    bias_matches = 0
    timing_warning = False
    while a or b:
        if any(s and (s.native_warning or s.gap or s.missing or s.received_ns < s.measured_ns) for s in (a, b)):
            timing_warning = True
        if not b or (a and a.measured_ns < b.measured_ns):
            missing_right += 1
            a = next(left, None)
        elif not a or b.measured_ns < a.measured_ns:
            missing_left += 1
            b = next(right, None)
        else:
            if a.segment != b.segment:
                timing_warning = True
            if rotation:
                delta = multiply(inverse(a.values), b.values)
                distance = 2 * math.atan2(math.hypot(*delta[:3]), abs(delta[3]))
            else:
                distance = math.dist(a.values, b.values)
                if left_name in UNCALIBRATED and a.bias is not None and b.bias is not None:
                    bias_maximum = max(bias_maximum or 0.0, math.dist(a.bias, b.bias))
                    bias_matches += 1
            matched += 1
            maximum = max(maximum or 0.0, distance)
            a, b = next(left, None), next(right, None)
    result = {"timing_warning": timing_warning, "same_reference_time": same_reference_time, "matched_times": matched,
              "only_left": missing_right, "only_right": missing_left, "unit": unit,
              "max_difference": maximum if same_reference_time else None}
    if left_name in UNCALIBRATED:
        result.update(bias_matched_times=bias_matches, max_bias_difference=bias_maximum)
    return result


def summarize(events, write=None):
    report = {}
    for sample in events:
        item = report.setdefault(sample.stream, {
            "count": 0, "unit": sample.unit, "first_ns": sample.measured_ns,
            "missing_sequences": 0, "gaps": 0, "early_receipts": 0,
        })
        item["count"] += 1
        item["last_ns"] = sample.measured_ns
        item["segment"] = sample.segment
        item["missing_sequences"] += sample.missing
        item["gaps"] += int(sample.gap)
        if sample.native_warning:
            item["native_warning_rows"] = item.get("native_warning_rows", 0) + 1
        item["early_receipts"] += int(sample.received_ns < sample.measured_ns)
        if sample.stream in UNCALIBRATED:
            item["bias_samples"] = item.get("bias_samples", 0) + int(sample.bias is not None)
        if sample.stream == GEOMAGNETIC:
            item["heading_accuracy_samples"] = item.get("heading_accuracy_samples", 0) + int(
                sample.heading_accuracy_rad is not None)
        if write:
            write(json.dumps(vars(sample), allow_nan=False))
    return report


def main():
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive")
    parser.add_argument("--stream", action="append", help="Select one or more native stream names")
    parser.add_argument("--order", choices=("measured", "received"), default="measured")
    parser.add_argument("--speed", type=float, default=0, help="0 for full speed, 1 for real time")
    parser.add_argument("--samples", action="store_true", help="Print PRIVATE normalized samples as JSON lines")
    parser.add_argument("--compare", help="Second archive to compare at exact measurement times")
    parser.add_argument("--against", help="Name of the second archive's stream")
    args = parser.parse_args()
    try:
        if args.compare is not None:
            require(args.stream and len(args.stream) == 1 and args.against and not args.samples
                    and args.speed == 0 and args.order == "measured")
            report = compare(args.archive, args.compare, args.stream[0], args.against)
            incomplete = (report["max_difference"] is None or report["timing_warning"]
                          or report["only_left"] or report["only_right"]
                          or report.get("bias_matched_times", report["matched_times"]) != report["matched_times"])
        else:
            require(args.against is None)
            events = replay(args.archive, args.stream, args.order)
            writer = None
            if args.samples:
                def writer(line):
                    print(line, flush=bool(args.speed))
            report = summarize(paced(events, args.order, args.speed), writer)
            incomplete = any(s["missing_sequences"] or s["gaps"] or s["early_receipts"] or s.get("native_warning_rows")
                             or s.get("bias_samples", s["count"]) != s["count"] for s in report.values())
        print(json.dumps(report, sort_keys=True, allow_nan=False), file=sys.stderr if args.samples else sys.stdout)
        return 1 if incomplete else 0
    except TimelineError as error:
        print("Cannot replay.", error, file=sys.stderr)
        return 2
    except (BadZipFile, OSError, ValueError, TypeError, KeyError, csv.Error, RuntimeError,
            EOFError, OverflowError, zlib.error):
        print("Cannot replay this input. Check stream selection, timing and format.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
