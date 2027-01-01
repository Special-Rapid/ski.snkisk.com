"""Offline candidates for changes in the phone's rotation about the vertical."""
import csv
from dataclasses import dataclass, replace
import io
import json
import math
from pathlib import Path
import sys
import time
from zipfile import BadZipFile
import zlib

from private_args import PrivateParser
from replay import ANDROID, ATTITUDES, G, IOS, TimelineError, attitude_samples, inverse, multiply, replay
from reversal_time import CrossingClock
from session_quality import GAP, SECOND, identity, require, snapshot
from waveform import (LONG_ANDROID_BYTES, MAX_ROWS, MAX_RUNTIME, MAX_SPAN, LimitError, check_directory,
                      limit, save_report, select_with_counts)


VERSION = "vertical-v1"
FILTER_SECONDS = 0.055
MIN_RATE = 0.15
MIN_ROTATION = 0.12
MIN_HOLD = 200_000_000
RESET_AFTER = 500_000_000
MAX_RATE = 8.0
MAX_STEP = 1.2
MAX_EVENTS = 50_000
GYRO_VERSION = "gravity-rate-v1"
GYRO_STREAMS = {ANDROID: "gyroscope", IOS: "rotation-rate"}
MAX_GRAVITY_AGE = 50_000_000
MIN_GRAVITY = 0.8 * G
MAX_GRAVITY = 1.2 * G


class GravityProjection:
    """Keep one measured up vector and one integration endpoint, never a future sample."""

    def __init__(self, platform):
        self.max_age = MAX_GRAVITY_AGE if platform == ANDROID else 0
        self.gravity = self.up = self.previous = None
        self.readings = self.invalid = self.jumps = 0
        self.unpaired = {"awaiting_initial_gravity": 0, "awaiting_resumed_gravity": 0,
                         "invalid_magnitude": 0, "age_out_of_range": 0}
        self.oldest_pair = None

    def update(self, sample):
        self.readings += 1
        # Cadence and pair age differ. Synchronized readings can both be fresh
        # even when the previous pair was more than 50 ms ago.
        if sample.missing or sample.gap:
            self.previous = None
        self.gravity = sample
        norm = math.hypot(*sample.values)
        if MIN_GRAVITY <= norm <= MAX_GRAVITY:
            self.up = tuple(v / norm for v in sample.values)
        else:
            self.invalid += 1
            self.up = self.previous = None

    def integrate(self, sample, seconds):
        """Integrate consecutive projected rates, resetting on either invalid endpoint."""
        left = self.previous
        self.previous = None
        # A reading from before a pause cannot explain a failure after resume.
        if self.gravity is None or self.gravity.segment != sample.segment:
            key = "awaiting_resumed_gravity" if sample.segment else "awaiting_initial_gravity"
            self.unpaired[key] += 1
            return None
        if self.up is None:
            self.unpaired["invalid_magnitude"] += 1
            return None
        age = sample.measured_ns - self.gravity.measured_ns
        if not 0 <= age <= self.max_age:
            self.unpaired["age_out_of_range"] += 1
            return None
        self.oldest_pair = max(self.oldest_pair or 0, age)
        speed = math.hypot(*sample.values)
        if speed > MAX_RATE:
            self.jumps += 1
            return None
        rate = sum(v * axis for v, axis in zip(sample.values, self.up))
        self.previous = (rate, speed)
        if left is None or seconds is None:
            return None
        if (left[1] + speed) * seconds / 2 > MAX_STEP:
            self.jumps += 1
            return None
        return (left[0] + rate) * seconds / 2

    def describe(self, report):
        unpaired = sum(self.unpaired.values())
        report.update(gravity_samples=self.readings, invalid_gravity=self.invalid,
                      unpaired_rates=unpaired, unpaired_rate_reasons=self.unpaired.copy(),
                      oldest_gravity_ns=self.oldest_pair)
        report["parameters"].update(max_gravity_age_ns=self.max_age,
                                    min_gravity_m_s2=MIN_GRAVITY, max_gravity_m_s2=MAX_GRAVITY)
        report["review"] |= bool(unpaired or self.invalid)



def vertical_step(before, after, seconds):
    """Project the shortest rotation vector onto the reference up axis."""
    x, y, z, w = multiply(after, inverse(before))
    sine = math.hypot(x, y, z)
    if not sine:
        return 0.0
    angle = 2 * math.atan2(sine, abs(w))
    if angle > MAX_STEP or angle > MAX_RATE * seconds:
        return None
    return angle * (-z if w < 0 else z) / sine


