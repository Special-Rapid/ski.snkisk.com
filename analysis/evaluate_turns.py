"""Compare independently marked turn transitions with a versioned detector locally."""
from bisect import bisect_left, bisect_right
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys


if __package__:
    from .private_args import PrivateParser
else:
    from private_args import PrivateParser


MS = 1_000_000
MINUTE = 60_000 * MS
MAX_NS = 180 * MINUTE
MAX_ROWS = 50_000
MAX_CANDIDATES = 250_000
DIRECTIONS = ("left", "right", "unknown")
NEGATIVES = ("stationary", "walking", "lift", "handling")
EXCLUDED = ("unknown", "pause", "safety")
SCORED = ("turns",) + NEGATIVES
KINDS = SCORED + EXCLUDED
FALSE_POSITIVE_TIMING = ("count", "confirmation_at_or_after_end", "receipt_only_at_or_after_end")


@dataclass(frozen=True)
class Event:
    time: int
    direction: str


@dataclass
class ReferenceOutcome:
    """Private per-mark state, retained only while comparing two detectors."""
    mark: Event
    matched: bool = False
    inside_abstention: bool = False


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    kind: str


def rows(path, columns):
    """One short physical line per row. Never print input lines or paths."""
    with path.open("rb") as source:
        for index in range(MAX_ROWS + 2):
            line = source.readline(513)
            if not line:
                if not index:
                    raise ValueError
                return
            if len(line) > 512 or index > MAX_ROWS:
                raise ValueError
            fields = next(csv.reader([line.decode("utf-8")], strict=True))
            if len(fields) != len(columns):
                raise ValueError
            if not index:
                if tuple(fields) != columns:
                    raise ValueError
            else:
                yield fields


def timestamp(value):
    if not re.fullmatch(r"[0-9]{1,14}", value) or int(value) > MAX_NS:
        raise ValueError
    return int(value)


def events(path, end):
    entries = []
    for value, direction in rows(path, ("time_ns", "direction")):
        time = timestamp(value)
        if direction not in DIRECTIONS or time >= end or (entries and time <= entries[-1].time):
            raise ValueError
        entries.append(Event(time, direction))
    return entries


def timeline(path):
    periods = []
    previous = 0
    for start, end, kind in rows(path, ("start_ns", "end_ns", "kind")):
        start, end = timestamp(start), timestamp(end)
        if start != previous or end <= start or kind not in KINDS:
            raise ValueError
        periods.append(Window(start, end, kind))
        previous = end
    if not periods:
        raise ValueError
    return periods


def abstentions(path, end, predicted_times):
    periods = []
    previous = 0
    if path is not None:
        for first, last in rows(path, ("start_ns", "end_ns")):
            first, last = timestamp(first), timestamp(last)
            if first < previous or not first < last <= end:
                raise ValueError
            index = bisect_left(predicted_times, first)
            if index < len(predicted_times) and predicted_times[index] < last:
                raise ValueError
            periods.append(Window(first, last, "abstained"))
            previous = last
    return periods


def match(reference, predicted, tolerance, budget=MAX_CANDIDATES):
    """Return ordered index pairs and candidate count. Both time lists increase strictly.

    Dynamic programming over eligible edges only. A Fenwick tree stores the best
    chain ending before each prediction index. Descending updates for each mark
    prevent a chain from using the same reference twice.
    """
    empty = (0, 0, 0, 0, -1)
    tree = [empty] * (len(predicted) + 1)
    links = []

    def best_before(count):
        best = empty
        while count:
            best = max(tree[count], best)
            count -= count & -count
        return best

    for i, time in enumerate(reference):
        low = bisect_left(predicted, time - tolerance)
        high = bisect_right(predicted, time + tolerance)
        if high - low > budget - len(links):
            raise ValueError
        for j in range(high - 1, low - 1, -1):
            count, cost, _, _, parent = best_before(j)
            # Maximize count, minimize total error, then prefer earlier endpoints.
            score = (count + 1, cost - abs(time - predicted[j]), -j, -i, len(links))
            links.append((i, j, parent))
            position = j + 1
            while position < len(tree):
                tree[position] = max(tree[position], score)
                position += position & -position

    trace = best_before(len(predicted))[-1]
    pairs = []
    while trace != -1:
        i, j, trace = links[trace]
        pairs.append((i, j))
    return pairs[::-1], len(links)


def fraction(numerator, denominator):
    return numerator / denominator if denominator else None


def coverage(duration, abstained):
    """Complement of reported abstentions, not evidence that a decision was correct."""
    return {"abstained_ns": abstained, "non_abstained_ns": duration - abstained,
            "fraction_abstained": fraction(abstained, duration)}


def error_summary(count, signed, absolute, maximum):
    return {
        "count": count,
        "mean_signed_ns": fraction(signed, count),
        "mean_absolute_ns": fraction(absolute, count),
        "max_absolute_ns": maximum,
    }


