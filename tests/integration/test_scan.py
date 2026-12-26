"""Tests for the library scan (tasks T049, T060), against the Kodi fakes and a real library file.

Rules come from PRD §4.1-§4.3, §7.2, §7.3, spec FR-012, FR-013, FR-017, FR-055 and research R5,
R6, R8-R10, R15:

- A scan walks each target folder once (one ``Files.GetDirectory`` per folder, phase 1 "Checking
  folders") and then processes the found pictures (phase 2 "Processing") in batches.
- New files are added; a registered file is read again only when its listed ``lastmodified`` text
  changed or its ``location_state`` differs from the location settings. A record whose disk path
  changed to another normal form gets the new path without a reread.
- Nested Sources: a found file gets a record under every Source containing it (its owning
  Sources), with folder levels from that root, and read through that Source's access root.
  Records never move to another Source when the Sources change; a new Source gets its records.
- Exclusions (glob patterns, exclusion paths, "exclude video clips") are counted, not registered.
  Glob patterns are decided below each owning Source's root; the others for the file as a whole.
- Cancel keeps the committed batches; ``PictureLib.LibraryVersion`` changes whenever the library
  changed. Credentials never reach the database, the log or a dialog.

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Callable, Iterator

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import ProgressUpdate, Source
from picturelib.kodi import session, ui, vfs
from picturelib.library import scan as scan_module
from picturelib.library.scan import ScanResult, scan
from picturelib.storage import db, pictures
from picturelib.storage import exclusions as exclusion_repo

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
MTIME = 1_714_737_501  # 2024-05-03 11:58:21 UTC
LATER_MTIME = MTIME + 3600
MP4_2024_05_03 = 3_797_582_301  # 2024-05-03 11:58:21 UTC in seconds since 1904-01-01
SEOUL = (37.5665, 126.978)
SEOUL_NFC = "서울"  # "서울" as two precomposed Hangul syllables
SEOUL_NFD = unicodedata.normalize("NFD", SEOUL_NFC)
SAJIN_NFC = "사진"  # "사진" (photo)
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN_NFC)
LIBRARY_VERSION = "PictureLib.LibraryVersion"
NO_CHANGE = ScanResult(0, 0, 0, 0, [], [], False)

JpegBuilder = Callable[..., bytes]
Mp4Builder = Callable[..., bytes]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every scan test in UTC at a fixed moment, so ``added_at`` is a known literal.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


def _rows(conn: sqlite3.Connection, sql: str = "SELECT * FROM picture") -> list[dict[str, object]]:
    """Read query rows as dicts, ordered by ``identity_key`` unless the query orders itself.

    Args:
        conn: A library connection.
        sql: The query.

    Returns:
        One dict per row, by column name.
    """
    if "ORDER BY" not in sql:
        sql += " ORDER BY identity_key"
    cursor = conn.execute(sql)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _column(conn: sqlite3.Connection, column: str) -> dict[str, object]:
    """Read one ``picture`` column for every record.

    Args:
        conn: A library connection.
        column: The column name (a literal of the test).

    Returns:
        The value by ``identity_key``.
    """
    rows = conn.execute(f"SELECT identity_key, {column} FROM picture ORDER BY identity_key")
    return {str(key): value for key, value in rows}


def _set_mtime(path: Path, epoch: int) -> None:
    """Set a file's modification time.

    Args:
        path: The file.
        epoch: Seconds since the Unix epoch.
    """
    os.utime(path, (epoch, epoch))


def _rewrite_keeping_mtime(path: Path, content: bytes) -> None:
    """Change a file's content but keep its modification time, so a listing does not see it.

    Args:
        path: The file.
        content: The new content.
    """
    mtime = path.stat().st_mtime
    path.write_bytes(content)
    os.utime(path, (mtime, mtime))


def _write_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with one picture Source per path.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths, as Kodi writes them.
    """
    sources = "".join(
        f'<source><name>s{index}</name><path pathversion="1">{path}</path></source>'
        for index, path in enumerate(paths)
    )
    text = f"<sources><pictures>{sources}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [
        str(call.args["message"]) for call in kodi.dialog_calls if call.method == "notification"
    ]


def _tree_state(root: Path) -> list[tuple[str, int, int]]:
    """Snapshot every file and folder below a directory: path, size, and modification time.

    Args:
        root: The directory.

    Returns:
        ``(relative path, size, mtime in ns)`` for every entry, sorted.
    """
    return sorted(
        (str(entry.relative_to(root)), entry.stat().st_size, entry.stat().st_mtime_ns)
        for entry in root.rglob("*")
    )


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the folder of every ``Files.GetDirectory`` request; the fake still answers them.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The requested ``directory`` values, in call order.
    """
    directories: list[str] = []
    answer = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Note the requested folder, then let the fake answer.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        directories.append(json.loads(jsonrpccommand)["params"]["directory"])
        return answer(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return directories


@pytest.fixture
def ticking_clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make every ``time.time()`` call one second later, so no progress update is throttled.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
        Nothing; the clock ticks for the rest of the test.
    """
    now = [float(EPOCH)]

    def tick() -> float:
        """Advance the clock by one second.

        Returns:
            The new time.
        """
        now[0] += 1
        return now[0]

    monkeypatch.setattr(time, "time", tick)
    yield


# --- registration and counts (AC 1) -------------------------------------------------------------


def test_scan_registers_only_supported_extensions_in_any_case(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """The eight PRD §4.2 extensions are registered whatever their case; other files are ignored.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    jpeg = jpeg_bytes()
    source = make_source(
        {
            "a.jpg": jpeg,
            "b.JPEG": jpeg,
            "c.Png": b"\x89PNG\r\n\x1a\n",
            "d.gif": b"GIF89a",
            "e.BMP": b"BM",
            "f.mov": mp4_bytes(MP4_2024_05_03),
            "g.MP4": mp4_bytes(MP4_2024_05_03),
            "h.mkv": b"\x1a\x45\xdf\xa3",
            "notes.txt": b"text",
            "i.heic": b"heic",
            "j.webm": b"webm",
        }
    )

    result = scan([source.path])

    assert result == ScanResult(8, 0, 0, 0, [], [], False)
    root = str(source.local_dir)
    rows = library_db.execute(
        "SELECT identity_key, file_name, extension, media_type FROM picture ORDER BY identity_key"
    ).fetchall()
    assert rows == [
        (f"{root}/a.jpg", "a.jpg", ".jpg", "image"),
        (f"{root}/b.JPEG", "b.JPEG", ".jpeg", "image"),
        (f"{root}/c.Png", "c.Png", ".png", "image"),
        (f"{root}/d.gif", "d.gif", ".gif", "image"),
        (f"{root}/e.BMP", "e.BMP", ".bmp", "image"),
        (f"{root}/f.mov", "f.mov", ".mov", "video"),
        (f"{root}/g.MP4", "g.MP4", ".mp4", "video"),
        (f"{root}/h.mkv", "h.mkv", ".mkv", "video"),
    ]


def test_scan_walks_subfolders_recursively(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Pictures in nested folders are found, and only below the scanned subfolder when given one.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"top.jpg": jpeg, "2024/05/a.jpg": jpeg, "2023/b.jpg": jpeg})
    root = str(source.local_dir)

    result = scan([f"{root}/2024"])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["2024/05/a.jpg"]


def test_scan_records_image_metadata_and_listing_values(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A JPEG's EXIF time, orientation and size are stored with its listing time and the add time.

    The capture time is before the add time (the fixed clock), so it is the representative date: a
    later one would not be valid (PRD §7.2, T269).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source(
        {"a.jpg": jpeg_bytes(taken="2023:05:03 11:58:21", orientation=6, exif_size=(4000, 3000))}
    )
    _set_mtime(source.local_dir / "a.jpg", MTIME)

    scan([source.path])

    columns = "taken_at, rep_date, orientation, width, height, file_mtime, added_at, location_state"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {
            "taken_at": "2023-05-03 11:58:21",
            "rep_date": "2023-05-03 11:58:21",
            "orientation": 6,
            "width": 4000,
            "height": 3000,
            "file_mtime": "2024-05-03T11:58:21Z",
            "added_at": "2023-11-14 22:13:20",
            "location_state": 2,
        }
    ]


def test_scan_counts_added_excluded_and_failed_files(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """``folder.jpg`` (default pattern) is excluded and an unreadable file failed, not registered.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "b.jpg": jpeg, "folder.jpg": jpeg, "locked.jpg": jpeg})
    locked = source.local_dir / "locked.jpg"
    locked.chmod(0)
    try:
        result = scan([source.path])
    finally:
        locked.chmod(0o644)

    assert result == ScanResult(2, 0, 1, 1, [], [], False)
    assert list(_column(library_db, "file_name").values()) == ["a.jpg", "b.jpg"]


def test_unreadable_file_is_registered_by_a_later_scan(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A failed file is not recorded, so the next scan tries it again as a new file.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"locked.jpg": jpeg_bytes(taken="2024:05:03 11:58:21")})
    locked = source.local_dir / "locked.jpg"
    locked.chmod(0)
    try:
        scan([source.path])
    finally:
        locked.chmod(0o644)

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert list(_column(library_db, "taken_at").values()) == ["2024-05-03 11:58:21"]


def test_unreadable_video_fails_and_is_not_registered(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], mp4_bytes: Mp4Builder
) -> None:
    """An MP4 that cannot be opened is a failure, not a video without a capture time.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        mp4_bytes: The MP4 builder.
    """
    source = make_source({"locked.mp4": mp4_bytes(MP4_2024_05_03), "empty.mp4": b""})
    locked = source.local_dir / "locked.mp4"
    locked.chmod(0)
    try:
        result = scan([source.path])
    finally:
        locked.chmod(0o644)

    assert result == ScanResult(1, 0, 0, 1, [], [], False)
    assert list(_column(library_db, "file_name").values()) == ["empty.mp4"]


def test_damaged_exif_is_registered_without_metadata_and_not_failed(
    library_db: sqlite3.Connection, make_source: Callable[..., Source]
) -> None:
    """A JPEG whose APP1 Exif block is garbage is a picture without EXIF fields, not a failure.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    garbage_app1 = b"\xff\xe1\x00\x10Exif\x00\x00II\x2a\x00\xff\xff\xff\x7f"
    source = make_source({"broken.jpg": b"\xff\xd8" + garbage_app1 + b"\xff\xd9"})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _rows(library_db, "SELECT taken_at, orientation, width, height FROM picture") == [
        {"taken_at": None, "orientation": None, "width": None, "height": None}
    ]


def test_result_notification_shows_the_four_counts(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """After the scan one notification reports added, updated, excluded and failed, with units.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "folder.jpg": jpeg_bytes()})

    scan([source.path])

    assert _notifications(kodi) == ["Added 1 files, excluded 1 files"]


