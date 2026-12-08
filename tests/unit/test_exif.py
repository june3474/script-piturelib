"""Tests for ``picturelib.media.exif`` (tasks T044, research R9, data-model §5).

JPEG files carry EXIF in an APP1 ``Exif`` segment holding a TIFF block; the size falls back to the
SOF frame header. PNG, GIF, and BMP give only their header size. Damaged EXIF leaves the affected
field ``None`` and never raises. Expected values are derived by hand from the TIFF 6.0 / EXIF 2.3,
JPEG, PNG, GIF89a, and BMP layouts; the literal byte strings spell those layouts out.
"""

from __future__ import annotations

import struct
from typing import Callable, Tuple

import pytest
from picturelib.media.exif import ImageInfo, read_image_info

SOI = bytes.fromhex("ffd8")
EOI = bytes.fromhex("ffd9")
# SOF0: length 17, 8-bit, height 12, width 16, three components.
SOF0_16X12 = bytes.fromhex("ffc0 0011 08 000c 0010 03 012200 021101 031101")
NOTHING = ImageInfo(None, None, None, None, None, None)

# Big-endian TIFF: IFD0 at 8 points to a GPS IFD at 26 (4 entries, values from 80):
# 37 deg 33' 59.4" N, 126 deg 58' 40.8" E = 37.5665, 126.978.
GPS_SEOUL_TIFF = bytes.fromhex(
    "4d4d002a 00000008"
    "0001"
    "8825 0004 00000001 0000001a"  # GPS IFD pointer, LONG, offset 26
    "00000000"
    "0004"
    "0001 0002 00000002 4e000000"  # GPSLatitudeRef, ASCII, 2, "N\0"
    "0002 0005 00000003 00000050"  # GPSLatitude, RATIONAL, 3, offset 80
    "0003 0002 00000002 45000000"  # GPSLongitudeRef, ASCII, 2, "E\0"
    "0004 0005 00000003 00000068"  # GPSLongitude, RATIONAL, 3, offset 104
    "00000000"
    "00000025 00000001 00000021 00000001 00000252 0000000a"  # 37/1, 33/1, 594/10
    "0000007e 00000001 0000003a 00000001 00000198 0000000a"  # 126/1, 58/1, 408/10
)

_Rationals = Tuple[int, int, int, int, int, int]


def _app1(tiff: bytes) -> bytes:
    r"""Wrap a TIFF block in an APP1 Exif segment.

    Args:
        tiff: The TIFF bytes.

    Returns:
        The segment: marker, big-endian length (counting itself), ``Exif\0\0``, TIFF.
    """
    return bytes.fromhex("ffe1") + struct.pack(">H", 2 + 6 + len(tiff)) + b"Exif\x00\x00" + tiff


def _jpeg(tiff: bytes) -> bytes:
    """Build a JPEG around a hand-written TIFF block: SOI, APP1, SOF0 16x12, EOI.

    Args:
        tiff: The TIFF bytes.

    Returns:
        The file bytes.
    """
    return SOI + _app1(tiff) + SOF0_16X12 + EOI


def _gps_tiff(lat_ref: bytes, lat: _Rationals, lon_ref: bytes, lon: _Rationals) -> bytes:
    r"""Build a TIFF with the layout of ``GPS_SEOUL_TIFF`` and other GPS values.

    Args:
        lat_ref: The ``GPSLatitudeRef`` field (2 bytes, such as ``b"S\0"``).
        lat: Degrees, minutes, seconds as numerator/denominator pairs.
        lon_ref: The ``GPSLongitudeRef`` field.
        lon: Degrees, minutes, seconds as numerator/denominator pairs.

    Returns:
        The TIFF bytes.
    """
    ifd0 = bytes.fromhex("4d4d002a 00000008 0001 8825 0004 00000001 0000001a 00000000")
    gps = (
        struct.pack(">H", 4)
        + struct.pack(">HHI", 1, 2, 2)
        + lat_ref.ljust(4, b"\x00")
        + struct.pack(">HHII", 2, 5, 3, 80)
        + struct.pack(">HHI", 3, 2, 2)
        + lon_ref.ljust(4, b"\x00")
        + struct.pack(">HHII", 4, 5, 3, 104)
        + bytes(4)
    )
    return ifd0 + gps + struct.pack(">6I", *lat) + struct.pack(">6I", *lon)


