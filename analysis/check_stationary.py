"""Summarize two independent channels from a user-selected stationary interval offline."""
import json
import math
from pathlib import Path
import sys
import time

from check_quarter_turn import MAX_DELAY, MAX_GAP, open_window, window_samples
from private_args import PrivateParser
from replay import ANDROID
from session_quality import identity, require, snapshot
from verify_backup import READ_ERRORS
from waveform import limit, seconds


class Channel:
    def __init__(self):
        self.count = self.missing = self.early = self.late = 0
        self.first = self.last = self.largest = None
        self.mean = [0.0] * 3
        self.scatter = self.energy = self.peak = 0.0

    def add(self, sample):
        stamp = sample.measured_ns
        if self.last is None:
            self.first = stamp
        else:
            self.largest = max(self.largest or 0, stamp - self.last)
            self.missing += sample.missing
        self.last = stamp
        delay = sample.received_ns - stamp
        self.early += int(delay < 0)
        self.late += int(delay > MAX_DELAY)
        self.count += 1
        # Welford's update accumulates the sum of squared distances to the vector mean.
        for axis, value in enumerate(sample.values):
            delta = value - self.mean[axis]
            self.mean[axis] += delta / self.count
            self.scatter += delta * (value - self.mean[axis])
        speed = math.hypot(*sample.values)
        self.energy += speed * speed
        self.peak = max(self.peak, speed)

    def coverage(self, start, stop):
        lead = self.first - start if self.count else None
        tail = stop - self.last if self.count else None
        issues = []
        if self.count < 2:
            issues.append("too_few_measurements")
        if self.count and max(lead, tail) > MAX_GAP:
            issues.append("uncovered_edge")
        if self.largest is not None and self.largest > MAX_GAP:
            issues.append("sparse")
        if self.missing:
            issues.append("missing_sequences")
        if self.early or self.late:
            issues.append("receipt_time")
        return {"measurements": self.count, "leading_ns": lead, "trailing_ns": tail,
                "longest_interval_ns": self.largest, "missing_sequences": self.missing,
                "early_receipts": self.early, "late_receipts": self.late, "issues": issues}


def inspect(source, window):
    require(window is not None)
    deadline = time.monotonic() + 240
    platform, names, bounds, warnings, recording_warnings = open_window(source, window, deadline)
    gravity, rate = Channel(), Channel()
    channels = dict(zip(names, (gravity, rate)))
    for sample in window_samples(source, names, bounds, deadline):
        channels[sample.stream].add(sample)
    limit(time.monotonic() <= deadline)
    coverage = {name: channel.coverage(*bounds) for name, channel in channels.items()}
    summary = None
    if not warnings and not any(c["issues"] for c in coverage.values()):
        summary = {
            "mean_gravity_xyz_m_s2": gravity.mean,
            "mean_gravity_magnitude_m_s2": math.hypot(*gravity.mean),
            "gravity_rms_deviation_m_s2": math.sqrt(max(0.0, gravity.scatter) / gravity.count),
            "angular_speed_rms_rad_s": math.sqrt(rate.energy / rate.count),
            "angular_speed_max_rad_s": rate.peak,
        }
    return {"method": "stationary-window-v1", "platform": "Android" if platform == ANDROID else "iOS",
            "window_duration_ns": bounds[1] - bounds[0], "coverage": coverage, "summary": summary,
            "window_issues": sorted(warnings), "recording_issues": sorted(recording_warnings)}


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--window", required=True, nargs=2, type=seconds, metavar=("START_S", "END_S"),
                        help="Closed interval up to 30 seconds, in elapsed recording time.")
    args = parser.parse_args(argv)
    try:
        require(args.archive.is_file())
        with args.archive.open("rb") as source:
            before = identity(snapshot(args.archive, source))
            result = inspect(source, args.window)
            require(before == identity(snapshot(args.archive, source)))
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return int(result["summary"] is None or bool(result["recording_issues"]))
    except READ_ERRORS:
        print("Cannot summarize this interval. Check the completed ZIP and the selected window.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
