"""Validate the separate iPhone travel ZIP without exposing individual readings."""
from collections import Counter
import math
import re
import time
from uuid import UUID

from session_quality import CLEAN_ENDS, SECOND, number, read_csv, read_json, require
from waveform import MAX_SPAN, limit


SOURCE = "iOS Core Location"
COLUMNS = ("session_id", "sequence", "estimated_elapsed_ns", "received_elapsed_ns", "timing",
           "speed_mps", "speed_accuracy_mps", "speed_valid", "course_deg", "course_accuracy_deg",
           "course_valid", "horizontal_accuracy_m", "simulated", "accessory")
STATES = {"finished", "silent", "notAuthorized", "reducedAccuracy", "unavailable",
          "sensorError", "overloaded", "lowStorage", "clockChanged", "limitReached"}
HELD = ("future", "stale", "duplicate", "reversed")
SILENCE = 30 * SECOND
ROW_LIMIT = 100_000


def scalar(text):
    require(re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text))
    value = float(text)
    require(math.isfinite(value))
    return value


def flags(row, estimated):
    usable = scalar(row["horizontal_accuracy_m"]) >= 0 and estimated
    speed, speed_error = scalar(row["speed_mps"]), scalar(row["speed_accuracy_mps"])
    course, course_error = scalar(row["course_deg"]), scalar(row["course_accuracy_deg"])
    valid_speed = usable and speed >= 0 and speed_error >= 0
    valid_course = usable and 0 <= course < 360 and course_error >= 0
    require(row["speed_valid"] == str(valid_speed).lower() and row["course_valid"] == str(valid_course).lower())
    return valid_speed, valid_course


def inspect(archive, names, meta, deadline):
    require(names == {"metadata.json", "travel.csv", "end.json"})
    require(set(meta) == {"schema", "source", "clock", "session_id", "start_ns"})
    require(type(meta["schema"]) is int and meta["schema"] == 9 and meta["source"] == SOURCE
            and meta["clock"] == "sessionElapsed" and meta["start_ns"] == "0")
    session = meta["session_id"]
    require(isinstance(session, str) and str(UUID(session)) == session)
    end = read_json(archive, "end.json")
    require(set(end) == {"reason", "elapsed_ns", "samples", "travel_status", "held", "valid_speed", "valid_course"})
    require(end["reason"] in CLEAN_ENDS and end["travel_status"] in STATES)
    require(all(type(end[k]) is int for k in ("samples", "held", "valid_speed", "valid_course")))
    duration = number(end["elapsed_ns"])
    require(0 < duration <= MAX_SPAN and 0 < end["samples"] <= ROW_LIMIT)
    require(end["travel_status"] != "limitReached" or end["samples"] == ROW_LIMIT)
    limit(archive.getinfo("travel.csv").file_size <= 64 * 1024**2)
    counts = Counter()
    timing = Counter()
    sources = {key: Counter() for key in ("simulated", "accessory")}
    previous, latest = 0, None
    max_gap = max_age = 0
    for n, row in enumerate(read_csv(archive, "travel.csv", COLUMNS, exact=True), 1):
        limit(time.monotonic() <= deadline)
        require(n <= end["samples"] and row["session_id"] == session and row["sequence"] == str(n))
        received = number(row["received_elapsed_ns"])
        require(previous <= received <= duration)
        previous = received
        status = row["timing"]
        timing[status] += 1
        estimated = status == "estimated"
        if estimated:
            stamp = number(row["estimated_elapsed_ns"])
            require(0 <= stamp <= received and 0 <= received - stamp <= 5 * SECOND)
            require(latest is None or stamp > latest)
            max_gap = max(max_gap, stamp - (latest or 0))
            max_age = max(max_age, received - stamp)
            latest = stamp
        else:
            require(status in HELD and row["estimated_elapsed_ns"] == "")
            if status in ("duplicate", "reversed"):
                require(latest is not None)
            counts["held"] += 1
        speed, course = flags(row, estimated)
        counts["samples"] += 1
        counts["valid_speed"] += int(speed)
        counts["valid_course"] += int(course)
        for key in sources:
            require(row[key] in ("true", "false", "unknown"))
            sources[key][row[key]] += 1
    require(all(counts[k] == end[k] for k in ("samples", "held", "valid_speed", "valid_course")))
    require(end["travel_status"] != "finished" or counts["valid_speed"] + counts["valid_course"] > 0)
    max_gap = max(max_gap, duration - (latest or 0))
    issues = []
    if end["travel_status"] != "finished":
        issues.append("subscription_ended" if end["travel_status"] != "silent" else "no_recent_reading")
    if counts["held"]:
        issues.append("held_measurements")
    if any(counts[k] < counts["samples"] for k in ("valid_speed", "valid_course")):
        issues.append("missing_fields")
    if max_gap >= SILENCE:
        issues.append("measurement_gap")
    if sources["simulated"]["true"]:
        issues.append("simulated")
    return {
        "status": "recorded", "platform": "ios", "reason": end["reason"], "terminal": end["travel_status"],
        "duration_ns": duration, "samples": counts["samples"], "held": counts["held"],
        "timing": dict(timing), "sources": sources,
        "valid_speed": counts["valid_speed"], "valid_course": counts["valid_course"],
        "estimated_max_gap_including_edges_ns": max_gap,
        "max_age_ns": max_age if latest is not None else None, "issues": issues,
    }
