"""Check one stationary-to-stationary quarter turn about the vertical, viewed from above."""
import json
import math
from pathlib import Path
import sys
import time
from zipfile import ZipFile

import check_attitude
from private_args import PrivateParser
from replay import ANDROID, IOS, attitude_samples, checked_session, inverse, multiply, replay
from session_quality import SECOND, number, read_csv, read_json, recording_plan, require, timeline
from turn_candidates import GravityProjection, GYRO_STREAMS
from verify_backup import READ_ERRORS, identity, snapshot
from waveform import MAX_SPAN, check_directory, limit, seconds


DIRECTIONS = {"clockwise": -1, "counterclockwise": 1}
ANDROID_ROTATIONS = ("rotation-vector", "game-rotation-vector")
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


def check_record(archive, deadline, window=None, *, rotation_warnings=None):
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
    selected_names = names
    if rotation_warnings is not None:
        require(platform == ANDROID and meta["schema"] == 1)
        selected_names += ANDROID_ROTATIONS
    require(set(selected_names) <= active)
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
    limit(sum(counts[name] for name in selected_names) <= (MAX_SOURCE_ROWS if window is not None else MAX_ROWS))
    selected = 0
    for name in selected_names:
        issues = warnings if name in names else rotation_warnings[name]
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
                issues.add("reported_timing")
            if platform == ANDROID and row["accuracy"] not in {"1", "2", "3"}:
                issues.add("sensor_accuracy")
        require(rows == counts[name] and rows > 0)
    return platform, names, (start, stop), warnings, recording_warnings


def open_window(source, window, deadline, *, rotation_warnings=None):
    check_directory(source, deadline, max_bytes=2 * 1024**3 if window is not None else 32 * 1024**2)
    with ZipFile(source) as archive:
        return check_record(archive, deadline, window, rotation_warnings=rotation_warnings)


def window_samples(source, names, bounds, deadline):
    samples = replay(source, names, checkpoint=lambda: limit(time.monotonic() <= deadline))
    yield from selected_samples(samples, bounds, deadline)


def selected_samples(samples, bounds, deadline):
    """Check complete streams but yield only measurements in the closed window."""
    start, stop = bounds
    selected = 0
    for i, sample in enumerate(samples, 1):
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


def check_timing(sample, interval, warnings):
    if sample.missing or (interval is not None and interval > MAX_GAP):
        warnings.add("missing_or_sparse")
    if not 0 <= sample.received_ns - sample.measured_ns <= MAX_DELAY:
        warnings.add("receipt_time")


def check_coverage(rows, bounds, warnings):
    start, stop = bounds
    if (len(rows) < 2 or rows[0][0] - start > STILL or stop - rows[-1][0] > STILL or
            rows[-1][0] - rows[0][0] < 3 * SECOND):
        warnings.add("short_coverage")


def motion(source, names, bounds, platform, deadline, warnings, poses=None):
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
        check_timing(sample, interval, warnings)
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
    check_coverage(pairs, bounds, warnings)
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


def summarize(pairs, tilt, sign, suggest_anchor=False, *, active_ranges=None):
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
            if active_ranges is not None:
                if active_ranges and active_ranges[-1][1] == left[0]:
                    active_ranges[-1] = (active_ranges[-1][0], right[0])
                else:
                    active_ranges.append((left[0], right[0]))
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


def rotation_change(poses, sign, convention, *, vertical_steps=None):
    """Accumulate shortest steps about the fixed reference axes, never the initial phone axes."""
    start, stop = poses[0][0], poses[-1][0]
    vertical = side = opposite = 0.0
    previous = None
    for t, q in poses:
        current = q if convention == check_attitude.DEVICE else inverse(q)
        if previous is not None:
            last, before = previous
            step = check_attitude.shortest_vector(multiply(current, inverse(before)))
            dt = (t - last) / SECOND
            angle = math.hypot(*step)
            if angle > min(check_attitude.MAX_STEP, dt * check_attitude.MAX_RATE):
                return None, "attitude_jump"
            if (t <= start + STILL or last >= stop - STILL) and angle > dt * MAX_STILL_RATE:
                return None, "attitude_not_still"
            vertical += step[2]
            if vertical_steps is not None:
                vertical_steps.append((last, t, step[2]))
            side += math.hypot(*step[:2])
            opposite += max(0, -sign * step[2])
        previous = t, current
    vertical, side, opposite = map(math.degrees, (vertical, side, opposite))
    return (vertical, abs(vertical - sign * 90), side, opposite), None


def rotation_angles(angles):
    vertical, error, side, opposite = angles
    return {"vertical_deg": round(vertical, 2), "absolute_error_deg": round(error, 2),
            "off_axis_deg": round(side, 2), "opposite_deg": round(opposite, 2)}


def attitude_comparison(poses, sign):
    """Compare both interpretations with the observer's direction. Never select a convention."""
    comparisons = {}
    angle_matches = 0
    plausible = False
    for convention in (check_attitude.DEVICE, check_attitude.REFERENCE):
        angles, failure = rotation_change(poses, sign, convention)
        if failure:
            return {"status": "insufficient", "reasons": [failure]}
        _, error, side, opposite = angles
        if error <= MAX_ERROR_DEG:
            angle_matches += 1
            if side <= MAX_SIDE_DEG and opposite <= MAX_RETURN_DEG:
                plausible = True
        comparisons[convention] = rotation_angles(angles)
    # With the phone nearly upside down, even the inverse can agree with the observed angle.
    reasons = ["ambiguous"] if angle_matches == 2 else ([] if plausible else ["no_match"])
    return {"comparisons": comparisons, "status": "review" if reasons else "compared", "reasons": reasons}


