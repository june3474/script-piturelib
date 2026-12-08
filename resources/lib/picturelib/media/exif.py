"""Image metadata from the head of an image file (tasks T052, research R9, PRD §7.2).

JPEG: the APP1 ``Exif`` segment (a TIFF block) gives ``DateTimeOriginal`` (0x9003), ``Orientation``
(0x0112), ``PixelXDimension``/``PixelYDimension`` (0xA002/0xA003), and the GPS IFD position; the
size falls back to the SOF frame header. PNG, GIF, and BMP give only their header size. Only the
first :data:`HEAD_SIZE` bytes are parsed. Damaged data leaves the affected field ``None`` and never
raises: every read is bounds-checked against the bytes at hand.
"""

from __future__ import annotations

import struct
from typing import Callable, NamedTuple, Tuple

from ..domain.times import parse_exif_datetime

HEAD_SIZE = 128 * 1024

_ASCII, _SHORT, _LONG, _RATIONAL = 2, 3, 4, 5
_TYPE_SIZES = {_ASCII: 1, _SHORT: 2, _LONG: 4, _RATIONAL: 8}
_TAG_ORIENTATION, _TAG_EXIF_IFD, _TAG_GPS_IFD = 0x0112, 0x8769, 0x8825
_TAG_DATE_TIME_ORIGINAL, _TAG_PIXEL_X, _TAG_PIXEL_Y = 0x9003, 0xA002, 0xA003
_TAG_LAT_REF, _TAG_LAT, _TAG_LON_REF, _TAG_LON = 1, 2, 3, 4
# Start-of-frame markers: 0xC0-0xCF except DHT (C4), JPG (C8), and DAC (CC).
_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# An IFD entry: (field type, value count, position of its value or offset field).
_Entry = Tuple[int, int, int]
_Size = Tuple[int, int]


class ImageInfo(NamedTuple):
    """Metadata of one image; every field is ``None`` when the file does not give it.

    Attributes:
        taken_at: ``DateTimeOriginal`` as ``YYYY-MM-DD HH:MM:SS`` (local time, no timezone).
        orientation: EXIF orientation, 1-8.
        width: Width in pixels, above 0.
        height: Height in pixels, above 0.
        latitude: Signed decimal degrees, -90 to 90.
        longitude: Signed decimal degrees, -180 to 180.
    """

    taken_at: str | None
    orientation: int | None
    width: int | None
    height: int | None
    latitude: float | None
    longitude: float | None


_NOTHING = ImageInfo(None, None, None, None, None, None)


class _Ifd:
    """One image file directory of a TIFF block, read without trusting any count or offset."""

    def __init__(self, tiff: bytes, order: str, offset: int) -> None:
        """Index the entries of the IFD at ``offset``; entries cut off by the block end are lost.

        Args:
            tiff: The whole TIFF block.
            order: ``"<"`` (``II``) or ``">"`` (``MM``).
            offset: The IFD's offset from the start of the block.
        """
        self._tiff = tiff
        self._order = order
        self._entries: dict[int, _Entry] = {}
        if offset + 2 > len(tiff):
            return
        (count,) = struct.unpack_from(order + "H", tiff, offset)
        for index in range(count):
            position = offset + 2 + 12 * index
            if position + 12 > len(tiff):
                break
            tag, kind, number = struct.unpack_from(order + "HHI", tiff, position)
            self._entries[tag] = (kind, number, position + 8)

    def _data(self, tag: int, kinds: tuple[int, ...]) -> bytes | None:
        """Get the raw value bytes of an entry.

        Args:
            tag: The entry's tag.
            kinds: The field types accepted for it.

        Returns:
            The value bytes (inline, or at the entry's offset), or ``None`` if the entry is missing,
            of another type, or reaches past the block.
        """
        entry = self._entries.get(tag)
        if entry is None or entry[0] not in kinds:
            return None
        kind, count, field = entry
        length = count * _TYPE_SIZES[kind]
        start = field
        if length > 4:
            (start,) = struct.unpack_from(self._order + "I", self._tiff, field)
        if start + length > len(self._tiff):
            return None
        return self._tiff[start : start + length]

    def integer(self, tag: int) -> int | None:
        """Read the first value of a SHORT or LONG entry.

        Args:
            tag: The entry's tag.

        Returns:
            The value, or ``None``.
        """
        entry = self._entries.get(tag)
        data = self._data(tag, (_SHORT, _LONG))
        if entry is None or not data:
            return None
        code = "H" if entry[0] == _SHORT else "I"
        return int(struct.unpack_from(self._order + code, data)[0])

    def text(self, tag: int) -> str | None:
        """Read an ASCII entry up to its first NUL.

        Args:
            tag: The entry's tag.

        Returns:
            The text, or ``None`` if missing or not ASCII.
        """
        data = self._data(tag, (_ASCII,))
        if data is None:
            return None
        try:
            return data.split(b"\x00", 1)[0].decode("ascii")
        except UnicodeDecodeError:
            return None

    def degrees(self, tag: int) -> float | None:
        """Read a GPS degrees/minutes/seconds entry (three RATIONALs) as decimal degrees.

        Args:
            tag: The entry's tag.

        Returns:
            Unsigned decimal degrees, or ``None`` if missing, short, or with a zero denominator.
        """
        data = self._data(tag, (_RATIONAL,))
        if data is None or len(data) < 24:
            return None
        values: tuple[int, ...] = struct.unpack_from(self._order + "6I", data)
        if 0 in values[1::2]:
            return None
        degrees, minutes, seconds = (values[i] / values[i + 1] for i in (0, 2, 4))
        return degrees + minutes / 60 + seconds / 3600

    def sub_ifd(self, tag: int) -> _Ifd:
        """Follow a pointer entry to another IFD.

        Args:
            tag: The pointer's tag (Exif or GPS IFD).

        Returns:
            The IFD; empty if the pointer is missing or points past the block.
        """
        offset = self.integer(tag)
        return _Ifd(self._tiff, self._order, len(self._tiff) if offset is None else offset)