def _date_tiff(count: int, offset: int, value: bytes) -> bytes:
    """Build a big-endian TIFF whose Exif IFD (at 26) has one ``DateTimeOriginal`` entry.

    The entry's out-of-line data area starts at offset 44.

    Args:
        count: The entry's ASCII count.
        offset: The entry's value offset.
        value: The bytes placed at offset 44.

    Returns:
        The TIFF bytes.
    """
    ifd0 = bytes.fromhex("4d4d002a 00000008 0001 8769 0004 00000001 0000001a 00000000")
    exif = struct.pack(">HHHII", 1, 0x9003, 2, count, offset) + bytes(4)
    return ifd0 + exif + value


def _app2_padding(total: int) -> bytes:
    """Build APP2 segments that fill exactly ``total`` bytes.

    Args:
        total: The byte count; 0 or at least 4.

    Returns:
        The segments (each at most 65537 bytes: marker plus a length of up to 65535).
    """
    padding = b""
    while total > 0:
        part = min(total, 65537)
        if 0 < total - part < 4:
            part -= 4
        padding += bytes.fromhex("ffe2") + struct.pack(">H", part - 2) + bytes(part - 4)
        total -= part
    return padding


# --- JPEG: EXIF fields in both byte orders ---------------------------------------------------


@pytest.mark.parametrize("big_endian", [False, True])
def test_date_time_original_becomes_stored_form(
    jpeg_bytes: Callable[..., bytes], big_endian: bool
) -> None:
    """``DateTimeOriginal`` (with its trailing NUL) becomes ``YYYY-MM-DD HH:MM:SS``.

    Args:
        jpeg_bytes: The JPEG builder.
        big_endian: Whether the TIFF block is ``MM``.
    """
    data = jpeg_bytes(taken="2024:05:03 11:58:21", big_endian=big_endian)

    assert read_image_info(data, ".jpg").taken_at == "2024-05-03 11:58:21"


@pytest.mark.parametrize("big_endian", [False, True])
def test_orientation_is_read(jpeg_bytes: Callable[..., bytes], big_endian: bool) -> None:
    """``Orientation`` is a SHORT stored inline in IFD0.

    Args:
        jpeg_bytes: The JPEG builder.
        big_endian: Whether the TIFF block is ``MM``.
    """
    data = jpeg_bytes(orientation=6, big_endian=big_endian)

    assert read_image_info(data, ".jpg").orientation == 6


@pytest.mark.parametrize(("value", "want"), [(0, None), (1, 1), (8, 8), (9, None)])
def test_orientation_outside_1_to_8_is_none(
    jpeg_bytes: Callable[..., bytes], value: int, want: int | None
) -> None:
    """Only the eight defined orientations are kept (data-model: 1-8).

    Args:
        jpeg_bytes: The JPEG builder.
        value: The stored orientation.
        want: The expected field.
    """
    assert read_image_info(jpeg_bytes(orientation=value), ".jpg").orientation == want


@pytest.mark.parametrize("big_endian", [False, True])
def test_pixel_dimensions_win_over_sof_size(
    jpeg_bytes: Callable[..., bytes], big_endian: bool
) -> None:
    """``PixelXDimension``/``PixelYDimension`` give the size when present.

    Args:
        jpeg_bytes: The JPEG builder.
        big_endian: Whether the TIFF block is ``MM``.
    """
    data = jpeg_bytes(exif_size=(4032, 3024), size=(16, 12), big_endian=big_endian)

    info = read_image_info(data, ".jpg")

    assert (info.width, info.height) == (4032, 3024)


def test_jpeg_without_exif_gives_sof_size_only(jpeg_bytes: Callable[..., bytes]) -> None:
    """Without APP1 the size comes from SOF0 and every EXIF field is ``None``.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    assert read_image_info(jpeg_bytes(size=(640, 480)), ".jpg") == ImageInfo(
        None, None, 640, 480, None, None
    )


def test_zero_pixel_dimension_falls_back_to_sof_size(jpeg_bytes: Callable[..., bytes]) -> None:
    """A zero EXIF dimension is no value, so the size pair comes from SOF0.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    data = jpeg_bytes(exif_size=(4032, 0), size=(16, 12))

    info = read_image_info(data, ".jpg")

    assert (info.width, info.height) == (16, 12)


