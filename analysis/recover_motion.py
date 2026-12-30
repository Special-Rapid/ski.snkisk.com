"""Inspect the intact beginning of each motion stream in an interrupted Android recording."""
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from motion_zip import FIXED_DATE, VALUE
from private_args import PrivateParser
from replay import ANDROID, ATTITUDES, UNCALIBRATED, device_to_reference
import session_quality as quality
import verify_backup as backup
from waveform import LimitError, check_directory


HEADER = (b"session_id,stream_id,sequence,native_timestamp_ns,session_elapsed_ns,"
          b"received_elapsed_ns,received_utc,accuracy,status,values_native\n")
RECOVERY_HEADER = b"sequence,session_elapsed_ns,received_elapsed_ns,accuracy,status,values_native\n"
STATUSES = {"ok", "before_start", "reversed", "duplicate", "gap", "clock_mismatch"}
UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z")
MEMBERS = (backup.ANDROID_FILES | backup.TRAVEL_FILES | {"annotations.json"}
           | {name + ".csv" for name in quality.SENSORS})


def integer(text):
    value = quality.number(text)
    quality.require(str(value) == text)
    return value


def timestamp(text):
    quality.require(isinstance(text, str) and UTC.fullmatch(text))
    quality.instant(text)


def recording(archive, names):
    quality.require(names <= MEMBERS)
    meta = quality.read_json(archive, "metadata.json")
    quality.require(type(meta["schema"]) is int and meta["schema"] == 1 and meta["source"] == ANDROID
                    and meta["clock"] == "elapsedRealtimeNanos")
    key = meta["session_id"]
    quality.require(isinstance(key, str))
    identifier = UUID(key)
    quality.require(str(identifier) == key and identifier.version == 4)
    start = integer(meta["start_ns"])
    quality.require(start >= 0)
    timestamp(meta["start_utc"])
    end = quality.read_json(archive, "end.json")
    reason = end["reason"]
    # An app export substitutes an explicit unclean marker for a missing end file.
    quality.require(reason in quality.END_REASONS - quality.CLEAN_ENDS)
    duration = integer(end["elapsed_ns"]) if "elapsed_ns" in end else None
    quality.require(duration is None or duration >= 0)
    capabilities = quality.read_json(archive, "sensor-capabilities.json")
    quality.require(set(capabilities) <= set(quality.SENSORS))
    quality.require(all(s in ("active", "failed", "unsupported") for s in capabilities.values()))
    if "requested_streams" in meta:
        selected = meta["requested_streams"]
        quality.require(isinstance(selected, list) and len(selected) == len(capabilities)
                        and set(selected) == set(capabilities))
    active = [s for s in quality.SENSORS if capabilities.get(s) == "active"]
    quality.require(active and all(s in active or s + ".csv" not in names for s in quality.SENSORS))
    return key, start, reason, duration, active


def check_values(name, values):
    fields = values.split(" ")
    quality.require(1 <= len(fields) <= 6 and all(len(v) <= 32 and VALUE.fullmatch(v) for v in fields))
    raw = tuple(map(float, fields))
    quality.require(all(math.isfinite(v) and abs(v) <= 1e12 for v in raw))
    if name in ATTITUDES:
        device_to_reference(raw, {"source": ANDROID})
    elif name in UNCALIBRATED:
        quality.require(len(raw) in (3, 6))
    elif name == "pressure":
        quality.require(len(raw) == 1 and raw[0] > 0)
    else:
        quality.require(len(raw) == 3)


def inspect_line(line, key, name, start, index):
    # Session.java emits only unquoted, ASCII fields with a mandatory final LF.
    if len(line) > quality.MAX_ROW_BYTES:
        return "oversized_row"
    if not line.endswith(b"\n"):
        return "unfinished_line"
    fields = line[:-1].decode("ascii").split(",")
    if len(fields) != 10:
        return "invalid_columns"
    if fields[0] != key or fields[1] != name:
        return "wrong_recording_or_sensor"
    if fields[2] != str(index):
        return "sequence_mismatch"
    native, measured, received = map(integer, fields[3:6])
    if native < 0 or native != start + measured or not 0 <= start + received < 2**63:
        return "invalid_clock"
    timestamp(fields[6])
    if fields[7] not in ("-1", "0", "1", "2", "3") or fields[8] not in STATUSES:
        return "invalid_flags"
    check_values(name, fields[9])
    return measured, received, fields[8], fields[7], fields[9]


