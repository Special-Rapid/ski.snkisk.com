"""Validate an explicitly incomplete iPhone projection for transfer, never for replay."""
import math
from typing import NamedTuple
from uuid import UUID

from iphone_channel import COLUMNS, check_excluded_predecessor, timing_status
from motion_zip import VALUE, check_deflate, check_member_headers, elapsed
from replay import IOS, checked_frames
from session_quality import SECOND, read_csv, read_json, require


CHANNELS = ("attitude", "gravity", "linear-acceleration", "rotation-rate")
MAX_TIME = 3 * 3600 * SECOND


class Row(NamedTuple):
    sequence: int
    measured_ns: int
    received_ns: int
    status: str


def rows(archive, channel, key, last):
    for index, row in enumerate(read_csv(archive, channel + ".csv", COLUMNS, exact=True), 1):
        require(row["sequence"] == str(index) and row["stream_id"] == channel and row["session_id"] == key)
        measured, received = elapsed(row["session_elapsed_ns"]), elapsed(row["received_elapsed_ns"])
        require(max(measured, received) <= last)
        fields = row["values_native"].split(" ")
        require(len(fields) == (4 if channel == "attitude" else 3))
        require(all(len(field) <= 32 and VALUE.fullmatch(field) for field in fields))
        values = tuple(map(float, fields))
        require(all(abs(v) <= 1e12 for v in values))
        if channel == "attitude":
            require(abs(math.hypot(*values) - 1) <= 0.001)
        yield Row(index, measured, received, row["status"])


def inspect(archive, names, meta, progress):
    require(names == {"metadata.json", "recovery.json"} | {channel + ".csv" for channel in CHANNELS})
    require(set(meta) == {"schema", "source", "session_id", "clock", "start_ns", "requested_hz",
                          "attitude_frame", "attitude_direction"})
    require(type(meta["schema"]) is int and meta["schema"] == 7 and meta["source"] == IOS)
    require(meta["clock"] == "sessionElapsed" and meta["start_ns"] == "0")
    require(type(meta["requested_hz"]) is int and meta["requested_hz"] in (25, 50, 100))
    require(meta["attitude_frame"] == "xArbitraryZVertical")
    require(meta["attitude_direction"] in ("unknown", "device_to_reference", "reference_to_device"))
    key = meta["session_id"]
    require(isinstance(key, str))
    identifier = UUID(key)
    require(str(identifier) == key and identifier.version == 4)
    check_member_headers(archive, swift=True)
    for member in archive.infolist():
        check_deflate(archive, member, checkpoint=lambda: progress.motion(0))
    detail = read_json(archive, "recovery.json")
    require(set(detail) == {"reason", "boundary", "frames", "samples", "last_observed_ns",
                            "excluded_before_start", "timing_warnings"})
    require(detail["reason"] == "missing_end")
    require(detail["boundary"] in ("available_end", "partial_row", "unequal_lengths", "inconsistent_row"))
    require(all(type(detail[k]) is int for k in ("frames", "samples", "excluded_before_start", "timing_warnings")))
    frames, excluded = detail["frames"], detail["excluded_before_start"]
    require(excluded >= 0 and 0 < frames <= 2_000_000 - excluded and detail["samples"] == 4 * frames)
    last = elapsed(detail["last_observed_ns"])
    require(last <= MAX_TIME)
    previous = None
    warnings = latest = 0
    sources = [rows(archive, channel, key, last) for channel in CHANNELS]
    for frame in checked_frames(sources, frames):
        sample = frame[0]
        require(all(row.status == sample.status for row in frame))
        pair = sample.measured_ns, sample.received_ns
        if sample.status != timing_status(*pair, previous):
            require(previous is None and excluded > 0)
            check_excluded_predecessor(sample.status, *pair, MAX_TIME)
        warnings += int(sample.status != "ok")
        latest = max(latest, *pair)
        previous = pair
        if sample.sequence % 2048 == 0:
            progress.motion(2048 * len(CHANNELS))
    progress.motion((frames % 2048) * len(CHANNELS))
    require(warnings == detail["timing_warnings"] and latest == last)
    return {"status": "recovered_prefix", "motion_rows": progress.total_rows, **detail}