def test_all_fields_together(jpeg_bytes: Callable[..., bytes]) -> None:
    """IFD0, the Exif IFD, and the GPS IFD are all read from one file.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    data = jpeg_bytes(
        taken="2023:12:31 23:59:59",
        orientation=3,
        exif_size=(4000, 3000),
        gps=(48.8566, 2.3522),
        big_endian=True,
    )

    info = read_image_info(data, ".jpeg")

    assert info[:4] == ("2023-12-31 23:59:59", 3, 4000, 3000)
    assert info.latitude == pytest.approx(48.8566, abs=1e-6)
    assert info.longitude == pytest.approx(2.3522, abs=1e-6)


def test_extension_case_is_ignored(jpeg_bytes: Callable[..., bytes]) -> None:
    """``.JPG`` is read like ``.jpg`` (extensions are matched without case, PRD §4.2).

    Args:
        jpeg_bytes: The JPEG builder.
    """
    assert read_image_info(jpeg_bytes(orientation=6), ".JPG").orientation == 6


# --- GPS ---------------------------------------------------------------------------------------


def test_gps_helper_matches_hand_written_layout() -> None:
    """The variant builder below produces exactly the hand-written Seoul TIFF."""
    seoul = _gps_tiff(b"N\x00", (37, 1, 33, 1, 594, 10), b"E\x00", (126, 1, 58, 1, 408, 10))

    assert seoul == GPS_SEOUL_TIFF


def test_gps_degrees_minutes_seconds_become_decimal() -> None:
    """37 deg 33' 59.4" N, 126 deg 58' 40.8" E is 37.5665, 126.978."""
    info = read_image_info(_jpeg(GPS_SEOUL_TIFF), ".jpg")

    assert info.latitude == pytest.approx(37.5665, abs=1e-9)
    assert info.longitude == pytest.approx(126.978, abs=1e-9)


@pytest.mark.parametrize(
    ("position", "big_endian"),
    [
        ((-33.8568, 151.2153), False),  # S, E
        ((40.7128, -74.006), True),  # N, W
        ((-22.9068, -43.1729), False),  # S, W
    ],
)
def test_southern_and_western_hemispheres_are_negative(
    jpeg_bytes: Callable[..., bytes], position: tuple[float, float], big_endian: bool
) -> None:
    """``S`` makes the latitude negative and ``W`` the longitude.

    Args:
        jpeg_bytes: The JPEG builder.
        position: Signed latitude and longitude written to the file.
        big_endian: Whether the TIFF block is ``MM``.
    """
    info = read_image_info(jpeg_bytes(gps=position, big_endian=big_endian), ".jpg")

    assert info.latitude == pytest.approx(position[0], abs=1e-6)
    assert info.longitude == pytest.approx(position[1], abs=1e-6)


def test_gps_zero_zero_is_no_value(jpeg_bytes: Callable[..., bytes]) -> None:
    """(0, 0) is what cameras write without a fix, so it is no value (data-model §5).

    Args:
        jpeg_bytes: The JPEG builder.
    """
    info = read_image_info(jpeg_bytes(gps=(0.0, 0.0), orientation=1), ".jpg")

    assert (info.latitude, info.longitude, info.orientation) == (None, None, 1)


