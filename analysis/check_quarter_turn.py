"""Check one stationary-to-stationary quarter turn about the vertical, viewed from above."""
import json
import math
from pathlib import Path
import sys
import time
from zipfile import ZipFile

import check_attitude
from private_args import PrivateParser
from replay import ANDROID, IOS, checked_session, inverse, multiply, replay
from session_quality import SECOND, number, read_csv, read_json, recording_plan, require, timeline
from turn_candidates import GravityProjection, GYRO_STREAMS
from verify_backup import READ_ERRORS, identity, snapshot
from waveform import MAX_SPAN, check_directory, limit, seconds


DIRECTIONS = {"clockwise": -1, "counterclockwise": 1}
MAX_ROWS = 24_000
MAX_SOURCE_ROWS = 4_000_000
MAX_GAP = SECOND // 10
MAX_DELAY = SECOND // 4
STILL = SECOND // 2
MAX_STILL_RATE = 0.12
MIN_ACTIVE_DEG = 60
MAX_TILT_DEG = 10
MAX_ERROR_DEG = 15
MAX_RETURN_DEG = 8
MAX_SIDE_DEG = 15


def check_record(archive, deadline, window=None):
    ceiling = 4 * 1024**3 if window is not None else 64 * 1024**2
    limit(sum(item.file_size for item in archive.infolist()) <= ceiling)
    meta, end, duration, active, frames = checked_session(archive)
    platform = meta["source"]
    require((platform == ANDROID and meta["schema"] in (1, 4)) or
            (platform == IOS and meta["schema"] in (2, 8)))
    require(duration is not None and 0 < duration <= MAX_SPAN)
    start, stop = (0, duration) if window is None else window
    require(type(start) is int and type(stop) is int)
    require(0 <= start < stop <= duration and stop - start <= 30 * SECOND)
    names = ("gravity", GYRO_STREAMS[platform])
    require(set(names) <= active)
    warnings, recording_warnings = set(), set()
    if platform == ANDROID:
        issues = set()
        require("events.csv" in archive.namelist())
        _, pauses = timeline(archive, end, issues)
        require(recording_plan(pauses, duration, meta["requested_hz"], active, end, issues,
                               projected=meta["schema"] == 4))
        segment = pauses.segment(start, start)
        if segment is None or segment != pauses.segment(stop, stop):
            warnings.add("paused")
        if meta["schema"] == 1:
            quality = read_json(archive, "recording-quality.json")
            counts = {name: quality[name]["count"] for name in active}
            require(all(type(n) is int and n >= 0 for n in counts.values()))
            require(type(end["samples"]) is int and sum(counts.values()) == end["samples"])
        else:
            counts = end["stream_counts"]
    else:
        counts = {name: frames for name in names}
        if end.get("timing_warnings") or end.get("excluded_before_start"):
            recording_warnings.add("reported_timing")
    limit(sum(counts[name] for name in names) <= (MAX_SOURCE_ROWS if window is not None else MAX_ROWS))
    selected = 0
    for name in names:
        rows = 0
        columns = {"status", "accuracy"} if platform == ANDROID else {"status"}
        columns.add("session_elapsed_ns")
        for rows, row in enumerate(read_csv(archive, name + ".csv", columns), 1):
            require(rows <= counts[name])
            if rows % 512 == 0:
                limit(time.monotonic() <= deadline)
            if not start <= number(row["session_elapsed_ns"]) <= stop:
                continue
            selected += 1
            limit(selected <= MAX_ROWS)
            if row["status"] != "ok":
                warnings.add("reported_timing")
            if platform == ANDROID and row["accuracy"] not in {"1", "2", "3"}:
                warnings.add("sensor_accuracy")
        require(rows == counts[name] and rows > 0)
    return platform, names, (start, stop), warnings, recording_warnings


def open_window(source, window, deadline):
    check_directory(source, deadline, max_bytes=2 * 1024**3 if window is not None else 32 * 1024**2)
    with ZipFile(source) as archive:
        return check_record(archive, deadline, window)


def window_samples(source, names, bounds, deadline):
    """Check both complete streams but yield only measurements in the closed window."""
    start, stop = bounds
    selected = 0
    for i, sample in enumerate(replay(source, names, checkpoint=lambda: limit(time.monotonic() <= deadline)), 1):
        limit(i <= MAX_SOURCE_ROWS)
        if i % 512 == 0:
            limit(time.monotonic() <= deadline)
        t = sample.measured_ns
        if not start <= t <= stop:
            continue
        selected += 1
        limit(selected <= MAX_ROWS)
        yield sample


