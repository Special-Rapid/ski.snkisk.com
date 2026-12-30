"""Score attitude and gravity-assisted rate candidates against one independent review."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

import evaluate_turns
import prepare_review
from private_args import PrivateParser
from replay import ATTITUDES, TimelineError
from session_quality import require
import turn_candidates
from verify_backup import READ_ERRORS, identity, snapshot
from waveform import LimitError, limit


def review_state(directory):
    files = [directory / name for name in ("source.txt", "intervals.csv", "marks.csv")]
    require(all(path.is_file() for path in files))
    return tuple(identity(path.stat()) for path in files)


def score(source, stream, timing, verified, output, tolerance_ms, keep_sums=False, *,
          long_android=False, deadline=float("inf"), outcomes=None, observe=None):
    source.seek(0)
    settings, candidates, withheld = turn_candidates.detect(source, stream, timing, long_android=long_android,
                                                            deadline=deadline)
    turn_candidates.save(output, settings, candidates, withheld)
    limit(time.monotonic() <= deadline)
    result = evaluate_turns.compare(
        verified / "windows.csv", verified / "reference.csv", output / "predictions.csv",
        settings["algorithm"], tolerance_ms, output / "unavailable.csv", keep_sums=keep_sums,
        confirmations=[(event.time_ns, event.direction, event.confirmed_ns) for event in candidates],
        receipts=[(event.confirmed_ns, event.last_receipt_ns) for event in candidates],
        outcomes=outcomes, observe=observe,
    )
    require(settings["duration_ns"] == result["duration_ns"])
    limit(time.monotonic() <= deadline)
    return {"detector": settings, "score": result}


def reference_overlap(attitude, gravity_rate):
    """Compare existing matches to the same references, never predictions to one another."""
    require(len(attitude) == len(gravity_rate))
    counts = dict(both=0, attitude_only=0, gravity_rate_only=0, neither=0,
                  attitude_misses_in_abstention=0, gravity_rate_misses_in_abstention=0)
    for a, g in zip(attitude, gravity_rate):
        require(a.mark == g.mark)
        if a.matched:
            counts["both" if g.matched else "attitude_only"] += 1
        else:
            counts["gravity_rate_only" if g.matched else "neither"] += 1
        # A prediction outside an abstention can still match a mark inside it.
        counts["attitude_misses_in_abstention"] += a.inside_abstention and not a.matched
        counts["gravity_rate_misses_in_abstention"] += g.inside_abstention and not g.matched
    return counts


@contextmanager
def verified_review(archive, review, *, long_android, deadline):
    """Bind all scores to one unchanged ZIP and one set of private worksheets."""
    require(archive.is_file())
    original = review_state(review)
    with archive.open("rb") as source, TemporaryDirectory() as directory:
        saved = identity(snapshot(archive, source))
        work = Path(directory)
        verified = work / "verified"
        labels = prepare_review.prepare(source, verified, review, long_android=long_android, deadline=deadline)
        yield source, work, verified, labels
        require(identity(snapshot(archive, source)) == saved and review_state(review) == original)


def compare(archive, review, attitude, timing, tolerance_ms, *, keep_sums=False, long_android=False,
            deadline=float("inf")):
    """Compile labels once and keep both sets of intermediate files private."""
    require(attitude in ATTITUDES and timing in ("threshold", "zero-crossing"))
    require(type(tolerance_ms) is int and 0 <= tolerance_ms <= 5000)
    with verified_review(archive, review, long_android=long_android, deadline=deadline) as inputs:
        source, work, verified, labels = inputs
        attitude_marks, rate_marks = [], []
        first = score(source, attitude, timing, verified, work / "attitude", tolerance_ms, keep_sums,
                      long_android=long_android, deadline=deadline, outcomes=attitude_marks)
        platform = first["detector"]["platform"]
        stream = turn_candidates.GYRO_STREAMS[platform]
        second = score(source, stream, timing, verified, work / "rate", tolerance_ms, keep_sums,
                       long_android=long_android, deadline=deadline, outcomes=rate_marks)
        require(second["detector"]["platform"] == platform)
        overlap = reference_overlap(attitude_marks, rate_marks)
        limit(time.monotonic() <= deadline)
    return {
        "format": 1, "timing": timing, "tolerance_ms": tolerance_ms,
        "labels": labels, "attitude": first, "gravity_rate": second,
        "reference_overlap": overlap,
        "review": first["detector"]["review"] or second["detector"]["review"],
    }


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--review", type=Path, required=True, help="Original completed worksheets for this ZIP")
    parser.add_argument("--attitude", required=True, choices=sorted(ATTITUDES))
    parser.add_argument("--timing", choices=("threshold", "zero-crossing"), default="threshold")
    parser.add_argument("--tolerance-ms", required=True, type=int, help="One inclusive tolerance, 0 to 5000 ms")
    parser.add_argument("--long-android", action="store_true", help="Allow a larger standard Android ZIP")
    args = parser.parse_args(argv)
    try:
        result = compare(args.archive, args.review, args.attitude, args.timing, args.tolerance_ms,
                         long_android=args.long_android)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return int(result["review"])
    except prepare_review.ReviewError as error:
        print(error, file=sys.stderr)
    except TimelineError:
        print("Check the measurement timeline and the verified attitude direction.", file=sys.stderr)
    except LimitError:
        print("The comparison exceeds a processing limit.", file=sys.stderr)
    except READ_ERRORS:
        print("Check the unchanged ZIP, both motion inputs, worksheets and tolerance.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
