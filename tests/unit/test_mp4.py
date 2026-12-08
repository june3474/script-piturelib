"""Tests for ``picturelib.media.mp4`` (tasks T045, research R8).

The creation time is ``moov/mvhd`` ``creation_time``: seconds since 1904-01-01 UTC, 32-bit in
version 0 and 64-bit in version 1, converted with ``time.localtime``. Top-level boxes are walked by
their sizes, so a large ``mdat`` is skipped without reading it. Box layouts follow ISO/IEC 14496-12
(QuickTime uses the same atoms for MOV).
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Callable

import fakekodi
import pytest
from picturelib.kodi.vfs import RangeReader
from picturelib.media.mp4 import read_creation_time

MAY_3_2024 = 3_797_582_301  # 2024-05-03 11:58:21 UTC = Unix 1_714_737_501 + 2_082_844_800
FTYP = struct.pack(">I4s4sI12s", 28, b"ftyp", b"isom", 0x200, b"isomiso2mp41")
FTYP_QT = struct.pack(">I4s4sI4s", 20, b"ftyp", b"qt  ", 0x20050300, b"qt  ")
# mvhd after the times: rate 1.0, volume 1.0, reserved, unity matrix, pre_defined, next track ID.
MVHD_REST = (
    struct.pack(">IH10x", 0x10000, 0x100)
    + struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    + bytes(24)
    + struct.pack(">I", 2)
)
GIB = 1 << 30


def _box(kind: bytes, payload: bytes) -> bytes:
    """Build a box with a 32-bit size.

    Args:
        kind: The four-character type.
        payload: The content.

    Returns:
        The box.
    """
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _mvhd(version: int, creation: int) -> bytes:
    """Build a complete ``mvhd`` box (108 bytes for version 0, 120 for version 1).

    Args:
        version: 0 (32-bit times) or 1 (64-bit times); other values are written as version 0.
        creation: ``creation_time`` (``modification_time`` is the same).

    Returns:
        The box.
    """
    if version == 1:
        times = struct.pack(">B3xQQIQ", 1, creation, creation, 600, 0)
    else:
        times = struct.pack(">B3xIIII", version, creation, creation, 600, 0)
    return _box(b"mvhd", times + MVHD_REST)


def _moov(*children: bytes) -> bytes:
    """Build a ``moov`` box.

    Args:
        *children: The child boxes.

    Returns:
        The box.
    """
    return _box(b"moov", b"".join(children))


class BytesReader:
    """A small file held in memory, read through the reader protocol.

    Attributes:
        size: The file size.
    """

    def __init__(self, data: bytes) -> None:
        """Hold the file.

        Args:
            data: The file bytes.
        """
        self._data = data
        self.size = len(data)

    def read_range(self, offset: int, size: int) -> bytes:
        """Read bytes at a position.

        Args:
            offset: The position.
            size: The most bytes to read.

        Returns:
            Up to ``size`` bytes.
        """
        return self._data[offset : offset + size]


class SparseReader:
    """A large file of zeros with data at a few offsets; it counts what is read.

    It fails the test on a read over 1 MiB (a box body was read instead of skipped) or on more than
    100 reads (the walk stepped through the file instead of seeking).

    Attributes:
        size: The file size.
        bytes_read: Total bytes returned so far.
    """

    def __init__(self, size: int, chunks: dict[int, bytes]) -> None:
        """Describe the file.

        Args:
            size: The file size.
            chunks: Data by offset; everything else is zero.
        """
        self.size = size
        self._chunks = chunks
        self._reads = 0
        self.bytes_read = 0

    def read_range(self, offset: int, size: int) -> bytes:
        """Read bytes at a position.

        Args:
            offset: The position.
            size: The most bytes to read.

        Returns:
            Up to ``size`` bytes.
        """
        self._reads += 1
        assert size <= 1 << 20, f"read of {size} bytes at {offset}"
        assert self._reads <= 100, "more than 100 reads"
        end = min(offset + size, self.size)
        buffer = bytearray(max(0, end - offset))
        for start, data in self._chunks.items():
            low, high = max(start, offset), min(start + len(data), end)
            if low < high:
                buffer[low - offset : high - offset] = data[low - start : high - start]
        self.bytes_read += len(buffer)
        return bytes(buffer)


@pytest.fixture(autouse=True)
def _utc(kodi: fakekodi.State) -> None:
    """Run every test in UTC unless it sets another timezone.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")