def errors(values, keep_sums=False):
    absolute = [abs(value) for value in values]
    total, magnitude = sum(values), sum(absolute)
    result = error_summary(len(values), total, magnitude, max(absolute, default=None))
    if keep_sums:
        result.update(signed_sum_ns=total, absolute_sum_ns=magnitude)
    return result


def detection(tp, fp, fn):
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": fraction(tp, tp + fp),
        "recall": fraction(tp, tp + fn),
        "f1": fraction(2 * tp, 2 * tp + fp + fn),
    }


def directions(matrix):
    known = DIRECTIONS[:2]
    correct = sum(matrix[d][d] for d in known)
    compared = sum(matrix[r][p] for r in known for p in known)
    withheld = sum(matrix[d]["unknown"] for d in known)
    return {
        "matched_by_reference_then_prediction": matrix,
        "known_pairs": compared,
        "accuracy_known_pairs": fraction(correct, compared),
        "unknown_prediction_on_known": withheld,
        "accuracy_including_withheld": fraction(correct, compared + withheld),
        "unknown_reference": sum(matrix["unknown"].values()),
    }


def check_timings(predicted, confirmations, receipts, end):
    """Check measurement and optional prefix receipt times even for unmatched predictions."""
    if confirmations is not None:
        # Only the paired detectors supply confirmation measurements, in prediction order.
        if len(confirmations) != len(predicted):
            raise ValueError
        previous_confirmation = -1
        for event, (time, direction, confirmed) in zip(predicted, confirmations):
            if (type(time) is not int or time != event.time or direction != event.direction or
                    type(confirmed) is not int or not time <= confirmed <= end or
                    confirmed <= previous_confirmation):
                raise ValueError
            previous_confirmation = confirmed
    if receipts is not None:
        if confirmations is None or len(receipts) != len(predicted):
            raise ValueError
        last = 0
        for (_, _, confirmed), (time, received) in zip(confirmations, receipts):
            if (type(time) is not int or time != confirmed or type(received) is not int or
                    not last <= received <= end):
                raise ValueError
            last = received


def evaluate(periods, reference, predicted, tolerance, withheld=(), *, keep_sums=False,
             confirmations=None, receipts=None, outcomes=None, observe=None):
    """Score only within the independent review windows. No filtering by detector status."""
    check_timings(predicted, confirmations, receipts, periods[-1].end)
    if observe is not None and receipts is None:
        raise ValueError("A decision requires input receipt times.")
    reference_times = [e.time for e in reference]
    predicted_times = [e.time for e in predicted]
    if outcomes is not None:
        outcomes[:] = [ReferenceOutcome(mark) for mark in reference]
    groups = {k: {"duration_ns": 0, "predictions": 0, "windows": 0} for k in KINDS}
    false_positive_timing = {k: dict.fromkeys(FALSE_POSITIVE_TIMING, 0) for k in SCORED}
    matrix = {r: {p: 0 for p in DIRECTIONS} for r in DIRECTIONS}
    phase, intervals, offsets = [], [], []
    receipt_offsets, delivery_delays = [], []
    early_receipts = 0
    budget = MAX_CANDIDATES
    abstained_by_kind = dict.fromkeys(SCORED, 0)
    abstained_marks = evaluated_ns = 0
    first_period = 0
    r0 = p0 = 0
    for window in periods:
        group = groups[window.kind]
        duration = window.end - window.start
        group["duration_ns"] += duration
        group["windows"] += 1
        # Strict half-open ranges. A match never crosses a review boundary.
        r1 = bisect_left(reference_times, window.end, r0)
        p1 = bisect_left(predicted_times, window.end, p0)
        group["predictions"] += p1 - p0
        if window.kind != "turns" and r1 > r0:
            raise ValueError
        if window.kind not in EXCLUDED:
            evaluated_ns += duration
            while first_period < len(withheld) and withheld[first_period].end <= window.start:
                first_period += 1
            k = first_period
            while k < len(withheld) and withheld[k].start < window.end:
                start = max(window.start, withheld[k].start)
                end = min(window.end, withheld[k].end)
                abstained_by_kind[window.kind] += end - start
                first = bisect_left(reference_times, start)
                stop = bisect_left(reference_times, end)
                abstained_marks += stop - first
                if outcomes is not None:
                    for index in range(first, stop):
                        outcomes[index].inside_abstention = True
                k += 1
        pairs = ()
        if window.kind == "turns":
            pairs, used = match(reference_times[r0:r1], predicted_times[p0:p1], tolerance, budget)
            budget -= used
            previous = None
            for i, j in pairs:
                expected, found = reference[r0 + i], predicted[p0 + j]
                if outcomes is not None:
                    outcomes[r0 + i].matched = True
                matrix[expected.direction][found.direction] += 1
                delta = found.time - expected.time
                if previous == (i - 1, j - 1):
                    intervals.append(delta - phase[-1])
                phase.append(delta)
                previous = (i, j)
                # Only timing summaries exclude later measurements and deliveries.
                if confirmations is None:
                    continue
                confirmed = confirmations[p0 + j][2]
                if confirmed >= window.end:
                    continue
                offsets.append(confirmed - expected.time)
                if receipts is not None:
                    received = receipts[p0 + j][1]
                    if received < confirmed:
                        early_receipts += 1
                    elif received < window.end:
                        receipt_offsets.append(received - expected.time)
                        delivery_delays.append(received - confirmed)
        if receipts is not None and window.kind in SCORED and (observe is not None or p1 - p0 > len(pairs)):
            # Keep the original matches and the estimate's window, even for a late decision.
            matched = {p0 + j for _, j in pairs}
            if observe is not None:
                # A miss has no decision time. Check evidence at its independent mark instead.
                found_marks = {r0 + i for i, _ in pairs}
                for index in range(r0, r1):
                    if index not in found_marks:
                        observe(window, "fn", reference[index].time, reference[index].time)
            timing = false_positive_timing[window.kind]
            for index in range(p0, p1):
                if observe is not None:
                    observe(window, "tp" if index in matched else "fp", *receipts[index])
                if index in matched:
                    continue
                timing["count"] += 1
                if confirmations[index][2] >= window.end:
                    timing["confirmation_at_or_after_end"] += 1
                elif receipts[index][1] >= window.end:
                    timing["receipt_only_at_or_after_end"] += 1
        r0, p0 = r1, p1

    hits = len(phase)
    abstained_ns = sum(abstained_by_kind.values())
    for kind, duration in abstained_by_kind.items():
        groups[kind]["detector_coverage"] = coverage(groups[kind]["duration_ns"], duration)
    missed = len(reference) - hits
    extra = groups["turns"]["predictions"] - hits
    negative_count = 0
    for kind in NEGATIVES:
        group = groups[kind]
        negative_count += group["predictions"]
        group["false_positives_per_minute"] = fraction(group["predictions"] * MINUTE, group["duration_ns"])
    result = {
        "duration_ns": periods[-1].end,
        "reviewed_ns": evaluated_ns,
        "reference_events": len(reference),
        "predicted_events": len(predicted),
        "by_activity": groups,
        "detection": detection(hits, extra + negative_count, missed),
        "turn_windows_only": detection(hits, extra, missed),
        "direction": directions(matrix),
        "transition_error": errors(phase, keep_sums),
        "interval_error": errors(intervals, keep_sums),
        "detector_abstention": {
            "reviewed_ns": abstained_ns,
            "fraction_of_reviewed": fraction(abstained_ns, evaluated_ns),
            "reference_events_inside": abstained_marks,
        },
    }
    if confirmations is not None:
        result["confirmation_offset"] = dict(errors(offsets, keep_sums), outside_window=hits - len(offsets))
    if receipts is not None:
        result["false_positive_timing"] = false_positive_timing
        result["receipt_offset"] = dict(errors(receipt_offsets, keep_sums), before_confirmation=early_receipts,
                                        outside_window=hits - len(receipt_offsets) - early_receipts)
        result["receipt_delay"] = errors(delivery_delays, keep_sums)
    return result


