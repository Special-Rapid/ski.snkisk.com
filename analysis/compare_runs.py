"""Evaluate one or both fixed detectors across independently reviewed recordings, one at a time."""
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import time
from zipfile import ZipFile

import compare_detectors
import evaluate_turns as evaluation
from private_args import PrivateParser
from replay import ANDROID, ATTITUDES, checked_session, replay
from session_quality import require
from turn_candidates import GYRO_STREAMS
from verify_backup import READ_ERRORS, identity, snapshot
import waveform


MAX_RECORDINGS = 24
MAX_COMPRESSED = 2 * 1024**3
MAX_EXPANDED = 4 * 1024**3
MAX_ROWS = 16_000_000
MAX_SECONDS = 900


def aggregate(scores):
    """Add independent counts and integer error totals. Never join adjacent recordings."""
    def total(field):
        return sum(score[field] for score in scores)

    def matches(group):
        return evaluation.detection(*(sum(score[group][name] for score in scores)
                                      for name in ("tp", "fp", "fn")))

    def errors(field):
        rows = [score[field] for score in scores]
        maximum = max((row["max_absolute_ns"] for row in rows if row["count"]), default=None)
        return evaluation.error_summary(sum(row["count"] for row in rows),
                                        sum(row["signed_sum_ns"] for row in rows),
                                        sum(row["absolute_sum_ns"] for row in rows), maximum)

    groups = {}
    for name in evaluation.KINDS:
        group = {key: sum(score["by_activity"][name][key] for score in scores)
                 for key in ("duration_ns", "windows", "predictions")}
        if name in evaluation.SCORED:
            # Both bundled detectors always supply an explicit abstention log.
            abstained = sum(score["by_activity"][name]["detector_coverage"]["abstained_ns"]
                            for score in scores)
            group["detector_coverage"] = evaluation.coverage(group["duration_ns"], abstained)
        if name in evaluation.NEGATIVES:
            group["false_positives_per_minute"] = evaluation.fraction(
                evaluation.MINUTE * group["predictions"], group["duration_ns"])
        groups[name] = group
    matrices = [score["direction"]["matched_by_reference_then_prediction"] for score in scores]
    matrix = {ref: {pred: sum(m[ref][pred] for m in matrices) for pred in evaluation.DIRECTIONS}
              for ref in evaluation.DIRECTIONS}
    withheld = {key: sum(score["detector_abstention"][key] for score in scores)
                for key in ("reviewed_ns", "reference_events_inside")}
    reviewed = total("reviewed_ns")
    withheld["fraction_of_reviewed"] = evaluation.fraction(withheld["reviewed_ns"], reviewed)
    unknown = groups["unknown"]["duration_ns"]
    return {
        "duration_ns": total("duration_ns"), "reviewed_ns": reviewed,
        "reference_events": total("reference_events"), "predicted_events": total("predicted_events"),
        "detection": matches("detection"), "turn_windows_only": matches("turn_windows_only"),
        "direction": evaluation.directions(matrix), "detector_abstention": withheld,
        "by_activity": groups, "unreviewed_fraction": evaluation.fraction(unknown, unknown + reviewed),
        "false_positive_timing": {
            kind: {field: sum(score["false_positive_timing"][kind][field] for score in scores)
                   for field in evaluation.FALSE_POSITIVE_TIMING}
            for kind in evaluation.SCORED
        },
        "transition_error": errors("transition_error"), "interval_error": errors("interval_error"),
        "confirmation_offset": dict(errors("confirmation_offset"), outside_window=sum(
            score["confirmation_offset"]["outside_window"] for score in scores)),
        "receipt_offset": dict(errors("receipt_offset"), **{
            key: sum(score["receipt_offset"][key] for score in scores)
            for key in ("before_confirmation", "outside_window")}),
        "receipt_delay": errors("receipt_delay"),
    }


def combine(results, key):
    detectors = [result[key]["detector"] for result in results]
    scores = [result[key]["score"] for result in results]
    settings = {name: detectors[0][name] for name in ("platform", "algorithm", "stream", "parameters")}
    require(all(all(item[k] == v for k, v in settings.items()) for item in detectors))
    version = scores[0]["evaluation_version"]
    require(all(score["evaluation_version"] == version for score in scores))
    return {"detector": settings, "evaluation_version": version,
            "recordings_needing_review": sum(item["review"] for item in detectors),
            "score": aggregate(scores)}