def test_version_0_creation_time(mp4_bytes: Callable[..., bytes]) -> None:
    """A 32-bit ``mvhd`` time is read.

    Args:
        mp4_bytes: The MP4 builder.
    """
    assert read_creation_time(BytesReader(mp4_bytes(MAY_3_2024))) == "2024-05-03 11:58:21"


def test_creation_time_follows_the_process_timezone(
    kodi: fakekodi.State, mp4_bytes: Callable[..., bytes]
) -> None:
    """The UTC time is converted to Kodi's local time (Seoul is UTC+9).

    Args:
        kodi: The fake Kodi state.
        mp4_bytes: The MP4 builder.
    """
    kodi.set_timezone("KST-9")

    assert read_creation_time(BytesReader(mp4_bytes(MAY_3_2024))) == "2024-05-03 20:58:21"


def test_version_1_creation_time_past_32_bits(mp4_bytes: Callable[..., bytes]) -> None:
    """A 64-bit time of 2**32 seconds is 2040-02-06 06:28:16 UTC, where version 0 wraps.

    Args:
        mp4_bytes: The MP4 builder.
    """
    assert read_creation_time(BytesReader(mp4_bytes(1 << 32))) == "2040-02-06 06:28:16"


def test_version_1_with_a_small_time() -> None:
    """Version 1 is read as 64 bits even when the high half is zero."""
    mvhd_v1 = bytes.fromhex(
        "00000078 6d766864"  # size 120, "mvhd"
        "01 000000"  # version 1, flags
        "00000000e25a81dd 00000000e25a81dd"  # creation, modification: 3_797_582_301
        "00000258 0000000000000000"  # timescale 600, duration 0
    )
    data = FTYP + _moov(mvhd_v1 + MVHD_REST)

    assert read_creation_time(BytesReader(data)) == "2024-05-03 11:58:21"


def test_moov_at_the_end_is_found(mp4_bytes: Callable[..., bytes]) -> None:
    """Without "fast start" ``moov`` follows ``mdat``.

    Args:
        mp4_bytes: The MP4 builder.
    """
    data = mp4_bytes(MAY_3_2024, moov_at_end=True)

    assert read_creation_time(BytesReader(data)) == "2024-05-03 11:58:21"


def test_mov_is_read_like_mp4() -> None:
    """A QuickTime file (``ftyp qt``, ``wide``, ``mdat``, then ``moov``) uses the same atoms."""
    data = FTYP_QT + _box(b"wide", b"") + _box(b"mdat", bytes(32)) + _moov(_mvhd(0, MAY_3_2024))

    assert read_creation_time(BytesReader(data)) == "2024-05-03 11:58:21"


def test_64_bit_mdat_is_skipped_by_seeking() -> None:
    """A 5 GiB ``mdat`` with size 1 and a 64-bit largesize is jumped over, not read."""
    mdat_size = 5 * GIB
    moov = _moov(_mvhd(0, MAY_3_2024))
    reader = SparseReader(
        28 + mdat_size + len(moov),
        {0: FTYP + struct.pack(">I4sQ", 1, b"mdat", mdat_size), 28 + mdat_size: moov},
    )

    assert read_creation_time(reader) == "2024-05-03 11:58:21"
    assert reader.bytes_read < 1024


def test_moov_with_a_64_bit_size_is_read() -> None:
    """A ``moov`` written with size 1 and a 64-bit largesize has its children after 16 bytes."""
    mvhd = _mvhd(0, MAY_3_2024)
    moov = struct.pack(">I4sQ", 1, b"moov", 16 + len(mvhd)) + mvhd

    assert read_creation_time(BytesReader(FTYP + moov)) == "2024-05-03 11:58:21"