def test_gps_on_equator_is_kept(jpeg_bytes: Callable[..., bytes]) -> None:
    """Only both coordinates zero is no value; latitude 0 alone is a real place.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    info = read_image_info(jpeg_bytes(gps=(0.0, 32.5825)), ".jpg")

    assert info.latitude == 0.0
    assert info.longitude == pytest.approx(32.5825, abs=1e-6)


@pytest.mark.parametrize(
    ("lat_ref", "lat", "lon_ref", "lon"),
    [
        (b"N\x00", (37, 1, 33, 0, 594, 10), b"E\x00", (126, 1, 58, 1, 408, 10)),  # 0 denominator
        (b"\x00\x00", (37, 1, 33, 1, 594, 10), b"E\x00", (126, 1, 58, 1, 408, 10)),  # no ref
        (b"N\x00", (37, 1, 33, 1, 594, 10), b"X\x00", (126, 1, 58, 1, 408, 10)),  # bad ref
        (b"N\x00", (90, 1, 0, 1, 1, 1), b"E\x00", (126, 1, 58, 1, 408, 10)),  # 90.0003 deg
        (b"N\x00", (37, 1, 33, 1, 594, 10), b"E\x00", (180, 1, 0, 1, 1, 1)),  # 180.0003 deg
    ],
)
def test_bad_coordinate_drops_the_whole_position(
    lat_ref: bytes, lat: _Rationals, lon_ref: bytes, lon: _Rationals
) -> None:
    """A coordinate that cannot be read or is out of range leaves both ``None``.

    A position with one coordinate is no position.

    Args:
        lat_ref: The ``GPSLatitudeRef`` field.
        lat: The latitude rationals.
        lon_ref: The ``GPSLongitudeRef`` field.
        lon: The longitude rationals.
    """
    info = read_image_info(_jpeg(_gps_tiff(lat_ref, lat, lon_ref, lon)), ".jpg")

    assert (info.latitude, info.longitude) == (None, None)


def test_range_limits_are_inclusive() -> None:
    """90 deg S and 180 deg W are valid coordinates."""
    tiff = _gps_tiff(b"S\x00", (90, 1, 0, 1, 0, 1), b"W\x00", (180, 1, 0, 1, 0, 1))

    info = read_image_info(_jpeg(tiff), ".jpg")

    assert (info.latitude, info.longitude) == (-90.0, -180.0)


# --- Damaged EXIF: only the affected field is lost ----------------------------------------------


def test_truncated_ifd_keeps_entries_before_the_cut() -> None:
    """IFD0 announces two entries but the block ends after the first: the first is still read."""
    tiff = bytes.fromhex(
        "49492a00 08000000"
        "0200"  # two entries announced
        "1201 0300 01000000 06000000"  # Orientation 6; the Exif IFD pointer is cut off
    )

    assert read_image_info(_jpeg(tiff), ".jpg") == ImageInfo(None, 6, 16, 12, None, None)


def test_value_offset_past_the_end_loses_only_that_field() -> None:
    """A date whose offset points past the TIFF block is ``None``; its neighbours are read."""
    tiff = bytes.fromhex(
        "4d4d002a 00000008"
        "0002"
        "0112 0003 00000001 00030000"  # Orientation 3
        "8769 0004 00000001 00000026"  # Exif IFD at 38
        "00000000"
        "0003"
        "9003 0002 00000014 0000ffff"  # DateTimeOriginal, 20 bytes at 65535: past the end
        "a002 0003 00000001 0fc00000"  # PixelXDimension, SHORT, 4032
        "a003 0003 00000001 0bd00000"  # PixelYDimension, SHORT, 3024
        "00000000"
    )

    assert read_image_info(_jpeg(tiff), ".jpg") == ImageInfo(None, 3, 4032, 3024, None, None)


def test_sub_ifd_offset_past_the_end_loses_only_its_fields() -> None:
    """An Exif IFD pointer past the end loses the date and pixel size, not IFD0 or SOF."""
    tiff = bytes.fromhex(
        "49492a00 08000000"
        "0200"
        "1201 0300 01000000 08000000"  # Orientation 8
        "6987 0400 01000000 00100000"  # Exif IFD at 4096: past the end
        "00000000"
    )

    assert read_image_info(_jpeg(tiff), ".jpg") == ImageInfo(None, 8, 16, 12, None, None)


def test_unknown_field_type_is_no_value() -> None:
    """An entry with an undefined TIFF type (13) cannot be read."""
    tiff = bytes.fromhex("49492a00 08000000 0100 1201 0d00 01000000 06000000 00000000")

    assert read_image_info(_jpeg(tiff), ".jpg").orientation is None


@pytest.mark.parametrize(
    ("count", "offset", "value", "want"),
    [
        (20, 44, b"2024:05:03 11:58:21\x00", "2024-05-03 11:58:21"),
        (19, 44, b"2024:05:03 11:58:21", "2024-05-03 11:58:21"),  # no NUL
        (24, 44, b"2024:05:03 11:58:21\x00\x00\x00\x00\x00", "2024-05-03 11:58:21"),  # padded
        (20, 44, b"2024:05:03 11:58:21", None),  # one byte short of the count
        (0xFFFFFFFF, 44, b"2024:05:03 11:58:21\x00", None),  # absurd count
        (20, 44, b"2024:05:03 11:58:2\xff\x00", None),  # not ASCII
        (20, 44, b"0000:00:00 00:00:00\x00", None),  # cameras' "unknown"
    ],
)
def test_date_field_variants(count: int, offset: int, value: bytes, want: str | None) -> None:
    """The date is read up to its first NUL and only when its bytes are all inside the block.

    Args:
        count: The entry's ASCII count.
        offset: The entry's value offset.
        value: The bytes at offset 44.
        want: The expected ``taken_at``.
    """
    assert read_image_info(_jpeg(_date_tiff(count, offset, value)), ".jpg").taken_at == want


@pytest.mark.parametrize(
    "tiff_hex",
    [
        "",
        "4949 2a00 0800",  # header cut short
        "5858 2a00 08000000 0000 00000000",  # unknown byte order
        "4949 2b00 08000000 0000 00000000",  # magic 43, not 42
        "4949 2a00 ff000000",  # IFD0 offset past the end
        "4949 2a00 08000000 02",  # entry count cut in half
    ],
)
def test_broken_tiff_header_keeps_sof_size(tiff_hex: str) -> None:
    """A TIFF block that cannot be parsed gives no EXIF fields but the SOF0 size remains.

    Args:
        tiff_hex: The TIFF bytes in hex.
    """
    data = _jpeg(bytes.fromhex(tiff_hex))

    assert read_image_info(data, ".jpg") == ImageInfo(None, None, 16, 12, None, None)


# --- JPEG segment walk ---------------------------------------------------------------------------


def test_non_exif_app1_before_exif_is_skipped(jpeg_bytes: Callable[..., bytes]) -> None:
    """An XMP APP1 segment is not EXIF; the Exif APP1 after it is read.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    xmp_payload = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta/>"
    xmp = bytes.fromhex("ffe1") + struct.pack(">H", 2 + len(xmp_payload)) + xmp_payload
    plain = jpeg_bytes(orientation=6)

    assert read_image_info(plain[:2] + xmp + plain[2:], ".jpg").orientation == 6