def inspect_stream(archive, names, key, start, duration, name, progress, output=None):
    result = {"rows": 0, "last_measured_ns": None, "last_received_ns": None,
              "timing_warnings": 0, "boundary": "missing_stream"}
    member = name + ".csv"
    if member not in names:
        return result
    with archive.open(member) as source:
        if source.readline(len(HEADER) + 1) != HEADER:
            result["boundary"] = "invalid_header"
            return result
        previous = None
        while True:
            line = source.readline(quality.MAX_ROW_BYTES + 1)
            if not line:
                result["boundary"] = "end_of_file" if result["rows"] else "no_samples"
                break
            try:
                row = inspect_line(line, key, name, start, result["rows"] + 1)
            except (ValueError, OverflowError):
                row = "invalid_row"
            if isinstance(row, str):
                result["boundary"] = row
                break
            measured, received, status, accuracy, values = row
            # A clock anomaly does not make a complete native reading disappear.
            if (status != "ok" or measured < 0 or received < measured
                    or (duration is not None and max(measured, received) > duration)
                    or (previous and (measured <= previous[0] or received < previous[1]))):
                result["timing_warnings"] += 1
            previous = measured, received
            result["rows"] += 1
            result["last_measured_ns"], result["last_received_ns"] = measured, received
            if output is not None:
                output.write(f"{result['rows']},{measured},{received},{accuracy},{status},{values}\n".encode("ascii"))
            if result["rows"] % 8192 == 0:
                progress.motion(8192)
        progress.motion(result["rows"] % 8192)
    return result


def member(name):
    info = ZipInfo(name, FIXED_DATE)
    info.compress_type = ZIP_DEFLATED
    return info


def recovery_details(stream, reason, item):
    details = {"format": "interrupted-android-motion", "version": 1, "status": "interrupted",
               "reason": reason, "stream": stream, **item}
    return (json.dumps(details, sort_keys=True) + "\n").encode("ascii")


def interrupted_zip(target, stream, reason, read_stream):
    """Build a research copy. Never represent it as a playable mobile recording."""
    with ZipFile(target, "w", allowZip64=False) as archive:
        with archive.open(member("interrupted.csv"), "w") as csv:
            csv.write(RECOVERY_HEADER)
            item = read_stream(stream, csv)
            if not item["rows"]:
                raise EmptyStream
        archive.writestr(member("recovery.json"), recovery_details(stream, reason, item))
    return item


class EmptyStream(ValueError):
    pass


def save_copy(output, stream, reason, read_stream, progress, check_source):
    # The link is the commit point. Concurrent attempts cannot overwrite an existing name.
    if os.path.lexists(output):
        raise FileExistsError
    with TemporaryDirectory(prefix=".ski-recovery-", dir=output.parent) as temporary:
        with NamedTemporaryFile(dir=temporary, delete=False) as staged:
            item = interrupted_zip(staged, stream, reason, read_stream)
            staged.flush()
            os.fsync(staged.fileno())
            with ZipFile(staged) as archive:
                names, _ = backup.check_members(archive, progress)
                quality.require(names == {"interrupted.csv", "recovery.json"})
        progress.check("Ready to save", item["rows"])
        check_source()
        os.link(staged.name, output)
    return item


class RecoveryMismatch(ValueError):
    pass


class CompareBytes:
    """Consume the same bytes that the recovery writer would emit, one row at a time."""

    def __init__(self, source):
        self.source = source

    def write(self, expected):
        if self.source.read(len(expected)) != expected:
            raise RecoveryMismatch

    def finish(self):
        if self.source.read(1):
            raise RecoveryMismatch


