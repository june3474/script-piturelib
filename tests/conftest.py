"""Shared pytest fixtures: a fresh fake Kodi for every test and test data builders (tasks T013).

Fixtures:

- ``kodi``: the fake Kodi state (``fakekodi.State``) with its helper methods.
- ``library_db``: a connection to a current-schema library in the fake ``addon_data``.
- ``make_source``: ``fakekodi.State.add_source``, which writes the files and ``sources.xml``.
- ``jpeg_bytes``: builds a JPEG with chosen EXIF fields.
- ``mp4_bytes``: builds an MP4 with a chosen ``mvhd`` creation time.
"""

from __future__ import annotations

import sqlite3
import struct
from typing import Callable, Iterator, Tuple

import fakekodi
import pytest
from fakekodi import Source
from picturelib.kodi import monitor
from picturelib.storage import db

_ASCII, _SHORT, _LONG, _RATIONAL = 2, 3, 4, 5
_TAG_ORIENTATION, _TAG_EXIF_IFD, _TAG_GPS_IFD = 0x0112, 0x8769, 0x8825
_TAG_DATE_TIME_ORIGINAL, _TAG_PIXEL_X, _TAG_PIXEL_Y = 0x9003, 0xA002, 0xA003
_TYPE_SIZES = {_ASCII: 1, _SHORT: 2, _LONG: 4, _RATIONAL: 8}

# An IFD entry before layout: (tag, type, count, value bytes in the file's byte order).
_Entry = Tuple[int, int, int, bytes]


