"""Contract tests for the export file format v2 (tasks T132, T260, contracts/export-format.md).

Format v2 (T260) carries smart album definitions in query format v2, with the ``path`` category;
the file keeps its v1 name. The import of v1 and v2 files is in ``tests/integration/test_import``.

The export runs as the add-on runs it: against the library in the fake ``addon_data``, with the
real modal progress dialog over the fake ``DialogProgress``, writing through the fake VFS. Every
expected value is a hand-written literal from the contract. The clock is frozen at
2026-11-09 21:30:00 in Seoul (``KST-9``), the contract example's ``exported_at``.

The roundtrip (export, import into an empty library, export again) is at the end (T133).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import Source
from integration import library_builder
from integration.library_builder import record
from picturelib.domain.smart import Category, Condition, SmartQuery, Sort
from picturelib.kodi import ui
from picturelib.library import writer
from picturelib.library.scan import scan
from picturelib.storage import db, smart
from picturelib.transfer import export, importer
from picturelib.transfer.export import ExportResult

EPOCH = 1794227400  # 2026-11-09 12:30:00 UTC, 21:30:00 in Seoul
FILE_NAME = "picturelib-export-20261109-213000.json"
ID_A = "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40"
ID_B = "0b7d3c51-1e1f-4a8e-8d2a-9c4e5f6a7b8c"
ID_C = "7a1e9f30-0c4d-4b2a-8e6f-1d2c3b4a5f60"
BAD_ID = "Not-A-UUID"
CREATED = "2026-11-02 09:00:00"
ADDON_XML = Path(__file__).resolve().parents[2] / "addon.xml"
# A URL's user info, as in ``smb://user:pass@host``: two slashes, then no slash before an ``@``.
CREDENTIALS = re.compile(r"//[^/\"\s]*@")

JsonObject = Dict[str, Any]


@pytest.fixture(autouse=True)
def _seoul_clock(kodi: fakekodi.State) -> None:
    """Freeze the clock at 2026-11-09 21:30:00 in Seoul for every test.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("KST-9")
    kodi.set_time(EPOCH)


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    """Give the test an empty export folder with a Korean name.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The folder.
    """
    folder = tmp_path / "내보내기"
    folder.mkdir()
    return folder


def _export(folder: str) -> ExportResult | None:
    """Export the library to a folder in the modal progress dialog, as the add-on does.

    Args:
        folder: The folder as Kodi's folder browser gives it, ending with ``/``.

    Returns:
        What ``export_library`` returned.
    """
    with ui.progress() as shown:
        return export.export_library(folder, shown)


def _exported(dest: Path) -> JsonObject:
    """Export to the folder and read the written file back as UTF-8 JSON.

    Args:
        dest: The export folder.

    Returns:
        The parsed file.
    """
    result = _export(f"{dest}/")
    assert result is not None
    parsed: JsonObject = json.loads(Path(result.path).read_text(encoding="utf-8"))
    return parsed


def _album(
    conn: sqlite3.Connection,
    public_id: str,
    name: str,
    album_type: str = "standard",
    created_at: str = CREATED,
    modified_at: str | None = None,
    poster: int | None = None,
) -> int:
    """Insert a user album row with a chosen public ID.

    Args:
        conn: A library connection.
        public_id: The public ID, well-formed or not.
        name: The name.
        album_type: ``standard`` or ``smart``.
        created_at: When it was created.
        modified_at: When it was changed; ``created_at`` if ``None``.
        poster: The poster's record ID.

    Returns:
        The album's internal ID.
    """
    with db.transaction(conn):
        cursor = conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at,"
            " poster_picture_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                public_id,
                album_type,
                name,
                name.casefold(),
                created_at,
                modified_at or created_at,
                poster,
            ),
        )
    return int(cursor.lastrowid or 0)


def _members(conn: sqlite3.Connection, album_id: int, *rows: tuple[int, str, object]) -> None:
    """Insert member rows of a standard album.

    Args:
        conn: A library connection.
        album_id: The album.
        *rows: ``(position, column, value)``; the column is ``picture_id``, ``folder_path`` or
            ``member_album_id``.
    """
    with db.transaction(conn):
        for position, column, value in rows:
            conn.execute(
                f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
                (album_id, position, value),
            )


def _save_smart(conn: sqlite3.Connection, album_id: int, query: SmartQuery) -> None:
    """Store a smart album's definition.

    Args:
        conn: A library connection.
        album_id: The smart album.
        query: The definition.
    """
    with db.transaction(conn):
        smart.save_smart(conn, album_id, query)


def _files(folder: Path) -> list[str]:
    """List every entry of a folder, hidden ones included.

    Args:
        folder: The folder.

    Returns:
        The names, sorted.
    """
    return sorted(os.listdir(folder))


# §1 The file