def test_first_exif_segment_wins(jpeg_bytes: Callable[..., bytes]) -> None:
    """A second Exif APP1 (the EXIF standard places the real one first) does not override it.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    first, second = (jpeg_bytes(orientation=value)[2 : -len(SOF0_16X12) - 2] for value in (6, 3))

    assert read_image_info(SOI + first + second + SOF0_16X12 + EOI, ".jpg").orientation == 6


def test_fill_bytes_before_a_marker_are_skipped(jpeg_bytes: Callable[..., bytes]) -> None:
    """JPEG allows any number of 0xFF fill bytes before a marker.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    plain = jpeg_bytes(orientation=6, size=(16, 12))

    info = read_image_info(plain[:2] + b"\xff\xff" + plain[2:], ".jpg")

    assert (info.orientation, info.width, info.height) == (6, 16, 12)


def test_huffman_table_is_not_taken_for_a_frame_header() -> None:
    """DHT (0xC4) sits in the SOF marker range but is not a frame header."""
    # DHT payload whose bytes 1-4 would read as height 0x0102 and width 0x0304.
    dht = bytes.fromhex("ffc4 0007 00 0102 0304")

    info = read_image_info(SOI + dht + SOF0_16X12 + EOI, ".jpg")

    assert (info.width, info.height) == (16, 12)


def test_progressive_frame_header_gives_size() -> None:
    """SOF2 (progressive JPEG) carries the size like SOF0."""
    sof2 = bytes.fromhex("ffc2 0011 08 01e0 0280 03 012200 021101 031101")  # 640x480

    info = read_image_info(SOI + sof2 + EOI, ".jpg")

    assert (info.width, info.height) == (640, 480)


@pytest.mark.parametrize(
    "data_hex",
    [
        "89504e47 0d0a1a0a",  # not a JPEG at all
        "ffd8 ffe0 0001",  # segment length below 2
        "ffd8 ffc0 0011 08 000c",  # SOF0 cut short
        "ffd8 ffda 000c 03 010002110311 003f00 ffc0 0011 08 000c 0010 03 012200 021101 031101",
    ],
)
def test_broken_jpeg_gives_no_fields(data_hex: str) -> None:
    """A file that is not a JPEG, a bad segment length, a cut header, or SOS first: no fields.

    Nothing after SOS (start of scan, 0xDA) is a header: entropy-coded data follows.

    Args:
        data_hex: The file bytes in hex.
    """
    assert read_image_info(bytes.fromhex(data_hex), ".jpg") == NOTHING


