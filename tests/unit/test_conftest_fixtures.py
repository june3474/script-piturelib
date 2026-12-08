"""Tests for the shared fixtures in ``tests/conftest.py`` (tasks T013).

The JPEG and MP4 builders feed the EXIF and MP4 parser tests, so their expected bytes here are
written out by hand from the TIFF 6.0 / EXIF 2.3 and ISO BMFF layouts, not computed by the builders.
"""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable

import fakekodi
import xbmcvfs
from fakekodi import Source

SOI = bytes.fromhex("ffd8")
EOI = bytes.fromhex("ffd9")
# SOF0: length 17, 8-bit, height 12, width 16, three components (Y 2x2, Cb and Cr 1x1).
SOF0_16X12 = bytes.fromhex("ffc0 0011 08 000c 0010 03 012200 021101 031101")


def _app1(tiff: bytes) -> bytes:
    r"""Wrap a TIFF block in an APP1 Exif segment.

    Args:
        tiff: The TIFF bytes.

    Returns:
        The segment: marker, big-endian length (counting itself), ``Exif\0\0``, TIFF.
    """
    return bytes.fromhex("ffe1") + struct.pack(">H", 2 + 6 + len(tiff)) + b"Exif\x00\x00" + tiff


def test_jpeg_without_exif_fields_has_no_app1(jpeg_bytes: Callable[..., bytes]) -> None:
    """With no EXIF fields the file is SOI, SOF0 with the size, EOI.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    assert jpeg_bytes(size=(16, 12)) == SOI + SOF0_16X12 + EOI


def test_jpeg_little_endian_orientation(jpeg_bytes: Callable[..., bytes]) -> None:
    """Orientation is a SHORT stored inline in IFD0 of an ``II`` TIFF.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    tiff = bytes.fromhex(
        "49492a00 08000000"  # II, 42, IFD0 at 8
        "0100"  # one entry
        "1201 0300 01000000 06000000"  # 0x0112 Orientation, SHORT, 1, value 6
        "00000000"  # no next IFD
    )

    assert jpeg_bytes(orientation=6, size=(16, 12)) == SOI + _app1(tiff) + SOF0_16X12 + EOI


def test_jpeg_big_endian_date_and_pixel_size(jpeg_bytes: Callable[..., bytes]) -> None:
    """Date and pixel size live in the Exif IFD; the date string is stored after the IFD.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    tiff = (
        bytes.fromhex(
            "4d4d002a 00000008"  # MM, 42, IFD0 at 8
            "0001"
            "8769 0004 00000001 0000001a"  # Exif IFD pointer, LONG, 1, offset 26
            "00000000"
            "0003"  # Exif IFD at 26: three entries, 42 bytes, data at 68
            "9003 0002 00000014 00000044"  # DateTimeOriginal, ASCII, 20, offset 68
            "a002 0004 00000001 00000fc0"  # PixelXDimension, LONG, 4032
            "a003 0004 00000001 00000bd0"  # PixelYDimension, LONG, 3024
            "00000000"
        )
        + b"2024:05:03 11:58:21\x00"
    )

    built = jpeg_bytes(
        taken="2024:05:03 11:58:21", exif_size=(4032, 3024), size=(16, 12), big_endian=True
    )

    assert built == SOI + _app1(tiff) + SOF0_16X12 + EOI


def test_jpeg_gps_south_east_as_degree_minute_second_rationals(
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """Negative latitude is ``S``, positive longitude ``E``; values are D/1, M/1, S*1000/1000.

    Sydney (-33.8568, 151.2153) is 33 51' 24.48" S, 151 12' 55.08" E.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    tiff = bytes.fromhex(
        "49492a00 08000000"
        "0100"
        "2588 0400 01000000 1a000000"  # GPS IFD pointer, LONG, 1, offset 26
        "00000000"
        "0400"  # GPS IFD at 26: four entries, 54 bytes, data at 80
        "0100 0200 02000000 53000000"  # GPSLatitudeRef, ASCII, 2, "S\0"
        "0200 0500 03000000 50000000"  # GPSLatitude, RATIONAL, 3, offset 80
        "0300 0200 02000000 45000000"  # GPSLongitudeRef, ASCII, 2, "E\0"
        "0400 0500 03000000 68000000"  # GPSLongitude, RATIONAL, 3, offset 104
        "00000000"
        "21000000 01000000 33000000 01000000 a05f0000 e8030000"  # 33/1 51/1 24480/1000
        "97000000 01000000 0c000000 01000000 28d70000 e8030000"  # 151/1 12/1 55080/1000
    )

    built = jpeg_bytes(gps=(-33.8568, 151.2153), size=(16, 12))

    assert built == SOI + _app1(tiff) + SOF0_16X12 + EOI


def test_jpeg_gps_ifd_follows_exif_ifd_and_its_data(jpeg_bytes: Callable[..., bytes]) -> None:
    """With both IFDs, the GPS pointer skips the Exif IFD and its date string.

    IFD0 has two entries (30 bytes), so the Exif IFD starts at 38; it has one entry (18 bytes)
    plus the 20-byte date, so the GPS IFD starts at 76.

    Args:
        jpeg_bytes: The JPEG builder.
    """
    data = jpeg_bytes(taken="2024:05:03 11:58:21", gps=(37.5, 127.0))
    tiff = data[2 + 10 :]

    assert tiff[10:22] == bytes.fromhex("6987 0400 01000000 26000000")  # Exif IFD at 38
    assert tiff[22:34] == bytes.fromhex("2588 0400 01000000 4c000000")  # GPS IFD at 76
    assert tiff[38:40] == bytes.fromhex("0100")
    assert tiff[76:78] == bytes.fromhex("0400")
    assert tiff[56:76] == b"2024:05:03 11:58:21\x00"


