"""Summarize optional Android on-change readings and check an explicitly supplied recording."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import ambient_archive
from private_args import PrivateParser
from replay import ANDROID
from session_quality import number, read_json, require
from verify_backup import Progress, READ_ERRORS, identity, recording, snapshot
from waveform import LimitError


def check(path, standard=None, verbose=False):
    progress = Progress(verbose)
    require(path.is_file())
    with path.open("rb") as source:
        saved = identity(snapshot(path, source))
        result = recording(source, progress, {})
        require(result.get("format") == "android_ambient")
        if standard is not None:
            require(result["pairable"] and standard.is_file())
            source.seek(0)
            with ZipFile(source) as archive:
                meta = read_json(archive, "metadata.json")
            with standard.open("rb") as other:
                before = identity(snapshot(standard, other))
                verified = recording(other, progress, {})
                require(verified["status"] == "counts_match")
                other.seek(0)
                with ZipFile(other) as archive:
                    reference = read_json(archive, "metadata.json")
                    end = read_json(archive, "end.json")
                require(reference["source"] == ANDROID and type(reference["schema"]) is int and
                        reference["schema"] == 1 and reference["clock"] == "elapsedRealtimeNanos")
                expected = ambient_archive.pairing(meta["session_id"], reference["session_id"])
                require(meta["pair_tag"] == expected)
                duration = number(end["elapsed_ns"])
                require(all((stream["last_receipt_ns"] or 0) <= duration for stream in result["streams"].values()))
                require(identity(snapshot(standard, other)) == before)
            result["pairing"] = "same_recording_id"
        else:
            result["pairing"] = "not_checked"
        require(identity(snapshot(path, source)) == saved)
    return result


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--standard", type=Path, help="Standard Android ZIP for an optional identity match")
    parser.add_argument("--progress", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = check(args.archive, args.standard, args.progress)
        print(json.dumps(report, allow_nan=False, sort_keys=True))
        return int(report["review"])
    except LimitError:
        print("The recording exceeds a processing limit.", file=sys.stderr)
    except READ_ERRORS:
        print("Check the optional sensor ZIP and the pairing choice or recording identity.", file=sys.stderr)
    except KeyboardInterrupt:
        print("Check cancelled.", file=sys.stderr)
        return 130
    return 2


if __name__ == "__main__":
    sys.exit(main())
