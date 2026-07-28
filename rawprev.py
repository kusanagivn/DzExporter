#!/usr/bin/env python3
"""
rawprev.py - Extract embedded JPEG previews (JpgFromRaw / PreviewImage)
from RAW files.

Concept
(similar to cdown's jpgfromraw, but implemented in Python):

  1. Read ONLY the required metadata section (about the first 64 KB
     of the file) using os.pread().

  2. Disable kernel readahead with posix_fadvise(..., POSIX_FADV_RANDOM)
     to prevent the system from reading ahead into the RAW sensor data.
     This is one of the main reasons ExifTool can be slower.

  3. Copy the JPEG using os.copy_file_range(), allowing the copy to
     happen inside the kernel with zero-copy I/O. The image data never
     passes through Python user space.

  4. Process files concurrently. The workload consists almost entirely
     of system calls, which release the GIL, so threads scale well.

Steps 2 and 3 are POSIX-only optimizations. On Windows they are simply
skipped: pread() falls back to lseek+read (see _pread) and the copy runs
through the ordinary read/write path, so results are identical -- only the
throughput of the fast path is lost.

Supported formats:
CR2, CR3, NEF, ARW/SR2, DNG, ORF, RW2, RAF, PEF, and other
TIFF-based RAW formats.

Usage:

    python3 rawprev.py /path/to/RAW /path/to/OUT -j 8
    python3 rawprev.py image.CR3 --stdout > preview.jpg
"""

from __future__ import annotations

import argparse
import os
import re
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HDR_WINDOW = 128 * 1024          # default metadata read window
MIN_BLOB = 8 * 1024              # only inspect tags with data larger than 8 KB
CHUNK = 4 * 1024 * 1024          # chunk size for the fallback path

# Windows opens file descriptors in text mode by default, which translates
# CRLF and stops at Ctrl-Z (0x1A) -- silently corrupting JPEG bytes. Every
# os.open() here is binary.
_O_BINARY = getattr(os, 'O_BINARY', 0)
_HAVE_PREAD = hasattr(os, 'pread')

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2,
             9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
TYPE_FMT = {1: 'B', 2: 'B', 3: 'H', 4: 'I', 6: 'b', 7: 'B',
            8: 'h', 9: 'i', 11: 'f', 12: 'd', 13: 'I', 16: 'Q', 17: 'q'}

RAW_EXTS = {'.cr2', '.cr3', '.crw', '.nef', '.nrw', '.arw', '.srf', '.sr2',
            '.dng', '.orf', '.rw2', '.raf', '.pef', '.raw', '.3fr', '.iiq',
            '.rwl', '.mrw', '.x3f', '.tif', '.tiff'}


# --------------------------------------------------------------------------
# Read files using a sliding window: never mmap the entire file, no readahead
# --------------------------------------------------------------------------
def _pread(fd, n: int, off: int) -> bytes:
    """Positional read that does not disturb the fd's own seek offset.

    os.pread() is POSIX-only; on Windows it does not exist at all, so fall
    back to lseek+read. That fallback is safe here only because no file
    descriptor is ever shared between threads -- process(), read_jpeg_rating()
    and read_xmp_file_rating() each open, use and close their own fd -- so
    there is no seek position to race over.

    Unlike a bare read(), this loops until `n` bytes are collected or EOF is
    hit, since callers treat a short return as "the file ended here".
    """
    if _HAVE_PREAD:
        return os.pread(fd, n, off)
    os.lseek(fd, off, os.SEEK_SET)
    chunks = []
    remaining = n
    while remaining > 0:
        block = os.read(fd, remaining)
        if not block:
            break
        chunks.append(block)
        remaining -= len(block)
    if not chunks:
        return b''
    return chunks[0] if len(chunks) == 1 else b''.join(chunks)


