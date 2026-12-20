"""Offline candidates for changes in the phone's rotation about the vertical."""
import argparse
import csv
from dataclasses import dataclass
import io
import json
import math
from pathlib import Path
import sys
import time
from zipfile import BadZipFile
import zlib

from replay import ATTITUDES, TimelineError, attitude_samples, inverse, multiply
from session_quality import GAP, SECOND, require
from waveform import (MAX_ROWS, MAX_RUNTIME, MAX_SPAN, LimitError, check_directory,
                      limit, save_report, select)


VERSION = "vertical-v1"
FILTER_SECONDS = 0.055
MIN_RATE = 0.15
MIN_ROTATION = 0.12
MIN_HOLD = 200_000_000
RESET_AFTER = 500_000_000
MAX_RATE = 8.0
MAX_STEP = 1.2
MAX_EVENTS = 50_000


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


class Detector:
    def __init__(self):
        self.rate = 0.0
        self.direction = self.pending = 0
        self.started = self.last_motion = 0
        self.rotation = 0.0

    def add(self, before, now, step):
        seconds = (now - before) / SECOND
        self.rate += -math.expm1(-seconds / FILTER_SECONDS) * (step / seconds - self.rate)
        if abs(self.rate) < MIN_RATE:
            self.pending = 0
            if now - self.last_motion >= RESET_AFTER:
                self.direction = 0
            return None

        sign = 1 if self.rate > 0 else -1
        self.last_motion = now
        if self.pending != sign:
            self.pending = sign
            self.started = before
            self.rotation = 0.0
        self.rotation += self.rate * seconds
        if now - self.started < MIN_HOLD or abs(self.rotation) < MIN_ROTATION:
            return None
        previous = self.direction
        self.direction = sign
        if previous == 0 or previous == sign:
            return None
        return Transition(self.started, "left" if sign > 0 else "right", now, self.rotation)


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


def detect(source, stream):
    require(stream in ATTITUDES)
    deadline = time.monotonic() + MAX_RUNTIME
    platform, _, duration, pauses = select(source, [stream], deadline)
    require(duration is not None and 0 < duration <= MAX_SPAN)
    check_directory(source, deadline)
    detector = Detector()
    transitions, unavailable = [], []
    early = missing = gaps = jumps = 0
    previous = None

    def skip(start, end):
        if start < end:
            if unavailable and unavailable[-1][1] == start:
                start = unavailable.pop()[0]
            unavailable.append((start, end))
            limit(len(unavailable) <= MAX_EVENTS)

    for count, sample in enumerate(attitude_samples(source, stream), 1):
        limit(count <= MAX_ROWS)
        if count % 1024 == 0:
            limit(time.monotonic() <= deadline)
        now = sample.measured_ns
        early += int(sample.received_ns < now)
        missing += sample.missing
        if previous is None:
            skip(0, now)
            gaps += int(edge_gap(0, now, pauses))
        else:
            before = previous.measured_ns
            step = None
            gaps += int(sample.gap)
            if not sample.missing and not sample.gap and previous.segment == sample.segment:
                step = vertical_step(previous.values, sample.values, (now - before) / SECOND)
                jumps += int(step is None)
            if step is None:
                detector = Detector()
                skip(before, now)
            else:
                event = detector.add(before, now, step)
                if event is not None:
                    transitions.append(event)
                    limit(len(transitions) <= MAX_EVENTS)
        previous = sample

    require(previous is not None)
    skip(previous.measured_ns, duration)
    gaps += int(edge_gap(previous.measured_ns, duration, pauses))
    limit(time.monotonic() <= deadline)
    report = {
        "algorithm": VERSION, "stream": stream, "platform": platform, "duration_ns": duration,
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
    return report, transitions, unavailable


def table(header, rows):
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue()


def save(directory, report, transitions, unavailable):
    predictions = table(("time_ns", "direction"), ((e.time_ns, e.direction) for e in transitions))
    details = table(("time_ns", "direction", "confirmed_ns", "rotation_rad"),
                    ((e.time_ns, e.direction, e.confirmed_ns, e.rotation_rad) for e in transitions))
    abstentions = table(("start_ns", "end_ns"), unavailable)
    payload = json.dumps(report, sort_keys=True, allow_nan=False)
    save_report(directory, payload, (("predictions.csv", predictions), ("details.csv", details),
                                     ("unavailable.csv", abstentions)))
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--stream", required=True, choices=sorted(ATTITUDES))
    parser.add_argument("--output", type=Path, required=True, help="New private directory")
    args = parser.parse_args(argv)
    try:
        with args.archive.open("rb") as source:
            report, transitions, unavailable = detect(source, args.stream)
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
        print("Check the recording, selected attitude stream and output location.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