def _coordinate(gps: _Ifd, ref_tag: int, tag: int, hemispheres: str, limit: float) -> float | None:
    """Read one signed GPS coordinate.

    Args:
        gps: The GPS IFD.
        ref_tag: The reference tag (``N``/``S`` or ``E``/``W``).
        tag: The degrees tag.
        hemispheres: The positive and the negative reference letter, such as ``"NS"``.
        limit: The largest valid magnitude.

    Returns:
        Signed decimal degrees, or ``None`` if unreadable or out of range.
    """
    reference = gps.text(ref_tag)
    value = gps.degrees(tag)
    if value is None or value > limit or reference not in (hemispheres[0], hemispheres[1]):
        return None
    return -value if reference == hemispheres[1] else value


def _position(gps: _Ifd) -> tuple[float | None, float | None]:
    """Read the GPS position; a position needs both coordinates and is not (0, 0).

    Args:
        gps: The GPS IFD.

    Returns:
        Latitude and longitude, or ``(None, None)``.
    """
    latitude = _coordinate(gps, _TAG_LAT_REF, _TAG_LAT, "NS", 90.0)
    longitude = _coordinate(gps, _TAG_LON_REF, _TAG_LON, "EW", 180.0)
    if latitude is None or longitude is None or (latitude == 0 and longitude == 0):
        return None, None
    return latitude, longitude


def _valid_size(width: int | None, height: int | None) -> _Size | None:
    """Keep a size only if both sides are known and above 0.

    Args:
        width: The width.
        height: The height.

    Returns:
        ``(width, height)``, or ``None``.
    """
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return width, height


def _read_tiff(tiff: bytes) -> ImageInfo:
    """Read the EXIF fields of a TIFF block; the size is the EXIF pixel size.

    Args:
        tiff: The TIFF block from the APP1 segment.

    Returns:
        The fields found.
    """
    order = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if order is None or len(tiff) < 8:
        return _NOTHING
    magic, ifd0_offset = struct.unpack_from(order + "HI", tiff, 2)
    if magic != 42:
        return _NOTHING
    ifd0 = _Ifd(tiff, order, ifd0_offset)
    exif = ifd0.sub_ifd(_TAG_EXIF_IFD)
    taken = exif.text(_TAG_DATE_TIME_ORIGINAL)
    orientation = ifd0.integer(_TAG_ORIENTATION)
    size = _valid_size(exif.integer(_TAG_PIXEL_X), exif.integer(_TAG_PIXEL_Y)) or (None, None)
    return ImageInfo(
        None if taken is None else parse_exif_datetime(taken),
        orientation if orientation is not None and 1 <= orientation <= 8 else None,
        size[0],
        size[1],
        *_position(ifd0.sub_ifd(_TAG_GPS_IFD)),
    )