def during_turn(steps, active_ranges):
    """Apportion each signed step at constant speed over its overlap with the reference motion."""
    ranges = iter(active_ranges)
    current = next(ranges, None)
    total = 0.0
    for start, stop, radians in steps:
        while current and current[0] < stop:
            left, right = current
            overlap = min(stop, right) - max(start, left)
            if overlap > 0:
                total += radians * overlap / (stop - start)
            if right > stop:
                break
            current = next(ranges, None)
    return math.degrees(total)


def android_rotation(source, name, bounds, deadline, sign, active_ranges, warnings):
    """Read each Android sensor on its own clock ticks, including validation beyond the window."""
    poses = []
    samples = attitude_samples(source, name, checkpoint=lambda: limit(time.monotonic() <= deadline))
    for sample in selected_samples(samples, bounds, deadline):
        check_timing(sample, sample.measured_ns - poses[-1][0] if poses else None, warnings)
        poses.append((sample.measured_ns, sample.values))
    check_coverage(poses, bounds, warnings)
    if not active_ranges:
        warnings.add("check_reference_motion")
    if warnings:
        return {"samples": len(poses), "status": "insufficient", "reasons": sorted(warnings)}
    steps = []
    angles, failure = rotation_change(poses, sign, check_attitude.DEVICE, vertical_steps=steps)
    if failure:
        return {"samples": len(poses), "status": "insufficient", "reasons": [failure]}
    active = during_turn(steps, active_ranges)
    _, error, side, opposite = angles
    flags = {"angle_error": error > MAX_ERROR_DEG, "off_axis": side > MAX_SIDE_DEG,
             "opposite_motion": opposite > MAX_RETURN_DEG, "weak_overlap": sign * active < MIN_ACTIVE_DEG}
    reasons = sorted(key for key, flag in flags.items() if flag)
    return {"samples": len(poses), "status": "review" if reasons else "compared",
            "reasons": reasons, "during_turn_deg": round(active, 2), **rotation_angles(angles)}


def inspect(source, direction, *, suggest_anchor=False, window=None, compare_attitude=False,
            compare_rotations=False):
    require(direction in DIRECTIONS)
    require(not (compare_attitude and compare_rotations))
    deadline = time.monotonic() + (240 if window is not None else 30)
    rotation_warnings = {name: set() for name in ANDROID_ROTATIONS} if compare_rotations else None
    platform, names, bounds, warnings, recording_warnings = open_window(
        source, window, deadline, rotation_warnings=rotation_warnings)
    warnings.update(recording_warnings)
    require(not compare_attitude or platform == IOS)
    poses = [] if compare_attitude else None
    pairs, tilt = motion(source, names, bounds, platform, deadline, warnings, poses)
    limit(time.monotonic() <= deadline)
    result = {"method": "vertical-quarter-v1", "rate": names[1], "expected": direction,
              "paired_rates": len(pairs)}
    if window is not None:
        result["window_duration_ns"] = bounds[1] - bounds[0]
    active_ranges = [] if compare_rotations else None
    if warnings:
        result.update(status="insufficient", reasons=sorted(warnings))
    else:
        result.update(summarize(pairs, tilt, DIRECTIONS[direction], suggest_anchor, active_ranges=active_ranges))
    if compare_attitude:
        result["attitude"] = (attitude_comparison(poses, DIRECTIONS[direction])
                              if result["status"] == "consistent" else
                              {"status": "insufficient", "reasons": ["check_reference_motion"]})
    if compare_rotations:
        reference = active_ranges if result["status"] == "consistent" else None
        streams = {name: android_rotation(source, name, bounds, deadline, DIRECTIONS[direction],
                                          reference, issues)
                   for name, issues in rotation_warnings.items()}
        statuses = {item["status"] for item in streams.values()}
        overall = next(s for s in ("insufficient", "review", "compared") if s in statuses)
        result["android_rotations"] = {"status": overall, "streams": streams}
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
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--compare-attitude", action="store_true",
                            help="Compare both iPhone quaternion conventions with the observed turn.")
    comparison.add_argument("--compare-rotations", action="store_true",
                            help="Compare Android rotation and game rotation vectors with the observed turn.")
    args = parser.parse_args(argv)
    try:
        require(args.archive.is_file())
        with args.archive.open("rb") as source:
            before = identity(snapshot(args.archive, source))
            result = inspect(source, args.direction, suggest_anchor=args.suggest_anchor, window=args.window,
                             compare_attitude=args.compare_attitude, compare_rotations=args.compare_rotations)
            require(before == identity(snapshot(args.archive, source)))
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
        return int(result["status"] != "consistent" or
                   (args.compare_attitude and result["attitude"]["status"] != "compared") or
                   (args.compare_rotations and result["android_rotations"]["status"] != "compared"))
    except READ_ERRORS:
        print("Cannot check this recording. Check the completed ZIP and the selected interval.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
