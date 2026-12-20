"""Use Android's self-reported intervals as context, never as reference turns."""
from bisect import bisect_right
from datetime import datetime
import re

from session_quality import number, read_json, require, SECOND


KINDS = {"stopped", "walking", "preparation", "skiing", "long_turns", "short_turns",
         "lift", "transit", "handling", "unknown"}
CONFIDENCE = {"unknown", "low", "medium", "high"}
CHANGE = {"revision", "id", "action", "at_utc"}
INTERVAL = {"start_ns", "end_ns", "kind", "confidence"}


def seconds_text(ns):
    return f"{ns // SECOND}.{ns % SECOND:09d}".rstrip("0").rstrip(".")


def validate_change(row, duration):
    require(isinstance(row, dict))
    revision, key, action = row["revision"], row["id"], row["action"]
    require(type(revision) is int and type(key) is int and 1 <= key <= revision)
    stamp = row["at_utc"]
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z", stamp))
    datetime.fromisoformat(stamp[:19])
    if action == "delete":
        require(set(row) == CHANGE and key < revision)
        return
    require(set(row) == CHANGE | INTERVAL)
    require(action == ("create" if revision == key else "update"))
    start, end = number(row["start_ns"]), number(row["end_ns"])
    require(0 <= start < end <= duration)
    require((str(start), str(end)) == (row["start_ns"], row["end_ns"]))
    require(row["kind"] in KINDS and row["confidence"] in CONFIDENCE)


def current_intervals(archive, session, duration):
    if "annotations.json" not in archive.namelist():
        return []
    data = read_json(archive, "annotations.json")
    require(type(data["schema"]) is int and data["schema"] == 1)
    require(data["session_id"] == session and data["duration_ns"] == str(duration))
    require(data["author"] == "self" and data["method"] == "manual_after_session")
    history, current = data["history"], data["current"]
    require(isinstance(history, list) and isinstance(current, list))
    require(type(data["revision"]) is int and data["revision"] == len(history))
    entries = {}
    for i, row in enumerate(history, 1):
        validate_change(row, duration)
        key = row["id"]
        require(row["revision"] == i and (key == i or key in entries))
        if row["action"] == "delete":
            del entries[key]
        else:
            entries[key] = row
    # Validate types on both sides. Python equality alone treats booleans as integers.
    for row in current:
        validate_change(row, duration)
    require(list(entries.values()) == current)
    return sorted(current, key=lambda row: int(row["start_ns"]))


def hints(entries, pauses):
    """Mark intersections, including nesting, without comparing all pairs."""
    ends = [pause.end for pause in pauses]
    latest = 0
    for i, row in enumerate(entries):
        start, end = int(row["start_ns"]), int(row["end_ns"])
        overlaps = start < latest or (i + 1 < len(entries) and int(entries[i + 1]["start_ns"]) < end)
        latest = max(end, latest)
        j = bisect_right(ends, start)
        paused = j < len(pauses) and pauses[j].start < end
        yield (seconds_text(start), seconds_text(end), row["kind"], row["confidence"],
               int(row["action"] == "update"), int(overlaps), int(paused))