@pytest.fixture(autouse=True)
def _fresh_kodi(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Reset the fake Kodi before every test, so no test sees another test's state.

    The addon's one monitor per interpreter (``kodi.monitor``) is dropped too: each test is a
    fresh interpreter, whose monitor is created at first use in that test's Kodi.

    "Delete empty albums automatically" starts off, although its default is on (T190).

    Args:
        tmp_path_factory: pytest's session temporary directory factory.
    """
    fakekodi.reset(tmp_path_factory.mktemp("kodi"))
    monitor._shared = None
    # Tests build empty albums at will; those that test the option turn it on themselves. The
    # real default is covered by tests/unit/test_settings_xml.py and test_kodi_adapters.py.
    fakekodi.state.settings["delete_empty_albums"] = False


@pytest.fixture
def kodi() -> fakekodi.State:
    """Give the test the fake Kodi state to arrange and inspect.

    Returns:
        This test's fresh state.
    """
    return fakekodi.state


@pytest.fixture
def library_db() -> Iterator[sqlite3.Connection]:
    """Open the library in the fake ``addon_data`` with ``db.open_library``, as the addon does.

    The file is new for every test (the fake Kodi is reset), so it is created at the latest schema
    with only the five system albums.

    Yields:
        The open connection; closed after the test.
    """
    connection = db.open_library()
    yield connection
    connection.close()


@pytest.fixture
def make_source(kodi: fakekodi.State) -> Callable[..., Source]:
    """Give the test the Source builder: ``make_source(tree, kind, credentials, name)``.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``fakekodi.State.add_source`` of this test's state.
    """
    return kodi.add_source


def _ifd(entries: list[_Entry], start: int, order: str) -> bytes:
    """Lay out one IFD and the values that do not fit in its entries.

    Args:
        entries: The entries, sorted by tag.
        start: The IFD's offset from the start of the TIFF header.
        order: ``"<"`` or ``">"``.

    Returns:
        The IFD followed by its out-of-line values.
    """
    data_offset = start + 2 + 12 * len(entries) + 4
    table = struct.pack(order + "H", len(entries))
    data = b""
    for tag, kind, count, value in entries:
        if len(value) <= 4:
            field = value.ljust(4, b"\x00")
        else:
            field = struct.pack(order + "I", data_offset + len(data))
            data += value
        table += struct.pack(order + "HHI", tag, kind, count) + field
    return table + struct.pack(order + "I", 0) + data


def _gps_entries(gps: tuple[float, float], order: str) -> list[_Entry]:
    """Encode a position as the four GPS IFD entries (reference letters and D/M/S rationals).

    Args:
        gps: Latitude and longitude in signed decimal degrees.
        order: ``"<"`` or ``">"``.

    Returns:
        The entries for tags 1-4.
    """
    entries: list[_Entry] = []
    for tag, value, letters in ((1, gps[0], "NS"), (3, gps[1], "EW")):
        degrees = int(abs(value))
        minutes_float = (abs(value) - degrees) * 60
        minutes = int(minutes_float)
        milliseconds = round((minutes_float - minutes) * 60 * 1000)
        rationals = struct.pack(order + "6I", degrees, 1, minutes, 1, milliseconds, 1000)
        letter = letters[0] if value >= 0 else letters[1]
        entries.append((tag, _ASCII, 2, letter.encode() + b"\x00"))
        entries.append((tag + 1, _RATIONAL, 3, rationals))
    return entries


def _tiff(
    taken: str | None,
    orientation: int | None,
    exif_size: tuple[int, int] | None,
    gps: tuple[float, float] | None,
    order: str,
) -> bytes:
    """Build the TIFF block of an APP1 Exif segment: IFD0, then the Exif IFD, then the GPS IFD.

    Args:
        taken: ``DateTimeOriginal`` text, or ``None``.
        orientation: ``Orientation``, or ``None``.
        exif_size: ``PixelXDimension`` and ``PixelYDimension``, or ``None``.
        gps: Latitude and longitude, or ``None``.
        order: ``"<"`` (``II``) or ``">"`` (``MM``).

    Returns:
        The TIFF bytes.
    """
    exif: list[_Entry] = []
    if taken is not None:
        exif.append((_TAG_DATE_TIME_ORIGINAL, _ASCII, len(taken) + 1, taken.encode() + b"\x00"))
    if exif_size is not None:
        exif.append((_TAG_PIXEL_X, _LONG, 1, struct.pack(order + "I", exif_size[0])))
        exif.append((_TAG_PIXEL_Y, _LONG, 1, struct.pack(order + "I", exif_size[1])))
    gps_entries = _gps_entries(gps, order) if gps is not None else []
    ifd0_count = (orientation is not None) + bool(exif) + bool(gps_entries)
    exif_start = 8 + 2 + 12 * ifd0_count + 4
    exif_ifd = _ifd(exif, exif_start, order) if exif else b""
    gps_start = exif_start + len(exif_ifd)
    ifd0: list[_Entry] = []
    if orientation is not None:
        ifd0.append((_TAG_ORIENTATION, _SHORT, 1, struct.pack(order + "H", orientation)))
    if exif:
        ifd0.append((_TAG_EXIF_IFD, _LONG, 1, struct.pack(order + "I", exif_start)))
    if gps_entries:
        ifd0.append((_TAG_GPS_IFD, _LONG, 1, struct.pack(order + "I", gps_start)))
    gps_ifd = _ifd(gps_entries, gps_start, order) if gps_entries else b""
    header = (b"II" if order == "<" else b"MM") + struct.pack(order + "HI", 42, 8)
    return header + _ifd(ifd0, 8, order) + exif_ifd + gps_ifd


def _jpeg_bytes(
    taken: str | None = None,
    orientation: int | None = None,
    exif_size: tuple[int, int] | None = None,
    gps: tuple[float, float] | None = None,
    size: tuple[int, int] = (16, 12),
    big_endian: bool = False,
) -> bytes:
    """Build a JPEG: SOI, an APP1 Exif segment if any EXIF field is given, SOF0, EOI.

    Args:
        taken: ``DateTimeOriginal`` as EXIF text, such as ``"2024:05:03 11:58:21"``.
        orientation: ``Orientation`` (1-8).
        exif_size: ``PixelXDimension`` and ``PixelYDimension``.
        gps: Latitude and longitude in signed decimal degrees.
        size: Width and height in the SOF0 frame header.
        big_endian: Write the TIFF block as ``MM`` instead of ``II``.

    Returns:
        The file bytes.
    """
    app1 = b""
    if (taken, orientation, exif_size, gps) != (None, None, None, None):
        tiff = _tiff(taken, orientation, exif_size, gps, ">" if big_endian else "<")
        app1 = b"\xff\xe1" + struct.pack(">H", 8 + len(tiff)) + b"Exif\x00\x00" + tiff
    width, height = size
    components = bytes.fromhex("012200 021101 031101")
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + components
    return b"\xff\xd8" + app1 + sof0 + b"\xff\xd9"


def _box(kind: bytes, payload: bytes) -> bytes:
    """Build an ISO BMFF box with a 32-bit size.

    Args:
        kind: The four-character box type.
        payload: The box content.

    Returns:
        The box.
    """
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _mp4_bytes(creation_time: int, moov_at_end: bool = False) -> bytes:
    """Build an MP4: ``ftyp``, ``moov`` with a complete ``mvhd``, and a small ``mdat``.

    ``mvhd`` is version 0 (32-bit times) when the time fits 32 bits, else version 1 (64-bit).

    Args:
        creation_time: ``mvhd`` creation (and modification) time, in seconds since 1904-01-01 UTC.
        moov_at_end: Put ``moov`` after ``mdat``, as files written without "fast start" do.

    Returns:
        The file bytes.
    """
    if creation_time > 0xFFFFFFFF:
        times = struct.pack(">BxxxQQIQ", 1, creation_time, creation_time, 1000, 0)
    else:
        times = struct.pack(">BxxxIIII", 0, creation_time, creation_time, 1000, 0)
    matrix = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    rest = struct.pack(">IH10x", 0x10000, 0x100) + matrix + bytes(24) + struct.pack(">I", 1)
    moov = _box(b"moov", _box(b"mvhd", times + rest))
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2mp41")
    mdat = _box(b"mdat", bytes(8))
    return ftyp + (mdat + moov if moov_at_end else moov + mdat)


@pytest.fixture
def jpeg_bytes() -> Callable[..., bytes]:
    """Give the test the JPEG builder (see ``_jpeg_bytes`` for its arguments).

    Returns:
        The builder.
    """
    return _jpeg_bytes


@pytest.fixture
def mp4_bytes() -> Callable[..., bytes]:
    """Give the test the MP4 builder: ``mp4_bytes(creation_time, moov_at_end=False)``.

    Returns:
        The builder.
    """
    return _mp4_bytes