@dataclass(frozen=True)
class Transition:
    time_ns: int
    direction: str
    confirmed_ns: int
    rotation_rad: float
    threshold_ns: int = None
    method: str = "threshold"
    last_receipt_ns: int = None


class Detector:
    def __init__(self, crossing=False):
        self.clock = CrossingClock() if crossing else None
        self.rate = 0.0
        self.direction = self.pending = 0
        self.started = self.last_motion = 0
        self.rotation = 0.0

    def add(self, before, now, step):
        seconds = (now - before) / SECOND
        if self.clock is not None:
            self.clock.observe(before, now, step / seconds)
        self.rate += -math.expm1(-seconds / FILTER_SECONDS) * (step / seconds - self.rate)
        if abs(self.rate) < MIN_RATE:
            self.pending = 0
            if self.direction and now - self.last_motion >= RESET_AFTER:
                self.direction = 0
                if self.clock is not None:
                    self.clock = CrossingClock()
            return None

        sign = 1 if self.rate > 0 else -1
        self.last_motion = now
        if self.pending != sign:
            self.pending = sign
            self.started = before
            self.rotation = 0.0
            if self.clock is not None:
                self.estimate = self.clock.estimate(sign, before, now)
        self.rotation += self.rate * seconds
        if now - self.started < MIN_HOLD or abs(self.rotation) < MIN_ROTATION:
            return None
        previous = self.direction
        self.direction = sign
        if previous == sign:
            return None
        if self.clock is not None:
            # A later estimate cannot precede this confirmed direction.
            self.clock = CrossingClock()
        if previous == 0:
            return None
        direction = "left" if sign > 0 else "right"
        if self.clock is None:
            return Transition(self.started, direction, now, self.rotation)
        estimate, method = self.estimate
        return Transition(estimate, direction, now, self.rotation, self.started, method)


def edge_gap(start, end, pauses):
    """Check only continuous active time before the first sample or after the last."""
    for pause, resume in pauses:
        if resume <= start:
            continue
        if pause >= end:
            break
        if pause - start > GAP:
            return True
        start = resume
    return end - start > GAP


def detect(source, stream, timing="threshold", *, long_android=False, deadline=float("inf")):
    require(timing in ("threshold", "zero-crossing"))
    crossing = timing == "zero-crossing"
    use_rate = stream in GYRO_STREAMS.values()
    require(use_rate or stream in ATTITUDES)
    deadline = min(deadline, time.monotonic() + MAX_RUNTIME)
    names = ["gravity", stream] if use_rate else [stream]
    platform, _, duration, pauses, expected = select_with_counts(
        source, names, deadline, long_android=long_android, check_summary=True)
    require(not use_rate or stream == GYRO_STREAMS[platform])
    require(duration is not None and 0 < duration <= MAX_SPAN)
    check_directory(source, deadline, max_bytes=LONG_ANDROID_BYTES if long_android else None)
    detector = Detector(crossing)
    transitions, unavailable = [], []
    last_receipt = 0
    early = missing = gaps = jumps = count = 0
    previous = None

    def skip(start, end):
        if start < end:
            if unavailable and unavailable[-1][1] == start:
                start = unavailable.pop()[0]
            unavailable.append((start, end))
            limit(len(unavailable) <= MAX_EVENTS)

    projection = GravityProjection(platform) if use_rate else None

    def checkpoint():
        limit(time.monotonic() <= deadline)

    # Measured replay yields gravity first on ties for both supported rate streams.
    samples = (replay(source, names, checkpoint=checkpoint) if use_rate else
               attitude_samples(source, stream, checkpoint=checkpoint))
    for rows, sample in enumerate(samples, 1):
        limit(rows <= MAX_ROWS)
        if rows % 1024 == 0:
            limit(time.monotonic() <= deadline)
        now = sample.measured_ns
        # Cover the entire measured-order prefix, including gravity on a tie.
        # Ignore any future row peeked by the merge iterator.
        last_receipt = max(last_receipt, sample.received_ns)
        early += int(sample.received_ns < now)
        missing += sample.missing
        if sample.stream == "gravity":
            gaps += int(sample.gap)
            projection.update(sample)
            continue

        count += 1
        seconds = None
        if previous is None:
            skip(0, now)
            gaps += int(edge_gap(0, now, pauses))
        else:
            before = previous.measured_ns
            gaps += int(sample.gap)
            if not sample.missing and not sample.gap and previous.segment == sample.segment:
                seconds = (now - before) / SECOND
        step = None
        if projection is not None:
            step = projection.integrate(sample, seconds)
            jumps = projection.jumps
        elif seconds is not None:
            step = vertical_step(previous.values, sample.values, seconds)
            jumps += int(step is None)
        if previous is not None:
            if step is None:
                detector = Detector(crossing)
                skip(before, now)
            else:
                event = detector.add(before, now, step)
                if event is not None:
                    transitions.append(replace(event, last_receipt_ns=last_receipt))
                    limit(len(transitions) <= MAX_EVENTS)
        previous = sample

    require(previous is not None)
    if expected:
        require(count == expected[stream])
        if projection is not None:
            require(projection.readings == expected["gravity"])
    skip(previous.measured_ns, duration)
    gaps += int(edge_gap(previous.measured_ns, duration, pauses))
    limit(time.monotonic() <= deadline)
    report = {
        "algorithm": GYRO_VERSION if use_rate else VERSION, "stream": stream,
        "platform": platform, "duration_ns": duration,
        "samples": count, "candidates": len(transitions), "pauses": len(pauses),
        "abstained_ns": sum(b - a for a, b in unavailable),
        "early_receipts": early, "missing_sequences": missing, "gaps": gaps, "jumps": jumps,
        "review": bool(early or missing or gaps or jumps or count < 2),
        "parameters": {
            "filter_seconds": FILTER_SECONDS, "min_rate_rad_s": MIN_RATE,
            "min_rotation_rad": MIN_ROTATION, "min_hold_ns": MIN_HOLD, "reset_ns": RESET_AFTER,
            "max_rate_rad_s": MAX_RATE, "max_step_rad": MAX_STEP, "max_gap_ns": GAP,
        },
    }
    if projection is not None:
        projection.describe(report)
    if crossing:
        report["algorithm"] = "gravity-rate-crossing-v1" if use_rate else "vertical-crossing-v1"
        report["timing"] = timing
        report["parameters"].update(max_bracket_ns=CrossingClock.MAX_BRACKET,
                                    max_crossing_age_ns=CrossingClock.MAX_AGE,
                                    zero_rate_rad_s=CrossingClock.ZERO_RATE)
        counts = {}
        for event in transitions:
            counts[event.method] = counts.get(event.method, 0) + 1
        report["timing_counts"] = counts
    return report, transitions, unavailable