def iphone_samples(source, bounds, deadline, poses):
    """Check complete frames, retaining only the bounded poses used with these exact rates."""
    start, stop = bounds
    with ZipFile(source) as archive:
        meta, end, duration, active, frames = checked_session(archive)
        check_attitude.timing_counts(end, frames)
        limit(frames * len(active) <= MAX_SOURCE_ROWS)
        for quat, gravity, angular, _ in check_attitude.native_frames(archive, meta, duration, frames, deadline):
            if start <= quat.measured_ns <= stop:
                limit((len(poses) + 1) * len(active) <= MAX_ROWS)
                poses.append((quat.measured_ns, quat.values))
                yield gravity
                yield angular


def motion(source, names, bounds, platform, deadline, warnings, poses=None):
    start, stop = bounds
    projection = GravityProjection(platform)
    previous = {}
    start_up = None
    tilt = 0.0
    pairs = []
    samples = (window_samples(source, names, bounds, deadline) if poses is None
               else iphone_samples(source, bounds, deadline, poses))
    for sample in samples:
        t = sample.measured_ns
        interval = None if sample.stream not in previous else t - previous[sample.stream]
        if sample.missing or (interval is not None and interval > MAX_GAP):
            warnings.add("missing_or_sparse")
        if not 0 <= sample.received_ns - t <= MAX_DELAY:
            warnings.add("receipt_time")
        previous[sample.stream] = t
        if sample.stream == "gravity":
            projection.update(sample)
            if projection.up is None:
                warnings.add("gravity_magnitude")
            else:
                if start_up is None:
                    start_up = projection.up
                dot = sum(a * b for a, b in zip(start_up, projection.up))
                tilt = max(tilt, math.degrees(math.acos(max(-1, min(1, dot)))))
            continue
        # Either Android stream can start first. Only trim unmatched leading samples.
        if projection.gravity is None:
            if math.hypot(*sample.values) > MAX_STILL_RATE:
                warnings.add("movement_before_gravity")
            continue
        step = projection.integrate(sample, interval / SECOND if interval is not None else None)
        if projection.previous is None or (step is None and pairs):
            warnings.add("unpaired_or_excessive_rate")
            continue
        vertical, speed = projection.previous
        lateral = math.sqrt(max(0, speed * speed - vertical * vertical))
        pairs.append((t, vertical, speed, lateral))
    if (len(pairs) < 2 or pairs[0][0] - start > STILL or stop - pairs[-1][0] > STILL or
            pairs[-1][0] - pairs[0][0] < 3 * SECOND):
        warnings.add("short_coverage")
    return pairs, tilt


def half_rotation(steps, total):
    """Interpolate within a single active run using the same linear rates as trapezoidal integration."""
    if not steps or any(a[1] != b[0] for a, b in zip(steps, steps[1:])):
        return None
    target = total / 2
    accumulated = 0.0
    for start, stop, u, v, delta in steps:
        if accumulated + delta >= target:
            # At a fraction p of the interval's angle, the squared rate is
            # (1-p)*u² + p*v². Use the average rate up to that point.
            p = min(1.0, max(0.0, (target - accumulated) / delta))
            rate = math.sqrt((1 - p) * u * u + p * v * v)
            fraction = p * (u + v) / (u + rate)
            ns = start + round(fraction * (stop - start))
            return {"elapsed_s": f"{ns // SECOND}.{ns % SECOND:09d}",
                    "left_ns": start, "right_ns": stop, "interval_ns": stop - start}
        accumulated += delta
    return None


def summarize(pairs, tilt, sign, suggest_anchor=False):
    start, stop = pairs[0][0], pairs[-1][0]
    edge_speed = max(speed for t, _, speed, _ in pairs if t <= start + STILL or t >= stop - STILL)
    steps = []
    angle = back = side = active = 0.0
    for left, right in zip(pairs, pairs[1:]):
        dt = (right[0] - left[0]) / SECOND
        delta = (left[1] + right[1]) * dt / 2
        angle += delta
        # Count only intervals bounded by two moving samples inside the turn.
        if (start + STILL < left[0] and right[0] < stop - STILL and
                min(sign * left[1], sign * right[1]) > MAX_STILL_RATE):
            active += sign * delta
            if suggest_anchor:
                steps.append((left[0], right[0], sign * left[1], sign * right[1], sign * delta))
        back += (max(0, -sign * left[1]) + max(0, -sign * right[1])) * dt / 2
        side += (left[3] + right[3]) * dt / 2
    active_radians = active
    angle, back, side, active = map(math.degrees, (angle, back, side, active))
    error = abs(angle - sign * 90)
    flags = {
        "not_still": edge_speed > MAX_STILL_RATE,
        "weak_turn": active < MIN_ACTIVE_DEG,
        "changing_tilt": tilt > MAX_TILT_DEG,
        "off_axis": side > MAX_SIDE_DEG,
        "opposite_motion": back > MAX_RETURN_DEG,
        "angle_error": error > MAX_ERROR_DEG,
    }
    result = {
        "status": "review" if any(flags.values()) else "consistent",
        "reasons": sorted(key for key, flag in flags.items() if flag),
        "vertical_deg": round(angle, 2), "absolute_error_deg": round(error, 2),
        "active_deg": round(active, 2),
        "opposite_deg": round(back, 2), "off_axis_deg": round(side, 2),
        "max_tilt_change_deg": round(tilt, 2), "peak_edge_rad_s": round(edge_speed, 4),
    }
    if suggest_anchor and result["status"] == "consistent":
        candidate = half_rotation(steps, active_radians)
        if candidate is not None:
            result["anchor_candidate"] = candidate
    return result