def fingerprint(source, attitude, platform, remaining, deadline, *, expected=None):
    """Match replay inputs across new archive IDs and annotations. Retain no raw readings."""
    names = ("gravity", GYRO_STREAMS[platform])
    if attitude is not None:
        names = (attitude, *names)
    streams = {name: hashlib.sha256() for name in names}
    counts = dict.fromkeys(names, 0)
    count = 0

    def checkpoint():
        waveform.limit(time.monotonic() <= deadline)

    for count, row in enumerate(replay(source, names, checkpoint=checkpoint), 1):
        waveform.limit(count <= remaining)
        if count % 1024 == 0:
            checkpoint()
        if expected is not None:
            counts[row.stream] += 1
            require(counts[row.stream] <= expected[row.stream])
        # Ignore receipt time, signed zeros and equivalent quaternion signs.
        sign = 1
        if row.stream == attitude and next(v for v in row.values if v) < 0:
            sign = -1
        values = [sign * v if v else 0.0 for v in row.values]
        streams[row.stream].update(struct.pack(">Q" + "d" * len(values), row.measured_ns, *values))
    require(expected is None or counts == expected)
    return tuple(streams[key].digest() for key in names), count


def file_state(path, review):
    require(path.is_file())
    return identity(path.stat()), compare_detectors.review_state(review) if review else None


def rate_result(path, review, platform, timing, tolerance_ms, *, long_android, deadline):
    with compare_detectors.verified_review(path, review, long_android=long_android, deadline=deadline) as inputs:
        source, work, verified, _ = inputs
        rate = compare_detectors.score(source, GYRO_STREAMS[platform], timing, verified, work / "rate",
                                       tolerance_ms, keep_sums=True, long_android=long_android, deadline=deadline)
        require(rate["detector"]["platform"] == platform)
    return {"gravity_rate": rate, "review": rate["detector"]["review"]}


def summary(results, gravity_rate_only):
    report = {"recordings": len(results), "gravity_rate": combine(results, "gravity_rate"),
              "review": any(result["review"] for result in results)}
    if gravity_rate_only:
        return report
    overlap = {key: sum(result["reference_overlap"][key] for result in results)
               for key in results[0]["reference_overlap"]}
    return dict(report, attitude=combine(results, "attitude"), reference_overlap=overlap)


def partition(runs, groups):
    """Each scored run belongs to exactly one group. Keep local run keys out of reports."""
    if groups is None:
        return []
    require(groups and len(groups) <= len(runs))
    positions = {key: i for i, (key, _, _) in enumerate(runs)}
    require(len(positions) == len(runs))
    indices = []
    for group in groups:
        require(group and len(group) <= len(positions))
        members = []
        for key in group:
            require(key in positions)
            members.append(positions.pop(key))
        indices.append(members)
    require(not positions)
    return indices


