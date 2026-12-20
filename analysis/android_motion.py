"""Android motion-only projection. Keep the complete recording separate from this interchange file."""
from uuid import UUID

from motion_zip import VALUE, check_deflate, check_member_headers, elapsed
from session_quality import SECOND, read_csv, recording_plan, require, timeline


# North-referenced rotation, raw calibration offsets, magnetic field and pressure stay private.
CHANNELS = ("accelerometer", "gyroscope", "gravity", "linear-acceleration", "game-rotation-vector")
COLUMNS = ("session_id", "stream_id", "sequence", "session_elapsed_ns", "received_elapsed_ns",
           "accuracy", "status", "values_native")
RATES = {25, 50, 100}
MAX_ROWS = 16_000_000


def validate(archive, meta, end, capabilities, active, duration):
    require(set(meta) == {"schema", "source", "clock", "start_ns", "session_id", "requested_hz"})
    require(meta["start_ns"] == "0")
    key = UUID(meta["session_id"])
    require(key.version == 4 and str(key) == meta["session_id"])
    require(type(meta["requested_hz"]) is int and meta["requested_hz"] in RATES)
    require(active and active <= set(CHANNELS) and set(capabilities) == active)
    members = {"metadata.json", "sensor-capabilities.json", "end.json", "events.csv"}
    require(set(archive.namelist()) == members | {name + ".csv" for name in active})
    check_member_headers(archive)
    for member in members:
        check_deflate(archive, archive.getinfo(member))

    require(set(end) == {"reason", "elapsed_ns", "samples", "stream_counts", "pause_count",
                         "paused_ns", "rate_changes", "final_requested_hz"})
    require(0 < elapsed(end["elapsed_ns"]) == duration <= 3 * 3600 * SECOND)
    require(elapsed(end["paused_ns"]) <= duration)
    counts = end["stream_counts"]
    require(isinstance(counts, dict) and set(counts) == active)
    require(all(type(n) is int and n > 0 for n in counts.values()))
    require(type(end["samples"]) is int and end["samples"] == sum(counts.values()) <= MAX_ROWS)

    allowed = ({"pause", "resume"} | {f"rate_{hz}hz" for hz in RATES}
               | {"resume_failed_" + name for name in active})
    require(archive.getinfo("events.csv").file_size <= 1024 * 1024)
    for event in read_csv(archive, "events.csv", ("session_elapsed_ns", "event"), exact=True):
        require(event["event"] in allowed and elapsed(event["session_elapsed_ns"]) <= duration)
    issues = set()
    _, pauses = timeline(archive, end, issues)
    plan = recording_plan(pauses, duration, meta["requested_hz"], active, end, issues, projected=True)
    require(plan and not issues)


def check_row(row, sequence, measured, received):
    require(str(sequence) == row["sequence"] and str(measured) == row["session_elapsed_ns"]
            and str(received) == row["received_elapsed_ns"])
    require(row["accuracy"] in ("-1", "0", "1", "2", "3"))
    require(row["status"] in ("ok", "gap", "clock_mismatch"))
    if row["status"] != "gap":
        require((row["status"] == "clock_mismatch") == (measured - received > SECOND))
    fields = row["values_native"].split(" ")
    require(3 <= len(fields) <= 5 and all(len(item) <= 32 and VALUE.fullmatch(item) for item in fields))