def test_result_notification_lists_added_excluded_and_failed_in_this_order(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Three non-zero counts keep the fixed order (PRD §7.3.1); the 0 updated is left out.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "b.jpg": jpeg, "folder.jpg": jpeg, "locked.jpg": jpeg})
    locked = source.local_dir / "locked.jpg"
    locked.chmod(0)
    try:
        scan([source.path])
    finally:
        locked.chmod(0o644)

    assert _notifications(kodi) == ["Added 2 files, excluded 1 files, failed 1 items"]


def test_scan_without_notify_shows_no_result_notification(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``notify=False`` (the automatic update) scans as usual but leaves the result to its caller.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "folder.jpg": jpeg_bytes()})

    result = scan([source.path], notify=False)

    assert result == ScanResult(1, 0, 1, 0, [], [], False)
    assert _column(library_db, "rel_path") == {f"{source.local_dir}/a.jpg": "a.jpg"}
    assert _notifications(kodi) == []


# --- no duplicates (AC 2) -------------------------------------------------------------------------


def test_rescan_adds_nothing_and_keeps_records(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Scanning the same Source again finds nothing to add or update and changes no record.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "sub/b.jpg": jpeg_bytes()})
    scan([source.path])
    before = _rows(library_db)

    result = scan([source.path])

    assert result == NO_CHANGE
    assert _rows(library_db) == before


def test_nfd_names_trailing_slash_and_upper_case_scheme_give_one_record(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """NFD names, a trailing ``/`` and ``SMB://NAS`` reach the same identity key: one record.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({f"{SAJIN_NFD}/{SEOUL_NFD}.jpg": jpeg_bytes()}, kind="smb", name="pics")

    first = scan(["smb://user:pw@nas/pics"])
    second = scan([f"SMB://user:pw@NAS/pics/{SAJIN_NFD}/"])
    third = scan([source.path])

    assert (first, second, third) == (ScanResult(1, 0, 0, 0, [], [], False), NO_CHANGE, NO_CHANGE)
    assert _rows(library_db, "SELECT identity_key, rel_path, file_name FROM picture") == [
        {
            "identity_key": f"smb://nas/pics/{SAJIN_NFC}/{SEOUL_NFC}.jpg",
            "rel_path": f"{SAJIN_NFD}/{SEOUL_NFD}.jpg",
            "file_name": f"{SEOUL_NFD}.jpg",
        }
    ]


# A target naming a folder through doubled separators (T226). ``{path}`` is the Source path as
# Kodi writes it, ending with ``/``; ``{local}`` is the local folder behind it.
DOUBLED_TARGETS = [
    pytest.param("local", "{path}/서울", id="doubled-after-the-root"),
    pytest.param("local", "{path}서울//", id="trailing-doubled"),
    pytest.param("local", "{path}서울//여름", id="doubled-inside"),
    pytest.param("local", "{path}//서울///여름//", id="tripled-and-doubled"),
    pytest.param("smb", "{path}/서울", id="smb-doubled-after-the-share"),
    pytest.param("smb", "{path}서울//여름/", id="smb-doubled-inside"),
    pytest.param("smb", "smb://user:pw@nas//pics1/서울", id="smb-doubled-after-the-host"),
]


def _seoul_source(make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, kind: str) -> Source:
    """Create the Source ``pics1``: ``서울/a.jpg``, ``서울/여름/b.jpg`` and ``c.jpg``.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        kind: ``local`` or ``smb``.

    Returns:
        The Source.
    """
    tree = {"서울/a.jpg": jpeg_bytes(), "서울/여름/b.jpg": jpeg_bytes(), "c.jpg": jpeg_bytes()}
    return make_source(tree, kind=kind)


@pytest.mark.parametrize(("kind", "target"), DOUBLED_TARGETS)
def test_target_with_doubled_separators_adds_no_second_record(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    kind: str,
    target: str,
) -> None:
    """Rescanning a folder through ``//`` finds the registered records: nothing added (AC 2).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        kind: The Source kind.
        target: The target, ``{path}`` standing for the Source path.
    """
    source = _seoul_source(make_source, jpeg_bytes, kind)
    scan([source.path])
    before = _rows(library_db)

    result = scan([target.format(path=source.path)])

    assert result == NO_CHANGE
    assert _rows(library_db) == before


@pytest.mark.parametrize(
    ("kind", "target", "key_root"),
    [
        pytest.param("local", "{path}/서울", None, id="doubled-after-the-root"),
        pytest.param("local", "{path}서울//", None, id="trailing-doubled"),
        pytest.param("smb", "{path}//서울", "smb://nas/pics1", id="smb-doubled-after-the-share"),
        pytest.param(
            "smb", "smb://user:pw@nas//pics1/서울", "smb://nas/pics1", id="smb-after-the-host"
        ),
    ],
)
def test_first_scan_through_doubled_separators_stores_the_clean_keys_and_paths(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    kind: str,
    target: str,
    key_root: str | None,
) -> None:
    """A first scan through ``//`` counts and stores what the clean target ``서울`` would.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        kind: The Source kind.
        target: The target, ``{path}`` standing for the Source path.
        key_root: The Source's identity key; its local folder if ``None``.
    """
    source = _seoul_source(make_source, jpeg_bytes, kind)
    root = key_root or str(source.local_dir)

    result = scan([target.format(path=source.path)])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    assert _rows(library_db, "SELECT identity_key, source_root, rel_path FROM picture") == [
        {"identity_key": f"{root}/서울/a.jpg", "source_root": root, "rel_path": "서울/a.jpg"},
        {"identity_key": f"{root}/서울/여름/b.jpg", "source_root": root,
         "rel_path": "서울/여름/b.jpg"},
    ]  # fmt: skip


def test_overlapping_targets_are_scanned_once(
    make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, listed: list[str]
) -> None:
    """A target inside another target adds nothing twice and lists no folder twice.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"sub/a.jpg": jpeg_bytes()})
    root = str(source.local_dir)

    result = scan([f"{root}/sub", source.path, f"{root}/sub/"])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert listed == [f"{root}/", f"{root}/sub/"]


def test_photos_does_not_contain_photos2(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """``/Photos`` and ``/Photos2`` are two roots: each picture keeps its own Source and folders.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    photos = make_source({"a.jpg": jpeg_bytes()}, name="Photos")
    photos2 = make_source({"b.jpg": jpeg_bytes()}, name="Photos2")

    scan([photos.path, photos2.path])

    assert _rows(library_db, "SELECT source_root, rel_path, folder1, last_folder FROM picture") == [
        {"source_root": str(photos.local_dir), "rel_path": "a.jpg", "folder1": "Photos",
         "last_folder": "Photos"},
        {"source_root": str(photos2.local_dir), "rel_path": "b.jpg", "folder1": "Photos2",
         "last_folder": "Photos2"},
    ]  # fmt: skip


# --- folder levels (AC 4) -------------------------------------------------------------------------


def test_folder_levels_and_last_folder_are_stored(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """1st-5th start at the root folder; deeper folders only show in ``last_folder``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"top.jpg": jpeg, "2024/Seoul/Gangnam/x/y/deep.jpg": jpeg}, name="Photos")
    root = str(source.local_dir)

    scan([source.path])

    columns = "folder1, folder2, folder3, folder4, folder5, last_folder, parent_key"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {"folder1": "Photos", "folder2": "2024", "folder3": "Seoul", "folder4": "Gangnam",
         "folder5": "x", "last_folder": "y", "parent_key": f"{root}/2024/Seoul/Gangnam/x/y"},
        {"folder1": "Photos", "folder2": None, "folder3": None, "folder4": None, "folder5": None,
         "last_folder": "Photos", "parent_key": root},
    ]  # fmt: skip


def test_korean_folder_names_compare_in_nfc_case_folded(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Folder names keep the disk notation; their ``*_cmp`` keys are NFC and case-folded.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({f"{SEOUL_NFD}/Trip/a.jpg": jpeg_bytes()}, name="Photos")

    scan([source.path])

    columns = "folder2, folder2_cmp, folder3_cmp, last_folder, last_folder_cmp, folder1_cmp"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {"folder2": SEOUL_NFD, "folder2_cmp": SEOUL_NFC, "folder3_cmp": "trip",
         "last_folder": "Trip", "last_folder_cmp": "trip", "folder1_cmp": "photos"},
    ]  # fmt: skip


# --- reprocessing (FR-012) ------------------------------------------------------------------------