def _jpeg_segments(data: bytes) -> list[tuple[int, bytes]]:
    """Split a JPEG into its marker segments up to the start of scan.

    Args:
        data: The file head.

    Returns:
        ``(marker, payload)`` per segment; the last payload may be cut short by the end of
        ``data``. Empty if ``data`` is not a JPEG.
    """
    segments: list[tuple[int, bytes]] = []
    position = 2 if data[:2] == b"\xff\xd8" else len(data)
    while position + 4 <= len(data) and data[position] == 0xFF:
        marker = data[position + 1]
        if marker == 0xFF:  # fill byte before a marker
            position += 1
            continue
        (length,) = struct.unpack_from(">H", data, position + 2)
        if marker in (0xD9, 0xDA) or length < 2:  # EOI, SOS, or a broken length
            break
        segments.append((marker, data[position + 4 : position + 2 + length]))
        position += 2 + length
    return segments


def _read_jpeg(data: bytes) -> ImageInfo:
    """Read a JPEG: EXIF from the first Exif APP1 segment; the size, unless EXIF has it, from SOF.

    Args:
        data: The file head.

    Returns:
        The metadata.
    """
    info: ImageInfo | None = None
    frame: _Size | None = None
    for marker, payload in _jpeg_segments(data):
        if marker == 0xE1 and info is None and payload.startswith(b"Exif\x00\x00"):
            info = _read_tiff(payload[6:])
        elif marker in _SOF_MARKERS and frame is None and len(payload) >= 5:
            height, width = struct.unpack_from(">HH", payload, 1)
            frame = _valid_size(width, height)
    info = info or _NOTHING
    if info.width is None and frame is not None:
        info = info._replace(width=frame[0], height=frame[1])
    return info


def _png_size(data: bytes) -> _Size | None:
    """Read the size from a PNG's IHDR chunk, which must come first.

    Args:
        data: The file head.

    Returns:
        ``(width, height)``, or ``None``.
    """
    if len(data) < 24 or data[:8] != _PNG_SIGNATURE or data[12:16] != b"IHDR":
        return None
    return _valid_size(*struct.unpack_from(">II", data, 16))


def _gif_size(data: bytes) -> _Size | None:
    """Read the logical screen size of a GIF.

    Args:
        data: The file head.

    Returns:
        ``(width, height)``, or ``None``.
    """
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    return _valid_size(*struct.unpack_from("<HH", data, 6))


def _bmp_size(data: bytes) -> _Size | None:
    """Read the size from a BMP's DIB header (OS/2 core header or Windows info header).

    Args:
        data: The file head.

    Returns:
        ``(width, height)``, or ``None``. A negative height (top-down rows) counts by magnitude.
    """
    if len(data) < 18 or data[:2] != b"BM":
        return None
    (header_size,) = struct.unpack_from("<I", data, 14)
    if header_size == 12 and len(data) >= 22:
        return _valid_size(*struct.unpack_from("<HH", data, 18))
    if header_size >= 40 and len(data) >= 26:
        width, height = struct.unpack_from("<ii", data, 18)
        return _valid_size(width, abs(height))
    return None


def _size_reader(read_size: Callable[[bytes], _Size | None]) -> Callable[[bytes], ImageInfo]:
    """Turn a header size reader into an image reader that gives only the size.

    Args:
        read_size: Reads ``(width, height)`` or ``None`` from the file head.

    Returns:
        The image reader.
    """

    def read(data: bytes) -> ImageInfo:
        """Read the size of one image.

        Args:
            data: The file head.

        Returns:
            The metadata with only the size.
        """
        size = read_size(data)
        return _NOTHING if size is None else _NOTHING._replace(width=size[0], height=size[1])

    return read


_READERS = {
    ".jpg": _read_jpeg,
    ".jpeg": _read_jpeg,
    ".png": _size_reader(_png_size),
    ".gif": _size_reader(_gif_size),
    ".bmp": _size_reader(_bmp_size),
}


def read_image_info(head_bytes: bytes, extension: str) -> ImageInfo:
    """Read an image's metadata from the start of its file.

    Args:
        head_bytes: The start of the file; only the first :data:`HEAD_SIZE` bytes are parsed.
        extension: The file extension with its dot, such as ``".jpg"`` (case is ignored). The file
            is parsed as that type; content of another type gives no fields.

    Returns:
        The metadata; all ``None`` for an unsupported extension or an unreadable header.
    """
    reader = _READERS.get(extension.lower())
    if reader is None:
        return _NOTHING
    return reader(head_bytes[:HEAD_SIZE])
