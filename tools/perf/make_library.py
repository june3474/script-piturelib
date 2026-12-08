r"""Write a synthetic photo tree for the stage-1 performance PoC (tasks T081, research R19).

The defaults are the R19 photo set (addendum 2026-11-10): 10,000 files three folder levels below
the output directory, five subfolders per level, so 125 leaf folders of 80 files. 85% JPEG
(60% of them with a taken time and GPS, 10% without EXIF, the rest with a time only), 10% PNG,
5% MP4 with an ``mvhd`` creation time. Every 10th folder and file, in creation order, has a Hangul
name. Run it with any Python 3.8 or later::

    python3 -I tools/perf/make_library.py /media/usb/perf-photos

and then copy the tree to the SMB share as well (R19: the same tree on both Sources).

- Counts are floored: ``int(share * count)``. PNG and MP4 shares are of all files; the GPS and
  no-EXIF shares are of the JPEGs. The rest of the files are spread one per leaf folder, first
  leaf folders first.
- Files are tiny (a few hundred bytes): an 8 x 8 grey baseline JPEG, a 1 x 1 PNG, an MP4 with
  only ``ftyp``, ``moov/mvhd`` and an empty ``mdat``. Taken times are spread over 2015-2024 (UTC);
  positions are within 0.04 degrees of six cities.
- The same distribution and seed always write the same paths and bytes.
- The output directory must be missing (its parent must exist) or empty. ``--force`` replaces an
  earlier output of this tool, recognised by its marker file :data:`MARKER` (which records the
  distribution); any other non-empty directory is refused and left alone. Nothing is written
  outside the output directory.

This tool is not packaged and the addon does not import it.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import struct
import sys
import time
import zlib
from pathlib import Path
from typing import NamedTuple, Sequence, Tuple

MARKER = ".picturelib-perf.json"

_Position = Tuple[float, float]
# An IFD entry before layout: (tag, type, count, value bytes, little-endian).
_Entry = Tuple[int, int, int, bytes]

_ASCII, _LONG, _RATIONAL = 2, 4, 5
_TAG_EXIF_IFD, _TAG_GPS_IFD, _TAG_DATE_TIME_ORIGINAL = 0x8769, 0x8825, 0x9003
_FIRST_TAKEN = 1_420_070_400  # 2015-01-01 00:00:00 UTC
_LAST_TAKEN = 1_735_689_599  # 2024-12-31 23:59:59 UTC
_MP4_TO_UNIX_SECONDS = 2_082_844_800  # 1904-01-01 to 1970-01-01
_JITTER = 0.04
_TOLERANCE = 1e-9  # so that a share such as 0.6 * 8500 floors to 5100, not 5099
CITIES: tuple[_Position, ...] = (
    (37.5665, 126.978),  # Seoul
    (35.1796, 129.0756),  # Busan
    (35.6762, 139.6503),  # Tokyo
    (48.8566, 2.3522),  # Paris
    (40.7128, -74.006),  # New York
    (-33.8688, 151.2093),  # Sydney
)


class Distribution(NamedTuple):
    """What tree to write.

    Attributes:
        total: How many picture files, at least 1.
        depth: Folder levels below the output directory, at least 0; files are on the last one.
        fanout: Subfolders per folder above the last level, at least 1.
        png_share: Share of all files that are PNG, 0-1.
        video_share: Share of all files that are MP4, 0-1.
        gps_share: Share of the JPEGs with a taken time and GPS, 0-1.
        no_exif_share: Share of the JPEGs without EXIF, 0-1.
        hangul_every: Every n-th folder and file, in creation order, gets a Hangul name.
        seed: The random seed.
    """

    total: int
    depth: int
    fanout: int
    png_share: float
    video_share: float
    gps_share: float
    no_exif_share: float
    hangul_every: int
    seed: int


DEFAULT = Distribution(
    total=10_000,
    depth=3,
    fanout=5,
    png_share=0.10,
    video_share=0.05,
    gps_share=0.60,
    no_exif_share=0.10,
    hangul_every=10,
    seed=20261110,
)
"""The R19 photo set."""

_MINIMUMS = (("total", 1), ("depth", 0), ("fanout", 1), ("hangul_every", 1))
_SHARES = ("png_share", "video_share", "gps_share", "no_exif_share")


class PlannedFile(NamedTuple):
    """One file to write.

    Attributes:
        rel_path: Its path below the output directory, ``/``-separated.
        kind: ``jpeg``, ``png`` or ``mp4``.
        taken: The taken (or creation) time as Unix seconds; ``None`` for none.
        gps: Latitude and longitude; ``None`` for none.
    """

    rel_path: str
    kind: str
    taken: int | None
    gps: _Position | None


class Plan(NamedTuple):
    """The tree to write.

    Attributes:
        folders: Every folder below the output directory, parents first.
        files: Every file, in creation order.
    """

    folders: list[str]
    files: list[PlannedFile]


class OutputNotEmpty(Exception):
    """The output directory holds files that this run must not replace."""


# --- file content -----------------------------------------------------------------------------


def _ifd(entries: Sequence[_Entry], start: int) -> bytes:
    """Lay out one little-endian IFD followed by the values that do not fit in its entries.

    Args:
        entries: The entries, sorted by tag.
        start: The IFD's offset from the start of the TIFF header.

    Returns:
        The IFD bytes.
    """
    data_offset = start + 2 + 12 * len(entries) + 4
    table, data = struct.pack("<H", len(entries)), b""
    for tag, kind, count, value in entries:
        if len(value) <= 4:
            field = value.ljust(4, b"\x00")
        else:
            field = struct.pack("<I", data_offset + len(data))
            data += value
        table += struct.pack("<HHI", tag, kind, count) + field
    return table + struct.pack("<I", 0) + data


def _gps_entries(gps: _Position) -> list[_Entry]:
    """Encode a position as the GPS IFD entries 1-4 (reference letters, degrees/minutes/seconds).

    Args:
        gps: Latitude and longitude in signed decimal degrees.

    Returns:
        The entries.
    """
    entries: list[_Entry] = []
    for tag, value, letters in ((1, gps[0], "NS"), (3, gps[1], "EW")):
        degrees = int(abs(value))
        minutes = int((abs(value) - degrees) * 60)
        seconds = round(((abs(value) - degrees) * 60 - minutes) * 60 * 10_000)
        rationals = struct.pack("<6I", degrees, 1, minutes, 1, seconds, 10_000)
        letter = letters[0] if value >= 0 else letters[1]
        entries.append((tag, _ASCII, 2, letter.encode() + b"\x00"))
        entries.append((tag + 1, _RATIONAL, 3, rationals))
    return entries


def _tiff(taken: str | None, gps: _Position | None) -> bytes:
    """Build the TIFF block of an Exif segment: IFD0, the Exif IFD, the GPS IFD.

    Args:
        taken: ``DateTimeOriginal`` text, or ``None``.
        gps: The position, or ``None``.

    Returns:
        The TIFF bytes.
    """
    pointers = (taken is not None) + (gps is not None)
    exif_start = 8 + 2 + 12 * pointers + 4
    exif_ifd = b""
    if taken is not None:
        value = taken.encode() + b"\x00"
        exif_ifd = _ifd([(_TAG_DATE_TIME_ORIGINAL, _ASCII, len(value), value)], exif_start)
    gps_start = exif_start + len(exif_ifd)
    gps_ifd = b"" if gps is None else _ifd(_gps_entries(gps), gps_start)
    ifd0: list[_Entry] = []
    if taken is not None:
        ifd0.append((_TAG_EXIF_IFD, _LONG, 1, struct.pack("<I", exif_start)))
    if gps is not None:
        ifd0.append((_TAG_GPS_IFD, _LONG, 1, struct.pack("<I", gps_start)))
    return b"II*\x00" + struct.pack("<I", 8) + _ifd(ifd0, 8) + exif_ifd + gps_ifd


def _segment(marker: int, payload: bytes) -> bytes:
    """Build a JPEG marker segment.

    Args:
        marker: The marker's second byte, such as ``0xDB``.
        payload: The segment content after the length.

    Returns:
        The segment.
    """
    return bytes((0xFF, marker)) + struct.pack(">H", 2 + len(payload)) + payload


def jpeg_bytes(taken: str | None, gps: _Position | None) -> bytes:
    """Build an 8 x 8 grey baseline JPEG, with an Exif segment if there is a time or a position.

    The image is one block whose DC difference and AC coefficients are all zero; both Huffman
    tables have a single one-bit code, so the scan data is the two bits ``00`` padded with ones.

    Args:
        taken: ``DateTimeOriginal`` as EXIF text, such as ``"2024:05:03 11:58:21"``.
        gps: Latitude and longitude in signed decimal degrees.

    Returns:
        The file bytes.
    """
    app1 = b""
    if taken is not None or gps is not None:
        app1 = _segment(0xE1, b"Exif\x00\x00" + _tiff(taken, gps))
    quantisation = _segment(0xDB, b"\x00" + bytes([1] * 64))
    frame = _segment(0xC0, struct.pack(">BHHB", 8, 8, 8, 1) + b"\x01\x11\x00")
    one_code = b"\x01" + bytes(15) + b"\x00"
    huffman = _segment(0xC4, b"\x00" + one_code) + _segment(0xC4, b"\x10" + one_code)
    scan = _segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x3f"
    return b"\xff\xd8" + app1 + quantisation + frame + huffman + scan + b"\xff\xd9"


def _chunk(kind: bytes, data: bytes) -> bytes:
    """Build a PNG chunk.

    Args:
        kind: The chunk type.
        data: The chunk data.

    Returns:
        Length, type, data and CRC.
    """
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png_bytes() -> bytes:
    """Build a 1 x 1 grey PNG.

    Returns:
        The file bytes.
    """
    header = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
    pixels = _chunk(b"IDAT", zlib.compress(b"\x00\x80", 9))
    return b"\x89PNG\r\n\x1a\n" + header + pixels + _chunk(b"IEND", b"")


def _box(kind: bytes, payload: bytes) -> bytes:
    """Build an ISO BMFF box with a 32-bit size.

    Args:
        kind: The box type.
        payload: The box content.

    Returns:
        The box.
    """
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def mp4_bytes(creation_time: int) -> bytes:
    """Build an MP4: ``ftyp``, ``moov`` with a version 0 ``mvhd``, and an empty ``mdat``.

    Args:
        creation_time: Seconds since 1904-01-01 UTC; must fit 32 bits (until 2040).

    Returns:
        The file bytes.
    """
    times = struct.pack(">BxxxIIII", 0, creation_time, creation_time, 1000, 0)
    matrix = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    rest = struct.pack(">IH10x", 0x10000, 0x100) + matrix + bytes(24) + struct.pack(">I", 1)
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomiso2mp41")
    return ftyp + _box(b"moov", _box(b"mvhd", times + rest)) + _box(b"mdat", b"")


def _content(file: PlannedFile) -> bytes:
    """Build the bytes of a planned file.

    Args:
        file: The file.

    Returns:
        Its content.
    """
    if file.kind == "png":
        return png_bytes()
    if file.kind == "mp4":
        return mp4_bytes(int(file.taken or 0) + _MP4_TO_UNIX_SECONDS)
    taken = (
        None if file.taken is None else time.strftime("%Y:%m:%d %H:%M:%S", time.gmtime(file.taken))
    )
    return jpeg_bytes(taken, file.gps)


# --- the plan ---------------------------------------------------------------------------------


def _validate(distribution: Distribution) -> None:
    """Check the distribution's values.

    Args:
        distribution: The distribution.

    Raises:
        ValueError: Naming the first invalid field.
    """
    for field, minimum in _MINIMUMS:
        if getattr(distribution, field) < minimum:
            raise ValueError(f"{field} must be at least {minimum}")
    for field in _SHARES:
        if not 0 <= getattr(distribution, field) <= 1:
            raise ValueError(f"{field} must be from 0 to 1")
    if distribution.png_share + distribution.video_share > 1:
        raise ValueError("png_share + video_share must be at most 1")
    if distribution.gps_share + distribution.no_exif_share > 1:
        raise ValueError("gps_share + no_exif_share must be at most 1")


def _share(share: float, count: int) -> int:
    """Count a share of a number of items, floored.

    Args:
        share: The share, 0-1.
        count: The number of items.

    Returns:
        ``int(share * count)``, tolerant of binary rounding just below a whole number.
    """
    return int(share * count + _TOLERANCE)


def _name(index: int, every: int, latin: str, hangul: str) -> str:
    """Name the n-th folder or file: in Hangul for every ``every``-th one.

    Args:
        index: Its 1-based creation number.
        every: The Hangul interval.
        latin: The Latin name pattern with one ``{}`` for the number.
        hangul: The Hangul name pattern.

    Returns:
        The name.
    """
    return (hangul if index % every == 0 else latin).format(index)


def _folders(distribution: Distribution) -> tuple[list[str], list[str]]:
    """Name the folders level by level.

    Args:
        distribution: The distribution.

    Returns:
        Every folder (parents first) and the leaf folders that hold the files (``""`` for the
        output directory itself when the depth is 0).
    """
    folders: list[str] = []
    level = [""]
    for _ in range(distribution.depth):
        below = []
        for parent in level:
            for _ in range(distribution.fanout):
                name = _name(
                    len(folders) + 1, distribution.hangul_every, "set-{:03d}", "모음-{:03d}"
                )
                below.append(f"{parent}/{name}" if parent else name)
                folders.append(below[-1])
        level = below
    return folders, level


def _kinds(distribution: Distribution, rng: random.Random) -> list[tuple[str, bool, bool]]:
    """Decide each file's kind and, for JPEGs, whether it has GPS or no EXIF.

    Args:
        distribution: The distribution.
        rng: The random source.

    Returns:
        ``(kind, has GPS, has no EXIF)`` per file, in creation order.
    """
    order = list(range(distribution.total))
    rng.shuffle(order)
    videos = _share(distribution.video_share, distribution.total)
    pngs = _share(distribution.png_share, distribution.total)
    jpegs = order[videos + pngs :]
    with_gps = _share(distribution.gps_share, len(jpegs))
    without_exif = _share(distribution.no_exif_share, len(jpegs))
    kinds = [("jpeg", False, False)] * distribution.total
    for index in order[:videos]:
        kinds[index] = ("mp4", False, False)
    for index in order[videos : videos + pngs]:
        kinds[index] = ("png", False, False)
    for index in jpegs[:with_gps]:
        kinds[index] = ("jpeg", True, False)
    for index in jpegs[with_gps : with_gps + without_exif]:
        kinds[index] = ("jpeg", False, True)
    return kinds


def _file(
    index: int, folder: str, kind: tuple[str, bool, bool], rng: random.Random, every: int
) -> PlannedFile:
    """Plan one file.

    Args:
        index: Its 1-based creation number.
        folder: Its folder below the output directory.
        kind: ``(kind, has GPS, has no EXIF)``.
        rng: The random source.
        every: The Hangul interval.

    Returns:
        The file.
    """
    name, with_gps, without_exif = kind
    extension = {"jpeg": "jpg", "png": "png", "mp4": "mp4"}[name]
    file_name = _name(index, every, "IMG_{:05d}." + extension, "사진_{:05d}." + extension)
    taken = rng.randint(_FIRST_TAKEN, _LAST_TAKEN)
    gps = None
    if with_gps:
        latitude, longitude = rng.choice(CITIES)
        gps = (
            latitude + rng.uniform(-_JITTER, _JITTER),
            longitude + rng.uniform(-_JITTER, _JITTER),
        )
    has_time = name == "mp4" or (name == "jpeg" and not without_exif)
    rel_path = f"{folder}/{file_name}" if folder else file_name
    return PlannedFile(rel_path, name, taken if has_time else None, gps)


def plan(distribution: Distribution) -> Plan:
    """Plan the tree of a distribution without writing anything.

    Args:
        distribution: The distribution.

    Returns:
        The folders and files.

    Raises:
        ValueError: If the distribution is invalid.
    """
    _validate(distribution)
    rng = random.Random(distribution.seed)
    folders, leaves = _folders(distribution)
    kinds = _kinds(distribution, rng)
    per_leaf, rest = divmod(distribution.total, len(leaves))
    files: list[PlannedFile] = []
    for position, leaf in enumerate(leaves):
        for _ in range(per_leaf + (position < rest)):
            index = len(files) + 1
            files.append(_file(index, leaf, kinds[index - 1], rng, distribution.hangul_every))
    return Plan(folders, files)


# --- writing ----------------------------------------------------------------------------------


def _prepare(output: Path, force: bool) -> None:
    """Make the output directory ready: create it, or clear an earlier output of this tool.

    Args:
        output: The output directory.
        force: Whether an earlier output of this tool may be replaced.

    Raises:
        OutputNotEmpty: If the directory holds files this run must not replace.
        FileNotFoundError: If the directory's parent does not exist.
    """
    if output.is_dir() and any(output.iterdir()):
        if not (force and (output / MARKER).is_file()):
            hint = " (--force replaces only an earlier output of this tool)" if force else ""
            raise OutputNotEmpty(f"{output} is not empty{hint}")
        shutil.rmtree(output)
    output.mkdir(exist_ok=True)


def generate(output: Path, distribution: Distribution, force: bool = False) -> Plan:
    """Write the tree of a distribution into a missing or empty directory.

    Args:
        output: The output directory; its parent must exist.
        distribution: The distribution.
        force: Replace an earlier output of this tool in ``output``.

    Returns:
        What was written.

    Raises:
        OutputNotEmpty: If ``output`` holds files this run must not replace.
        FileNotFoundError: If the parent of ``output`` does not exist.
    """
    planned = plan(distribution)
    _prepare(output, force)
    for folder in planned.folders:
        (output / folder).mkdir()
    for file in planned.files:
        (output / file.rel_path).write_bytes(_content(file))
    marker = {"tool": "tools/perf/make_library.py", "distribution": distribution._asdict()}
    (output / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    return planned


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser, the R19 values as defaults.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(description="Write the PictureLib performance photo tree.")
    parser.add_argument("output", type=Path, help="a missing or empty directory to write into")
    options: tuple[tuple[str, type], ...] = (
        ("total", int),
        ("depth", int),
        ("fanout", int),
        ("png_share", float),
        ("video_share", float),
        ("gps_share", float),
        ("no_exif_share", float),
        ("hangul_every", int),
        ("seed", int),
    )
    for name, kind in options:
        default = getattr(DEFAULT, name)
        option = "--" + name.replace("_", "-")
        parser.add_argument(option, type=kind, default=default, help=f"default {default}")
    parser.add_argument(
        "--force", action="store_true", help="replace an earlier output of this tool"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Write the tree the arguments ask for and report it.

    Args:
        argv: The arguments; ``None`` reads ``sys.argv``.

    Returns:
        0 when written, 1 when the output directory cannot be used. An invalid distribution is
        a usage error (``SystemExit`` with status 2).
    """
    parser = _parser()
    arguments = parser.parse_args(argv)
    distribution = Distribution(*(getattr(arguments, field) for field in Distribution._fields))
    try:
        plan(distribution)
    except ValueError as error:
        parser.error(str(error))
    try:
        planned = generate(arguments.output, distribution, arguments.force)
    except (OutputNotEmpty, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(
        f"{arguments.output}: {len(planned.files)} files in {len(planned.folders)} folders "
        f"(seed {distribution.seed})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
