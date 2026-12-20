"""Android motion-only projection. Keep the complete recording separate from this interchange file."""
import re
import struct
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZIP_STORED
import zlib

from session_quality import SECOND, number, read_csv, recording_plan, require, timeline


# North-referenced rotation, raw calibration offsets, magnetic field and pressure stay private.
CHANNELS = ("accelerometer", "gyroscope", "gravity", "linear-acceleration", "game-rotation-vector")
COLUMNS = ("session_id", "stream_id", "sequence", "session_elapsed_ns", "received_elapsed_ns",
           "accuracy", "status", "values_native")
RATES = {25, 50, 100}
FIXED_DATE = (2000, 1, 1, 12, 0, 0)
VALUE = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?")
MAX_ROWS = 16_000_000
LOCAL_HEADER = struct.Struct("<4s5H3I2H")
DESCRIPTOR = struct.Struct("<4s3I")
CENTRAL_HEADER = struct.Struct("<4s6H3I5H2I")
FOOTER = struct.Struct("<4s4H2IH")
STREAMED = 1 << 3
UTF8 = 1 << 11


def checked_sizes(info):
    sizes = info.CRC, info.compress_size, info.file_size
    require(max(sizes) < 2**32)
    if info.compress_type == ZIP_STORED:
        require(info.compress_size == info.file_size)
    else:
        require(info.compress_type == ZIP_DEFLATED)
    return sizes


def check_member_headers(archive):
    """Match the two ZIP32 headers and, for a streaming writer, its signed data descriptor."""
    require(not archive.comment)
    source = archive.fp
    saved = source.tell()
    try:
        year, month, day, hour, minute, second = FIXED_DATE
        date = ((year - 1980) << 9) | (month << 5) | day
        clock = (hour << 11) | (minute << 5) | (second // 2)
        directory = bytearray()
        offset = 0
        for info in archive.infolist():
            require(info.header_offset == offset and info.orig_filename == info.filename)
            require(not info.extra and not info.comment and not info.reserved)
            require(info.extract_version in (10, 20) and info.flag_bits & ~(UTF8 | STREAMED) == 0)
            name = info.filename.encode("ascii")
            common = info.extract_version, info.flag_bits, info.compress_type, clock, date
            sizes = checked_sizes(info)
            # Android ZipOutputStream defers these three values until the member is complete.
            streamed = info.flag_bits & STREAMED
            local = (0, 0, 0) if streamed else sizes
            source.seek(offset)
            header = LOCAL_HEADER.pack(b"PK\x03\x04", *common, *local, len(name), 0)
            require(source.read(len(header)) == header and source.read(len(name)) == name)
            source.seek(info.compress_size, 1)
            if streamed:
                require(source.read(DESCRIPTOR.size) == DESCRIPTOR.pack(b"PK\x07\x08", *sizes))
            # The two supported writers use ordinary file entries with no disk or internal flags.
            creator = info.create_version + (info.create_system << 8)
            require(creator in (10, 20, 0x0314) and info.external_attr in (0, 0o600 << 16))
            directory.extend(CENTRAL_HEADER.pack(b"PK\x01\x02", creator, *common, *sizes,
                                                 len(name), 0, 0, 0, 0, info.external_attr, offset))
            directory.extend(name)
            offset = source.tell()
            require(offset < 2**32)
        count = len(archive.infolist())
        require(source.read(len(directory)) == directory)
        footer = FOOTER.pack(b"PK\x05\x06", 0, 0, count, count, len(directory), offset, 0)
        require(source.read(len(footer)) == footer and not source.read(1))
    finally:
        source.seek(saved)


def check_deflate(archive, info):
    """Require one complete raw DEFLATE stream of exactly the stated lengths."""
    if info.compress_type != ZIP_DEFLATED:
        return
    # The headers already guarantee ASCII names and no extra fields.
    source = archive.fp
    saved = source.tell()
    try:
        source.seek(info.header_offset + LOCAL_HEADER.size + len(info.filename))
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        remaining = info.compress_size
        expanded = 0
        while remaining:
            require(not decoder.eof)
            block = source.read(min(remaining, 65536))
            require(block)
            remaining -= len(block)
            while block:
                expanded += len(decoder.decompress(block, 65536))
                require(expanded <= info.file_size and not decoder.unused_data)
                block = decoder.unconsumed_tail
        require(decoder.eof and expanded == info.file_size)
    finally:
        source.seek(saved)


def elapsed(text):
    n = number(text)
    require(n >= 0 and str(n) == text)
    return n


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
