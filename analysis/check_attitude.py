"""Compare both iPhone quaternion conventions. No recording is changed or selected."""
from array import array
import csv
import json
import math
from pathlib import Path
import sys
import time
from zipfile import BadZipFile, ZipFile
import zlib

from private_args import PrivateParser
from replay import G, checked_frames, checked_session, decode_stream, inverse, multiply
from session_quality import GAP, SECOND, require
from waveform import (MAX_EXPANDED, MAX_ROWS, MAX_RUNTIME, MAX_SPAN,
                      LimitError, check_directory, limit)


DEVICE = "device_to_reference"
REFERENCE = "reference_to_device"
MIN_RATE = 0.25
MAX_RATE = 8.0
MAX_STEP = 1.2
MIN_MOVEMENT_NS = 600_000_000
MIN_ANGLE = 0.8
MIN_SPREAD = 0.15
MIN_TILT = 10.0
FLAGS = {"early_receipt", "reversed", "duplicate", "receipt_reversed", "gap"}


def normalized(v):
    norm = math.hypot(*v)
    return tuple(x / norm for x in v)


def inclination(v):
    return math.degrees(math.atan2(math.hypot(v[0], v[1]), v[2]))


def rotation_vector(before, after):
    """Express the shortest step in the earlier device's axes."""
    return shortest_vector(multiply(inverse(before), after))


def shortest_vector(delta):
    """Convert a relative quaternion to radians without treating q and -q as different poses."""
    x, y, z, w = delta
    sine = math.hypot(x, y, z)
    if not sine:
        return (0.0, 0.0, 0.0)
    angle = 2 * math.atan2(sine, abs(w))
    return tuple(v * (-angle if w < 0 else angle) / sine for v in (x, y, z))