def test_file_is_named_by_the_local_export_time_in_the_chosen_folder(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """One file ``picturelib-export-YYYYMMDD-HHMMSS.json`` in local time, nothing else.

    Catches: a UTC or missing time stamp, another name pattern, a leftover temporary file.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    result = _export(f"{dest}/")

    assert result is not None
    assert result.path == f"{dest}/{FILE_NAME}"
    assert _files(dest) == [FILE_NAME]


def test_existing_file_of_the_same_name_is_kept_and_the_new_one_gets_suffix_2(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """An earlier export of the same second is not overwritten: the new file is ``-2``.

    Catches: overwriting the existing file, or writing it under the same name.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    (dest / FILE_NAME).write_text("이전 파일", encoding="utf-8")

    result = _export(f"{dest}/")

    assert result is not None
    assert result.path == f"{dest}/picturelib-export-20261109-213000-2.json"
    assert (dest / FILE_NAME).read_text(encoding="utf-8") == "이전 파일"
    assert _files(dest) == ["picturelib-export-20261109-213000-2.json", FILE_NAME]


def test_write_error_propagates_and_leaves_no_file_in_the_folder(
    library_db: sqlite3.Connection, dest: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that fails halfway raises ``OSError``; no temporary or partial file remains.

    The library is large enough (about 160 KB) for two pieces: the writer gathers 64 KiB or
    more before each ``write`` (T139, 2026-12-03).

    Catches: swallowing the error (the caller would report success), or writing the file
    without the temporary file and rename.

    Args:
        library_db: A library connection.
        dest: The export folder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    keys = [f"/m/P/{number:03d}-{'가족' * 15}.jpg" for number in range(400)]
    library_builder.add_records(library_db, *(record(key) for key in keys))
    real = xbmcvfs.File.write
    writes: list[int] = []

    def failing_second_write(self: xbmcvfs.File, buffer: str | bytes | bytearray) -> bool:
        """Write the first piece; the disk is full from the second on.

        Args:
            self: The file.
            buffer: The data.

        Returns:
            Whether it was written.
        """
        writes.append(1)
        return len(writes) == 1 and real(self, buffer)

    monkeypatch.setattr(xbmcvfs.File, "write", failing_second_write)

    with pytest.raises(OSError):
        _export(f"{dest}/")

    assert len(writes) == 2
    assert _files(dest) == []


def test_top_level_fields_name_the_format_and_where_the_file_came_from(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """The top level is exactly the format, its version, three facts and the two arrays.

    ``format``, ``format_version`` 2, the library's schema version, the add-on version, the
    local export time, ``pictures`` and ``albums``; nothing else.

    Catches: a wrong format name or version, a schema version not read from the library, an
    add-on version not from ``addon.xml``, ``exported_at`` in UTC or another format.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    (schema_version,) = library_db.execute("PRAGMA user_version").fetchone()
    addon_version = ET.parse(ADDON_XML).getroot().get("version")

    exported = _exported(dest)

    assert exported == {
        "format": "picturelib-export",
        "format_version": 2,
        "schema_version": schema_version,
        "addon_version": addon_version,
        "exported_at": "2026-11-09 21:30:00",
        "pictures": [],
        "albums": [],
    }


def test_result_counts_records_albums_and_damaged_albums(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """The result counts picture records (not files), exported albums and left-out albums.

    Catches: counting files instead of records, counting system or damaged albums as written.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(
        library_db,
        record("/m/P/a.jpg"),
        record("/m/P/a.jpg", source_root="/m"),
        record("/m/P/b.jpg"),
    )
    _album(library_db, ID_A, "가족 여행")
    _album(library_db, ID_B, "스마트 가", "smart")  # no definition: damaged

    result = _export(f"{dest}/")

    assert result == ExportResult(f"{dest}/{FILE_NAME}", 3, 1, 1)


# §2 pictures[]


def test_picture_is_written_with_every_stored_value(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """Every field of a record, with ``rel_path`` in its own (disk) notation, not the key's.

    Catches: a missing or renamed field, a value converted on the way (``file_mtime`` to local
    time, ``rel_path`` rebuilt from the key), Korean text escaped or broken.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    disk_rel_path = unicodedata.normalize("NFD", "2024/서울/a.jpg")
    library_builder.add_records(
        library_db,
        record(
            "/m/P/2024/서울/a.jpg",
            rel_path=disk_rel_path,
            file_mtime="2024-05-03T03:00:00Z",
            taken_at="2024-05-03 11:58:21",
            orientation=6,
            width=4032,
            height=3024,
            latitude=37.5665,
            longitude=126.978,
            country="Korea, Republic of",
            city="서울",
            location_state=2,
            file_size=4_294_967_296,
        ),
    )

    exported = _exported(dest)

    assert exported["pictures"] == [
        {
            "key": "/m/P/2024/서울/a.jpg",
            "source_root": "/m/P",
            "rel_path": disk_rel_path,
            "media_type": "image",
            "added_at": "2024-01-01 00:00:00",
            "file_mtime": "2024-05-03T03:00:00Z",
            "file_size": 4_294_967_296,
            "taken_at": "2024-05-03 11:58:21",
            "orientation": 6,
            "width": 4032,
            "height": 3024,
            "location_state": 2,
            "latitude": 37.5665,
            "longitude": 126.978,
            "country": "Korea, Republic of",
            "city": "서울",
        }
    ]


def test_file_is_utf8_with_korean_text_unescaped(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """Korean paths are written as UTF-8 characters and read back unchanged.

    Catches: Korean written as JSON escapes or in another encoding (the file is plain UTF-8).

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(library_db, record("/m/P/가족/사진.jpg"))

    result = _export(f"{dest}/")

    assert result is not None
    text = Path(result.path).read_bytes().decode("utf-8")
    assert '"key": "/m/P/가족/사진.jpg"' in text
    assert json.loads(text)["pictures"][0]["rel_path"] == "가족/사진.jpg"


def test_picture_without_optional_values_has_only_the_required_fields(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """A video with no metadata: the six required fields; optional ones are left out, not null.

    Catches: writing ``null`` for missing values, or leaving out ``location_state`` 0.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(library_db, record("/m/P/clip.mp4", location_state=0))

    exported = _exported(dest)

    assert exported["pictures"] == [
        {
            "key": "/m/P/clip.mp4",
            "source_root": "/m/P",
            "rel_path": "clip.mp4",
            "media_type": "video",
            "added_at": "2024-01-01 00:00:00",
            "location_state": 0,
        }
    ]


def test_location_is_written_as_stored_with_locations_switched_off(
    library_db: sqlite3.Connection, dest: Path, kodi: fakekodi.State
) -> None:
    """With "Use Exif location" off, a record still processed with places keeps them all.

    Catches: filtering the location state or values by the current settings (user decision
    2026-12-03: the import adapts them).

    Args:
        library_db: A library connection.
        dest: The export folder.
        kodi: The fake Kodi state.
    """
    kodi.settings["location_enabled"] = False
    kodi.settings["location_geocode"] = False
    library_builder.add_records(
        library_db,
        record(
            "/m/P/부산.jpg",
            latitude=35.1796,
            longitude=129.0756,
            country="Korea, Republic of",
            city="부산",
            location_state=2,
        ),
        record("/m/P/좌표.jpg", latitude=-33.8688, longitude=151.2093, location_state=1),
    )

    exported = _exported(dest)

    places = [
        {k: p[k] for k in p if k in ("location_state", "latitude", "longitude", "country", "city")}
        for p in exported["pictures"]
    ]
    assert places == [
        {
            "location_state": 2,
            "latitude": 35.1796,
            "longitude": 129.0756,
            "country": "Korea, Republic of",
            "city": "부산",
        },
        {"location_state": 1, "latitude": -33.8688, "longitude": 151.2093},
    ]


def test_pictures_are_ordered_by_key_then_source_root_in_code_point_order(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """One entry per record, by ``key`` then ``source_root`` code points; two Sources, two entries.

    The keys are added out of order, so neither insertion order, natural order (``9`` before
    ``10``), case-folded order (``a`` before ``B``) nor UTF-16 order (``😀`` before ``ｚ``) matches.

    Catches: ordering by ID, path sort key, case or UTF-16, one entry per file, or the two
    records of one file in another order.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(
        library_db,
        record("/m/P/a.jpg"),
        record("/m/P/9.jpg"),
        record("/m/P/가.jpg"),
        record("/m/P/😀.jpg"),
        record("/m/P/10.jpg"),
        record("/m/P/ｚ.jpg"),
        record("/m/P/B.jpg"),
        record("/m/P/é.jpg"),
        record("/m/P/a.jpg", source_root="/m"),
    )

    exported = _exported(dest)

    assert [(p["key"], p["source_root"], p["rel_path"]) for p in exported["pictures"]] == [
        ("/m/P/10.jpg", "/m/P", "10.jpg"),
        ("/m/P/9.jpg", "/m/P", "9.jpg"),
        ("/m/P/B.jpg", "/m/P", "B.jpg"),
        ("/m/P/a.jpg", "/m", "P/a.jpg"),
        ("/m/P/a.jpg", "/m/P", "a.jpg"),
        ("/m/P/é.jpg", "/m/P", "é.jpg"),
        ("/m/P/가.jpg", "/m/P", "가.jpg"),
        ("/m/P/ｚ.jpg", "/m/P", "ｚ.jpg"),
        ("/m/P/😀.jpg", "/m/P", "😀.jpg"),
    ]


def test_records_of_removed_sources_and_missing_files_are_written(
    library_db: sqlite3.Connection,
    dest: Path,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """Records are written whatever their validity.

    A file gone from a current Source, and a record whose Source is no longer a Picture Source.

    Catches: leaving out records of other than current Sources, or of files that do not exist.

    Args:
        library_db: A library connection.
        dest: The export folder.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"있음.jpg": jpeg_bytes()})
    root = str(source.local_dir)
    library_builder.add_records(
        library_db,
        record(f"{root}/있음.jpg", source_root=root),
        record(f"{root}/없음.jpg", source_root=root),
        record("/old/P/a.jpg", source_root="/old/P"),
    )

    exported = _exported(dest)

    assert sorted(p["key"] for p in exported["pictures"]) == sorted(
        ["/old/P/a.jpg", f"{root}/없음.jpg", f"{root}/있음.jpg"]
    )


# §2 albums[]


def test_system_albums_are_not_written(library_db: sqlite3.Connection, dest: Path) -> None:
    """A library with only its five system albums exports no album.

    Catches: writing ``system.*`` albums, which every library has and the import ignores.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    assert _exported(dest)["albums"] == []


def test_albums_are_ordered_by_created_at_then_public_id(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """Order by ``created_at``, then ``public_id``; not by ID or name.

    A and B are created at the same time, C earlier; they are added A, B, C, which is also their
    name order. The contract order is C, then B before A by public ID (``0b7d...`` < ``3f0c...``).

    Catches: ordering by internal ID, by name, or without the ``public_id`` tie-break.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    _album(library_db, ID_A, "가", created_at="2026-11-02 09:00:00")
    _album(library_db, ID_B, "나", created_at="2026-11-02 09:00:00")
    _album(library_db, ID_C, "다", created_at="2026-11-01 09:00:00")

    exported = _exported(dest)

    assert [a["public_id"] for a in exported["albums"]] == [ID_C, ID_B, ID_A]


def test_standard_album_is_written_with_its_members_in_the_order_added(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """A standard album is written with every field and its members in the order added.

    The poster is an identity key; members by position: pictures and folders by identity key,
    albums by public ID. An album without poster has ``poster`` null.

    The members are inserted out of position order, with gaps, as edits leave them.

    Catches: members by insertion order, a picture member by record ID, an album member by
    internal ID, a missing ``poster`` key for an album without one.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    ids = library_builder.add_records(
        library_db, record("/m/P/2024/a.jpg"), record("/m/P/2024/b.jpg"), record("/m/P/2023/c.jpg")
    )
    busan = _album(library_db, ID_B, "부산", created_at="2026-11-01 09:00:00")
    family = _album(
        library_db,
        ID_A,
        "가족 여행",
        created_at="2026-11-02 09:00:00",
        modified_at="2026-11-03 09:00:00",
        poster=ids[1],
    )
    _members(
        library_db,
        family,
        (7, "picture_id", ids[0]),
        (3, "folder_path", "/m/P/2023"),
        (5, "member_album_id", busan),
        (9, "picture_id", ids[1]),
    )

    exported = _exported(dest)

    assert exported["albums"] == [
        {
            "public_id": ID_B,
            "type": "standard",
            "name": "부산",
            "created_at": "2026-11-01 09:00:00",
            "modified_at": "2026-11-01 09:00:00",
            "poster": None,
            "members": [],
        },
        {
            "public_id": ID_A,
            "type": "standard",
            "name": "가족 여행",
            "created_at": "2026-11-02 09:00:00",
            "modified_at": "2026-11-03 09:00:00",
            "poster": "/m/P/2024/b.jpg",
            "members": [
                {"kind": "folder", "ref": "/m/P/2023"},
                {"kind": "album", "ref": ID_B},
                {"kind": "picture", "ref": "/m/P/2024/a.jpg"},
                {"kind": "picture", "ref": "/m/P/2024/b.jpg"},
            ],
        },
    ]


def test_two_member_records_of_one_file_are_written_once_at_the_first(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """Members for both records of a file (two Sources) give one member, where the first was.

    Catches: writing the file twice (the import would see a duplicate), or keeping the last.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    inner, outer, other = library_builder.add_records(
        library_db,
        record("/m/P/a.jpg"),
        record("/m/P/a.jpg", source_root="/m"),
        record("/m/P/b.jpg"),
    )
    album = _album(library_db, ID_A, "둘")
    _members(
        library_db,
        album,
        (1, "picture_id", outer),
        (2, "picture_id", other),
        (3, "picture_id", inner),
    )

    exported = _exported(dest)

    assert exported["albums"][0]["members"] == [
        {"kind": "picture", "ref": "/m/P/a.jpg"},
        {"kind": "picture", "ref": "/m/P/b.jpg"},
    ]


SMART_QUERY = SmartQuery(
    (
        Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
        Category(
            "date",
            "and",
            1,
            0,
            (
                Condition("rep_date", "after", "2024-01-01"),
                Condition("taken", "before", "2024-12-31", "or"),
            ),
        ),
        Category("place", "or", 0, 1, (Condition("country", "eq", "대한민국"),)),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, (Condition("album", "in", ID_B),)),
        Category("path", "or", 0, 0, (Condition("items", "under", "/m/P/2024/서울/旅行"),)),
    ),
    Sort("taken_at", "desc"),
    100,
)


def test_path_in_album_is_written_with_its_sort_and_no_limit(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """The sort of an "are in" album is the user's, so it is exported; its limit is unused.

    Catches: the default sort written in place of the chosen one, or an unused limit exported.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    path_in = Condition("items", "in", "/m/P/2024/서울/旅行")
    categories = tuple(
        Category(name, "and", 0, 0, (path_in,) if name == "path" else ())
        for name in ("media", "date", "place", "folder", "album", "path")
    )
    smart_id = _album(library_db, ID_A, "바로 안", "smart")
    _save_smart(library_db, smart_id, SmartQuery(categories, Sort("file_name", "desc"), 100))

    query = _exported(dest)["albums"][0]["query"]

    assert (query["sort"], query["limit"]) == ({"field": "file_name", "direction": "desc"}, None)


def test_album_sorted_by_the_representative_date_is_written_with_that_sort(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """The sort field ``rep_date`` is written by its name, in the unchanged query version 2.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    smart_id = _album(library_db, ID_A, "날짜순", "smart")
    dated = Condition("rep_date", "after", "2024-01-01")
    categories = tuple(
        Category(name, "and", 0, 0, (dated,) if name == "date" else ())
        for name in ("media", "date", "place", "folder", "album", "path")
    )
    _save_smart(library_db, smart_id, SmartQuery(categories, Sort("rep_date", "desc"), 100))

    written = _exported(dest)["albums"][0]["query"]

    assert (written["version"], written["sort"], written["limit"]) == (
        2,
        {"field": "rep_date", "direction": "desc"},
        100,
    )


def test_smart_album_is_written_with_its_definition_naming_albums_by_public_id(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """A smart album is written with its definition in query format v2.

    With ``rep_date``, a condition's own ``join``, brackets, the ``album`` condition's value as
    the public ID, and the sixth category ``path`` with its folder (CJK kept unescaped).

    Catches: an album condition written by internal ID, a lost condition ``join`` or bracket,
    ``members`` on a smart album, a smart album's poster left out.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    (picture,) = library_builder.add_records(library_db, record("/m/P/a.jpg"))
    _album(library_db, ID_B, "부산", created_at="2026-11-01 09:00:00")
    smart_id = _album(library_db, ID_A, "2024년 사진", "smart", poster=picture)
    _save_smart(library_db, smart_id, SMART_QUERY)

    exported = _exported(dest)

    assert exported["albums"][1] == {
        "public_id": ID_A,
        "type": "smart",
        "name": "2024년 사진",
        "created_at": CREATED,
        "modified_at": CREATED,
        "poster": "/m/P/a.jpg",
        "query": {
            "version": 2,
            "categories": [
                {
                    "category": "media",
                    "join": "and",
                    "open": 0,
                    "close": 0,
                    "conditions": [{"field": "media_type", "op": "is", "value": "image"}],
                },
                {
                    "category": "date",
                    "join": "and",
                    "open": 1,
                    "close": 0,
                    "conditions": [
                        {"field": "rep_date", "op": "after", "value": "2024-01-01"},
                        {"field": "taken", "op": "before", "value": "2024-12-31", "join": "or"},
                    ],
                },
                {
                    "category": "place",
                    "join": "or",
                    "open": 0,
                    "close": 1,
                    "conditions": [{"field": "country", "op": "eq", "value": "대한민국"}],
                },
                {"category": "folder", "join": "and", "open": 0, "close": 0, "conditions": []},
                {
                    "category": "album",
                    "join": "and",
                    "open": 0,
                    "close": 0,
                    "conditions": [{"field": "album", "op": "in", "value": ID_B}],
                },
                {
                    "category": "path",
                    "join": "or",
                    "open": 0,
                    "close": 0,
                    "conditions": [
                        {"field": "items", "op": "under", "value": "/m/P/2024/서울/旅行"}
                    ],
                },
            ],
            "sort": {"field": "taken_at", "direction": "desc"},
            "limit": 100,
        },
    }


# §2 Damaged albums


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning lines of the log.

    Args:
        kodi: The fake Kodi state.

    Returns:
        Their messages, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


def test_smart_album_whose_definition_cannot_be_read_is_left_out_with_a_warning(
    library_db: sqlite3.Connection, dest: Path, kodi: fakekodi.State
) -> None:
    """A smart album without a loadable definition is not written, is counted and warned about.

    Catches: writing it with no or a broken ``query`` (the import would reject the whole file),
    leaving it out silently.

    Args:
        library_db: A library connection.
        dest: The export folder.
        kodi: The fake Kodi state.
    """
    _album(library_db, ID_A, "망가진 앨범", "smart")
    _album(library_db, ID_B, "멀쩡한 앨범")

    result = _export(f"{dest}/")

    assert result is not None
    assert (result.albums, result.damaged) == (1, 1)
    albums = json.loads(Path(result.path).read_text(encoding="utf-8"))["albums"]
    assert [album["public_id"] for album in albums] == [ID_B]
    warnings = _warnings(kodi)
    assert len(warnings) == 1
    assert ID_A in warnings[0]


def test_album_with_a_malformed_public_id_is_left_out_and_so_are_members_pointing_at_it(
    library_db: sqlite3.Connection, dest: Path, kodi: fakekodi.State
) -> None:
    """An album with a malformed public ID is left out, and so are members pointing at it.

    A user album whose public ID is not a lower-case UUID is not written, nor are standard album
    members pointing at it; it is counted and warned about once.

    Catches: writing an album or a member reference the import rejects as a format error.

    Args:
        library_db: A library connection.
        dest: The export folder.
        kodi: The fake Kodi state.
    """
    (picture,) = library_builder.add_records(library_db, record("/m/P/a.jpg"))
    bad = _album(library_db, BAD_ID, "옛 앨범", created_at="2026-11-01 09:00:00")
    holder = _album(library_db, ID_A, "모음")
    _members(library_db, holder, (1, "member_album_id", bad), (2, "picture_id", picture))

    result = _export(f"{dest}/")

    assert result is not None
    assert (result.albums, result.damaged) == (1, 1)
    albums = json.loads(Path(result.path).read_text(encoding="utf-8"))["albums"]
    assert [(album["public_id"], album["members"]) for album in albums] == [
        (ID_A, [{"kind": "picture", "ref": "/m/P/a.jpg"}])
    ]
    warnings = _warnings(kodi)
    assert len(warnings) == 1
    assert BAD_ID in warnings[0]


def test_smart_album_referring_to_an_album_with_a_malformed_public_id_is_left_out(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """A smart album referring to a malformed public ID is damaged too.

    A definition whose ``album`` condition names a malformed public ID cannot be read: both
    albums are left out.

    Catches: writing the definition with the malformed value (the import rejects the file).

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    _album(library_db, BAD_ID, "옛 앨범", created_at="2026-11-01 09:00:00")
    smart_id = _album(library_db, ID_A, "참조", "smart")
    _save_smart(library_db, smart_id, SMART_QUERY._replace(categories=_album_category(BAD_ID)))

    result = _export(f"{dest}/")

    assert result is not None
    assert (result.albums, result.damaged) == (0, 2)


def _album_category(public_id: str) -> tuple[Category, ...]:
    """Build a definition's categories with one ``album`` condition only.

    Args:
        public_id: The public ID the condition names.

    Returns:
        The five categories.
    """
    return (
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, ()),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, (Condition("album", "in", public_id),)),
    )


def test_member_pointing_at_a_damaged_smart_album_with_a_valid_public_id_stays(
    library_db: sqlite3.Connection, dest: Path
) -> None:
    """A member pointing at a damaged smart album with a well-formed public ID is written.

    Only members pointing at malformed public IDs go: a damaged definition keeps its well-formed
    ID, so a member pointing at it is written (the import skips what it cannot find).

    Catches: dropping members of every damaged album rather than of malformed IDs only.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    damaged = _album(library_db, ID_B, "망가진 앨범", "smart", created_at="2026-11-01 09:00:00")
    holder = _album(library_db, ID_A, "모음")
    _members(library_db, holder, (1, "member_album_id", damaged))

    exported = _exported(dest)

    assert exported["albums"] == [
        {
            "public_id": ID_A,
            "type": "standard",
            "name": "모음",
            "created_at": CREATED,
            "modified_at": CREATED,
            "poster": None,
            "members": [{"kind": "album", "ref": ID_B}],
        }
    ]


# Progress and cancel (research R15)


def _export_dialog(kodi: fakekodi.State) -> list[tuple[int | None, str]]:
    """Give what the export's progress dialog showed.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(percent, message)`` per update of the one dialog.
    """
    (dialog,) = kodi.progress
    return [(update.percent, update.message) for update in dialog.updates]


def test_progress_is_one_writing_stage_counting_pictures_and_albums_written(
    library_db: sqlite3.Connection, dest: Path, kodi: fakekodi.State
) -> None:
    """Progress is one "Writing" stage counting the records written, one advance per record.

    Its total is the pictures plus the exported albums; the damaged album is not counted.

    Catches: a total of files or of every album, a missing or extra advance, a second stage.

    Args:
        library_db: A library connection.
        dest: The export folder.
        kodi: The fake Kodi state.
    """
    library_builder.add_records(library_db, record("/m/P/a.jpg"), record("/m/P/b.jpg"))
    _album(library_db, ID_A, "가족 여행")
    _album(library_db, ID_B, "망가진 앨범", "smart")

    _export(f"{dest}/")

    assert _export_dialog(kodi) == [
        (0, "Writing\n0 / 3"),
        (33, "Writing\n1 / 3"),
        (66, "Writing\n2 / 3"),
        (100, "Writing\n3 / 3"),
    ]


@pytest.mark.parametrize(
    ("picture_keys", "cancel_at_update", "shown_before_cancel"),
    [
        (["/m/P/a.jpg"], 1, "Writing\n0 / 2"),
        (["/m/P/a.jpg", "/m/P/b.jpg", "/m/P/c.jpg"], 2, "Writing\n1 / 4"),
        (["/m/P/a.jpg"], 2, "Writing\n1 / 2"),
    ],
    ids=["before-the-first-record", "at-a-picture", "at-an-album"],
)
def test_cancel_returns_none_and_leaves_no_file(
    library_db: sqlite3.Connection,
    dest: Path,
    kodi: fakekodi.State,
    picture_keys: list[str],
    cancel_at_update: int,
    shown_before_cancel: str,
) -> None:
    """Cancel returns ``None`` and leaves nothing in the folder (research R15 cancel table).

    A cancel pressed once writing starts stops before the first record; one pressed after the
    first record stops before the next, a picture or an album. No temporary file, no export file.

    Catches: no cancel check per record (in either array), a record written after the cancel
    (checking after a record instead of before it), a partial or finished file left.

    Args:
        library_db: A library connection.
        dest: The export folder.
        kodi: The fake Kodi state.
        picture_keys: The pictures; with one, the record after the first is the album.
        cancel_at_update: The dialog update after which the user has cancelled.
        shown_before_cancel: The last progress the dialog showed.
    """
    library_builder.add_records(library_db, *(record(key) for key in picture_keys))
    _album(library_db, ID_A, "가족 여행")
    kodi.cancel_progress_when = lambda updates: len(updates) >= cancel_at_update

    result = _export(f"{dest}/")

    assert result is None
    assert _files(dest) == []
    assert _export_dialog(kodi)[-1][1] == shown_before_cancel


# §1 One read transaction, nothing changed, nothing read


def test_writes_by_another_connection_during_the_export_do_not_appear(
    library_db: sqlite3.Connection, dest: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is a snapshot of the library when the export began.

    Another connection adds and deletes pictures once the export has started; the file does not
    show it.

    Catches: reading the counts, the pictures and the albums outside one read transaction.

    Args:
        library_db: A library connection, here the other writer.
        dest: The export folder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    (first, _) = library_builder.add_records(library_db, record("/m/P/a.jpg"), record("/m/P/b.jpg"))
    _album(library_db, ID_A, "가족 여행")
    real = xbmcgui.DialogProgress.update

    def write_meanwhile(self: xbmcgui.DialogProgress, percent: int, message: str = "") -> None:
        """Show the update; when the export starts writing, another writer changes the library.

        Args:
            self: The dialog.
            percent: The percentage.
            message: The text.
        """
        real(self, percent, message)
        if message.startswith("Writing\n0 /"):
            library_builder.add_records(library_db, record("/m/P/new.jpg"))
            with db.transaction(library_db):
                library_db.execute("DELETE FROM picture WHERE id = ?", (first,))

    monkeypatch.setattr(xbmcgui.DialogProgress, "update", write_meanwhile)

    result = _export(f"{dest}/")

    assert result is not None
    exported = json.loads(Path(result.path).read_text(encoding="utf-8"))
    assert [p["key"] for p in exported["pictures"]] == ["/m/P/a.jpg", "/m/P/b.jpg"]
    assert result.pictures == 2


def test_export_changes_nothing_in_the_library(library_db: sqlite3.Connection, dest: Path) -> None:
    """The library is the same before and after, with no write job recorded.

    Catches: running the export as a write job, or writing anything back.

    Args:
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(library_db, record("/m/P/a.jpg"))
    _album(library_db, ID_A, "가족 여행")
    _album(library_db, ID_B, "망가진 앨범", "smart")
    before = list(library_db.iterdump())

    _export(f"{dest}/")

    assert list(library_db.iterdump()) == before


def test_export_opens_no_picture_file_and_lists_no_folder(
    library_db: sqlite3.Connection,
    dest: Path,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the export folder is touched: no picture is opened or checked, no folder listed.

    Catches: checking or reading pictures while exporting (the contract writes records as they
    are, valid or not).

    Args:
        library_db: A library connection.
        dest: The export folder.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    scan([source.path], notify=False)
    touched: list[str] = []
    real_file = xbmcvfs.File.__init__
    real_exists = xbmcvfs.exists
    real_jsonrpc = xbmc.executeJSONRPC

    def opening(self: xbmcvfs.File, filepath: str, mode: str | None = None) -> None:
        """Open a file, noting its path.

        Args:
            self: The file.
            filepath: The path.
            mode: The mode.
        """
        touched.append(filepath)
        real_file(self, filepath, mode)

    def checking(path: str) -> bool:
        """Check a path, noting it.

        Args:
            path: The path.

        Returns:
            Whether it exists.
        """
        touched.append(path)
        return real_exists(path)

    def asking(jsonrpccommand: str) -> str:
        """Send a JSON-RPC request, noting it.

        Args:
            jsonrpccommand: The request.

        Returns:
            The answer.
        """
        touched.append(jsonrpccommand)
        return real_jsonrpc(jsonrpccommand)

    monkeypatch.setattr(xbmcvfs.File, "__init__", opening)
    monkeypatch.setattr(xbmcvfs, "exists", checking)
    monkeypatch.setattr(xbmc, "executeJSONRPC", asking)

    _export(f"{dest}/")

    assert touched
    assert [path for path in touched if not path.startswith(f"{dest}/")] == []


def test_two_exports_of_the_same_library_differ_only_in_exported_at(
    library_db: sqlite3.Connection, dest: Path, kodi: fakekodi.State
) -> None:
    """Five seconds apart, the files differ in their name and ``exported_at`` only.

    Catches: anything in the content that is not determined by the library.

    Args:
        library_db: A library connection.
        dest: The export folder.
        kodi: The fake Kodi state.
    """
    library_builder.add_records(
        library_db, record("/m/P/b.jpg"), record("/m/P/a.jpg"), record("/m/P/a.jpg", "/m")
    )
    _album(library_db, ID_B, "부산", created_at="2026-11-01 09:00:00")
    smart_id = _album(library_db, ID_A, "2024년 사진", "smart")
    _save_smart(library_db, smart_id, SMART_QUERY)
    first = _exported(dest)
    kodi.set_time(EPOCH + 5)

    second = _exported(dest)

    assert (first.pop("exported_at"), second.pop("exported_at")) == (
        "2026-11-09 21:30:00",
        "2026-11-09 21:30:05",
    )
    assert first == second
    assert _files(dest) == [FILE_NAME, "picturelib-export-20261109-213005.json"]


# §1 Credentials (constitution III)


def test_file_has_no_credentials_from_a_source_with_inline_credentials(
    library_db: sqlite3.Connection,
    dest: Path,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """A scanned SMB Source with ``user:pw@`` in its path exports identity keys only.

    Catches: any path written as Kodi reaches it (access path) instead of its identity key.

    Args:
        library_db: A library connection.
        dest: The export folder.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"2024/a.jpg": jpeg_bytes()}, kind="smb", credentials="inline")
    scan([source.path], notify=False)
    (picture_id,) = library_db.execute("SELECT id FROM picture").fetchone()
    album = _album(library_db, ID_A, "가족 여행", poster=picture_id)
    _members(
        library_db, album, (1, "picture_id", picture_id), (2, "folder_path", "smb://nas/pics1/2024")
    )

    result = _export(f"{dest}/")

    assert result is not None
    text = Path(result.path).read_text(encoding="utf-8")
    assert "smb://nas/pics1/2024/a.jpg" in text
    assert CREDENTIALS.search(text) is None


def test_log_hides_the_credentials_of_the_export_folder(
    library_db: sqlite3.Connection, tmp_path: Path, kodi: fakekodi.State
) -> None:
    """Exporting to ``smb://user:pw@nas/out/`` logs where it wrote with the credentials hidden.

    Catches: logging the folder or file as given, credentials included.

    Args:
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state.
    """
    share = tmp_path / "out"
    share.mkdir()
    kodi.add_smb_share("nas", "out", share)
    _album(library_db, ID_A, "망가진 앨범", "smart")

    result = _export("smb://user:pw@nas/out/")

    assert result is not None
    assert _files(share) == [FILE_NAME]
    logged = [message for message, _ in kodi.log]
    assert any(f"smb://<CRED>@nas/out/{FILE_NAME}" in message for message in logged)
    assert [message for message in logged if "user:pw" in message] == []


# §6 Roundtrip: export, import into an empty library, export again (T133)


def _import_file(path: str) -> None:
    """Import a file as the add-on does: check it, then merge it in an ``import`` write job.

    Args:
        path: The file.
    """
    with ui.progress() as shown:
        plan = importer.load_and_validate(path, shown)
    assert plan is not None

    def job(running: writer.WriteJob) -> object:
        """Merge inside the job.

        Args:
            running: The running job.

        Returns:
            The report.
        """
        with ui.progress() as shown:
            return importer.apply_import(running, plan, shown)

    assert writer.run_write_job("import", 30503, job) is not None


def test_roundtrip_through_an_empty_library_gives_the_same_file(
    library_db: sqlite3.Connection,
    dest: Path,
    make_source: Callable[..., Source],
    kodi: fakekodi.State,
) -> None:
    """Export, empty the library, import, export again: the same content but ``exported_at``.

    The library has a Korean path in disk spelling (NFD), the three location states, a standard
    album with each kind of member and a poster, a smart album whose definition has ``rep_date``,
    file sizes of 0 and past 4 GiB,
    a condition's own ``join``, parentheses, an ``album`` condition and a ``path`` condition (not
    checked against the Sources, PRD §7.13), and an album holding both.

    Catches: anything the import loses or changes that the export writes: a time, a location
    value, a member's order or kind, a definition's join or bracket, a poster, a Korean name.

    Args:
        library_db: A library connection.
        dest: The export folder.
        make_source: The Source builder.
        kodi: The fake Kodi state.
    """
    disk = unicodedata.normalize("NFD", "2024/서울/a.jpg")
    source = make_source({disk: b"a", "2024/b.jpg": b"b", "2023/c.mp4": b"c"})
    root = str(source.local_dir)
    a, b, c = library_builder.add_records(
        library_db,
        record(
            f"{root}/2024/서울/a.jpg",
            root,
            rel_path=disk,
            file_mtime="2024-05-03T03:00:00Z",
            taken_at="2024-05-03 11:58:21",
            orientation=6,
            width=4032,
            height=3024,
            latitude=37.5665,
            longitude=126.978,
            country="Korea, Republic of",
            city="서울",
            file_size=4_294_967_296,
        ),
        record(f"{root}/2024/b.jpg", root, latitude=-33.8688, longitude=151.2093, location_state=1),
        record(
            f"{root}/2023/c.mp4",
            root,
            added_at="2025-02-03 04:05:06",
            location_state=0,
            file_size=0,
        ),
    )
    busan = _album(library_db, ID_B, "부산", created_at="2026-11-01 09:00:00", poster=a)
    _members(library_db, busan, (1, "picture_id", a), (2, "folder_path", f"{root}/2024"))
    smart_id = _album(
        library_db, ID_A, "2024년 사진", "smart", modified_at="2026-11-04 10:00:00", poster=a
    )
    _save_smart(library_db, smart_id, SMART_QUERY)
    both = _album(library_db, ID_C, "모음", created_at="2026-11-03 09:00:00")
    _members(
        library_db,
        both,
        (1, "member_album_id", smart_id),
        (4, "picture_id", c),
        (6, "member_album_id", busan),
        (7, "picture_id", b),
    )
    first = _exported(dest)
    with db.transaction(library_db):
        library_db.execute("DELETE FROM album WHERE type <> 'system'")
        library_db.execute("DELETE FROM picture")

    _import_file(str(dest / FILE_NAME))
    kodi.set_time(EPOCH + 5)
    second = _exported(dest)

    assert len(first["pictures"]) == 3
    assert [album["public_id"] for album in first["albums"]] == [ID_B, ID_A, ID_C]
    assert second["exported_at"] == "2026-11-09 21:30:05"
    first.pop("exported_at")
    second.pop("exported_at")
    assert second == first
