"""One independently sampled iPhone sensor per relative ZIP."""
from uuid import UUID

from motion_zip import VALUE, check_deflate, check_member_headers, elapsed
from session_quality import GAP, SECOND, read_csv, read_json, require


ALTIMETER_GAP = 10 * SECOND
UNITS = {"gyroscope": "rad/s", "magnetometer": "uT"}
COLUMNS = ("session_id", "stream_id", "sequence", "session_elapsed_ns", "received_elapsed_ns",
           "status", "values_native")


def validate(archive, metadata, end, active):
    """Each schema permits only the selected sensor's native contract."""
    common = {"schema", "clock", "start_ns", "session_id", "source", "stream"}
    stream = metadata["stream"]
    require(isinstance(stream, str) and active == {stream})
    if metadata["schema"] == 6:
        require(set(metadata) == common | {"units", "reference", "reference_elapsed_ns"})
        require(stream == "altimeter" and metadata["units"] == ["m", "kPa"])
        require(metadata["reference"] == "first_event" and end["excluded_before_start"] == 0)
        require(elapsed(metadata["reference_elapsed_ns"]) <= elapsed(end["elapsed_ns"]))
    else:
        require(set(metadata) == common | {"unit", "requested_hz"})
        units = {"accelerometer": "g"} if metadata["schema"] == 3 else UNITS
        require(stream in units and metadata["unit"] == units[stream])
        require(type(metadata["requested_hz"]) is int and metadata["requested_hz"] in (25, 50, 100))
    identifier = UUID(metadata["session_id"])
    require(str(identifier) == metadata["session_id"] and identifier.version == 4)
    require(set(end) == {"reason", "elapsed_ns", "frames", "samples", "stream_status",
                         "excluded_before_start", "timing_warnings"})
    require(end["stream_status"] == "finished")
    excluded, warnings = end["excluded_before_start"], end["timing_warnings"]
    require(type(excluded) is int and type(warnings) is int)
    require(0 <= excluded <= warnings <= end["frames"] + excluded <= 2_000_000)
    if metadata["schema"] in (5, 6):
        require(0 < elapsed(end["elapsed_ns"]) <= 3 * 3600 * SECOND)
        check_member_headers(archive, swift=True)


def gap_limit(name):
    return ALTIMETER_GAP if name == "altimeter" else GAP


def timing_status(measured, received, previous, limit=GAP):
    flags = []
    if received < measured:
        flags.append("early_receipt")
    if previous is not None:
        interval = measured - previous[0]
        if interval < 0:
            flags.append("reversed")
        elif interval == 0:
            flags.append("duplicate")
        if received < previous[1]:
            flags.append("receipt_reversed")
        if interval > limit:
            flags.append("gap")
    return "|".join(flags) or "ok"


def check_excluded_predecessor(status, measured, received, duration):
    """Choose feasible predecessor times. An omitted row must have a negative time."""
    flags = status.split("|")
    # Choose a negative time whenever the claimed relation permits one.
    prior_receipt = received + 1 if "receipt_reversed" in flags else -1
    if "reversed" in flags:
        prior_measurement = measured + 1
    elif "duplicate" in flags:
        prior_measurement = measured
    elif "gap" in flags:
        prior_measurement = min(-1, measured - GAP - 1)
    else:
        prior_measurement = max(-1, measured - GAP)
    previous = prior_measurement, prior_receipt
    require(min(previous) < 0 and max(previous) <= duration)
    require(timing_status(measured, received, previous) == status)


def independent_rows(archive, name, *, checkpoint=None):
    """Cross-check the schema 5 or 6 projection before treating it as a complete series."""
    # Start this full pass only after the reader has applied its channel and size limits.
    info = archive.getinfo(name + ".csv")
    require(info.file_size <= 512 * 1024**2)
    for member in archive.infolist():
        check_deflate(archive, member, checkpoint=checkpoint)
    end = read_json(archive, "end.json")
    altitude = name == "altimeter"
    if altitude:
        reference = read_json(archive, "metadata.json")["reference_elapsed_ns"]
    excluded = end["excluded_before_start"]
    warnings = excluded
    duration = elapsed(end["elapsed_ns"])
    previous = None
    count = 0
    for count, row in enumerate(read_csv(archive, name + ".csv", COLUMNS, exact=True), 1):
        require(count <= end["frames"] and row["sequence"] == str(count))
        measured = elapsed(row["session_elapsed_ns"])
        received = elapsed(row["received_elapsed_ns"])
        fields = row["values_native"].split(" ")
        require(len(fields) == (2 if altitude else 3))
        require(all(len(v) <= 32 and VALUE.fullmatch(v) for v in fields))
        if altitude:
            require(float(fields[1]) > 0 and (count != 1 or row["session_elapsed_ns"] == reference))
        status = row["status"]
        if status != timing_status(measured, received, previous, gap_limit(name)):
            # Flags describe the original predecessor, which may have been omitted.
            require(excluded > 0)
            excluded -= 1
            check_excluded_predecessor(status, measured, received, duration)
        warnings += int(status != "ok")
        previous = (measured, received)
        yield row
    require(count == end["frames"] and warnings == end["timing_warnings"])
