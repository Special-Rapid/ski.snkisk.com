"""ZIP32 structure shared by the mobile relative motion projections."""
import re
import struct
from zipfile import ZIP_DEFLATED, ZIP_STORED
import zlib

from session_quality import number, require


FIXED_DATE = (2000, 1, 1, 12, 0, 0)
VALUE = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?")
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


def check_member_headers(archive, *, swift=False):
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
            creator = info.create_version + (info.create_system << 8)
            # ZIPFoundation marks ordinary files with Unix file type and mode.
            if swift and creator == 0x0315:
                require(info.external_attr == 0o100644 << 16 and info.flag_bits == UTF8)
            else:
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


def check_deflate(archive, info, *, checkpoint=None):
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
                if checkpoint is not None:
                    checkpoint()
                expanded += len(decoder.decompress(block, 65536))
                require(expanded <= info.file_size and not decoder.unused_data)
                block = decoder.unconsumed_tail
        if checkpoint is not None:
            checkpoint()
        require(decoder.eof and expanded == info.file_size)
    finally:
        source.seek(saved)


def elapsed(text):
    n = number(text)
    require(n >= 0 and str(n) == text)
    return n