def test_size_0_box_runs_to_the_end_of_the_file() -> None:
    """A last ``moov`` with size 0 extends to the end of the file and is read."""
    moov_body = _moov(_mvhd(0, MAY_3_2024))[4:]
    data = FTYP + _box(b"mdat", bytes(16)) + struct.pack(">I", 0) + moov_body

    assert read_creation_time(BytesReader(data)) == "2024-05-03 11:58:21"


def test_size_0_mdat_ends_the_walk_without_reading_it() -> None:
    """``mdat`` with size 0 covers the rest of a 5 GiB file: no ``moov`` and nothing more read."""
    reader = SparseReader(5 * GIB, {0: FTYP + struct.pack(">I4s", 0, b"mdat")})

    assert read_creation_time(reader) is None
    assert reader.bytes_read < 1024


def test_creation_time_zero_is_no_value(mp4_bytes: Callable[..., bytes]) -> None:
    """Cameras without a clock write 0.

    Args:
        mp4_bytes: The MP4 builder.
    """
    assert read_creation_time(BytesReader(mp4_bytes(0))) is None


def test_child_boxes_before_mvhd_are_skipped() -> None:
    """``mvhd`` is found after other ``moov`` children."""
    data = FTYP + _moov(_box(b"udta", bytes(12)), _box(b"iods", bytes(8)), _mvhd(0, MAY_3_2024))

    assert read_creation_time(BytesReader(data)) == "2024-05-03 11:58:21"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        FTYP + _box(b"mdat", bytes(16)),  # no moov
        FTYP + _moov(_box(b"trak", bytes(16))),  # moov without mvhd
        FTYP + _moov(_mvhd(2, MAY_3_2024)),  # unknown mvhd version
        FTYP + _box(b"udta", _mvhd(0, MAY_3_2024)),  # mvhd outside moov
        FTYP + b"\x00\x00\x00\x04" + _moov(_mvhd(0, MAY_3_2024)),  # box smaller than its header
        FTYP + struct.pack(">I4sQ", 1, b"free", 15) + _moov(_mvhd(0, MAY_3_2024)),  # largesize 15
        FTYP + struct.pack(">I4sH", 1, b"mdat", 0),  # file ends inside the 64-bit size
        bytes.fromhex("1a45dfa3 9f 4286 81 01 42f7 81 01 4282 88 6d6174726f736b61"),  # MKV (EBML)
    ],
)
def test_files_without_a_readable_mvhd_give_none(data: bytes) -> None:
    """Empty, ``moov``-less, malformed, and Matroska files have no creation time.

    Args:
        data: The file bytes.
    """
    assert read_creation_time(BytesReader(data)) is None


@pytest.mark.parametrize(
    "cut_from_mvhd",
    [
        -6,  # inside the moov header
        4,  # inside the mvhd header
        14,  # inside creation_time (bytes 12-15 of the box)
    ],
)
def test_truncated_file_gives_none(mp4_bytes: Callable[..., bytes], cut_from_mvhd: int) -> None:
    """A file cut before the end of ``creation_time`` has no value and does not raise.

    Args:
        mp4_bytes: The MP4 builder.
        cut_from_mvhd: Where the file ends, relative to the start of the ``mvhd`` box.
    """
    data = mp4_bytes(MAY_3_2024, moov_at_end=True)
    mvhd_start = len(data) - 108  # mvhd version 0 is the last box: 108 bytes

    assert read_creation_time(BytesReader(data[: mvhd_start + cut_from_mvhd])) is None


def test_reads_through_the_kodi_range_reader(
    tmp_path: Path, mp4_bytes: Callable[..., bytes]
) -> None:
    """``kodi.vfs.RangeReader`` satisfies the reader protocol on a real file.

    Args:
        tmp_path: pytest's per-test directory.
        mp4_bytes: The MP4 builder.
    """
    path = tmp_path / "clip.mp4"
    path.write_bytes(mp4_bytes(MAY_3_2024, moov_at_end=True))

    with RangeReader(str(path)) as reader:
        assert read_creation_time(reader) == "2024-05-03 11:58:21"