def compare(windows, expected, predictions, algorithm, tolerance_ms, unavailable=None, *,
            keep_sums=False, confirmations=None, receipts=None, outcomes=None, observe=None):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", algorithm):
        raise ValueError
    if type(tolerance_ms) is not int or not 0 <= tolerance_ms <= 5000:
        raise ValueError
    periods = timeline(windows)
    end = periods[-1].end
    reference = events(expected, end)
    predicted = events(predictions, end)
    withheld = abstentions(unavailable, end, [e.time for e in predicted])
    result = evaluate(periods, reference, predicted, tolerance_ms * MS, withheld,
                      keep_sums=keep_sums, confirmations=confirmations, receipts=receipts, outcomes=outcomes,
                      observe=observe)
    if unavailable is None:
        result["detector_abstention"] = None
        for kind in SCORED:
            result["by_activity"][kind]["detector_coverage"] = None
    unknown = result["by_activity"]["unknown"]["duration_ns"]
    result["unreviewed_fraction"] = fraction(unknown, unknown + result["reviewed_ns"])
    result.update({"evaluation_version": 1, "algorithm": algorithm, "tolerance_ms": tolerance_ms})
    return result


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("windows", type=Path, help="independently reviewed, contiguous half-open windows")
    parser.add_argument("reference", type=Path, help="manual transition times and directions")
    parser.add_argument("predictions", type=Path, help="transitions from one detector")
    parser.add_argument("--algorithm", required=True, help="public-safe algorithm and version label")
    parser.add_argument("--tolerance-ms", required=True, type=int, help="inclusive, from 0 through 5000")
    parser.add_argument("--abstentions", type=Path, help="optional periods without a detector decision")
    args = parser.parse_args(argv)
    try:
        report = compare(args.windows, args.reference, args.predictions, args.algorithm,
                         args.tolerance_ms, args.abstentions)
    except (ValueError, OSError, csv.Error):
        print("Cannot score these files. Check the CSV format, labels, time ranges and limits.", file=sys.stderr)
        return 2
    print(json.dumps(report, allow_nan=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