def compare(runs, tuning, attitude, timing, tolerance_ms, *, long_android=False, gravity_rate_only=False,
            groups=None):
    """A local run key groups captures of the same descent, even from different devices."""
    require(attitude is None if gravity_rate_only else attitude in ATTITUDES)
    require(timing in ("threshold", "zero-crossing"))
    require(type(tolerance_ms) is int and 0 <= tolerance_ms <= 5000)
    require(runs)
    waveform.limit(len(runs) + len(tuning) <= MAX_RECORDINGS)
    indices = partition(runs, groups)
    deadline = time.monotonic() + MAX_SECONDS
    sources = [(key, Path(path), None) for key, path in tuning]
    sources.extend((key, Path(path), Path(review)) for key, path, review in runs)
    keys = set()
    initial = []
    compressed = 0
    for key, path, review in sources:
        require(re.fullmatch("[a-z0-9][a-z0-9_-]{0,31}", key) and key not in keys)
        keys.add(key)
        state = file_state(path, review)
        initial.append(state)
        compressed += state[0][2]
        waveform.limit(compressed <= MAX_COMPRESSED)

    platform = None
    seen_ids, seen_inputs = set(), set()
    expanded = 0
    remaining = MAX_ROWS
    results = []
    for (_, path, review), original in zip(sources, initial):
        waveform.limit(time.monotonic() <= deadline)
        with path.open("rb") as source:
            require(identity(snapshot(path, source)) == original[0])
            step_end = min(deadline, time.monotonic() + waveform.MAX_RUNTIME)
            waveform.check_directory(source, step_end, max_bytes=waveform.LONG_ANDROID_BYTES if long_android else None)
            expected = None
            with ZipFile(source) as archive:
                size = sum(item.file_size for item in archive.infolist())
                expanded += size
                single_limit = waveform.LONG_ANDROID_EXPANDED if long_android else waveform.MAX_EXPANDED
                waveform.limit(size <= single_limit and expanded <= MAX_EXPANDED)
                metadata, end, duration, active, _ = checked_session(archive)
                require(duration is not None and 0 < duration <= waveform.MAX_SPAN)
                platform = platform or metadata["source"]
                require(platform == metadata["source"])
                if long_android:
                    require(platform == ANDROID and metadata["schema"] == 1)
                    counts = waveform.long_recording_counts(archive, active, end)
                    # Enforce each selected detector's limits, even for tuning inputs.
                    expected = waveform.selected_counts(counts, ["gravity", GYRO_STREAMS[platform]])
                    if not gravity_rate_only:
                        expected.update(waveform.selected_counts(counts, [attitude]))
                    waveform.limit(sum(expected.values()) <= remaining)
                key = metadata["session_id"]
                require(key not in seen_ids)
                seen_ids.add(key)
            signature, count = fingerprint(source, attitude, platform, remaining, step_end, expected=expected)
            remaining -= count
            require(signature not in seen_inputs)
            seen_inputs.add(signature)
            require(identity(snapshot(path, source)) == original[0])
            waveform.limit(time.monotonic() <= step_end)
        if review:
            require(file_state(path, review) == original)
            if gravity_rate_only:
                results.append(rate_result(path, review, platform, timing, tolerance_ms,
                                           long_android=long_android, deadline=deadline))
            else:
                results.append(compare_detectors.compare(path, review, attitude, timing, tolerance_ms,
                                                         keep_sums=True, long_android=long_android, deadline=deadline))
            waveform.limit(time.monotonic() <= deadline)

    for (_, path, review), saved in zip(sources, initial):
        require(file_state(path, review) == saved)
    waveform.limit(time.monotonic() <= deadline)
    # Reuse the very same detections and marks. The checks and budgets above cover the entire batch.
    report = summary(results, gravity_rate_only)
    report.update(tuning_excluded=len(tuning), timing=timing, tolerance_ms=tolerance_ms)
    if indices:
        report["groups"] = [
            dict(summary([results[i] for i in members], gravity_rate_only), number=number)
            for number, members in enumerate(indices, 1)
        ]
        waveform.limit(time.monotonic() <= deadline)
    if gravity_rate_only:
        return dict(report, format=2, mode="gravity_rate_only")
    return dict(report, format=1)


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="append", nargs=3, required=True, metavar=("RUN", "ZIP", "REVIEW"))
    parser.add_argument("--group", action="append", nargs="+", metavar="RUN",
                        help="Group scored run keys in order. Use each exactly once across all groups.")
    parser.add_argument("--tuning", action="append", nargs=2, default=[], metavar=("RUN", "ZIP"),
                        help="Check overlap with this tuning recording without scoring it")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--attitude", choices=sorted(ATTITUDES), help="Compare this attitude stream with gravity and rate")
    mode.add_argument("--gravity-rate-only", action="store_true", help="Evaluate only gravity and angular rate")
    parser.add_argument("--timing", default="threshold", choices=("threshold", "zero-crossing"))
    parser.add_argument("--tolerance-ms", type=int, required=True)
    parser.add_argument("--long-android", action="store_true",
                        help="Allow larger standard Android ZIPs within the combined limits")
    args = parser.parse_args(argv)
    try:
        report = compare(args.run, args.tuning, args.attitude, args.timing, args.tolerance_ms,
                         long_android=args.long_android, gravity_rate_only=args.gravity_rate_only, groups=args.group)
        print(json.dumps(report, sort_keys=True, allow_nan=False))
        return int(report["review"])
    except waveform.LimitError:
        print("Combined recording comparison exceeds a processing limit.", file=sys.stderr)
    except READ_ERRORS:
        print("Check distinct runs, groups, unchanged recordings, matching reviews and detector inputs.", file=sys.stderr)
    except KeyboardInterrupt:
        print("Comparison cancelled.", file=sys.stderr)
        return 130
    return 2


if __name__ == "__main__":
    sys.exit(main())