def attitude_comparison(poses, sign):
    """Compare both interpretations with the observer's direction. Never select a convention."""
    comparisons = {}
    angle_matches = 0
    plausible = False
    start, stop = poses[0][0], poses[-1][0]
    for convention in (check_attitude.DEVICE, check_attitude.REFERENCE):
        vertical = side = opposite = 0.0
        previous = None
        for t, q in poses:
            current = q if convention == check_attitude.DEVICE else inverse(q)
            if previous is not None:
                last, before = previous
                # Left multiplication expresses each step in the fixed reference axes.
                step = check_attitude.shortest_vector(multiply(current, inverse(before)))
                dt = (t - last) / SECOND
                angle = math.hypot(*step)
                if angle > min(check_attitude.MAX_STEP, dt * check_attitude.MAX_RATE):
                    return {"status": "insufficient", "reasons": ["attitude_jump"]}
                if (t <= start + STILL or last >= stop - STILL) and angle > dt * MAX_STILL_RATE:
                    return {"status": "insufficient", "reasons": ["attitude_not_still"]}
                vertical += step[2]
                side += math.hypot(*step[:2])
                opposite += max(0, -sign * step[2])
            previous = t, current
        vertical, side, opposite = map(math.degrees, (vertical, side, opposite))
        error = abs(vertical - sign * 90)
        if error <= MAX_ERROR_DEG:
            angle_matches += 1
            if side <= MAX_SIDE_DEG and opposite <= MAX_RETURN_DEG:
                plausible = True
        comparisons[convention] = {"vertical_deg": round(vertical, 2), "absolute_error_deg": round(error, 2),
                                   "off_axis_deg": round(side, 2), "opposite_deg": round(opposite, 2)}
    # With the phone nearly upside down, even the inverse can agree with the observed angle.
    reasons = ["ambiguous"] if angle_matches == 2 else ([] if plausible else ["no_match"])
    return {"comparisons": comparisons, "status": "review" if reasons else "compared", "reasons": reasons}


def inspect(source, direction, *, suggest_anchor=False, window=None, compare_attitude=False):
    require(direction in DIRECTIONS)
    deadline = time.monotonic() + (240 if window is not None else 30)
    platform, names, bounds, warnings, recording_warnings = open_window(source, window, deadline)
    warnings.update(recording_warnings)
    require(not compare_attitude or platform == IOS)
    poses = [] if compare_attitude else None
    pairs, tilt = motion(source, names, bounds, platform, deadline, warnings, poses)
    limit(time.monotonic() <= deadline)
    result = {"method": "vertical-quarter-v1", "rate": names[1], "expected": direction,
              "paired_rates": len(pairs)}
    if window is not None:
        result["window_duration_ns"] = bounds[1] - bounds[0]
    if warnings:
        result.update(status="insufficient", reasons=sorted(warnings))
    else:
        result.update(summarize(pairs, tilt, DIRECTIONS[direction], suggest_anchor))
    if compare_attitude:
        result["attitude"] = (attitude_comparison(poses, DIRECTIONS[direction])
                              if result["status"] == "consistent" else
                              {"status": "insufficient", "reasons": ["check_reference_motion"]})
    limit(time.monotonic() <= deadline)
    return result


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--direction", required=True, choices=DIRECTIONS)
    parser.add_argument("--window", nargs=2, type=seconds, metavar=("START_S", "END_S"),
                        help="Check a closed interval up to 30 s long using elapsed session seconds.")
    parser.add_argument("--suggest-anchor", action="store_true",
                        help="Show a possible elapsed time for comparing one continuous turn manually.")
    parser.add_argument("--compare-attitude", action="store_true",
                        help="Compare both iPhone quaternion conventions with the observed turn.")
    args = parser.parse_args(argv)
    try:
        require(args.archive.is_file())
        with args.archive.open("rb") as source:
            before = identity(snapshot(args.archive, source))
            result = inspect(source, args.direction, suggest_anchor=args.suggest_anchor, window=args.window,
                             compare_attitude=args.compare_attitude)
            require(before == identity(snapshot(args.archive, source)))
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
        return int(result["status"] != "consistent" or
                   (args.compare_attitude and result["attitude"]["status"] != "compared"))
    except READ_ERRORS:
        print("Cannot check this recording. Check the completed ZIP and the selected interval.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
