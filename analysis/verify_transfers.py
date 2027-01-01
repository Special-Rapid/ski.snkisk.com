"""Check explicit recording ZIP and backup pairs, in order, without printing paths."""
import json
from pathlib import Path
import sys
import time

from private_args import PrivateParser
from session_quality import identity
from verify_backup import verify


MAX_PAIRS = 32
MAX_SECONDS = 1800


def stamp(path):
    try:
        return identity(path.stat())
    except (OSError, ValueError, OverflowError):
        return None


def summary(report):
    if "status" in report:
        return {"problem": report["status"]}
    item = {key: report[key]["status"] for key in ("archive", "recording", "copy")}
    if "platform" in report:
        item["platform"] = report["platform"]
    if "filesystem" in report["copy"]:
        item["filesystem"] = report["copy"]["filesystem"]
    if "quality_warnings" in report["recording"]:
        item["quality_warnings"] = len(report["recording"]["quality_warnings"])
    return item


def check(pairs, verbose=False):
    if not 1 <= len(pairs) <= MAX_PAIRS:
        raise ValueError("Invalid pair count")
    deadline = time.monotonic() + MAX_SECONDS
    # Recheck all names after the last pair. An earlier file might have changed
    # while a large recording elsewhere in the list was being verified.
    initial = [(stamp(source), stamp(copy)) for source, copy in pairs]
    seen = {}
    items = []
    for index, ((source, copy), stamps) in enumerate(zip(pairs, initial), 1):
        if time.monotonic() >= deadline:
            items.append({"pair": index, "code": 2, "problem": "not_checked"})
            continue
        if verbose:
            print("Pair", index, "of", len(pairs), file=sys.stderr, flush=True)
        report, code = verify(source, copy, verbose, deadline=deadline)
        item = {"pair": index, "code": code, **summary(report)}
        # A second name or swapped pair is not evidence of another backup.
        files = {value[:2] for value in stamps if value is not None}
        reused = sorted({seen[key] for key in files if key in seen})
        if reused:
            item["reused_from"] = reused
            item["code"] = max(code, 1)
        for key in files:
            seen.setdefault(key, index)
        items.append(item)

    for index, ((source, copy), stamps) in enumerate(zip(pairs, initial)):
        item = items[index]
        if item.get("problem") == "not_checked":
            continue
        if (stamp(source), stamp(copy)) != stamps or (None in stamps and item["code"] != 2):
            items[index] = {"pair": index + 1, "code": 2, "problem": "file_changed_or_unavailable"}

    codes = [item["code"] for item in items]
    return {
        "method": "verify-transfers-v1", "requested": len(items),
        "verified": codes.count(0), "review": codes.count(1), "unverified": codes.count(2),
        "results": items,
    }, max(codes)


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--pair", nargs=2, type=Path, action="append", required=True,
                        metavar=("RECORDING", "COPY"),
                        help=f"two paths to check together, repeat for up to {MAX_PAIRS} pairs")
    parser.add_argument("--progress", action="store_true", help="print pair number and progress to stderr")
    args = parser.parse_args(argv)
    if len(args.pair) > MAX_PAIRS:
        parser.error("Too many pairs")
    try:
        result, code = check(args.pair, args.progress)
    except KeyboardInterrupt:
        print("Verification cancelled. No result.", file=sys.stderr)
        return 130
    print(json.dumps(result, sort_keys=True, allow_nan=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
