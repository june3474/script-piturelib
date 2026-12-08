"""Creation time of MP4 and MOV video clips (tasks T053, research R8, PRD §7.2).

The time is ``moov/mvhd`` ``creation_time``: seconds since 1904-01-01 00:00 UTC, 32-bit in
``mvhd`` version 0 and 64-bit in version 1 (ISO/IEC 14496-12; QuickTime MOV uses the same atoms).
Boxes are walked by their sizes, reading only box headers, so ``moov`` is found after a large
``mdat`` without reading it. MKV is not read (the scan does not call this for it).
"""

from __future__ import annotations

import struct
from typing import Protocol, Tuple

from ..domain.times import mp4_epoch_to_local

# A box: (type, offset of its payload, offset just past its end).
_Box = Tuple[bytes, int, int]


class RangeReadable(Protocol):
    """A file that reads byte ranges, such as ``kodi.vfs.RangeReader``.

    Attributes:
        size: The file size in bytes.
    """

    size: int

    def read_range(self, offset: int, size: int) -> bytes:
        """Read bytes at a position.

        Args:
            offset: The position from the start of the file.
            size: The most bytes to read.

        Returns:
            Up to ``size`` bytes; fewer at the end of the file.
        """
        ...


def _box_at(reader: RangeReadable, position: int, end: int) -> _Box | None:
    """Read the header of the box at a position.

    Size 1 means a 64-bit size follows the type; size 0 means the box runs to ``end``.

    Args:
        reader: The file.
        position: Where the box starts.
        end: Where the enclosing box (or the file) ends.

    Returns:
        The box, or ``None`` if the header is cut off or its size is smaller than the header.
    """
    header = reader.read_range(position, 16)
    if len(header) < 8:
        return None
    size, kind = struct.unpack_from(">I4s", header)
    payload = position + 8
    if size == 1:
        if len(header) < 16:
            return None
        (size,) = struct.unpack_from(">Q", header, 8)
        payload = position + 16
    elif size == 0:
        size = end - position
    if position + size < payload:
        return None
    return kind, payload, position + size


def _find_box(reader: RangeReadable, start: int, end: int, wanted: bytes) -> tuple[int, int] | None:
    """Find the first box of a type among the boxes between two offsets.

    Args:
        reader: The file.
        start: Where the first box starts.
        end: Where the enclosing box (or the file) ends.
        wanted: The four-character type.

    Returns:
        The payload start and the box end, or ``None`` if there is no such box or a malformed box
        comes first.
    """
    position = start
    while position < end:
        box = _box_at(reader, position, end)
        if box is None:
            return None
        kind, payload, box_end = box
        if kind == wanted:
            return payload, box_end
        position = box_end
    return None


def _creation_seconds(mvhd: bytes) -> int | None:
    """Read ``creation_time`` from the start of an ``mvhd`` payload.

    Args:
        mvhd: The payload's first 12 bytes (fewer if the file is cut).

    Returns:
        Seconds since 1904-01-01 UTC, or ``None`` for an unknown version or cut data.
    """
    if len(mvhd) >= 8 and mvhd[0] == 0:
        return int(struct.unpack_from(">I", mvhd, 4)[0])
    if len(mvhd) >= 12 and mvhd[0] == 1:
        return int(struct.unpack_from(">Q", mvhd, 4)[0])
    return None


def read_creation_time(reader: RangeReadable) -> str | None:
    """Read the ``moov/mvhd`` creation time as local time.

    Args:
        reader: The open file.

    Returns:
        ``YYYY-MM-DD HH:MM:SS`` in the process timezone (Kodi's, research R8), or ``None`` if the
        file has no readable ``mvhd`` or its time is 0.
    """
    moov = _find_box(reader, 0, reader.size, b"moov")
    mvhd = None if moov is None else _find_box(reader, moov[0], moov[1], b"mvhd")
    if mvhd is None:
        return None
    seconds = _creation_seconds(reader.read_range(mvhd[0], 12))
    return None if seconds is None else mp4_epoch_to_local(seconds)