def test_only_files_with_a_changed_lastmodified_are_read_again(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A changed listing time rereads the file; a changed file with the same time is skipped.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    old = jpeg_bytes(taken="2020:01:01 00:00:00")
    source = make_source({"changed.jpg": old, "same.jpg": old})
    root = str(source.local_dir)
    for name in ("changed.jpg", "same.jpg"):
        _set_mtime(source.local_dir / name, MTIME)
    scan([source.path])
    new = jpeg_bytes(taken="2024:05:03 11:58:21")
    (source.local_dir / "changed.jpg").write_bytes(new)
    _set_mtime(source.local_dir / "changed.jpg", LATER_MTIME)
    _rewrite_keeping_mtime(source.local_dir / "same.jpg", new)

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert _column(library_db, "taken_at") == {
        f"{root}/changed.jpg": "2024-05-03 11:58:21",
        f"{root}/same.jpg": "2020-01-01 00:00:00",
    }
    assert _column(library_db, "file_mtime") == {
        f"{root}/changed.jpg": "2024-05-03T12:58:21Z",
        f"{root}/same.jpg": "2024-05-03T11:58:21Z",
    }


def test_reprocessing_keeps_the_record_id_and_added_time(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A reread file is the same record: its ID and its first ``added_at`` stay.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    _set_mtime(source.local_dir / "a.jpg", MTIME)
    scan([source.path])
    (picture_id,) = library_db.execute("SELECT id FROM picture").fetchone()
    _set_mtime(source.local_dir / "a.jpg", LATER_MTIME)
    kodi.set_time(EPOCH + 86_400)

    scan([source.path])

    assert _rows(library_db, "SELECT id, added_at, file_mtime FROM picture") == [
        {"id": picture_id, "added_at": "2023-11-14 22:13:20", "file_mtime": "2024-05-03T12:58:21Z"}
    ]


# --- Kodi time zone changes (FR-055, T194) --------------------------------------------------------


def _photo_and_video_scanned_in_seoul(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> Source:
    """Scan a Source with ``a.jpg`` and ``clip.mp4`` (both modified at ``MTIME``) in Asia/Seoul.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.

    Returns:
        The scanned Source.
    """
    kodi.set_timezone("Asia/Seoul")
    source = make_source({"a.jpg": jpeg_bytes(), "clip.mp4": mp4_bytes(MP4_2024_05_03)})
    for name in ("a.jpg", "clip.mp4"):
        _set_mtime(source.local_dir / name, MTIME)
    assert scan([source.path]) == ScanResult(2, 0, 0, 0, [], [], False)
    return source


def test_changing_the_kodi_timezone_rereads_no_unchanged_file(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """After Seoul -> New York no file is read again and the video keeps its capture time.

    Kodi lists ``lastmodified`` in local time of its zone, so the listed text changes with the
    zone although the files did not (Tier 2 R8). FR-055: the video's ``taken_at`` (local time of
    the zone it was first processed in) is not recomputed.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = _photo_and_video_scanned_in_seoul(kodi, make_source, jpeg_bytes, mp4_bytes)
    kodi.set_timezone("America/New_York")

    result = scan([source.path])

    assert result == NO_CHANGE
    root = str(source.local_dir)
    assert _column(library_db, "taken_at")[f"{root}/clip.mp4"] == "2024-05-03 20:58:21"


def test_after_a_timezone_change_only_the_file_with_a_new_mtime_is_read_again(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """In New York a file modified later is read again; the unchanged one is not.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = _photo_and_video_scanned_in_seoul(kodi, make_source, jpeg_bytes, mp4_bytes)
    kodi.set_timezone("America/New_York")
    _set_mtime(source.local_dir / "a.jpg", LATER_MTIME)

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    root = str(source.local_dir)
    assert _column(library_db, "file_mtime") == {
        f"{root}/a.jpg": "2024-05-03T12:58:21Z",
        f"{root}/clip.mp4": "2024-05-03T11:58:21Z",
    }


def test_switching_the_timezone_away_and_back_rereads_nothing(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """Seoul -> New York -> Seoul: neither later scan reads an unchanged file again.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = _photo_and_video_scanned_in_seoul(kodi, make_source, jpeg_bytes, mp4_bytes)
    kodi.set_timezone("America/New_York")
    in_new_york = scan([source.path])
    kodi.set_timezone("Asia/Seoul")

    back_in_seoul = scan([source.path])

    assert (in_new_york, back_in_seoul) == (NO_CHANGE, NO_CHANGE)


def test_scan_stores_the_modification_time_as_utc_text(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """``file_mtime`` is the file's mtime in UTC with ``T`` and ``Z``, whatever Kodi's zone.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = _photo_and_video_scanned_in_seoul(kodi, make_source, jpeg_bytes, mp4_bytes)

    root = str(source.local_dir)
    assert _column(library_db, "file_mtime") == {
        f"{root}/a.jpg": "2024-05-03T11:58:21Z",
        f"{root}/clip.mp4": "2024-05-03T11:58:21Z",
    }


def test_record_with_a_legacy_local_file_mtime_is_read_once_and_stored_as_utc(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """A record from before T194 (Kodi's local text) is read again once, then stays current.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = _photo_and_video_scanned_in_seoul(kodi, make_source, jpeg_bytes, mp4_bytes)
    root = str(source.local_dir)
    with library_db:
        library_db.execute(
            "UPDATE picture SET file_mtime = '2024-05-03 20:58:21' WHERE identity_key = ?",
            (f"{root}/a.jpg",),
        )

    first = scan([source.path])
    second = scan([source.path])

    assert (first, second) == (ScanResult(0, 1, 0, 0, [], [], False), NO_CHANGE)
    assert _column(library_db, "file_mtime")[f"{root}/a.jpg"] == "2024-05-03T11:58:21Z"


def test_location_on_with_geocoding_fills_korean_city(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A JPEG taken in Seoul gets its coordinates, country and city (state 2, the defaults).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({f"{SEOUL_NFC}/a.jpg": jpeg_bytes(gps=SEOUL)})

    scan([source.path])

    columns = "latitude, longitude, country, city, country_cmp, city_cmp, location_state"
    rows = _rows(library_db, f"SELECT {columns} FROM picture")
    assert rows[0]["latitude"] == pytest.approx(37.5665, abs=1e-6)
    assert rows[0]["longitude"] == pytest.approx(126.978, abs=1e-6)
    assert {k: v for k, v in rows[0].items() if k not in ("latitude", "longitude")} == {
        "country": "South Korea",
        "city": "Seoul",
        "country_cmp": "south korea",
        "city_cmp": "seoul",
        "location_state": 2,
    }


def test_turning_geocoding_off_clears_country_and_city_but_keeps_coordinates(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """State 2 records become state 1 on the next scan: no country or city, same coordinates.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(gps=SEOUL)})
    scan([source.path])
    kodi.settings["location_geocode"] = False

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    columns = (
        "country, city, country_cmp, city_cmp, location_state, latitude IS NOT NULL AS has_lat"
    )
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {"country": None, "city": None, "country_cmp": None, "city_cmp": None,
         "location_state": 1, "has_lat": 1},
    ]  # fmt: skip


def test_turning_location_off_clears_every_location_column(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """With "Use Exif location" off, the next scan clears coordinates, country and city (state 0).

    The child setting "convert to country/city" stays on: the parent decides.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(gps=SEOUL)})
    scan([source.path])
    kodi.settings["location_enabled"] = False

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    columns = "latitude, longitude, country, city, country_cmp, city_cmp, location_state"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {"latitude": None, "longitude": None, "country": None, "city": None,
         "country_cmp": None, "city_cmp": None, "location_state": 0},
    ]  # fmt: skip


def test_only_records_whose_location_state_differs_are_read_again(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A record already at the current location state is not reread, even if its file changed.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    old = jpeg_bytes(taken="2020:01:01 00:00:00", gps=SEOUL)
    source = make_source({"done/a.jpg": old, "todo/b.jpg": old})
    root = str(source.local_dir)
    scan([source.path])
    kodi.settings["location_geocode"] = False
    scan([f"{root}/done"])
    new = jpeg_bytes(taken="2024:05:03 11:58:21", gps=SEOUL)
    for name in ("done/a.jpg", "todo/b.jpg"):
        _rewrite_keeping_mtime(source.local_dir / name, new)

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert _column(library_db, "taken_at") == {
        f"{root}/done/a.jpg": "2020-01-01 00:00:00",
        f"{root}/todo/b.jpg": "2024-05-03 11:58:21",
    }
    assert set(_column(library_db, "location_state").values()) == {1}


def test_turning_location_back_on_fills_country_and_city_again(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A state 0 record gets its coordinates, country and city back once location is on again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["location_enabled"] = False
    source = make_source({"a.jpg": jpeg_bytes(gps=SEOUL)})
    scan([source.path])
    kodi.settings["location_enabled"] = True

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    columns = "country, city, location_state, latitude IS NOT NULL AS has_lat"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {"country": "South Korea", "city": "Seoul", "location_state": 2, "has_lat": 1}
    ]


def test_position_far_from_any_city_has_coordinates_without_country(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Over the open Pacific the geocoder finds no city within 50 km: country and city stay empty.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"sea.jpg": jpeg_bytes(gps=(-30.0, -140.0))})

    scan([source.path])

    columns = "country, city, location_state, latitude"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {"country": None, "city": None, "location_state": 2, "latitude": -30.0}
    ]


# --- nested Sources: a record per owning Source (PRD §4.1, §7.3, research R6) -------------------


def test_scanning_the_outer_source_registers_a_nested_file_under_both_sources(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A file below ``pics`` and ``pics/trip`` gets a record per root, folders from that root.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/2024/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([source.path])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    columns = "identity_key, source_root, rel_path, folder1, folder2, folder3, last_folder"
    query = f"SELECT {columns} FROM picture ORDER BY source_root, identity_key"
    assert _rows(library_db, query) == [
        {"identity_key": f"{root}/b.jpg", "source_root": root, "rel_path": "b.jpg",
         "folder1": "pics", "folder2": None, "folder3": None, "last_folder": "pics"},
        {"identity_key": f"{root}/trip/2024/a.jpg", "source_root": root,
         "rel_path": "trip/2024/a.jpg", "folder1": "pics", "folder2": "trip", "folder3": "2024",
         "last_folder": "2024"},
        {"identity_key": f"{root}/trip/2024/a.jpg", "source_root": f"{root}/trip",
         "rel_path": "2024/a.jpg", "folder1": "trip", "folder2": "2024", "folder3": None,
         "last_folder": "2024"},
    ]  # fmt: skip


def test_scanning_the_inner_source_registers_its_files_under_the_outer_source_too(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Whichever folder is scanned, a found file gets a record under every Source containing it.

    Only the scanned folder is walked: ``b.jpg`` beside it stays unregistered.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/2024/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([f"{root}/trip/"])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    columns = "source_root, rel_path, folder1, last_folder"
    assert _rows(library_db, f"SELECT {columns} FROM picture ORDER BY source_root") == [
        {"source_root": root, "rel_path": "trip/2024/a.jpg", "folder1": "pics",
         "last_folder": "2024"},
        {"source_root": f"{root}/trip", "rel_path": "2024/a.jpg", "folder1": "trip",
         "last_folder": "2024"},
    ]  # fmt: skip


@pytest.mark.parametrize("below", ["", "trip/"], ids=["outer", "inner"])
def test_rescanning_nested_sources_adds_nothing_and_keeps_every_record(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    below: str,
) -> None:
    """Each record is matched by its own Source and file, so neither Source's scan redoes one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        below: The scanned folder below the outer root: the outer or the inner Source.
    """
    source = make_source({"trip/2024/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")
    scan([source.path])
    before = _rows(library_db)

    result = scan([f"{source.path}{below}"])

    assert result == NO_CHANGE
    assert _rows(library_db) == before


def test_nested_sources_share_one_listing_of_each_folder(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """Both Sources' records of a folder's files come from one ``Files.GetDirectory`` of it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"trip/2024/a.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([source.path, f"{root}/trip/"])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert listed == [f"{root}/", f"{root}/trip/", f"{root}/trip/2024/"]


def test_adding_a_nested_source_later_adds_its_records_and_keeps_the_old_ones(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The new Source's record is read and added; the outer record keeps its ID, root and data.

    The file changed without a new listing time, so only the new record shows the new content.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/2024/a.jpg": jpeg_bytes(taken="2020:01:01 00:00:00")}, name="pics")
    root = str(source.local_dir)
    scan([source.path])
    _rewrite_keeping_mtime(
        source.local_dir / "trip/2024/a.jpg", jpeg_bytes(taken="2024:05:03 11:58:21")
    )
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    columns = "id, source_root, rel_path, folder1, folder2, last_folder, taken_at"
    assert _rows(library_db, f"SELECT {columns} FROM picture ORDER BY id") == [
        {"id": 1, "source_root": root, "rel_path": "trip/2024/a.jpg", "folder1": "pics",
         "folder2": "trip", "last_folder": "2024", "taken_at": "2020-01-01 00:00:00"},
        {"id": 2, "source_root": f"{root}/trip", "rel_path": "2024/a.jpg", "folder1": "trip",
         "folder2": "2024", "last_folder": "2024", "taken_at": "2024-05-03 11:58:21"},
    ]  # fmt: skip


def test_removing_the_nested_source_leaves_every_record_with_its_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """No record changes its owning Source: the gone Source's record waits for Clean, unchanged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/2024/a.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")
    scan([source.path])
    before = _rows(library_db)
    _write_sources(kodi, source.path)

    result = scan([source.path])

    assert result == NO_CHANGE
    assert _rows(library_db) == before
    assert _rows(library_db, "SELECT source_root, rel_path FROM picture ORDER BY source_root") == [
        {"source_root": root, "rel_path": "trip/2024/a.jpg"},
        {"source_root": f"{root}/trip", "rel_path": "2024/a.jpg"},
    ]


def test_folder_renamed_to_another_normal_form_gets_the_new_disk_path_without_a_reread(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Same identity key, new disk notation (NFC folder now NFD): the stored path follows the disk.

    Otherwise the stored path would no longer open the file. The file itself did not change, so
    it is not read again: content rewritten under the same listing time does not show.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source(
        {f"{SEOUL_NFC}/a.jpg": jpeg_bytes(taken="2020:01:01 00:00:00")}, name="pics"
    )
    scan([source.path])
    _rewrite_keeping_mtime(
        source.local_dir / SEOUL_NFC / "a.jpg", jpeg_bytes(taken="2024:05:03 11:58:21")
    )
    (source.local_dir / SEOUL_NFC).rename(source.local_dir / SEOUL_NFD)

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    columns = "id, identity_key, rel_path, folder2, folder2_cmp, taken_at"
    assert _rows(library_db, f"SELECT {columns} FROM picture") == [
        {
            "id": 1,
            "identity_key": f"{source.local_dir}/{SEOUL_NFC}/a.jpg",
            "rel_path": f"{SEOUL_NFD}/a.jpg",
            "folder2": SEOUL_NFD,
            "folder2_cmp": SEOUL_NFC,
            "taken_at": "2020-01-01 00:00:00",
        }
    ]


def test_each_record_is_read_through_its_own_source_access_root(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The outer record opens the file through ``nas``, the inner one through ``NAS`` as defined.

    Both roots have the same identity (the host is case-insensitive) but are written differently,
    which shows which Source definition each read used.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes(taken="2024:05:03 11:58:21")}, kind="smb",
                         name="pics")  # fmt: skip
    _write_sources(kodi, source.path, "smb://user:pw@NAS/pics/trip/")
    opened: list[str] = []
    real_read_head = vfs.read_head

    def recording(path: str, max_bytes: int) -> bytes:
        """Note the opened path, then read it for real.

        Args:
            path: The path to open.
            max_bytes: How many bytes to read at most.

        Returns:
            The bytes read.
        """
        opened.append(path)
        return real_read_head(path, max_bytes)

    monkeypatch.setattr(vfs, "read_head", recording)

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert opened == ["smb://user:pw@nas/pics/trip/a.jpg", "smb://user:pw@NAS/pics/trip/a.jpg"]
    columns = "source_root, rel_path, taken_at"
    assert _rows(library_db, f"SELECT {columns} FROM picture ORDER BY source_root") == [
        {"source_root": "smb://nas/pics", "rel_path": "trip/a.jpg",
         "taken_at": "2024-05-03 11:58:21"},
        {"source_root": "smb://nas/pics/trip", "rel_path": "a.jpg",
         "taken_at": "2024-05-03 11:58:21"},
    ]  # fmt: skip


# --- nested Sources: the summary counts files, one outcome each (research R6 addendum) ----------


def _nested_sources(
    kodi: fakekodi.State, make_source: Callable[..., Source], tree: dict[str, bytes]
) -> Source:
    """Create the Source ``pics`` with ``tree`` and define ``pics`` and ``pics/trip`` as Sources.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        tree: The files below ``pics``, by relative path.

    Returns:
        The outer Source.
    """
    source = make_source(tree, name="pics")
    _write_sources(kodi, source.path, f"{source.local_dir}/trip/")
    return source


def _record_count(conn: sqlite3.Connection) -> int:
    """Count the ``picture`` records.

    Args:
        conn: A library connection.

    Returns:
        The number of rows.
    """
    return int(conn.execute("SELECT count(*) FROM picture").fetchone()[0])


def test_scan_counts_a_file_below_two_sources_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Three files, one of them below both Sources: four records, but three files added.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    tree = {"trip/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes(), "c.jpg": jpeg_bytes()}
    source = _nested_sources(kodi, make_source, tree)

    result = scan([source.path])

    assert result == ScanResult(3, 0, 0, 0, [], [], False)
    assert _record_count(library_db) == 4


def test_file_added_under_one_source_and_excluded_under_the_other_counts_as_added(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``raw/*`` excludes ``trip/raw/a.jpg`` only below ``pics/trip``: added 1, excluded 0.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_file_globs"] = "raw/*"
    source = _nested_sources(kodi, make_source, {"trip/raw/a.jpg": jpeg_bytes()})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _record_count(library_db) == 1


def test_file_excluded_under_every_source_counts_as_one_exclusion(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """An exclusion path leaves the file out below both Sources: excluded 1, not 2.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested_sources(kodi, make_source, {"trip/a.jpg": jpeg_bytes()})
    with db.transaction(library_db):
        exclusion_repo.add(library_db, f"{source.local_dir}/trip/a.jpg", "file")

    result = scan([source.path])

    assert result == ScanResult(0, 0, 1, 0, [], [], False)


def test_file_unreadable_under_every_source_counts_as_one_failure(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Both records' reads fail on the same locked file: failed 1, not 2.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested_sources(kodi, make_source, {"trip/a.jpg": jpeg_bytes()})
    locked = source.local_dir / "trip/a.jpg"
    locked.chmod(0)
    try:
        result = scan([source.path])
    finally:
        locked.chmod(0o644)

    assert result == ScanResult(0, 0, 0, 1, [], [], False)
    assert _record_count(library_db) == 0


def test_file_unchanged_under_one_source_and_excluded_under_the_other_counts_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """After ``raw/*`` is set, the ``pics`` record is current and ``pics/trip`` excludes it.

    Unchanged comes before excluded, so the file is no exclusion.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested_sources(kodi, make_source, {"trip/raw/a.jpg": jpeg_bytes()})
    scan([source.path])
    kodi.settings["exclude_file_globs"] = "raw/*"

    result = scan([source.path])

    assert result == NO_CHANGE


def test_file_updated_under_one_source_and_excluded_under_the_other_counts_as_updated(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A changed file is reread below ``pics`` and excluded below ``pics/trip``: updated 1.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested_sources(kodi, make_source, {"trip/raw/a.jpg": jpeg_bytes()})
    _set_mtime(source.local_dir / "trip/raw/a.jpg", MTIME)
    scan([source.path])
    _set_mtime(source.local_dir / "trip/raw/a.jpg", LATER_MTIME)
    kodi.settings["exclude_file_globs"] = "raw/*"

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)


def test_file_new_under_one_source_and_changed_under_the_other_counts_as_added(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The file changed and ``pics/trip`` became a Source: one record updated, one added.

    Added comes before updated, so the file is added 1, updated 0.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, name="pics")
    _set_mtime(source.local_dir / "trip/a.jpg", MTIME)
    scan([source.path])
    _set_mtime(source.local_dir / "trip/a.jpg", LATER_MTIME)
    _write_sources(kodi, source.path, f"{source.local_dir}/trip/")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _record_count(library_db) == 2


def test_file_failing_for_its_new_record_and_unchanged_for_the_old_counts_as_failed(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The ``pics`` record is current; the new ``pics/trip`` record cannot read the file.

    Failed comes before unchanged, so the file is failed 1.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, name="pics")
    scan([source.path])
    _write_sources(kodi, source.path, f"{source.local_dir}/trip/")
    locked = source.local_dir / "trip/a.jpg"
    locked.chmod(0)
    try:
        result = scan([source.path])
    finally:
        locked.chmod(0o644)

    assert result == ScanResult(0, 0, 0, 1, [], [], False)
    assert _record_count(library_db) == 1


def test_file_whose_records_are_committed_in_two_batches_counts_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With batches of 1, the file's two records are two commits, still one added file.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 1)
    source = _nested_sources(kodi, make_source, {"trip/a.jpg": jpeg_bytes()})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _record_count(library_db) == 2


def test_cancel_between_a_files_two_batches_counts_its_committed_record(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batches of 1, cancel after the first: the ``pics`` record stays, so the file is added 1.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 1)
    source = _nested_sources(kodi, make_source, {"trip/a.jpg": jpeg_bytes()})
    kodi.cancel_progress_when = lambda updates: (updates[-1].percent or 0) >= 50

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], True)
    assert _rows(library_db, "SELECT source_root FROM picture") == [
        {"source_root": str(source.local_dir)}
    ]


# --- cancel (research R15) ----------------------------------------------------------------------


def test_cancel_while_processing_keeps_committed_batches_and_drops_the_current_one(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With batches of 2, cancel after the 3rd of 5 files: files 1-2 stay, file 3 is dropped.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    jpeg = jpeg_bytes()
    source = make_source({f"{name}.jpg": jpeg for name in "abcde"})
    kodi.cancel_progress_when = lambda updates: (updates[-1].percent or 0) >= 60

    result = scan([source.path])

    assert result == ScanResult(2, 0, 0, 0, [], [], True)
    assert list(_column(library_db, "file_name").values()) == ["a.jpg", "b.jpg"]


def _abort_on_opening(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, name: str) -> None:
    """Send Kodi's abort signal (``raise_abort``) as the scan opens a file of that name.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        name: The file name.
    """

    class Hooked(xbmcvfs.File):
        """The fake file, which raises the abort before the named file opens."""

        def __init__(self, filepath: str, mode: str | None = None) -> None:
            """Raise the abort if this is the file, then open it.

            Args:
                filepath: The file path.
                mode: The open mode.
            """
            if filepath.endswith("/" + name):
                kodi.raise_abort()
            super().__init__(filepath, mode)

    monkeypatch.setattr(xbmcvfs, "File", Hooked)


@pytest.mark.parametrize("dialog", ["modal", "background"])
def test_kodi_shutting_down_stops_the_scan_as_a_cancel_does(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    dialog: str,
) -> None:
    """Kodi's abort while ``c.jpg`` is read: files 1-2 stay, the batch of c and d is dropped.

    Both dialogs stop: the modal one of a manual scan and the background one of the update.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        dialog: ``"modal"`` (the scan opens it) or ``"background"`` (the caller's).
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    jpeg = jpeg_bytes()
    source = make_source({f"{name}.jpg": jpeg for name in "abcde"})
    _abort_on_opening(monkeypatch, kodi, "c.jpg")

    if dialog == "modal":
        result = scan([source.path])
    else:
        with ui.background_progress() as shown:
            result = scan([source.path], shown, notify=False)

    assert result == ScanResult(2, 0, 0, 0, [], [], True)
    assert list(_column(library_db, "file_name").values()) == ["a.jpg", "b.jpg"]


def test_cancel_notification_says_the_scan_was_cancelled(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The result notification of a cancelled scan says so, with what was kept.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    source = make_source({f"{name}.jpg": jpeg_bytes() for name in "abcde"})
    kodi.cancel_progress_when = lambda updates: (updates[-1].percent or 0) >= 60

    scan([source.path])

    assert _notifications(kodi) == [
        "Scan cancelled: added 2 files",
    ]


def test_cancel_notification_of_a_scan_that_kept_nothing_is_the_prefix_alone(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Cancelled at its first progress update: the notice says so and adds no "No changes".

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    kodi.cancel_progress_when = lambda updates: True

    result = scan([source.path])

    assert result == ScanResult(0, 0, 0, 0, [], [], True)
    assert _notifications(kodi) == ["Scan cancelled:"]


def test_result_notification_keeps_kodis_default_display_time(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A manual scan's result gets ``time=0`` (Kodi's 5 s); only the empty-source notice is longer.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})

    scan([source.path])

    assert [c.args["time"] for c in kodi.dialog_calls if c.method == "notification"] == [0]


def test_cancel_while_checking_folders_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """Cancel in the folder check stops listing, writes nothing and keeps the library version.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "sub/b.jpg": jpeg_bytes()})
    version = session.bump_library_version()
    kodi.cancel_progress_when = lambda updates: True

    result = scan([source.path])

    assert result == ScanResult(0, 0, 0, 0, [], [], True)
    assert listed == []
    assert [u.message for u in kodi.progress[0].updates] == ["Checking folders\n0 files"]
    assert _rows(library_db) == []
    assert session.get_home_property(LIBRARY_VERSION) == version


def test_cancel_before_the_first_batch_commits_keeps_the_library_version(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Cancel right at the start of processing commits nothing, so skins need not reload.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    version = session.bump_library_version()
    kodi.cancel_progress_when = lambda updates: updates[-1].percent == 0

    result = scan([source.path])

    assert result == ScanResult(0, 0, 0, 0, [], [], True)
    assert _rows(library_db) == []
    assert session.get_home_property(LIBRARY_VERSION) == version


def test_cancel_after_a_committed_batch_changes_the_library_version(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cancelled scan that committed a batch did change the library: widgets must reload.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    source = make_source({f"{name}.jpg": jpeg_bytes() for name in "abcde"})
    version = session.bump_library_version()
    kodi.cancel_progress_when = lambda updates: (updates[-1].percent or 0) >= 60

    scan([source.path])

    assert session.get_home_property(LIBRARY_VERSION) not in ("", version)


def test_scan_failing_after_a_committed_batch_keeps_it_and_changes_the_version(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database error in the 2nd batch fails the job; the 1st batch stays and widgets reload.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    source = make_source({f"{name}.jpg": jpeg_bytes() for name in "abcde"})
    upsert = pictures.upsert_picture
    calls: list[str] = []

    def failing_third(conn: sqlite3.Connection, record: pictures.PictureRecord) -> None:
        """Write like the repository, but fail the third write as a full disk would.

        Args:
            conn: The connection.
            record: The record.

        Raises:
            sqlite3.OperationalError: On the third write.
        """
        calls.append(record.identity_key)
        if len(calls) == 3:
            raise sqlite3.OperationalError("database or disk is full")
        upsert(conn, record)

    monkeypatch.setattr(pictures, "upsert_picture", failing_third)
    version = session.bump_library_version()

    result = scan([source.path])

    assert result is None
    assert list(_column(library_db, "file_name").values()) == ["a.jpg", "b.jpg"]
    assert _rows(library_db, "SELECT kind, status FROM write_job ORDER BY id") == [
        {"kind": "scan", "status": "failed"}
    ]
    assert session.get_home_property(LIBRARY_VERSION) not in ("", version)


# --- exclusions (AC 3, FR-016, FR-017) ------------------------------------------------------------


def test_exclude_videos_skips_new_videos_and_keeps_registered_ones(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """With "exclude video clips" on, a new video is excluded and a registered one stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = make_source({"old.mp4": mp4_bytes(MP4_2024_05_03), "a.jpg": jpeg_bytes()})
    scan([source.path])
    (source.local_dir / "new.mov").write_bytes(mp4_bytes(MP4_2024_05_03))
    (source.local_dir / "b.jpg").write_bytes(jpeg_bytes())
    kodi.settings["scan_exclude_videos"] = True

    result = scan([source.path])

    assert result == ScanResult(1, 0, 1, 0, [], [], False)
    assert list(_column(library_db, "file_name").values()) == ["a.jpg", "b.jpg", "old.mp4"]


def test_registered_video_is_still_updated_when_videos_are_excluded(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    mp4_bytes: Mp4Builder,
) -> None:
    """The video setting only stops new registrations: a changed registered video is reread.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        mp4_bytes: The MP4 builder.
    """
    source = make_source({"old.mp4": mp4_bytes(0)})
    _set_mtime(source.local_dir / "old.mp4", MTIME)
    scan([source.path])
    (source.local_dir / "old.mp4").write_bytes(mp4_bytes(MP4_2024_05_03))
    _set_mtime(source.local_dir / "old.mp4", LATER_MTIME)
    kodi.settings["scan_exclude_videos"] = True

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert list(_column(library_db, "taken_at").values()) == ["2024-05-03 11:58:21"]


def test_glob_patterns_exclude_by_name_and_by_relative_path(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A pattern without ``/`` matches file names, one with ``/`` the path below the owning root.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    kodi.settings["exclude_file_globs"] = "*.gif|private/**"
    source = make_source(
        {"a.jpg": jpeg, "b.gif": b"GIF89a", "private/c.jpg": jpeg, "x/private/d.jpg": jpeg}
    )

    result = scan([source.path])

    assert result == ScanResult(2, 0, 2, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["a.jpg", "x/private/d.jpg"]


def test_glob_pattern_with_a_leading_slash_is_anchored_at_the_source_root(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``/2024/*.jpg`` excludes ``2024/a.jpg`` only, not the same folder deeper down.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    kodi.settings["exclude_file_globs"] = "/2024/*.jpg"
    source = make_source({"2024/a.jpg": jpeg, "other/2024/a.jpg": jpeg})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 1, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["other/2024/a.jpg"]


def test_glob_patterns_are_decided_per_source_below_each_root(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``raw/*`` excludes ``trip/raw/a.jpg`` in ``pics/trip`` (``raw/a.jpg``), not in ``pics``.

    Below ``pics`` the file is ``trip/raw/a.jpg``, which the pattern does not match as a whole,
    so it is registered there; ``raw/b.jpg`` is only below ``pics`` and excluded there.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_file_globs"] = "raw/*"
    source = make_source({"trip/raw/a.jpg": jpeg_bytes(), "raw/b.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 1, 0, [], [], False)
    assert _rows(library_db, "SELECT source_root, rel_path FROM picture") == [
        {"source_root": root, "rel_path": "trip/raw/a.jpg"}
    ]


def test_exclusion_paths_and_the_video_setting_exclude_a_file_under_every_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """They do not depend on the root: each excluded file is left out of both Sources' records.

    The summary counts files: two files below two Sources are two exclusions.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    kodi.settings["scan_exclude_videos"] = True
    tree = {"trip/a.jpg": jpeg_bytes(), "trip/v.mp4": mp4_bytes(MP4_2024_05_03),
            "trip/c.jpg": jpeg_bytes()}  # fmt: skip
    source = make_source(tree, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")
    with db.transaction(library_db):
        exclusion_repo.add(library_db, f"{root}/trip/a.jpg", "file")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 2, 0, [], [], False)
    assert _rows(library_db, "SELECT source_root, rel_path FROM picture ORDER BY source_root") == [
        {"source_root": root, "rel_path": "trip/c.jpg"},
        {"source_root": f"{root}/trip", "rel_path": "c.jpg"},
    ]


def test_registered_video_gets_the_record_of_a_nested_source_added_while_videos_are_excluded(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    mp4_bytes: Mp4Builder,
) -> None:
    """The video setting only keeps out files not yet registered, whatever their Source.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        mp4_bytes: The MP4 builder.
    """
    source = make_source({"trip/v.mp4": mp4_bytes(MP4_2024_05_03)}, name="pics")
    root = str(source.local_dir)
    scan([source.path])
    kodi.settings["scan_exclude_videos"] = True
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _rows(library_db, "SELECT source_root, rel_path FROM picture ORDER BY source_root") == [
        {"source_root": root, "rel_path": "trip/v.mp4"},
        {"source_root": f"{root}/trip", "rel_path": "v.mp4"},
    ]


def test_invalid_glob_pattern_is_reported_once_and_the_others_apply(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``[abc`` is reported in one notification and in the result; ``*.gif`` still excludes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_file_globs"] = "[abc|*.gif"
    source = make_source({"a.jpg": jpeg_bytes(), "b.gif": b"GIF89a", "sub/c.jpg": jpeg_bytes()})

    result = scan([source.path])

    assert result == ScanResult(2, 0, 1, 0, ["[abc"], [], False)
    assert _notifications(kodi) == [
        "Invalid exclusion patterns ignored: [abc",
        "Added 2 files, excluded 1 files",
    ]


def test_exclusion_paths_exclude_a_file_and_everything_below_a_folder(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A file exclusion path excludes that file; a folder one excludes its whole subtree.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "b.jpg": jpeg, "skip/c.jpg": jpeg, "skip/d/e.jpg": jpeg})
    root = str(source.local_dir)
    with db.transaction(library_db):
        exclusion_repo.add(library_db, f"{root}/b.jpg", "file")
        exclusion_repo.add(library_db, f"{root}/skip", "folder")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 3, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["a.jpg"]


def test_excluded_registered_file_is_counted_and_kept_unchanged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A registered file a new pattern excludes is not reread, not deleted: excluded only.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    _set_mtime(source.local_dir / "a.jpg", MTIME)
    scan([source.path])
    before = _rows(library_db)
    _set_mtime(source.local_dir / "a.jpg", LATER_MTIME)
    kodi.settings["exclude_file_globs"] = "a.*"

    result = scan([source.path])

    assert result == ScanResult(0, 0, 1, 0, [], [], False)
    assert _rows(library_db) == before


def test_path_glob_excludes_every_picture_below_a_matching_folder(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``raw`` excludes the subtree of every folder named ``raw``, not ``rawx`` or ``raw.jpg``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    kodi.settings["exclude_path_globs"] = "raw"
    source = make_source(
        {"a.jpg": jpeg, "raw.jpg": jpeg, "rawx/e.jpg": jpeg, "raw/b.jpg": jpeg,
         "x/raw/c.jpg": jpeg, "x/raw/deep/d.jpg": jpeg}
    )  # fmt: skip

    result = scan([source.path])

    assert result == ScanResult(3, 0, 3, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["a.jpg", "raw.jpg", "rawx/e.jpg"]


def test_path_glob_in_nfc_excludes_a_folder_named_in_nfd_on_disk(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``/사진`` typed in NFC excludes the ``사진`` folder a disk lists in NFD.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_path_globs"] = "/" + SAJIN_NFC
    source = make_source({f"{SAJIN_NFD}/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 1, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["b.jpg"]


def test_file_and_path_globs_each_exclude_by_their_own_setting(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The file setting ``b.jpg`` matches files, the path setting ``raw`` matches folders.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    kodi.settings["exclude_file_globs"] = "b.jpg"
    kodi.settings["exclude_path_globs"] = "raw"
    source = make_source({"a.jpg": jpeg, "b.jpg": jpeg, "x/b.jpg": jpeg, "raw/c.jpg": jpeg})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 3, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["a.jpg"]


def test_path_glob_and_exclusion_paths_each_exclude(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The path pattern ``raw`` and the excluded folder ``skip`` both keep their subtree out.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    kodi.settings["exclude_path_globs"] = "raw"
    source = make_source({"a.jpg": jpeg, "raw/b.jpg": jpeg, "skip/c.jpg": jpeg})
    with db.transaction(library_db):
        exclusion_repo.add(library_db, f"{source.local_dir}/skip", "folder")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 2, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["a.jpg"]


@pytest.mark.parametrize(
    ("case_sensitive", "want_excluded", "want_kept"),
    [
        pytest.param(True, 1, ["Folder.jpg", "a.jpg", "x/FOLDER.JPG"], id="on"),
        pytest.param(False, 3, ["a.jpg"], id="off"),
        pytest.param(None, 3, ["a.jpg"], id="default-off"),
    ],
)
def test_file_glob_case_follows_the_case_setting(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    case_sensitive: bool | None,
    want_excluded: int,
    want_kept: list[str],
) -> None:
    """``folder.jpg`` skips ``Folder.jpg`` and ``FOLDER.JPG`` too unless case sensitivity is on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        case_sensitive: The ``exclude_case_sensitive`` setting; None leaves the shipped default.
        want_excluded: The excluded count the scan reports.
        want_kept: The relative paths registered, in identity key order.
    """
    jpeg = jpeg_bytes()
    if case_sensitive is not None:
        kodi.settings["exclude_case_sensitive"] = case_sensitive
    kodi.settings["exclude_file_globs"] = "folder.jpg"
    source = make_source(
        {"a.jpg": jpeg, "folder.jpg": jpeg, "Folder.jpg": jpeg, "x/FOLDER.JPG": jpeg}
    )

    result = scan([source.path])

    assert result == ScanResult(4 - want_excluded, 0, want_excluded, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == want_kept


@pytest.mark.parametrize(
    ("case_sensitive", "want_excluded", "want_kept"),
    [
        pytest.param(True, 1, ["RAW/c.jpg", "a.jpg", "x/Raw/d.jpg"], id="on"),
        pytest.param(False, 3, ["a.jpg"], id="off"),
        pytest.param(None, 3, ["a.jpg"], id="default-off"),
    ],
)
def test_path_glob_case_follows_the_case_setting(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    case_sensitive: bool | None,
    want_excluded: int,
    want_kept: list[str],
) -> None:
    """``raw`` skips the ``RAW`` and ``Raw`` folders too unless case sensitivity is on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        case_sensitive: The ``exclude_case_sensitive`` setting; None leaves the shipped default.
        want_excluded: The excluded count the scan reports.
        want_kept: The relative paths registered, in identity key order.
    """
    jpeg = jpeg_bytes()
    if case_sensitive is not None:
        kodi.settings["exclude_case_sensitive"] = case_sensitive
    kodi.settings["exclude_path_globs"] = "raw"
    source = make_source({"a.jpg": jpeg, "raw/b.jpg": jpeg, "RAW/c.jpg": jpeg, "x/Raw/d.jpg": jpeg})

    result = scan([source.path])

    assert result == ScanResult(4 - want_excluded, 0, want_excluded, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == want_kept


def test_case_setting_leaves_exclusion_paths_exact(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """With case ignored an excluded folder ``old`` still keeps ``OLD`` in: keys are exact.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    kodi.settings["exclude_case_sensitive"] = False
    source = make_source({"old/a.jpg": jpeg, "OLD/b.jpg": jpeg})
    with db.transaction(library_db):
        exclusion_repo.add(library_db, f"{source.local_dir}/old", "folder")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 1, 0, [], [], False)
    assert list(_column(library_db, "rel_path").values()) == ["OLD/b.jpg"]


@pytest.mark.parametrize(
    ("pattern", "want_result", "want_rows"),
    [
        pytest.param(
            "/raw", ScanResult(1, 0, 1, 0, [], [], False),
            [("", "trip/raw/a.jpg")], id="anchored-only-below-trip",
        ),
        pytest.param(
            "trip/raw", ScanResult(2, 0, 0, 0, [], [], False),
            [("", "raw/b.jpg"), ("/trip", "raw/a.jpg")], id="path-only-below-pics",
        ),
        pytest.param("raw", ScanResult(0, 0, 2, 0, [], [], False), [], id="name-below-both"),
    ],
)  # fmt: skip
def test_path_globs_are_decided_per_source_below_each_root(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    pattern: str,
    want_result: ScanResult,
    want_rows: list[tuple[str, str]],
) -> None:
    """``trip/raw/a.jpg`` is ``raw/a.jpg`` below the nested ``trip``: each root decides alone.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        pattern: The ``exclude_path_globs`` setting.
        want_result: The scan result.
        want_rows: Each record's Source root (as a suffix of ``pics``) and path below it.
    """
    kodi.settings["exclude_path_globs"] = pattern
    source = make_source({"trip/raw/a.jpg": jpeg_bytes(), "raw/b.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _write_sources(kodi, source.path, f"{root}/trip/")

    result = scan([source.path])

    assert result == want_result
    sql = "SELECT source_root, rel_path FROM picture ORDER BY source_root, rel_path"
    assert _rows(library_db, sql) == [
        {"source_root": root + suffix, "rel_path": rel_path} for suffix, rel_path in want_rows
    ]


def test_invalid_path_globs_are_reported_as_written_after_the_invalid_file_globs(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """One notice lists ``[abc | b[`` from the file setting, then ``raw[/`` from the path one.

    The valid ``skip`` path pattern still excludes its folder.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_file_globs"] = "[abc|b["
    kodi.settings["exclude_path_globs"] = "raw[/|skip"
    source = make_source({"a.jpg": jpeg_bytes(), "skip/c.jpg": jpeg_bytes()})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 1, 0, ["[abc", "b[", "raw[/"], [], False)
    assert _notifications(kodi) == [
        "Invalid exclusion patterns ignored: [abc | b[ | raw[/",
        "Added 1 files, excluded 1 files",
    ]


def test_invalid_path_glob_alone_is_reported(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """With valid file patterns, an invalid path pattern still gets the notice.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_path_globs"] = "raw["
    source = make_source({"a.jpg": jpeg_bytes()})

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, ["raw["], [], False)
    assert _notifications(kodi)[0] == "Invalid exclusion patterns ignored: raw["


# --- video time (FR-055) ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tz", "expected"),
    [("KST-9", "2024-05-03 20:58:21"), ("EST5", "2024-05-03 06:58:21")],
)
def test_video_taken_at_follows_the_kodi_timezone(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    mp4_bytes: Mp4Builder,
    tz: str,
    expected: str,
) -> None:
    """The MP4 ``creation_time`` (UTC) is stored as local time of the timezone Kodi set.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        mp4_bytes: The MP4 builder.
        tz: The ``TZ`` Kodi sets.
        expected: The local time of 2024-05-03 11:58:21 UTC there.
    """
    kodi.set_timezone(tz)
    source = make_source({"clip.mp4": mp4_bytes(MP4_2024_05_03, moov_at_end=True)})

    scan([source.path])

    assert list(_column(library_db, "taken_at").values()) == [expected]


def test_mkv_and_video_without_creation_time_have_no_taken_at(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], mp4_bytes: Mp4Builder
) -> None:
    """MKV is not read and a zero ``creation_time`` is no value: ``rep_date`` is ``added_at``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        mp4_bytes: The MP4 builder.
    """
    source = make_source({"a.mkv": b"\x1a\x45\xdf\xa3", "b.mp4": mp4_bytes(0)})

    scan([source.path])

    assert _rows(library_db, "SELECT file_name, taken_at, rep_date FROM picture") == [
        {"file_name": "a.mkv", "taken_at": None, "rep_date": "2023-11-14 22:13:20"},
        {"file_name": "b.mp4", "taken_at": None, "rep_date": "2023-11-14 22:13:20"},
    ]


# --- credentials (constitution III) -------------------------------------------------------------


def _all_text_values(conn: sqlite3.Connection) -> list[str]:
    """Read every text value of every table of the library.

    Args:
        conn: A library connection.

    Returns:
        The values.
    """
    tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    values: list[str] = []
    for table in tables:
        for row in conn.execute(f'SELECT * FROM "{table}"'):
            values.extend(value for value in row if isinstance(value, str))
    return values


def test_no_credentials_reach_the_database_log_or_dialogs(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """After scanning an inline-credential and a password-store SMB Source, no ``@`` is stored.

    The unreadable file and the unreadable folder make the scan log their paths.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    inline = make_source(
        {"a.jpg": jpeg_bytes(), "locked.jpg": jpeg_bytes(), "shut/x.jpg": jpeg_bytes()},
        kind="smb",
        credentials="inline",
    )
    stored = make_source({"b.jpg": jpeg_bytes()}, kind="smb", credentials="store")
    locked, shut = inline.local_dir / "locked.jpg", inline.local_dir / "shut"
    locked.chmod(0)
    shut.chmod(0)
    try:
        result = scan([inline.path, stored.path])
    finally:
        locked.chmod(0o644)
        shut.chmod(0o755)

    assert result == ScanResult(2, 0, 0, 2, [], [], False)
    values = _all_text_values(library_db)
    assert "smb://nas/pics1/a.jpg" in values
    assert [value for value in values if "@" in value or "user:pw" in value] == []
    shown = [str(arg) for call in kodi.dialog_calls for arg in call.args.values()]
    shown += [update.message for record in kodi.progress for update in record.updates]
    logged = [message for message, _ in kodi.log]
    assert [text for text in shown + logged if "user:pw" in text] == []
    assert any("locked.jpg" in message for message in logged)
    assert any("shut" in message for message in logged)


# --- virtual Sources and targets outside every Source -------------------------------------------


def test_virtual_source_target_is_skipped_and_reported(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A ``plugin://`` Source cannot be scanned: it is listed as skipped and notified.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _write_sources(kodi, "plugin://plugin.image.flickr/")

    result = scan(["plugin://plugin.image.flickr/"])

    assert result == ScanResult(0, 0, 0, 0, [], ["plugin://plugin.image.flickr/"], False)
    assert _notifications(kodi) == [
        "Sources on virtual paths are not scanned: plugin://plugin.image.flickr/",
        "No changes",
    ]


def test_target_below_the_second_virtual_source_is_skipped_as_that_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A folder inside the second virtual Source reports that Source; it is no failure.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _write_sources(kodi, "upnp://server/", "plugin://plugin.image.flickr/")

    result = scan(["plugin://plugin.image.flickr/albums/"])

    assert result == ScanResult(0, 0, 0, 0, [], ["plugin://plugin.image.flickr/"], False)


def test_target_outside_every_source_with_a_virtual_source_defined_fails(
    kodi: fakekodi.State, tmp_path: Path, library_db: sqlite3.Connection
) -> None:
    """A virtual Source does not take in an unrelated target: that target is a failure.

    Args:
        kodi: The fake Kodi state.
        tmp_path: A folder outside every Source.
        library_db: A library connection.
    """
    _write_sources(kodi, "plugin://plugin.image.flickr/")

    result = scan([str(tmp_path)])

    assert result == ScanResult(0, 0, 0, 1, [], [], False)


def test_target_outside_every_source_fails_and_is_not_listed(
    tmp_path: Path, library_db: sqlite3.Connection, listed: list[str]
) -> None:
    """A folder that no Picture Source contains is not scanned: one failure, no listing.

    Args:
        tmp_path: A folder outside every Source.
        library_db: A library connection.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    (tmp_path / "a.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    result = scan([str(tmp_path)])

    assert result == ScanResult(0, 0, 0, 1, [], [], False)
    assert listed == []
    assert _rows(library_db) == []


# --- library version (contracts/external-lookup §5) ---------------------------------------------


def test_scan_that_changed_the_library_changes_its_version(
    make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A scan that added a picture sets ``PictureLib.LibraryVersion`` to a new value.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    version = session.bump_library_version()

    scan([source.path])

    assert session.get_home_property(LIBRARY_VERSION) not in ("", version)


def test_scan_that_changed_nothing_keeps_the_library_version(
    make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A rescan without changes leaves ``PictureLib.LibraryVersion`` alone (no widget reload).

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    version = session.bump_library_version()

    scan([source.path])

    assert session.get_home_property(LIBRARY_VERSION) == version


def test_scan_runs_as_a_scan_write_job(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """The scan goes through the write queue as a ``scan`` job labelled "Scan".

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})

    scan([source.path])

    assert _rows(library_db, "SELECT kind, label, status FROM write_job ORDER BY id") == [
        {"kind": "scan", "label": "Scan", "status": "succeeded"}
    ]


def test_scan_queued_behind_a_running_job_does_not_open_its_progress_while_waiting(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """While the scan waits, only the "Waiting" window shows; cancel there opens no progress.

    Kodi has one modal progress dialog, so the scan's own one opens only after the wait.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    other = db.open_library()
    try:
        with db.transaction(other, immediate=True):
            other.execute(
                "INSERT INTO write_job (kind, label, session, status, requested_at)"
                " VALUES ('clean', 'Clean', ?, 'running', '2023-11-14 22:13:20')",
                (session.session_id(),),
            )
        session.write_heartbeat(1)
        kodi.cancel_progress_when = lambda updates: True

        result = scan([source.path])
    finally:
        other.close()

    assert result is None
    assert [record.heading for record in kodi.progress] == ["Waiting"]


# --- progress (research R15) --------------------------------------------------------------------


@pytest.mark.usefixtures("ticking_clock")
def test_progress_checks_folders_without_a_bar_then_processes_with_one(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Phase 1 hides the bar and counts found pictures; phase 2 counts to 100 at the very end.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "sub/b.jpg": jpeg, "sub/c.jpg": jpeg, "sub/n.txt": b""})

    scan([source.path])

    (record,) = kodi.progress
    assert (record.kind, record.heading, record.closed) == ("modal", "PictureLib", True)
    assert record.updates == [
        ProgressUpdate(None, "PictureLib", "Checking folders\n0 files"),
        ProgressUpdate(None, "PictureLib", "Checking folders\n1 files - pics1"),
        ProgressUpdate(None, "PictureLib", "Checking folders\n3 files - sub"),
        ProgressUpdate(0, "PictureLib", "Processing\n0 / 3 files"),
        ProgressUpdate(33, "PictureLib", "Processing\n1 / 3 files - pics1"),
        ProgressUpdate(66, "PictureLib", "Processing\n2 / 3 files - sub"),
        ProgressUpdate(100, "PictureLib", "Processing\n3 / 3 files - sub"),
    ]


def test_progress_reaches_100_only_after_the_last_batch_is_committed(
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the bar shows 100, every picture is already in the database.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({f"{name}.jpg": jpeg_bytes() for name in "abc"})
    reader = db.open_library()
    seen_at_100: list[int] = []
    update = xbmcgui.DialogProgress.update

    def counting_update(dialog: xbmcgui.DialogProgress, percent: int, message: str = "") -> None:
        """Count the committed records when the bar is set to 100, then update the dialog.

        Args:
            dialog: The dialog.
            percent: The bar value.
            message: The text.
        """
        if percent == 100:
            seen_at_100.append(reader.execute("SELECT count(*) FROM picture").fetchone()[0])
        update(dialog, percent, message)

    monkeypatch.setattr(xbmcgui.DialogProgress, "update", counting_update)
    try:
        scan([source.path])
    finally:
        reader.close()

    assert seen_at_100 == [3]


def test_progress_text_never_carries_a_numeric_percent(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """No progress message has ``NN%``; the skin draws the bar (PRD §9.2).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({f"{index:03d}.jpg": jpeg_bytes() for index in range(150)})

    scan([source.path])

    messages = [update.message for update in kodi.progress[0].updates]
    assert [message for message in messages if re.search(r"\d\s*%", message)] == []
    percents = [update.percent for update in kodi.progress[0].updates if update.percent is not None]
    assert percents == sorted(percents)
    assert percents[-1] == 100
    assert percents.count(100) == 1


def test_each_folder_is_listed_once_across_both_phases(
    make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, listed: list[str]
) -> None:
    """One ``Files.GetDirectory`` per folder; processing reuses the folder-check listing.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "x/b.jpg": jpeg, "x/y/c.jpg": jpeg, "z/d.jpg": jpeg})
    root = str(source.local_dir)

    scan([source.path])

    assert listed == [f"{root}/", f"{root}/x/", f"{root}/z/", f"{root}/x/y/"]


# --- unreachable roots and original files (constitution I, VI) ----------------------------------


def test_unreachable_root_changes_no_record(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A Source that cannot be listed is one failure; its records stay exactly as they were.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "sub/b.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    before = _rows(library_db)
    kodi.disconnect(source.path)
    kodi.settings["location_enabled"] = False
    _write_sources(kodi, source.path, "smb://user:pw@nas/pics1/sub/")

    result = scan([source.path])

    assert result == ScanResult(0, 0, 0, 1, [], [], False)
    assert _rows(library_db) == before


def test_scan_never_changes_the_original_files(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """Every file and folder has the same size and modification time after two scans (SC-004).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    source = make_source(
        {
            "a.jpg": jpeg_bytes(gps=SEOUL),
            f"{SEOUL_NFD}/b.mp4": mp4_bytes(MP4_2024_05_03),
            "folder.jpg": jpeg_bytes(),
        }
    )
    before = _tree_state(source.local_dir)

    scan([source.path])
    kodi.settings["location_geocode"] = False
    scan([source.path])

    assert _tree_state(source.local_dir) == before


def test_scan_reports_to_a_progress_it_is_given_instead_of_its_own_dialog(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Given a background progress (the automatic update), the scan opens no modal dialog.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})

    with ui.background_progress() as progress:
        result = scan([source.path], progress)

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    (record,) = kodi.progress
    assert record.kind == "background"
    assert record.updates[-1] == ProgressUpdate(100, "PictureLib: Processing", "1 / 1 files")


# --- file size (T252) ---------------------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every picture file opened through ``xbmcvfs.File``; the fake still opens it.

    Kodi's own files (``special://``, such as ``sources.xml``) are not recorded.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The opened paths, in order; the test clears it when it wants.
    """
    paths: list[str] = []

    class Recording(xbmcvfs.File):
        """The fake file, which notes every picture file it opens."""

        def __init__(self, filepath: str, mode: str | None = None) -> None:
            """Note the path unless it is one of Kodi's own files, then open it.

            Args:
                filepath: The file path.
                mode: The open mode.
            """
            if not filepath.startswith("special://"):
                paths.append(filepath)
            super().__init__(filepath, mode)

    monkeypatch.setattr(xbmcvfs, "File", Recording)
    return paths


def _forget_sizes(conn: sqlite3.Connection) -> None:
    """Empty every record's ``file_size``, as a library migrated from schema version 2 has it.

    Args:
        conn: A library connection.
    """
    conn.execute("UPDATE picture SET file_size = NULL")


def _grow_keeping_mtime(path: Path, extra: int) -> None:
    """Append bytes to a file but keep its modification time: only the listed size changes.

    Args:
        path: The file.
        extra: How many bytes to append.
    """
    _rewrite_keeping_mtime(path, path.read_bytes() + b"\x00" * extra)


def test_scan_stores_the_listed_size_of_every_new_image_and_video(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
) -> None:
    """Each new record keeps the listing's byte count; an empty file stores 0, not nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    jpeg = jpeg_bytes()
    mp4 = mp4_bytes(MP4_2024_05_03)
    source = make_source(
        {"a.jpg": jpeg, "clip.mp4": mp4, "h.mkv": b"\x1a\x45\xdf\xa3", "empty.png": b""}
    )
    root = str(source.local_dir)

    result = scan([source.path])

    assert result == ScanResult(4, 0, 0, 0, [], [], False)
    assert _column(library_db, "file_size") == {
        f"{root}/a.jpg": len(jpeg),
        f"{root}/clip.mp4": len(mp4),
        f"{root}/empty.png": 0,
        f"{root}/h.mkv": 4,
    }


def test_changed_file_is_read_again_with_its_new_size(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A new listing time rereads the file; the record gets the new metadata and the new size.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(taken="2020:01:01 00:00:00")})
    _set_mtime(source.local_dir / "a.jpg", MTIME)
    scan([source.path])
    new = jpeg_bytes(taken="2024:05:03 11:58:21") + b"\x00" * 1000
    (source.local_dir / "a.jpg").write_bytes(new)
    _set_mtime(source.local_dir / "a.jpg", LATER_MTIME)

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert _rows(library_db, "SELECT taken_at, file_size FROM picture") == [
        {"taken_at": "2024-05-03 11:58:21", "file_size": len(new)}
    ]


def test_record_without_a_size_gets_the_listed_size_without_reading_the_file(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    opened: list[str],
) -> None:
    """A migrated record (no size, mtime and location current) is filled from the listing alone.

    Each counts as updated; no file is opened, so content changed under the same listing time
    does not show.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        opened: The files opened through ``xbmcvfs.File``.
    """
    jpeg = jpeg_bytes(taken="2020:01:01 00:00:00")
    mp4 = mp4_bytes(MP4_2024_05_03)
    source = make_source({"a.jpg": jpeg, "clip.mp4": mp4})
    root = str(source.local_dir)
    scan([source.path])
    _forget_sizes(library_db)
    _rewrite_keeping_mtime(source.local_dir / "a.jpg", jpeg_bytes(taken="2024:05:03 11:58:21"))
    opened.clear()
    version = session.bump_library_version()

    result = scan([source.path])

    assert result == ScanResult(0, 2, 0, 0, [], [], False)
    assert opened == []
    assert _column(library_db, "file_size") == {f"{root}/a.jpg": len(jpeg),
                                                f"{root}/clip.mp4": len(mp4)}  # fmt: skip
    assert _column(library_db, "taken_at")[f"{root}/a.jpg"] == "2020-01-01 00:00:00"
    assert session.get_home_property(LIBRARY_VERSION) not in ("", version)


def test_size_changed_under_the_same_listing_time_is_stored_without_a_reread(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    opened: list[str],
) -> None:
    """Only the size differs from the record: it gets the listed size, its metadata stays.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        opened: The files opened through ``xbmcvfs.File``.
    """
    jpeg = jpeg_bytes(taken="2020:01:01 00:00:00")
    source = make_source({"a.jpg": jpeg, "b.jpg": jpeg})
    root = str(source.local_dir)
    scan([source.path])
    _grow_keeping_mtime(source.local_dir / "a.jpg", 500)
    opened.clear()

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert opened == []
    assert _column(library_db, "file_size") == {f"{root}/a.jpg": len(jpeg) + 500,
                                                f"{root}/b.jpg": len(jpeg)}  # fmt: skip


def test_country_and_city_write_also_stores_the_listed_size(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    opened: list[str],
) -> None:
    """Turning the conversion on fills the place from the stored coordinates and the size, unread.

    One scan settles the record: the next one changes nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        opened: The files opened through ``xbmcvfs.File``.
    """
    kodi.settings["location_geocode"] = False
    jpeg = jpeg_bytes(gps=SEOUL)
    source = make_source({"a.jpg": jpeg})
    scan([source.path])
    _grow_keeping_mtime(source.local_dir / "a.jpg", 7)
    kodi.settings["location_geocode"] = True
    opened.clear()

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert opened == []
    assert _rows(library_db, "SELECT city, location_state, file_size FROM picture") == [
        {"city": "Seoul", "location_state": 2, "file_size": len(jpeg) + 7}
    ]
    assert scan([source.path]) == NO_CHANGE


def test_disk_path_write_also_stores_the_listed_size(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    opened: list[str],
) -> None:
    """A folder renamed to another normal form gets the new path and the listed size, unread.

    One scan settles the record: the next one changes nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        opened: The files opened through ``xbmcvfs.File``.
    """
    jpeg = jpeg_bytes()
    source = make_source({f"{SEOUL_NFC}/a.jpg": jpeg}, name="pics")
    scan([source.path])
    _grow_keeping_mtime(source.local_dir / SEOUL_NFC / "a.jpg", 3)
    (source.local_dir / SEOUL_NFC).rename(source.local_dir / SEOUL_NFD)
    opened.clear()

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert opened == []
    assert _rows(library_db, "SELECT rel_path, file_size FROM picture") == [
        {"rel_path": f"{SEOUL_NFD}/a.jpg", "file_size": len(jpeg) + 3}
    ]
    assert scan([source.path]) == NO_CHANGE


def test_every_record_of_a_file_below_nested_sources_gets_the_size(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    opened: list[str],
) -> None:
    """Both owning Sources' records are filled, unread; the summary counts the file once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        opened: The files opened through ``xbmcvfs.File``.
    """
    jpeg = jpeg_bytes()
    source = _nested_sources(kodi, make_source, {"trip/a.jpg": jpeg})
    root = str(source.local_dir)
    scan([source.path])
    _forget_sizes(library_db)
    opened.clear()

    result = scan([source.path])

    assert result == ScanResult(0, 1, 0, 0, [], [], False)
    assert opened == []
    query = "SELECT source_root, file_size FROM picture ORDER BY source_root"
    assert _rows(library_db, query) == [
        {"source_root": root, "file_size": len(jpeg)},
        {"source_root": f"{root}/trip", "file_size": len(jpeg)},
    ]


def test_scan_after_the_sizes_are_filled_writes_nothing_and_keeps_the_library_version(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Once a scan filled the sizes, the next one finds every record current.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    scan([source.path])
    _forget_sizes(library_db)
    assert scan([source.path]) == ScanResult(0, 2, 0, 0, [], [], False)
    before = _rows(library_db)
    version = session.bump_library_version()

    result = scan([source.path])

    assert result == NO_CHANGE
    assert _rows(library_db) == before
    assert session.get_home_property(LIBRARY_VERSION) == version


def test_negative_listed_size_is_stored_as_unknown_and_does_not_stop_the_scan(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kodi listing ``size: -1`` for a file registers it without a size, and keeps it settled.

    The file beside it keeps its real size.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    jpeg = jpeg_bytes(taken="2024:05:03 11:58:21")
    source = make_source({"odd.jpg": jpeg, "fine.jpg": jpeg})
    answer = xbmc.executeJSONRPC

    def negative_size(jsonrpccommand: str) -> str:
        """Let the fake answer, then list ``odd.jpg`` with size -1.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response with the size of ``odd.jpg`` replaced.
        """
        response = json.loads(answer(jsonrpccommand))
        for item in response.get("result", {}).get("files", []):
            if item["label"] == "odd.jpg":
                item["size"] = -1
        return json.dumps(response)

    monkeypatch.setattr(xbmc, "executeJSONRPC", negative_size)

    result = scan([source.path])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    assert _rows(library_db, "SELECT file_name, taken_at, file_size FROM picture") == [
        {"file_name": "fine.jpg", "taken_at": "2024-05-03 11:58:21", "file_size": len(jpeg)},
        {"file_name": "odd.jpg", "taken_at": "2024-05-03 11:58:21", "file_size": None},
    ]
    assert scan([source.path]) == NO_CHANGE


def test_adding_one_file_stores_its_listed_size(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """The one-file add (context menu "Add") keeps the size its folder listing gives.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({f"{SAJIN_NFC}/a.jpg": jpeg})

    result = scan_module.scan_file(library_db, f"{source.local_dir}/{SAJIN_NFC}/a.jpg")

    assert result == scan_module.AddResult(scan_module.ADDED, True)
    assert list(_column(library_db, "file_size").values()) == [len(jpeg)]