def statistics(values):
    if not values:
        return {"count": 0, "median": None, "p95": None, "rms": None}
    ordered = sorted(values)
    n = len(ordered)
    return {"count": n, "median": (ordered[(n - 1) // 2] + ordered[n // 2]) / 2,
            "p95": ordered[math.ceil(n * 0.95) - 1],
            "rms": math.sqrt(math.fsum(v * v for v in values) / n)}


class Comparison:
    def __init__(self):
        self.gravity = array("d")
        self.rates = array("d")

    def observe_up(self, orientation, up):
        rotated = multiply(multiply(orientation, (*up, 0)), inverse(orientation))
        self.gravity.append(inclination(rotated))

    def observe_rate(self, before, after, rate, seconds):
        step = rotation_vector(before, after)
        self.rates.append(math.dist(rate, (v / seconds for v in step)))

    def report(self):
        return {"gravity_error_deg": statistics(self.gravity),
                "moving_rate_error_rad_s": statistics(self.rates)}


class Motion:
    """Angle-weighted device-axis scatter. Reversing one axis gives no spread."""

    def __init__(self):
        self.matrix = [0.0] * 9
        self.duration = 0
        self.angle = 0.0

    def observe(self, rate, elapsed):
        angle = math.hypot(*rate) * elapsed / SECOND
        axis = normalized(rate)
        self.duration += elapsed
        self.angle += angle
        for i, v in enumerate(axis):
            for j, w in enumerate(axis):
                self.matrix[i * 3 + j] += angle * v * w

    @property
    def spread(self):
        if not self.angle:
            return None
        return max(0.0, 1.0 - math.fsum((v / self.angle) ** 2 for v in self.matrix))


def native_frames(archive, metadata, duration, count, deadline):
    """Validate the four synchronized iPhone channels without assuming a transform direction."""
    require(metadata["schema"] in (2, 8) and metadata["attitude_frame"] == "xArbitraryZVertical")
    require(metadata["attitude_direction"] in (DEVICE, REFERENCE, "unknown"))
    names = ("attitude", "gravity", "rotation-rate", "linear-acceleration")
    sources = [decode_stream(archive, metadata, name, duration, count, diagnose_ios=True)
               for name in names]
    for quat, gravity, angular, linear in checked_frames(sources, count):
        if quat.sequence % 1024 == 0:
            limit(time.monotonic() <= deadline)
        require(quat.status == gravity.status == angular.status == linear.status)
        flags = quat.status.split("|")
        require(quat.status == "ok" or (len(flags) == len(set(flags)) and set(flags) <= FLAGS))
        yield quat, gravity, angular, flags


def timing_counts(end, count):
    excluded = end.get("excluded_before_start", 0)
    warnings = end.get("timing_warnings", 0)
    require(type(excluded) is int and 0 <= excluded <= MAX_ROWS)
    require(type(warnings) is int and 0 <= warnings <= count + excluded)
    return excluded, warnings


def inspect(archive, deadline):
    limit(sum(member.file_size for member in archive.infolist()) <= MAX_EXPANDED)
    metadata, end, duration, active, count = checked_session(archive)
    require(metadata["schema"] in (2, 8))
    limit(duration <= MAX_SPAN and count * len(active) <= MAX_ROWS)
    excluded, warnings = timing_counts(end, count)
    forward, reverse = Comparison(), Comparison()
    motion = Motion()
    previous = None
    gaps = flagged = early = invalid = discarded = 0
    last_ns = None
    peak_tilt = 0.0
    for quat, gravity, angular, flags in native_frames(archive, metadata, duration, count, deadline):
        now = quat.measured_ns
        is_early = quat.received_ns < now
        flagged += int(quat.status != "ok")
        early += int(is_early)
        gaps += int(quat.gap or (last_ns is None and now > GAP))
        last_ns = now
        speed = math.hypot(*angular.values)
        valid = 0.8 * G <= math.hypot(*gravity.values) <= 1.2 * G and speed <= MAX_RATE
        invalid += int(not valid)
        if not valid or is_early or any(f not in ("ok", "gap") for f in flags):
            previous = None
            continue
        q = quat.values
        up = normalized(gravity.values)
        tilt = math.degrees(math.atan2(math.hypot(up[0], up[1]), abs(up[2])))
        peak_tilt = max(peak_tilt, tilt)
        forward.observe_up(q, up)
        reverse.observe_up(inverse(q), up)
        if previous is not None and not quat.gap and "gap" not in flags:
            t0, q0, r0 = previous
            elapsed = now - t0
            seconds = elapsed / SECOND
            average = tuple((a + b) / 2 for a, b in zip(r0, angular.values))
            step = math.hypot(*rotation_vector(q0, q))
            if step > min(MAX_STEP, MAX_RATE * seconds):
                discarded += 1
            elif math.hypot(*average) >= MIN_RATE:
                motion.observe(average, elapsed)
                forward.observe_rate(q0, q, average, seconds)
                reverse.observe_rate(inverse(q0), inverse(q), average, seconds)
        previous = now, q, angular.values
    gaps += int(duration - last_ns > GAP)
    issues = []
    if excluded or warnings or flagged or gaps or early or discarded or invalid:
        issues.append("check_timing_or_samples")
    if motion.duration < MIN_MOVEMENT_NS or motion.angle < MIN_ANGLE:
        issues.append("limited_motion")
    if motion.spread is None or motion.spread < MIN_SPREAD:
        issues.append("limited_axis_variation")
    if peak_tilt < MIN_TILT:
        issues.append("limited_tilt")
    results = {DEVICE: forward.report(), REFERENCE: reverse.report()}
    # Flat or frozen attitude can give indistinguishable errors despite changing rate readings.
    if all(results[DEVICE][channel]["count"] and
           math.isclose(results[DEVICE][channel]["rms"], results[REFERENCE][channel]["rms"],
                        abs_tol=1e-9) for channel in results[DEVICE]):
        issues.append("indistinguishable_errors")
    limit(time.monotonic() <= deadline)
    return {"format": 1, "frames": count, "duration_ns": duration, "excluded_before_start": excluded,
            "timing_warnings": warnings, "flagged_frames": flagged, "early_receipts": early,
            "invalid_frames": invalid, "gaps": gaps, "rejected_steps": discarded,
            "moving_ns": motion.duration, "motion_rad": motion.angle,
            "axis_spread": motion.spread, "max_tilt_from_vertical_deg": peak_tilt,
            "issues": issues, "comparisons": results}


def compare(source):
    deadline = time.monotonic() + MAX_RUNTIME
    check_directory(source, deadline)
    with ZipFile(source) as archive:
        return inspect(archive, deadline)


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.archive.open("rb") as source:
            report = compare(source)
        print(json.dumps(report, sort_keys=True, allow_nan=False))
        return int(bool(report["issues"]))
    except LimitError:
        print("The recording exceeds a processing limit.", file=sys.stderr)
    except (BadZipFile, OSError, ValueError, TypeError, KeyError, csv.Error, RuntimeError,
            EOFError, OverflowError, zlib.error):
        print("Check the iPhone recording, frame timing and export format.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