def table(header, rows):
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue()


def save(directory, report, transitions, unavailable):
    predictions = table(("time_ns", "direction"), ((e.time_ns, e.direction) for e in transitions))
    header = ("time_ns", "direction", "confirmed_ns", "rotation_rad")
    extended = report.get("timing") == "zero-crossing"
    if extended:
        header += ("threshold_ns", "timing_method")
    details = table(header, ((e.time_ns, e.direction, e.confirmed_ns, e.rotation_rad)
                             + ((e.threshold_ns, e.method) if extended else ()) for e in transitions))
    abstentions = table(("start_ns", "end_ns"), unavailable)
    payload = json.dumps(report, sort_keys=True, allow_nan=False)
    save_report(directory, payload, (("predictions.csv", predictions), ("details.csv", details),
                                     ("unavailable.csv", abstentions)))
    return payload


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--stream", required=True, choices=sorted(ATTITUDES | set(GYRO_STREAMS.values())),
                        help="An attitude stream, or gyroscope / rotation-rate paired with gravity")
    parser.add_argument("--timing", choices=("threshold", "zero-crossing"), default="threshold",
                        help="Estimate a sign change or keep the start of sustained rotation (default)")
    parser.add_argument("--output", type=Path, required=True, help="New private directory")
    parser.add_argument("--long-android", action="store_true", help="Allow a larger standard Android ZIP")
    args = parser.parse_args(argv)
    try:
        if args.long_android:
            require(args.archive.is_file())
        with args.archive.open("rb") as source:
            if args.long_android:
                before = identity(snapshot(args.archive, source))
            report, transitions, unavailable = detect(source, args.stream, args.timing,
                                                       long_android=args.long_android)
            if args.long_android:
                require(identity(snapshot(args.archive, source)) == before)
        print(save(args.output, report, transitions, unavailable))
        return int(report["review"])
    except TimelineError as error:
        print("Cannot estimate turns.", error, file=sys.stderr)
    except LimitError:
        print("Cannot estimate turns. Processing limit exceeded.", file=sys.stderr)
    except FileExistsError:
        print("Choose a new output directory.", file=sys.stderr)
    except (BadZipFile, OSError, ValueError, TypeError, KeyError, csv.Error, RuntimeError,
            EOFError, OverflowError, zlib.error):
        print("Check the recording, selected motion streams and output location.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
