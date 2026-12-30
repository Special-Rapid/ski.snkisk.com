"""Check linear acceleration available at existing decisions or missed reference marks."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
import time
from zipfile import ZipFile

import compare_detectors
from evaluate_turns import MS, SCORED, Window
import prepare_review
from private_args import PrivateParser
from replay import ANDROID, ATTITUDES, IOS, checked_session, replay
from session_quality import COLUMNS, read_csv, require
from turn_candidates import GYRO_STREAMS
from verify_backup import READ_ERRORS
from waveform import MAX_ROWS, MAX_RUNTIME, LimitError, limit, select_with_counts


CHANNEL = "linear-acceleration"
SPAN = 250 * MS
MAX_GAP = 100 * MS
MAX_VISITS = 5_000_000
STATES = ("boundary", "not_recorded", "clock", "gap", "late", "zero", "constant", "varying")


@dataclass
class Probe:
    window: Window
    outcome: str
    end: int
    cutoff: int
    count: int = 0
    previous: int = None
    first: tuple = None
    changed: bool = False
    early: bool = False
    late: bool = False
    broken: bool = False
    squares: float = 0.0

    @property
    def crosses_boundary(self):
        return self.end - SPAN < self.window.start or max(self.end, self.cutoff) >= self.window.end

    def add(self, sample):
        # Only the prefix received by this decision can contribute a value.
        t = sample.measured_ns
        if sample.received_ns > self.cutoff:
            self.late = True
            return
        if sample.received_ns < t:
            self.early = True
            return
        if self.previous is None:
            self.first = sample.values
            self.broken = t - (self.end - SPAN) > MAX_GAP
        else:
            self.broken |= bool(sample.missing) or t - self.previous > MAX_GAP
        self.changed |= sample.values != self.first
        self.squares += sum(v * v for v in sample.values)
        self.previous = t
        self.count += 1

    def state(self, recorded):
        if self.crosses_boundary:
            return "boundary"
        if not recorded:
            return "not_recorded"
        if self.early or self.cutoff < self.end:
            return "clock"
        if self.broken:
            return "gap"
        if self.previous is None or self.end - self.previous > MAX_GAP:
            return "late" if self.late else "gap"
        if not self.changed:
            return "zero" if self.first == (0, 0, 0) else "constant"
        return "varying"


def measure(source, probes, stream, long_android, deadline):
    """Replay the full selected series once. Keep aggregates per probe instead of a row buffer."""
    source.seek(0)
    with ZipFile(source) as archive:
        metadata, _, _, active, _ = checked_session(archive)
        if CHANNEL not in active:
            require(CHANNEL + ".csv" not in archive.namelist())
            return False
        # A registered Android sensor can have a valid header but no measurements.
        empty = (metadata["source"] == ANDROID and metadata["schema"] == 1 and
                 next(read_csv(archive, CHANNEL + ".csv", COLUMNS), None) is None)
    # Check the frame sequence and both clocks against the selected iPhone detector.
    names = [CHANNEL, stream] if metadata["source"] == IOS else [CHANNEL]
    *_, counts = select_with_counts(source, names, deadline, long_android=long_android)
    if empty:
        require(not counts or counts[CHANNEL] == 0)
        return True
    usable = sorted((probe for probe in probes if not probe.crosses_boundary), key=lambda p: p.end)
    ends = [probe.end for probe in usable]
    visits = measurements = 0

    def checkpoint():
        limit(time.monotonic() <= deadline)

    for n, sample in enumerate(replay(source, names, checkpoint=checkpoint), 1):
        limit(n <= MAX_ROWS)
        if n % 1024 == 0:
            checkpoint()
        if sample.stream != CHANNEL:
            continue
        measurements += 1
        t = sample.measured_ns
        first = bisect_left(ends, t)
        stop = bisect_right(ends, t + SPAN, first)
        visits += stop - first
        limit(visits <= MAX_VISITS)
        for i in range(first, stop):
            usable[i].add(sample)
    require(not counts or measurements == counts[CHANNEL])
    return True


def summarize(probes, recorded, detection):
    groups = {}
    for activity in SCORED:
        groups[activity] = {
            role: {"count": 0, "states": dict.fromkeys(STATES, 0), "mean_event_rms_m_s2": None}
            for role in (("tp", "fp", "fn") if activity == "turns" else ("fp",))
        }
    for p in probes:
        row = groups[p.window.kind][p.outcome]
        state = p.state(recorded)
        row["count"] += 1
        row["states"][state] += 1
        if state == "varying":
            rms = math.sqrt(p.squares / p.count)
            mean = row["mean_event_rms_m_s2"] or 0
            row["mean_event_rms_m_s2"] = mean + (rms - mean) / row["states"][state]
    for role in ("tp", "fp", "fn"):
        require(sum(g[role]["count"] for g in groups.values() if role in g) == detection[role])
    return {"recorded": recorded, "lookback_ms": SPAN // MS, "max_gap_ms": MAX_GAP // MS,
            "by_activity": groups}


def inspect(archive, review, stream, timing, tolerance_ms, *, long_android=False):
    deadline = time.monotonic() + MAX_RUNTIME
    probes = []

    def observe(*args):
        probes.append(Probe(*args))

    with compare_detectors.verified_review(archive, review, long_android=long_android, deadline=deadline) as inputs:
        source, work, verified, labels = inputs
        result = compare_detectors.score(source, stream, timing, verified, work / "detector", tolerance_ms,
                                         long_android=long_android, deadline=deadline, observe=observe)
        recorded = measure(source, probes, stream, long_android, deadline)
        summary = summarize(probes, recorded, result["score"]["detection"])
        limit(time.monotonic() <= deadline)
    review_needed = result["detector"]["review"] or not probes or any(p.state(recorded) != "varying" for p in probes)
    return {"format": 1, "timing": timing, "tolerance_ms": tolerance_ms, "labels": labels, **result,
            "acceleration": summary, "review": review_needed}


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--review", type=Path, required=True, help="Completed independent worksheets")
    parser.add_argument("--stream", choices=sorted(ATTITUDES | set(GYRO_STREAMS.values())), required=True)
    parser.add_argument("--timing", choices=("threshold", "zero-crossing"), default="threshold")
    parser.add_argument("--tolerance-ms", required=True, type=int, help="Inclusive matching tolerance, 0 to 5000 ms")
    parser.add_argument("--long-android", action="store_true", help="Allow a larger standard Android ZIP")
    args = parser.parse_args(argv)
    try:
        result = inspect(args.archive, args.review, args.stream, args.timing, args.tolerance_ms,
                         long_android=args.long_android)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return int(result["review"])
    except prepare_review.ReviewError as error:
        print(error, file=sys.stderr)
    except LimitError:
        print("The comparison exceeds a processing limit.", file=sys.stderr)
    except READ_ERRORS:
        print("Check the unchanged ZIP, detector inputs, timing, worksheets and tolerance.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