def test_app1_starting_at_128_kib_is_not_read(jpeg_bytes: Callable[..., bytes]) -> None:
    """Only the first 128 KiB are parsed: an APP1 that starts at byte 131072 is ignored.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    plain = jpeg_bytes(taken="2024:05:03 11:58:21", orientation=6)
    data = plain[:2] + _app2_padding(131072 - 2) + plain[2:]

    assert read_image_info(data, ".jpg") == NOTHING


def test_app1_ending_at_128_kib_is_read(jpeg_bytes: Callable[..., bytes]) -> None:
    """An APP1 whose last byte (the date's NUL) is byte 131071 is fully read.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    plain = jpeg_bytes(taken="2024:05:03 11:58:21")
    app1_length = len(plain) - len(SOI) - len(SOF0_16X12) - len(EOI)
    data = plain[:2] + _app2_padding(131072 - 2 - app1_length) + plain[2:]

    assert read_image_info(data, ".jpg").taken_at == "2024-05-03 11:58:21"


# --- Other formats: header size only -------------------------------------------------------------

PNG_640X480 = bytes.fromhex(
    "89504e47 0d0a1a0a"  # signature
    "0000000d 49484452"  # IHDR, length 13
    "00000280 000001e0 08 06 00 00 00"  # width 640, height 480, depth 8, RGBA
    "00000000"  # CRC (not checked)
)
GIF89A_320X240 = bytes.fromhex("474946383961 4001 f000 f70000")
GIF87A_320X240 = bytes.fromhex("474946383761 4001 f000 f70000")
# BITMAPINFOHEADER, width 640, height -480 (top-down rows).
BMP_640X480 = bytes.fromhex(
    "424d 36100e00 00000000 36000000"  # magic, file size, reserved, pixel data offset
    "28000000 80020000 20feffff 0100 1800 00000000"  # header size 40, width, height, ...
)
# BITMAPCOREHEADER (OS/2), 16-bit width 320 and height 240.
BMP_CORE_320X240 = bytes.fromhex("424d 1a840300 00000000 1a000000 0c000000 4001 f000 0100 1800")


@pytest.mark.parametrize(
    ("data", "extension", "size"),
    [
        (PNG_640X480, ".png", (640, 480)),
        (GIF89A_320X240, ".gif", (320, 240)),
        (GIF87A_320X240, ".gif", (320, 240)),
        (BMP_640X480, ".bmp", (640, 480)),
        (BMP_CORE_320X240, ".bmp", (320, 240)),
    ],
)
def test_header_size_of_other_formats(data: bytes, extension: str, size: tuple[int, int]) -> None:
    """PNG, GIF, and BMP give their size and nothing else.

    Args:
        data: The file head.
        extension: The file extension.
        size: Width and height.
    """
    assert read_image_info(data, extension) == ImageInfo(None, None, size[0], size[1], None, None)


@pytest.mark.parametrize(
    ("data", "extension"),
    [
        (PNG_640X480[:20], ".png"),  # cut inside IHDR
        (PNG_640X480[:12] + b"IDAT" + PNG_640X480[16:], ".png"),  # first chunk not IHDR
        (PNG_640X480[:16] + bytes(4) + PNG_640X480[20:], ".png"),  # width 0
        (PNG_640X480[:1] + b"Q" + PNG_640X480[2:], ".png"),  # bad signature
        (GIF89A_320X240[:8], ".gif"),  # cut inside the size
        (b"GIF90a" + GIF89A_320X240[6:], ".gif"),  # unknown version
        (GIF89A_320X240[:6] + bytes(2) + GIF89A_320X240[8:], ".gif"),  # width 0
        (BMP_640X480[:24], ".bmp"),  # cut inside the size
        (b"XX" + BMP_640X480[2:], ".bmp"),  # bad magic
        (BMP_640X480[:18] + bytes.fromhex("80fdffff") + BMP_640X480[22:], ".bmp"),  # width -640
        (BMP_CORE_320X240[:18] + bytes(2) + BMP_CORE_320X240[20:], ".bmp"),  # width 0
        (PNG_640X480, ".jpg"),  # PNG named .jpg: not a JPEG
        (b"", ".jpg"),
        (b"", ".png"),
        (b"", ".gif"),
        (b"", ".bmp"),
        (GIF89A_320X240, ".tif"),  # not a supported image type
    ],
)
def test_unreadable_header_gives_no_fields(data: bytes, extension: str) -> None:
    """A cut, mislabelled, or invalid header gives every field ``None`` without raising.

    Args:
        data: The file head.
        extension: The file extension.
    """
    assert read_image_info(data, extension) == NOTHING