class Window:
    __slots__ = ('fd', 'size', 'base', 'buf')

    def __init__(self, fd: int, size: int):
        self.fd = fd
        self.size = size
        self.base = 0
        self.buf = _pread(fd, min(HDR_WINDOW, size), 0)

    def get(self, off: int, n: int) -> bytes:
        if off < 0 or n <= 0 or off + n > self.size:
            raise ValueError('read outside file bounds')
        rel = off - self.base
        if rel >= 0 and rel + n <= len(self.buf):
            return self.buf[rel:rel + n]
        if n > HDR_WINDOW:                       # large request -> read directly
            return _pread(self.fd, n, off)
        start = (off // 4096) * 4096             # align to the page boundary
        length = min(HDR_WINDOW, self.size - start)
        self.base = start
        self.buf = _pread(self.fd, length, start)
        rel = off - start
        return self.buf[rel:rel + n]


# --------------------------------------------------------------------------
# TIFF / EXIF IFD walker
# --------------------------------------------------------------------------
class Cand:
    """A JPEG candidate: offset, length, and priority."""
    __slots__ = ('off', 'len', 'src')

    def __init__(self, off, length, src):
        self.off, self.len, self.src = off, length, src

    def __repr__(self):
        return f'<{self.src} @{self.off} {self.len}B>'


def _values(w: Window, base: int, e: str, typ: int, count: int,
            raw4: bytes, limit: int = 16):
    tsz = TYPE_SIZE.get(typ)
    if not tsz or count <= 0:
        return []
    if typ in (5, 10):  # RATIONAL / SRATIONAL: pairs of (u)int32, never inline
        off = struct.unpack(e + 'I', raw4)[0] + base
        n = min(count, limit)
        if off + n * tsz > w.size:
            return []
        data = w.get(off, n * tsz)
        n = min(n, len(data) // tsz)
        if n <= 0:
            return []
        sub_fmt = 'I' if typ == 5 else 'i'
        flat = struct.unpack_from(f'{e}{n * 2}{sub_fmt}', data, 0)
        return [(flat[i], flat[i + 1]) for i in range(0, len(flat), 2)]
    fmt = TYPE_FMT.get(typ)
    if not fmt:
        return []
    total = tsz * count
    if total <= 4:
        data, n = raw4, count
    else:
        off = struct.unpack(e + 'I', raw4)[0] + base
        n = min(count, limit)
        if off + n * tsz > w.size:
            return []
        data = w.get(off, n * tsz)
    n = min(n, len(data) // tsz)
    if n <= 0:
        return []
    return list(struct.unpack_from(f'{e}{n}{fmt}', data, 0))


def _ascii(w: Window, base: int, e: str, count: int, raw4: bytes) -> str:
    if count <= 4:
        data = raw4[:count]
    else:
        off = struct.unpack(e + 'I', raw4)[0] + base
        if off < 0 or off + count > w.size:
            return ''
        data = w.get(off, count)
    data = data.split(b'\x00', 1)[0]
    # EXIF's ASCII type is nominally 7-bit, but tools in the wild (this
    # tool included, via exiftool) commonly write UTF-8 into it for
    # Artist/Copyright/ImageDescription. Try UTF-8, fall back to Latin-1
    # (always succeeds -- 1 byte per code point) rather than mangling
    # non-ASCII bytes with a lossy 'ascii'/'replace' decode.
    try:
        return data.decode('utf-8').strip()
    except UnicodeDecodeError:
        return data.decode('latin-1').strip()


def _blob_offset(e: str, typ: int, count: int, raw4: bytes):
    """Absolute offset of tag data when it is stored outside the entry."""
    tsz = TYPE_SIZE.get(typ, 0)
    if tsz * count <= 4:
        return None
    return struct.unpack(e + 'I', raw4)[0]


def walk_ifd(w: Window, e: str, base: int, ifd_off: int,
             cands: list, seen: set, depth: int = 0, chain: bool = True):
    """Walk an IFD (and its linked IFD chain), collecting JPEG candidates."""
    if depth > 6:
        return
    while ifd_off:
        abs_ifd = base + ifd_off
        if abs_ifd in seen or abs_ifd + 2 > w.size:
            return
        seen.add(abs_ifd)
        try:
            n = struct.unpack(e + 'H', w.get(abs_ifd, 2))[0]
        except Exception:
            return
        if n == 0 or n > 512 or abs_ifd + 2 + n * 12 + 4 > w.size:
            return

        tags = {}
        subifds, makernote = [], None
        for i in range(n):
            try:
                ent = w.get(abs_ifd + 2 + i * 12, 12)
            except Exception:
                break
            tag, typ = struct.unpack_from(e + 'HH', ent, 0)
            count = struct.unpack_from(e + 'I', ent, 4)[0]
            raw4 = ent[8:12]

            if tag in (0x0111, 0x0117, 0x0201, 0x0202, 0x0103,
                       0x00FE, 0x0100, 0x0101, 0x0011, 0x8769):
                tags[tag] = _values(w, base, e, typ, count, raw4)
            elif tag == 0x014A:                      # SubIFDs
                subifds = _values(w, base, e, typ, count, raw4, limit=8)
            elif tag == 0x927C:                      # MakerNote
                off = _blob_offset(e, typ, count, raw4)
                if off is not None:
                    makernote = (off + base, TYPE_SIZE.get(typ, 1) * count)
            elif typ in (1, 7) and TYPE_SIZE.get(typ, 1) * count > MIN_BLOB:
                # blob tag (for example, Panasonic 0x002E JpgFromRaw, Olympus, etc.)
                off = _blob_offset(e, typ, count, raw4)
                if off is not None:
                    off += base
                    if off + 3 <= w.size:
                        try:
                            if w.get(off, 3) == b'\xff\xd8\xff':
                                cands.append(Cand(off, count, f'tag{tag:04X}'))
                        except Exception:
                            pass

        # (a) StripOffsets + StripByteCounts with Compression = JPEG
        comp = tags.get(0x0103, [None])[0]
        so, sbc = tags.get(0x0111), tags.get(0x0117)
        if so and sbc and comp in (6, 7, 99, None):
            cands.append(Cand(base + so[0], sbc[0], 'strip'))

        # (b) JPEGInterchangeFormat (thumbnail / PreviewImage / JpgFromRaw)
        jif, jifl = tags.get(0x0201), tags.get(0x0202)
        if jif and jifl and jifl[0] > 0:
            cands.append(Cand(base + jif[0], jifl[0], 'jif'))

        # (c) EXIF IFD (may contain a preview)
        exif = tags.get(0x8769)
        if exif:
            walk_ifd(w, e, base, exif[0], cands, seen, depth + 1, chain=False)

        for s in subifds:
            walk_ifd(w, e, base, s, cands, seen, depth + 1, chain=False)

        if makernote:
            walk_makernote(w, e, makernote[0], makernote[1],
                           cands, seen, depth + 1)

        if not chain:
            return
        try:
            nxt = struct.unpack(e + 'I', w.get(abs_ifd + 2 + n * 12, 4))[0]
        except Exception:
            return
        if nxt == 0 or nxt == ifd_off:
            return
        ifd_off = nxt


def _flat_ifd_entries(w: Window, e: str, ifd_off: int, limit: int = 400):
    """{tag: raw4} for a flat IFD, for tags whose value is a single inline
    LONG/IFD (fits in the 4-byte entry field) -- no blob/offset chasing."""
    try:
        n = struct.unpack(e + 'H', w.get(ifd_off, 2))[0]
    except Exception:
        return {}
    if n <= 0 or n > limit:
        return {}
    entries = {}
    for i in range(n):
        try:
            ent = w.get(ifd_off + 2 + i * 12, 12)
        except Exception:
            break
        tag = struct.unpack_from(e + 'H', ent, 0)[0]
        entries[tag] = struct.unpack_from(e + 'I', ent, 8)[0]
    return entries


def _olympus_preview(w: Window, e: str, base: int, ifd_off: int):
    """Olympus/OM System MakerNote: CameraSettingsIFD (tag 0x2020) holds
    PreviewImageStart (0x0101) / PreviewImageLength (0x0102). Both are
    offsets relative to the maker note's own start (`base`), unlike
    Canon/Sony/Pentax, which use file-relative offsets."""
    top = _flat_ifd_entries(w, e, ifd_off)
    cam_off = top.get(0x2020)
    if cam_off is None:
        return None
    cam = _flat_ifd_entries(w, e, base + cam_off)
    start, length = cam.get(0x0101), cam.get(0x0102)
    if start is None or not length:
        return None
    img_off = base + start
    if img_off < 0 or img_off + 3 > w.size:
        return None
    return Cand(img_off, length, 'olympus')


def walk_makernote(w: Window, e: str, off: int, size: int,
                   cands: list, seen: set, depth: int):
    """Canon/Sony: flat IFD with file-relative offsets. Nikon: nested TIFF."""
    if depth > 6 or off + 16 > w.size:
        return
    try:
        head = w.get(off, 16)
    except Exception:
        return

    if head[:6] == b'Nikon\x00':
        tiff = off + 10
        if tiff + 8 > w.size:
            return
        bo = w.get(tiff, 2)
        ne = '<' if bo == b'II' else '>'
        first = struct.unpack(ne + 'I', w.get(tiff + 4, 4))[0]
        nc: list = []
        walk_ifd(w, ne, tiff, first, nc, seen, depth + 1, chain=False)
        cands.extend(nc)
        # Nikon tag 0x0011 -> offset to the preview IFD (relative to TIFF)
        return

    if head[:5] == b'OLYMP' or head[:9] == b'OM SYSTEM':
        # Olympus/OM System: flat IFD, but offsets are relative to `off`
        # (the maker note start), not the file start. skip=8 is the
        # classic "OLYMP\0" + 2-byte version header; skip=16 is the
        # newer "OM SYSTEM\0\0\0" + "II" + 2-byte marker header.
        for skip in (8, 16):
            pos = off + skip
            if pos + 6 > w.size:
                continue
            cand = _olympus_preview(w, e, off, pos)
            if cand:
                cands.append(cand)
                return
        return

    # Canon / Sony / Pentax: flat IFD with file-relative offsets. Some
    # manufacturers insert a header before the IFD ("SONY DSC \0\0\0",
    # "AOC\0", "Panasonic\0\0\0", etc.), so try several plausible positions.
    for skip in (0, 8, 10, 12, 14, 16):
        pos = off + skip
        if pos + 6 > w.size:
            break
        try:
            n = struct.unpack(e + 'H', w.get(pos, 2))[0]
        except Exception:
            continue
        if 0 < n <= 300 and pos + 2 + n * 12 + 4 <= w.size:
            before = len(cands)
            walk_ifd(w, e, 0, pos, cands, seen, depth + 1, chain=False)
            if len(cands) > before or skip == 0:
                return


def _tiff_header(w: Window):
    """(byte-order char, IFD0 offset) for a TIFF-based RAW, or None."""
    head = w.get(0, 16)
    bo = head[:2]
    if bo == b'II':
        e = '<'
    elif bo == b'MM':
        e = '>'
    else:
        return None
    magic = struct.unpack(e + 'H', head[2:4])[0]
    if magic not in (42, 0x4F52, 0x5352, 0x0055, 43):
        return None
    first = struct.unpack(e + 'I', head[4:8])[0]
    return e, first


def scan_tiff(w: Window) -> list:
    hdr = _tiff_header(w)
    if hdr is None:
        return []
    e, first = hdr
    cands: list = []
    walk_ifd(w, e, 0, first, cands, set())
    return cands


# --------------------------------------------------------------------------
# EXIF extraction (Make/Model/exposure/GPS) for embedding into the output
# --------------------------------------------------------------------------
def _read_ifd_tags(w: Window, e: str, base: int, ifd_off: int, wanted: dict):
    """Read specific tags from a flat IFD. `wanted` maps
    tag_id -> (name, expected_TIFF_types).

    A tag ID whose on-disk type doesn't match what that tag is supposed
    to be is skipped -- some vendors (e.g. Panasonic RW2) reuse standard
    tag IDs for their own unrelated proprietary data, so trusting the ID
    alone can misread garbage as, say, a resolution rational.

    Returns {name: value}: ASCII decoded to str, single-count values
    unwrapped, RATIONAL as (numerator, denominator) tuple(s).
    """
    try:
        n = struct.unpack(e + 'H', w.get(ifd_off, 2))[0]
    except Exception:
        return {}
    if n <= 0 or n > 400:
        return {}
    out = {}
    for i in range(n):
        try:
            ent = w.get(ifd_off + 2 + i * 12, 12)
        except Exception:
            break
        tag, typ = struct.unpack_from(e + 'HH', ent, 0)
        spec = wanted.get(tag)
        if spec is None:
            continue
        name, expected_types = spec
        if typ not in expected_types:
            continue
        count = struct.unpack_from(e + 'I', ent, 4)[0]
        raw4 = ent[8:12]
        try:
            if typ == 2:
                val = _ascii(w, base, e, count, raw4)
                if val:
                    out[name] = val
            else:
                vals = _values(w, base, e, typ, count, raw4)
                if vals:
                    out[name] = vals[0] if count == 1 else vals
        except Exception:
            continue
    return out


# IFD0-level tags (also CR3's CMT1 mini-TIFF -- see _cr3_exif_tags).
# tag_id -> (name, expected TIFF types) -- see _read_ifd_tags for why the
# type is checked rather than trusting the tag ID alone.
_IFD0_TAGS = {
    0x010E: ('ImageDescription', (2,)), 0x010F: ('Make', (2,)),
    0x0110: ('Model', (2,)), 0x0112: ('Orientation', (3,)),
    0x011A: ('XResolution', (5,)), 0x011B: ('YResolution', (5,)),
    0x0128: ('ResolutionUnit', (3,)), 0x0131: ('Software', (2,)),
    0x0132: ('DateTime', (2,)), 0x013B: ('Artist', (2,)),
    0x8298: ('Copyright', (2,)),
    0x8769: ('ExifIFD', (4, 13)), 0x8825: ('GPSIFD', (4, 13)),
}
# ExifIFD-level tags (also CR3's CMT2 mini-TIFF).
_EXIF_TAGS = {
    0x829A: ('ExposureTime', (5,)), 0x829D: ('FNumber', (5,)),
    0x8822: ('ExposureProgram', (3,)), 0x8827: ('ISOSpeedRatings', (3,)),
    0x9003: ('DateTimeOriginal', (2,)), 0x9004: ('CreateDate', (2,)),
    0x9011: ('OffsetTimeOriginal', (2,)),
    0x9204: ('ExposureBiasValue', (10,)), 0x9207: ('MeteringMode', (3,)),
    0x9209: ('Flash', (3,)), 0x920A: ('FocalLength', (5,)),
    0xA001: ('ColorSpace', (3,)), 0xA002: ('ExifImageWidth', (3, 4)),
    0xA003: ('ExifImageHeight', (3, 4)), 0xA403: ('WhiteBalance', (3,)),
    0xA405: ('FocalLengthIn35mmFormat', (3,)), 0xA433: ('LensMake', (2,)),
    0xA434: ('LensModel', (2,)), 0xA435: ('LensSerialNumber', (2,)),
}
# GPSInfo-level tags (also CR3's CMT4 mini-TIFF).
_GPS_TAGS = {
    0x0001: ('GPSLatitudeRef', (2,)), 0x0002: ('GPSLatitude', (5,)),
    0x0003: ('GPSLongitudeRef', (2,)), 0x0004: ('GPSLongitude', (5,)),
    0x0005: ('GPSAltitudeRef', (1,)), 0x0006: ('GPSAltitude', (5,)),
}


def _bmff_children(w: Window, start: int, end: int):
    """[(fourcc, body_offset, box_end), ...] for direct child boxes of an
    ISO-BMFF container in [start, end). Best-effort: stops at the first
    box it can't parse instead of raising."""
    out = []
    off = start
    while off + 8 <= end:
        try:
            hdr = w.get(off, 8)
        except Exception:
            break
        size = struct.unpack('>I', hdr[:4])[0]
        typ = hdr[4:8]
        body = off + 8
        if size == 1:
            try:
                size = struct.unpack('>Q', w.get(off + 8, 8))[0]
            except Exception:
                break
            body = off + 16
        elif size == 0:
            size = end - off
        if size < 8 or off + size > end:
            break
        out.append((typ, body, off + size))
        off += size
    return out


_CR3_PREVIEW_UUID = bytes.fromhex('85c0b687820f11e08111f4ce462b6a48')


def _cr3_exif_tags(w: Window) -> dict:
    """Canon CR3: the CNCV/CTBO uuid box (same one holding THMB) also holds
    CMT1-CMT4 -- each a small self-contained mini-TIFF (its own 'II'/'MM'
    + magic-42 header, addressed relative to its own start) mirroring
    IFD0 (CMT1), ExifIFD (CMT2), MakerNotes (CMT3, unused here) and
    GPSInfo (CMT4)."""
    try:
        top = _bmff_children(w, 0, w.size)
    except Exception:
        return {}
    moov = next(((b, e) for t, b, e in top if t == b'moov'), None)
    if moov is None:
        return {}
    result = {}
    for t, body, end in _bmff_children(w, *moov):
        if t != b'uuid':
            continue
        try:
            guid = w.get(body, 16)
        except Exception:
            continue
        if guid != _CR3_PREVIEW_UUID:
            continue
        for ct, cbody, _cend in _bmff_children(w, body + 16, end):
            try:
                head = w.get(cbody, 8)
                bo = head[:2]
                e = '<' if bo == b'II' else '>' if bo == b'MM' else None
                if e is None or struct.unpack(e + 'H', head[2:4])[0] != 42:
                    continue
                ifd_off = cbody + struct.unpack(e + 'I', head[4:8])[0]
            except Exception:
                continue
            if ct == b'CMT1':
                result.update(_read_ifd_tags(w, e, cbody, ifd_off, _IFD0_TAGS))
            elif ct == b'CMT2':
                result.update(_read_ifd_tags(w, e, cbody, ifd_off, _EXIF_TAGS))
            elif ct == b'CMT4':
                gps = _read_ifd_tags(w, e, cbody, ifd_off, _GPS_TAGS)
                if gps:
                    result['GPS'] = gps
        break
    result.pop('ExifIFD', None)
    result.pop('GPSIFD', None)
    return result


def extract_exif_tags(w: Window) -> dict:
    """Common EXIF tags (Make/Model/exposure/date/lens/GPS/etc.) from the
    RAW's own metadata. TIFF-based formats (NEF/ARW/DNG/ORF/RW2/PEF/CR2)
    read IFD0 -> ExifIFD -> GPSIFD; Canon CR3 reads its CMT1/CMT2/CMT4
    boxes. Empty dict if unsupported (e.g. RAF) or nothing found."""
    try:
        magic = w.get(0, 12)
    except Exception:
        return {}
    if magic[4:8] == b'ftyp':
        return _cr3_exif_tags(w)

    hdr = _tiff_header(w)
    if hdr is None:
        return {}
    e, ifd0_off = hdr
    tags = _read_ifd_tags(w, e, 0, ifd0_off, _IFD0_TAGS)
    result = {k: v for k, v in tags.items() if k not in ('ExifIFD', 'GPSIFD')}
    exif_off = tags.get('ExifIFD')
    if isinstance(exif_off, int):
        result.update(_read_ifd_tags(w, e, 0, exif_off, _EXIF_TAGS))
    gps_off = tags.get('GPSIFD')
    if isinstance(gps_off, int):
        gps = _read_ifd_tags(w, e, 0, gps_off, _GPS_TAGS)
        if gps:
            result['GPS'] = gps
    return result


def _as_rational(val):
    from PIL.TiffImagePlugin import IFDRational
    if isinstance(val, tuple) and len(val) == 2:
        return IFDRational(*val)
    if isinstance(val, list):
        return tuple(_as_rational(v) for v in val)
    return val


def build_exif_app1(tags: dict):
    """Serialize `tags` (from extract_exif_tags) into a ready-to-splice
    JPEG APP1 segment (b'\\xff\\xe1' + length + b'Exif\\x00\\x00' + TIFF),
    using Pillow's Exif serializer. None if there's nothing to embed."""
    if not tags:
        return None
    from PIL import Image

    exif = Image.Exif()
    for name, tag_id in (
        ('ImageDescription', 0x010E), ('Make', 0x010F), ('Model', 0x0110),
        ('Orientation', 0x0112), ('XResolution', 0x011A),
        ('YResolution', 0x011B), ('ResolutionUnit', 0x0128),
        ('Software', 0x0131), ('DateTime', 0x0132), ('Artist', 0x013B),
        ('Copyright', 0x8298),
    ):
        if name in tags:
            exif[tag_id] = _as_rational(tags[name])

    exif_ifd = None
    for tag_id, (name, _types) in _EXIF_TAGS.items():
        if name not in tags:
            continue
        if exif_ifd is None:
            exif_ifd = exif.get_ifd(0x8769)
        exif_ifd[tag_id] = _as_rational(tags[name])

    gps = tags.get('GPS')
    if gps:
        gps_ifd = exif.get_ifd(0x8825)
        for tag_id, (name, _types) in _GPS_TAGS.items():
            if name not in gps:
                continue
            gps_ifd[tag_id] = _as_rational(gps[name])

    try:
        blob = exif.tobytes()
    except Exception:
        return None
    if not blob:
        return None
    return b'\xff\xe1' + struct.pack('>H', len(blob) + 2) + blob


def build_xmp_app1(tags: dict):
    """Minimal XMP packet mirroring Artist/Copyright into dc:creator /
    dc:rights, for tools (Adobe Bridge, Lightroom) that read XMP instead
    of/in addition to EXIF. None if neither tag is present."""
    artist = tags.get('Artist')
    copyright_ = tags.get('Copyright')
    if not artist and not copyright_:
        return None
    from xml.sax.saxutils import escape

    parts = []
    if artist:
        parts.append(
            '<dc:creator><rdf:Seq><rdf:li>%s</rdf:li></rdf:Seq></dc:creator>'
            % escape(artist)
        )
    if copyright_:
        parts.append(
            '<dc:rights><rdf:Alt><rdf:li xml:lang="x-default">%s</rdf:li>'
            '</rdf:Alt></dc:rights>' % escape(copyright_)
        )
    xmp = (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="rawprev">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        + ''.join(parts) +
        '</rdf:Description></rdf:RDF></x:xmpmeta>'
        '<?xpacket end="w"?>'
    ).encode('utf-8')
    identifier = b'http://ns.adobe.com/xap/1.0/\x00'
    payload = identifier + xmp
    if len(payload) + 2 > 65535:
        return None  # would overflow the 16-bit segment length; skip
    return b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload


_EXIF_APP1_ID = b'Exif\x00\x00'
_XMP_APP1_ID = b'http://ns.adobe.com/xap/1.0/\x00'


def _locate_app1_payloads(w: Window, off: int, length: int):
    """Find the first APP1 EXIF and APP1 XMP segments in a JPEG's marker
    chain (scanned up to a byte budget, not the whole file -- ratings
    live in the header, never in the compressed scan data).

    Returns {'exif': (payload_start, payload_end), 'xmp': (...)} with
    absolute file offsets, identifier prefix already stripped, for
    whichever kinds are found -- so callers can go straight from this
    to `w.get(start, end - start)` on just the metadata bytes.
    """
    found = {}
    budget = min(length, HDR_WINDOW)
    try:
        head = w.get(off, budget)
    except Exception:
        return found
    i, n = 2, len(head)  # skip SOI
    while i + 4 <= n:
        if head[i] != 0xFF:
            break
        marker = head[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if 0xD0 <= marker <= 0xD8:
            i += 2
            continue
        if marker in (0xD9, 0xDA):  # EOI / SOS: header segments are done
            break
        seg_len = (head[i + 2] << 8) | head[i + 3]
        if seg_len < 2:
            break
        if marker == 0xE1:
            payload = head[i + 4:i + 2 + seg_len]
            if 'exif' not in found and payload.startswith(_EXIF_APP1_ID):
                start = off + i + 4 + len(_EXIF_APP1_ID)
                found['exif'] = (start, off + i + 2 + seg_len)
            elif 'xmp' not in found and payload.startswith(_XMP_APP1_ID):
                start = off + i + 4 + len(_XMP_APP1_ID)
                found['xmp'] = (start, off + i + 2 + seg_len)
        i += 2 + seg_len
    return found


def _existing_app1_kinds(w: Window, off: int, length: int):
    """Which of {'exif', 'xmp'} the candidate JPEG's own leading APP1
    segments already carry, so we never insert a duplicate segment."""
    return set(_locate_app1_payloads(w, off, length).keys())


# --------------------------------------------------------------------------
# Rating reader (JPEG EXIF + XMP, and standalone .xmp sidecars) --
# replaces shelling out to exiftool for Step 2's "Move Rating Photo".
# --------------------------------------------------------------------------
_RATING_TAGS = {0x4746: ('Rating', (3, 4))}  # Windows Rating, SHORT or LONG
_XMP_RATING_RE = re.compile(rb'xmp:Rating(?:="(-?\d+)"|>(-?\d+)<)')


def _exif_rating(w: Window, start: int, end: int):
    """Rating from an embedded EXIF TIFF blob spanning [start, end) --
    IFD0 tag 0x4746, the same convention Windows Explorer/exiftool use."""
    try:
        head = w.get(start, min(end - start, 8))
        bo = head[:2]
        e = '<' if bo == b'II' else '>' if bo == b'MM' else None
        if e is None or struct.unpack(e + 'H', head[2:4])[0] != 42:
            return None
        ifd_off = start + struct.unpack(e + 'I', head[4:8])[0]
    except Exception:
        return None
    return _read_ifd_tags(w, e, start, ifd_off, _RATING_TAGS).get('Rating')


def _xmp_rating_from_bytes(data: bytes):
    """xmp:Rating from raw XMP/RDF text, as either an attribute
    (xmp:Rating="4") or an element (<xmp:Rating>4</xmp:Rating>)."""
    match = _XMP_RATING_RE.search(data)
    if not match:
        return None
    try:
        return int(match.group(1) or match.group(2))
    except ValueError:
        return None


def read_jpeg_rating(path):
    """Rating for a JPEG file: prefer XMP over EXIF when both are
    present (matches exiftool's own default resolution -- verified:
    `exiftool -EXIF:Rating=2 -XMP:Rating=5 file.jpg` then plain
    `-Rating` reports 5, not 2). None if neither is present/valid."""
    try:
        fd = os.open(path, os.O_RDONLY | _O_BINARY)
    except OSError:
        return None
    try:
        size = os.fstat(fd).st_size
        if size < 16:
            return None
        w = Window(fd, size)
        if w.get(0, 2) != b'\xff\xd8':
            return None
        payloads = _locate_app1_payloads(w, 0, size)
        if 'xmp' in payloads:
            start, end = payloads['xmp']
            try:
                rating = _xmp_rating_from_bytes(w.get(start, end - start))
            except Exception:
                rating = None
            if rating is not None:
                return rating
        if 'exif' in payloads:
            start, end = payloads['exif']
            return _exif_rating(w, start, end)
        return None
    except Exception:
        return None
    finally:
        os.close(fd)


def read_xmp_file_rating(path):
    """xmp:Rating from a standalone .xmp sidecar file (plain XML text,
    read within a bounded window -- these are always small)."""
    try:
        fd = os.open(path, os.O_RDONLY | _O_BINARY)
    except OSError:
        return None
    try:
        size = os.fstat(fd).st_size
        if size == 0:
            return None
        data = _pread(fd, min(size, HDR_WINDOW), 0)
        return _xmp_rating_from_bytes(data)
    except Exception:
        return None
    finally:
        os.close(fd)


def _is_apple_double(name: str) -> bool:
    return name.startswith('._')


def find_rated_files(folder, min_rating: int = 3, jobs: int | None = None) -> set:
    """Stems (casefolded) of every .jpg/.jpeg/.xmp under `folder` (any
    depth) whose Rating >= min_rating -- pure-Python replacement for the
    old `exiftool -r -if '$Rating >= N' ...` batched call."""
    targets = []
    for dirpath, _dirnames, filenames in os.walk(folder):
        for name in filenames:
            if _is_apple_double(name):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in ('.jpg', '.jpeg', '.xmp'):
                continue
            targets.append(os.path.join(dirpath, name))

    if not targets:
        return set()

    def rate(path):
        ext = os.path.splitext(path)[1].lower()
        rating = read_xmp_file_rating(path) if ext == '.xmp' else read_jpeg_rating(path)
        return path, rating

    names = set()
    workers = jobs or min(16, (os.cpu_count() or 4) * 2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for path, rating in pool.map(rate, targets):
            if rating is not None and rating >= min_rating:
                stem = os.path.splitext(os.path.basename(path))[0]
                names.add(stem.casefold())
    return names


# --------------------------------------------------------------------------
# Canon CR3 (ISO BMFF)
# --------------------------------------------------------------------------
def scan_cr3(w: Window) -> list:
    cands: list = []
    _bmff(w, 0, w.size, cands, 0)
    return cands


def _stbl_sample(w: Window, start: int, end: int):
    """First sample's (offset, size) from a sample table's stsz + stco/co64.

    Canon stores the full-size JpgFromRaw as an ordinary QuickTime track
    sample (not a PRVW/THMB box), addressed the standard ISO-BMFF way:
    stsz gives the sample size, stco/co64 gives the chunk (byte) offset.
    """
    stsz_data = None
    co_type, co_data = None, None
    off = start
    while off + 8 <= end:
        try:
            hdr = w.get(off, 8)
        except Exception:
            break
        size = struct.unpack('>I', hdr[:4])[0]
        typ = hdr[4:8]
        body = off + 8
        if size == 1:
            size = struct.unpack('>Q', w.get(off + 8, 8))[0]
            body = off + 16
        elif size == 0:
            size = end - off
        if size < 8 or off + size > end:
            break
        blob = min(size - (body - off), 4096)
        if typ == b'stsz':
            stsz_data = w.get(body, blob)
        elif typ in (b'co64', b'stco'):
            co_type, co_data = typ, w.get(body, blob)
        off += size

    if not stsz_data or not co_data:
        return None
    try:
        _, sample_size, sample_count = struct.unpack('>III', stsz_data[0:12])
        if sample_count < 1:
            return None
        if sample_size == 0:
            first_size = struct.unpack('>I', stsz_data[12:16])[0]
        else:
            first_size = sample_size
        _, entry_count = struct.unpack('>II', co_data[0:8])
        if entry_count < 1:
            return None
        if co_type == b'co64':
            first_off = struct.unpack('>Q', co_data[8:16])[0]
        else:
            first_off = struct.unpack('>I', co_data[8:12])[0]
        return first_off, first_size
    except Exception:
        return None


def _bmff(w: Window, start: int, end: int, cands: list, depth: int):
    if depth > 5:
        return
    off = start
    while off + 8 <= end:
        try:
            hdr = w.get(off, 8)
        except Exception:
            return
        size = struct.unpack('>I', hdr[:4])[0]
        typ = hdr[4:8]
        body = off + 8
        if size == 1:
            size = struct.unpack('>Q', w.get(off + 8, 8))[0]
            body = off + 16
        elif size == 0:
            size = end - off
        if size < 8 or off + size > end:
            return

        if typ == b'PRVW' or typ == b'THMB':
            blob = min(size - (body - off), 1024)
            try:
                data = w.get(body, blob)
                p = data.find(b'\xff\xd8\xff')
                if p >= 0:
                    cands.append(Cand(body + p, off + size - (body + p),
                                      typ.decode()))
            except Exception:
                pass
        elif typ == b'stbl':
            sample = _stbl_sample(w, body, off + size)
            if sample:
                s_off, s_size = sample
                if s_size >= MIN_BLOB and s_off + 3 <= w.size:
                    try:
                        if w.get(s_off, 3) == b'\xff\xd8\xff':
                            cands.append(Cand(s_off, s_size, 'trak'))
                    except Exception:
                        pass
        elif typ == b'uuid':
            # Canon's CR3 "preview" uuid box has an extra 8-byte header
            # (beyond the 16-byte UUID) before its nested PRVW box; a plain
            # container uuid does not. Try both, keep whichever finds something.
            for skip in (16, 24):
                inner = body + skip
                if inner + 8 > off + size:
                    continue
                before = len(cands)
                _bmff(w, inner, off + size, cands, depth + 1)
                if len(cands) > before:
                    break
        elif typ in (b'moov', b'trak', b'mdia', b'minf', b'CMT1'):
            _bmff(w, body, off + size, cands, depth + 1)
        off += size


# --------------------------------------------------------------------------
# Fujifilm RAF: the header contains the offset/length of the full-size JPEG
# --------------------------------------------------------------------------
def scan_raf(w: Window) -> list:
    h = w.get(0, 96)
    off, length = struct.unpack('>II', h[84:92])
    if 0 < length and off + length <= w.size:
        return [Cand(off, length, 'raf')]
    return []


# --------------------------------------------------------------------------
# Select + write output
# --------------------------------------------------------------------------
def _is_displayable_jpeg(w: Window, off: int, length: int) -> bool:
    """True unless the stream's SOF marker is a lossless variant (SOF3/7/11/15).

    Some DNGs (e.g. Leica) compress the raw CFA sensor data itself with
    lossless JPEG and still tag it Compression=JPEG, so it passes the SOI
    check and looks like a strip candidate -- but SOF3 isn't a format any
    normal JPEG decoder (or this tool's consumers) can display. Reject it
    in favor of the real baseline/progressive preview.
    """
    try:
        head = w.get(off, min(length, HDR_WINDOW))
    except Exception:
        return False
    i, n = 2, len(head)  # skip SOI (FFD8)
    while i + 4 <= n:
        if head[i] != 0xFF:
            i += 1
            continue
        marker = head[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0x00, 0xD8) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xD9:  # EOI reached, no SOF found
            break
        seg_len = (head[i + 2] << 8) | head[i + 3]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return marker in (0xC0, 0xC1, 0xC2, 0xC9, 0xCA)
        if seg_len < 2:
            break
        i += 2 + seg_len
    return True  # inconclusive (SOF outside the scanned window): don't reject


def valid_cands(w: Window, cands: list) -> list:
    """Remove duplicates, validate SOI/SOF, and return a descending-size list."""
    ok, seen = [], set()
    for c in cands:
        if c.len < 1024 or c.off < 0 or c.off + c.len > w.size:
            continue
        if c.off in seen:
            continue
        try:
            if w.get(c.off, 3) != b'\xff\xd8\xff':
                continue
        except Exception:
            continue
        if not _is_displayable_jpeg(w, c.off, c.len):
            continue
        seen.add(c.off)
        ok.append(c)
    ok.sort(key=lambda c: c.len, reverse=True)
    return ok


def pick(w: Window, cands: list, nth: int = 1, smallest: bool = False):
    """nth=1 -> largest image (JpgFromRaw/PreviewImage). smallest -> thumbnail."""
    ok = valid_cands(w, cands)
    if not ok:
        return None
    if smallest:
        return ok[-1]
    return ok[min(nth, len(ok)) - 1]


def copy_out(fd_in: int, off: int, length: int, out_path: str,
             prefix: bytes = b'') -> int:
    fd_out = os.open(out_path,
                     os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY, 0o644)
    try:
        written_prefix = os.write(fd_out, prefix) if prefix else 0
        remaining, src = length, off
        if hasattr(os, 'copy_file_range'):
            while remaining > 0:
                try:
                    n = os.copy_file_range(fd_in, fd_out, remaining,
                                           offset_src=src)
                except OSError:
                    break
                if n == 0:
                    break
                src += n
                remaining -= n
        while remaining > 0:                      # fallback / remaining data
            buf = _pread(fd_in, min(CHUNK, remaining), src)
            if not buf:
                break
            os.write(fd_out, buf)
            src += len(buf)
            remaining -= len(buf)
        return written_prefix + (length - remaining)
    finally:
        os.close(fd_out)


def process(path: str, out_dir: str | None, nth: int, smallest: bool,
            to_stdout: bool, listing: bool = False, embed_exif: bool = False):
    """Returns (path, written_bytes_or_None, error_or_None, exif_status).

    exif_status is None unless embed_exif was requested for a file
    write, in which case it's one of:
      'attached'        -- new EXIF and/or XMP metadata was embedded
      'already_present'  -- the source stream already carried it (kept
                             as-is, nothing duplicated)
      'unavailable'      -- embed_exif was on but no usable tags were
                             found (e.g. CR3/RAF gaps) or building the
                             segment failed
    """
    fd = os.open(path, os.O_RDONLY | _O_BINARY)
    try:
        size = os.fstat(fd).st_size
        if size < 1024:
            return path, None, 'file is too small', None
        # DISABLE readahead: essential to avoid reading into RAW sensor data
        if hasattr(os, 'posix_fadvise'):
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_RANDOM)

        w = Window(fd, size)
        magic = w.get(0, 12)
        if magic[4:8] == b'ftyp':
            cands = scan_cr3(w)
        elif magic[:4] == b'FUJI':
            cands = scan_raf(w)
        else:
            cands = scan_tiff(w)
        if not cands:
            return path, None, 'no embedded JPEG found', None

        if listing:
            print(f'== {os.path.basename(path)}')
            for i, c in enumerate(valid_cands(w, cands), 1):
                print(f'   #{i} {c.src:>10}  offset={c.off:<12} '
                      f'{c.len/1024:.0f} KiB')
            return path, 0, None, None

        best = pick(w, cands, nth, smallest)
        if best is None:
            return path, None, 'invalid candidate', None

        if hasattr(os, 'posix_fadvise'):
            os.posix_fadvise(fd, best.off, best.len, os.POSIX_FADV_WILLNEED)

        prefix_segments = b''
        exif_status = None
        if embed_exif and not to_stdout:
            try:
                existing = _existing_app1_kinds(w, best.off, best.len)
            except Exception:
                existing = set()
            # Check what the source stream already carries independently of
            # whether we can extract new tags -- e.g. RAF's embedded preview
            # often already has its own EXIF even though extract_exif_tags()
            # doesn't support RAF's container, so it must still count as
            # "already_present" rather than "unavailable".
            already_exif = 'exif' in existing
            already_xmp = 'xmp' in existing
            added_exif = added_xmp = False
            if not (already_exif and already_xmp):
                try:
                    tags = extract_exif_tags(w)
                except Exception:
                    tags = {}
                if tags:
                    if not already_exif:
                        try:
                            exif_app1 = build_exif_app1(tags)
                            if exif_app1:
                                prefix_segments += exif_app1
                                added_exif = True
                        except Exception:
                            pass
                    if not already_xmp:
                        try:
                            xmp_app1 = build_xmp_app1(tags)
                            if xmp_app1:
                                prefix_segments += xmp_app1
                                added_xmp = True
                        except Exception:
                            pass
            if added_exif or added_xmp:
                exif_status = 'attached'
            elif already_exif or already_xmp:
                exif_status = 'already_present'
            else:
                exif_status = 'unavailable'

        if to_stdout:
            written, src, rem = 0, best.off, best.len
            while rem > 0:
                buf = _pread(fd, min(CHUNK, rem), src)
                if not buf:
                    break
                sys.stdout.buffer.write(buf)
                src += len(buf)
                rem -= len(buf)
                written += len(buf)
        else:
            stem = os.path.splitext(os.path.basename(path))[0]
            out = os.path.join(out_dir, stem + '.jpg')
            if prefix_segments:
                soi = w.get(best.off, 2)
                written = copy_out(fd, best.off + 2, best.len - 2, out,
                                    prefix=soi + prefix_segments)
            else:
                written = copy_out(fd, best.off, best.len, out)

        if hasattr(os, 'posix_fadvise'):
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        return path, written, None, exif_status
    except Exception as ex:
        return path, None, f'{type(ex).__name__}: {ex}', None
    finally:
        os.close(fd)


def collect(root: str, exts: set, recursive: bool):
    if os.path.isfile(root):
        yield root
        return
    if recursive:
        for dirpath, _, files in os.walk(root):
            for f in sorted(files):
                if os.path.splitext(f)[1].lower() in exts:
                    yield os.path.join(dirpath, f)
    else:
        for f in sorted(os.listdir(root)):
            p = os.path.join(root, f)
            if os.path.isfile(p) and os.path.splitext(f)[1].lower() in exts:
                yield p


def main():
    ap = argparse.ArgumentParser(
        description='Extract embedded JPEGs from RAW files, many times faster than ExifTool.')
    ap.add_argument('input', help='RAW file or directory')
    ap.add_argument('output', nargs='?', help='output directory')
    ap.add_argument('-j', '--jobs', type=int, default=min(16, (os.cpu_count() or 4) * 2),
                    help='number of threads (SD card: 4-8, NVMe: 16-32)')
    ap.add_argument('-e', '--ext', default=None,
                    help='comma-separated file extensions, e.g. cr3,arw,nef')
    ap.add_argument('-r', '--recursive', action='store_true')
    ap.add_argument('-n', '--nth', type=int, default=1,
                    help='extract the Nth largest image (1 = largest, default)')
    ap.add_argument('--smallest', '--preview', dest='smallest',
                    action='store_true', help='extract the smallest thumbnail')
    ap.add_argument('--list', dest='listing', action='store_true',
                    help='only list embedded JPEGs found; do not write files')
    ap.add_argument('--stdout', action='store_true',
                    help='write to stdout (single file only)')
    ap.add_argument('--exif', action='store_true',
                    help='embed Make/Model/exposure/date/GPS EXIF from the '
                         'source RAW (TIFF-based formats only: NEF/ARW/DNG/'
                         'ORF/RW2/PEF/CR2, not CR3/RAF)')
    ap.add_argument('-q', '--quiet', action='store_true')
    args = ap.parse_args()

    exts = RAW_EXTS
    if args.ext:
        exts = {'.' + x.strip().lstrip('.').lower() for x in args.ext.split(',')}

    if not args.stdout and not args.listing:
        if not args.output:
            ap.error('an output directory is required (or use --stdout)')
        os.makedirs(args.output, exist_ok=True)

    files = list(collect(args.input, exts, args.recursive))
    if not files:
        print('No RAW files found.', file=sys.stderr)
        return 1

    t0 = time.monotonic()
    total = ok = fail = 0

    if args.stdout:
        _, n, err, _exif_status = process(files[0], None, args.nth, args.smallest, True)
        if err:
            print(f'ERROR {files[0]}: {err}', file=sys.stderr)
            return 1
        return 0

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for path, n, err, exif_status in pool.map(
                lambda p: process(p, args.output, args.nth, args.smallest,
                                  False, args.listing, args.exif),
                files):
            if err:
                fail += 1
                print(f'ERROR {os.path.basename(path)}: {err}', file=sys.stderr)
            else:
                ok += 1
                total += n or 0
                if not args.quiet:
                    suffix = f' [exif: {exif_status}]' if args.exif else ''
                    print(f'{os.path.basename(path)} -> {(n or 0)/1e6:.1f} MB{suffix}')

    dt = time.monotonic() - t0
    print(f'\n{ok} OK, {fail} errors, {total/2**20:.0f} MiB in {dt:.2f}s '
          f'({total/2**20/max(dt, 1e-9):.0f} MiB/s, '
          f'{ok/max(dt, 1e-9):.0f} file/s)', file=sys.stderr)
    return 0 if fail == 0 else 2


if __name__ == '__main__':
    sys.exit(main())