def _top_level_boxes(data: bytes) -> list[tuple[bytes, int, int]]:
    """Walk the top-level ISO BMFF boxes by their 32-bit sizes.

    Args:
        data: The file.

    Returns:
        ``(type, offset, size)`` per box.
    """
    boxes = []
    offset = 0
    while offset < len(data):
        (size,) = struct.unpack(">I", data[offset : offset + 4])
        boxes.append((data[offset + 4 : offset + 8], offset, size))
        offset += size
    return boxes


def test_mp4_v0_mvhd_holds_32_bit_creation_time(mp4_bytes: Callable[..., bytes]) -> None:
    """A time that fits 32 bits gives an ``mvhd`` v0 (108 bytes) right inside ``moov``.

    Args:
        mp4_bytes: The MP4 builder.
    """
    data = mp4_bytes(3_000_000_000)

    boxes = _top_level_boxes(data)
    assert [b[0] for b in boxes] == [b"ftyp", b"moov", b"mdat"]
    moov_offset = boxes[1][1]
    assert boxes[1][2] == 8 + 108
    assert data[moov_offset + 8 : moov_offset + 8 + 28] == bytes.fromhex(
        "0000006c 6d766864"  # size 108, "mvhd"
        "00 000000"  # version 0, flags
        "b2d05e00 b2d05e00"  # creation and modification time 3,000,000,000
        "000003e8 00000000"  # timescale 1000, duration 0
    )


def test_mp4_v1_mvhd_holds_64_bit_creation_time_after_mdat(
    mp4_bytes: Callable[..., bytes],
) -> None:
    """A time over 32 bits gives an ``mvhd`` v1 (120 bytes); ``moov_at_end`` puts it last.

    Args:
        mp4_bytes: The MP4 builder.
    """
    data = mp4_bytes(2**32 + 5, moov_at_end=True)

    boxes = _top_level_boxes(data)
    assert [b[0] for b in boxes] == [b"ftyp", b"mdat", b"moov"]
    moov_offset = boxes[2][1]
    assert boxes[2][2] == 8 + 120
    assert boxes[2][1] + boxes[2][2] == len(data)
    assert data[moov_offset + 8 : moov_offset + 8 + 40] == bytes.fromhex(
        "00000078 6d766864"  # size 120, "mvhd"
        "01 000000"  # version 1, flags
        "00000001 00000005 00000001 00000005"  # creation and modification time 2**32 + 5
        "000003e8 00000000 00000000"  # timescale 1000, 64-bit duration 0
    )


def test_kodi_fixture_is_the_fresh_fake_state(kodi: fakekodi.State) -> None:
    """The ``kodi`` fixture is the state the fakes use in this test.

    Args:
        kodi: The fake Kodi state.
    """
    assert kodi is fakekodi.state


def _sources_xml() -> ET.Element:
    """Parse the profile's ``sources.xml``.

    Returns:
        The root element.
    """
    path = Path(xbmcvfs.translatePath("special://profile/sources.xml"))
    return ET.fromstring(path.read_bytes())


def test_make_source_local_writes_tree_and_picture_source(
    make_source: Callable[..., Source],
) -> None:
    """A local Source is a folder with the tree, listed under ``<pictures>``.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"2024/가족.jpg": b"jpeg", "b.mp4": b"mp4"})

    assert (source.local_dir / "2024" / "가족.jpg").read_bytes() == b"jpeg"
    assert (source.local_dir / "b.mp4").read_bytes() == b"mp4"
    assert source.path == f"{source.local_dir}/"
    entries = [(s.findtext("name"), s.findtext("path")) for s in _sources_xml().iter("source")]
    assert entries == [(source.name, source.path)]


def test_make_source_smb_inline_round_trips_korean_name_through_utf8(
    make_source: Callable[..., Source],
) -> None:
    """An SMB Source with inline credentials opens, and its Korean name survives UTF-8.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"jpeg"}, kind="smb", credentials="inline", name="공유-2")

    assert source.path == "smb://user:pw@nas/공유-2/"
    assert xbmcvfs.exists(source.path + "a.jpg")
    assert not xbmcvfs.exists("smb://nas/공유-2/a.jpg")
    raw = Path(xbmcvfs.translatePath("special://profile/sources.xml")).read_bytes()
    assert "공유-2".encode() in raw
    assert _sources_xml().find("pictures/source/name") is not None
    assert [s.findtext("name") for s in _sources_xml().iter("source")] == ["공유-2"]


def test_make_source_smb_store_opens_without_credentials(
    make_source: Callable[..., Source],
) -> None:
    """With ``credentials="store"`` the path has no credentials and the server is stored.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"jpeg"}, kind="smb", credentials="store")

    assert "@" not in source.path
    assert xbmcvfs.exists(source.path + "a.jpg")


def test_make_source_nfs_is_an_export_of_server_nas(make_source: Callable[..., Source]) -> None:
    """An NFS Source is ``nfs://nas/<name>/``, opens without credentials, and keeps Korean names.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"서울/a.jpg": b"jpeg"}, kind="nfs", name="사진")

    assert source.path == "nfs://nas/사진/"
    assert xbmcvfs.exists(source.path + "서울/a.jpg")
    assert [s.findtext("path") for s in _sources_xml().iter("source")] == ["nfs://nas/사진/"]


def test_make_source_appends_to_existing_sources(make_source: Callable[..., Source]) -> None:
    """Each call adds one more ``<source>``; earlier ones stay.

    Args:
        make_source: The Source builder.
    """
    first = make_source({"a.jpg": b"1"})
    second = make_source({"b.jpg": b"2"})

    assert first.local_dir != second.local_dir
    paths = [s.findtext("path") for s in _sources_xml().iter("source")]
    assert paths == [first.path, second.path]