def check_copy(path, stream, reason, read_stream, progress, check_source):
    quality.require(path.is_file())
    with path.open("rb") as source:
        before = backup.snapshot(path, source)
        check_directory(source, progress.deadline, max_bytes=backup.MAX_BYTES)
        with ZipFile(source) as archive:
            names, _ = backup.check_members(archive, progress)
            quality.require(names == {"interrupted.csv", "recovery.json"})
            with archive.open("interrupted.csv") as csv:
                compare = CompareBytes(csv)
                compare.write(RECOVERY_HEADER)
                item = read_stream(stream, compare)
                if not item["rows"]:
                    raise EmptyStream
                compare.finish()
            with archive.open("recovery.json") as metadata:
                details = CompareBytes(metadata)
                details.write(recovery_details(stream, reason, item))
                details.finish()
        progress.check("Finished", 1)
        quality.require(backup.identity(backup.snapshot(path, source)) == backup.identity(before))
        check_source()
    return item


def inspect(path, verbose=False, *, stream=None, output=None, check=None):
    progress = backup.Progress(verbose)
    try:
        quality.require(output is None or check is None)
        quality.require((stream is None) == (output is None and check is None))
        quality.require(path.is_file())
        with path.open("rb") as source:
            before = backup.snapshot(path, source)

            def check_source():
                quality.require(backup.identity(backup.snapshot(path, source)) == backup.identity(before))

            check_directory(source, progress.deadline, max_bytes=backup.MAX_BYTES)
            with ZipFile(source) as archive:
                names, _ = backup.check_members(archive, progress)
                key, start, reason, duration, active = recording(archive, names)

                def read_stream(name, destination=None):
                    return inspect_stream(archive, names, key, start, duration, name, progress, destination)

                if stream is None:
                    streams = {s: read_stream(s) for s in active}
                    check_source()
                    progress.check("Finished", 1)
                else:
                    if stream not in active:
                        raise EmptyStream
                    if check is not None:
                        item = check_copy(check, stream, reason, read_stream, progress, check_source)
                    else:
                        item = save_copy(output, stream, reason, read_stream, progress, check_source)
                    streams = {stream: item}
    except LimitError:
        return {"status": "limit_reached"}, 2
    except EmptyStream:
        return {"status": "no_recoverable_rows"}, 2
    except RecoveryMismatch:
        return {"status": "recovery_mismatch"}, 2
    except FileExistsError:
        return {"status": "destination_exists"}, 2
    except backup.READ_ERRORS:
        if check is not None:
            return {"status": "cannot_check_recovery"}, 2
        status = "unreadable_changed_or_unsupported" if output is None else "cannot_recover"
        return {"status": status}, 2
    report = {"status": "interrupted", "reason": reason, "motion_rows": progress.total_rows,
              "streams": streams}
    if output is not None:
        report["recovery"] = {"status": "saved", "stream": stream}
    if check is not None:
        report["recovery"] = {"status": "prefix_matches", "stream": stream}
    return report, 1


def main(argv=None):
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("recording", type=Path, help="private standard Android ZIP")
    parser.add_argument("--progress", action="store_true", help="report progress to stderr")
    parser.add_argument("--stream", choices=quality.SENSORS, action="append",
                        help="one sensor to save or check")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output", type=Path, action="append", help="new private recovery ZIP")
    mode.add_argument("--check", type=Path, action="append",
                      help="compare an existing recovery ZIP against the original")
    args = parser.parse_args(argv)
    if args.stream or args.output or args.check:
        if len(args.stream or []) != 1 or len(args.output or args.check or []) != 1:
            parser.error("Specify one stream and one recovery file together.")
    try:
        report, code = inspect(args.recording, args.progress, stream=args.stream[0] if args.stream else None,
                               output=args.output[0] if args.output else None,
                               check=args.check[0] if args.check else None)
    except KeyboardInterrupt:
        print("Cancelled. Check the destination before retrying." if args.output else
              "Inspection cancelled. No result.", file=sys.stderr)
        return 130
    print(json.dumps(report, sort_keys=True, allow_nan=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
