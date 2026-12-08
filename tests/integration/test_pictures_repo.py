"""Tests for the picture repository ``storage/pictures.py`` (tasks T058), on a real library file.

What the repository owns (data-model §3, §6.1, PRD §7.2, §7.4.1):

- A record is one file under one owning Source (research R6): ``upsert_picture`` writes it by
  ``(source_root, identity_key)`` and derives its stored columns from its own root: parent key,
  file name, extension, folder levels, comparison keys and natural sort keys. The same file under
  nested Sources has one record per root.
- Lookups by key (every owning Source), below a folder (``identity_key`` range, whole segments), by
  owning Source, and of the records whose owning Source is no longer current (``orphaned``).
- ``delete_pictures`` removes records in the caller's transaction, with their album members:
  picture members by the foreign key, folder members left without pictures by the repository.

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import unicodedata
import uuid
from typing import Callable

import pytest
from picturelib.storage import db, pictures
from picturelib.storage.pictures import PictureRecord, StoredPicture

SEOUL_NFC = "서울"
SEOUL_NFD = unicodedata.normalize("NFD", SEOUL_NFC)
ADDED = "2023-11-14 22:13:20"


class _RollBack(Exception):
    """Raised by a test to roll its transaction back."""


def _record(
    identity_key: str,
    source_root: str = "/m/Photos",
    rel_path: str | None = None,
    **fields: object,
) -> PictureRecord:
    """Build a record below ``source_root`` with no metadata unless given.

    Args:
        identity_key: The picture's identity key.
        source_root: The owning Source root.
        rel_path: The path below the root; derived from the key when ``None``.
        **fields: Other ``PictureRecord`` fields to set.

    Returns:
        The record.
    """
    values: dict[str, object] = {
        "identity_key": identity_key,
        "source_root": source_root,
        "rel_path": identity_key[len(source_root) + 1 :] if rel_path is None else rel_path,
        "media_type": "image",
        "added_at": ADDED,
        "file_mtime": "2024-05-03 11:58:21",
        "taken_at": None,
        "orientation": None,
        "width": None,
        "height": None,
        "latitude": None,
        "longitude": None,
        "country": None,
        "city": None,
        "location_state": 2,
        "file_size": None,
    }
    values.update(fields)
    return PictureRecord(**values)  # type: ignore[arg-type]


def _add(conn: sqlite3.Connection, *records: PictureRecord) -> list[int]:
    """Upsert records in one transaction.

    Args:
        conn: A library connection.
        *records: The records.

    Returns:
        Their IDs, in order.
    """
    with db.transaction(conn):
        for record in records:
            pictures.upsert_picture(conn, record)
    query = "SELECT id FROM picture WHERE source_root = ? AND identity_key = ?"
    pairs = [(record.source_root, record.identity_key) for record in records]
    return [conn.execute(query, pair).fetchone()[0] for pair in pairs]


def _row(
    conn: sqlite3.Connection, identity_key: str, columns: str, source_root: str = "/m/Photos"
) -> dict[str, object]:
    """Read some columns of one record.

    Args:
        conn: A library connection.
        identity_key: The record's key.
        columns: Comma-separated column names (a literal of the test).
        source_root: The record's owning Source root.

    Returns:
        The values by column name.
    """
    cursor = conn.execute(
        f"SELECT {columns} FROM picture WHERE source_root = ? AND identity_key = ?",
        (source_root, identity_key),
    )
    names = [column[0] for column in cursor.description]
    return dict(zip(names, cursor.fetchone()))


def _album(conn: sqlite3.Connection, name: str) -> int:
    """Create a standard album.

    Args:
        conn: A library connection.
        name: The album name.

    Returns:
        The album ID.
    """
    cursor = conn.execute(
        "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
        " VALUES (?, 'standard', ?, ?, ?, ?)",
        (str(uuid.uuid4()), name, name.casefold(), ADDED, ADDED),
    )
    return int(cursor.lastrowid or 0)


def _member(conn: sqlite3.Connection, album_id: int, position: int, **target: object) -> None:
    """Add one member to a standard album.

    Args:
        conn: A library connection.
        album_id: The album.
        position: The member's position.
        **target: ``picture_id``, ``folder_path`` or ``member_album_id``.
    """
    ((column, value),) = target.items()
    conn.execute(
        f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
        (album_id, position, value),
    )


def _members(conn: sqlite3.Connection, album_id: int) -> list[tuple[object, ...]]:
    """List an album's members.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        ``(position, picture_id, folder_path, member_album_id)`` by position.
    """
    return conn.execute(
        "SELECT position, picture_id, folder_path, member_album_id FROM album_member"
        " WHERE album_id = ? ORDER BY position",
        (album_id,),
    ).fetchall()


# --- upsert_picture -----------------------------------------------------------------------------


def test_upsert_stores_the_record_with_its_derived_columns(library_db: sqlite3.Connection) -> None:
    """Parent key, file name, lower-case extension and folder levels come from the paths.

    Args:
        library_db: A library connection.
    """
    key = "smb://nas/Photos/2024/Trip/IMG_1.JPG"
    _add(library_db, _record(key, "smb://nas/Photos", taken_at="2024-05-03 11:58:21", width=4))

    columns = (
        "source_root, rel_path, parent_key, file_name, extension, media_type, added_at,"
        " file_mtime, folder1, folder2, folder3, folder4, folder5, last_folder, taken_at, width"
    )
    assert _row(library_db, key, columns, "smb://nas/Photos") == {
        "source_root": "smb://nas/Photos",
        "rel_path": "2024/Trip/IMG_1.JPG",
        "parent_key": "smb://nas/Photos/2024/Trip",
        "file_name": "IMG_1.JPG",
        "extension": ".jpg",
        "media_type": "image",
        "added_at": ADDED,
        "file_mtime": "2024-05-03 11:58:21",
        "folder1": "Photos",
        "folder2": "2024",
        "folder3": "Trip",
        "folder4": None,
        "folder5": None,
        "last_folder": "Trip",
        "taken_at": "2024-05-03 11:58:21",
        "width": 4,
    }


def test_upsert_keeps_disk_notation_and_compares_in_nfc_case_folded(
    library_db: sqlite3.Connection,
) -> None:
    """NFD folder and file names stay as on disk; the ``*_cmp`` keys are NFC and case-folded.

    Args:
        library_db: A library connection.
    """
    key = f"/m/Photos/{SEOUL_NFC}/Ab.jpg"
    record = _record(key, rel_path=f"{SEOUL_NFD}/Ab.jpg", country="South Korea", city="Seoul")
    _add(library_db, record)

    columns = (
        "rel_path, file_name, folder2, folder1_cmp, folder2_cmp, folder3_cmp, last_folder_cmp,"
        " country_cmp, city_cmp"
    )
    assert _row(library_db, key, columns) == {
        "rel_path": f"{SEOUL_NFD}/Ab.jpg",
        "file_name": "Ab.jpg",
        "folder2": SEOUL_NFD,
        "folder1_cmp": "photos",
        "folder2_cmp": SEOUL_NFC,
        "folder3_cmp": None,
        "last_folder_cmp": SEOUL_NFC,
        "country_cmp": "south korea",
        "city_cmp": "seoul",
    }


def test_upsert_without_country_and_city_has_no_comparison_keys(
    library_db: sqlite3.Connection,
) -> None:
    """``country_cmp`` and ``city_cmp`` are NULL when the values are.

    Args:
        library_db: A library connection.
    """
    _add(library_db, _record("/m/Photos/a.jpg"))

    assert _row(library_db, "/m/Photos/a.jpg", "country_cmp, city_cmp") == {
        "country_cmp": None,
        "city_cmp": None,
    }


def test_upsert_of_a_known_key_updates_the_same_record_and_keeps_added_at(
    library_db: sqlite3.Connection,
) -> None:
    """A second upsert of a key rewrites its metadata; ID and first ``added_at`` stay.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/a.jpg"
    (first_id,) = _add(library_db, _record(key, taken_at="2020-01-01 00:00:00"))

    (second_id,) = _add(
        library_db,
        _record(key, added_at="2025-01-01 00:00:00", taken_at=None, file_mtime="x", latitude=1.5),
    )

    assert second_id == first_id
    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (1,)
    assert _row(library_db, key, "added_at, taken_at, file_mtime, latitude") == {
        "added_at": ADDED,
        "taken_at": None,
        "file_mtime": "x",
        "latitude": 1.5,
    }


def test_upsert_of_a_known_key_under_another_source_root_adds_a_record(
    library_db: sqlite3.Connection,
) -> None:
    """The same file below nested Sources gets one record per root (research R6).

    Args:
        library_db: A library connection.
    """
    key = f"/m/Photos/{SEOUL_NFC}/a.jpg"

    outer_id, inner_id = _add(
        library_db,
        _record(key, rel_path=f"{SEOUL_NFD}/a.jpg"),
        _record(key, f"/m/Photos/{SEOUL_NFC}", rel_path="a.jpg"),
    )

    assert outer_id != inner_id
    rows = library_db.execute(
        "SELECT id, source_root, rel_path FROM picture WHERE identity_key = ? ORDER BY id", (key,)
    ).fetchall()
    assert rows == [
        (outer_id, "/m/Photos", f"{SEOUL_NFD}/a.jpg"),
        (inner_id, f"/m/Photos/{SEOUL_NFC}", "a.jpg"),
    ]


def test_folder_levels_of_each_record_start_at_its_own_source_root(
    library_db: sqlite3.Connection,
) -> None:
    """Folder levels count from the owning root; key-derived columns are the same (PRD §4.3).

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/2024/a.jpg"
    _add(library_db, _record(key), _record(key, "/m/Photos/trip"))

    levels = (
        "rel_path, folder1, folder2, folder3, folder4, last_folder, folder1_cmp, folder3_cmp,"
        " last_folder_cmp"
    )
    assert _row(library_db, key, levels) == {
        "rel_path": "trip/2024/a.jpg",
        "folder1": "Photos",
        "folder2": "trip",
        "folder3": "2024",
        "folder4": None,
        "last_folder": "2024",
        "folder1_cmp": "photos",
        "folder3_cmp": "2024",
        "last_folder_cmp": "2024",
    }
    assert _row(library_db, key, levels, "/m/Photos/trip") == {
        "rel_path": "2024/a.jpg",
        "folder1": "trip",
        "folder2": "2024",
        "folder3": None,
        "folder4": None,
        "last_folder": "2024",
        "folder1_cmp": "trip",
        "folder3_cmp": None,
        "last_folder_cmp": "2024",
    }
    from_key = "parent_key, file_name, path_sort, name_sort"
    assert _row(library_db, key, from_key, "/m/Photos/trip") == _row(library_db, key, from_key)
    assert _row(library_db, key, "parent_key") == {"parent_key": "/m/Photos/trip/2024"}


def test_upsert_of_one_source_record_leaves_the_other_source_record_alone(
    library_db: sqlite3.Connection,
) -> None:
    """Rewriting the record of one ``(source_root, identity_key)`` changes no other record.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    outer_id, inner_id = _add(
        library_db,
        _record(key, taken_at="2020-01-01 00:00:00"),
        _record(key, "/m/Photos/trip", taken_at="2020-01-01 00:00:00"),
    )

    again = _add(library_db, _record(key, "/m/Photos/trip", taken_at="2024-05-03 11:58:21"))

    assert again == [inner_id]
    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (2,)
    assert _row(library_db, key, "id, taken_at") == {
        "id": outer_id,
        "taken_at": "2020-01-01 00:00:00",
    }
    assert _row(library_db, key, "taken_at", "/m/Photos/trip") == {
        "taken_at": "2024-05-03 11:58:21"
    }


def test_update_rel_path_rewrites_the_disk_path_of_one_record_and_its_folders(
    library_db: sqlite3.Connection,
) -> None:
    """A folder and file now in NFD: name, folder levels and listed size follow; the rest stays.

    The same file's record under the nested Source keeps its own path.

    Args:
        library_db: A library connection.
    """
    key = f"/m/Photos/{SEOUL_NFC}/{SEOUL_NFC}.jpg"
    outer_id, inner_id = _add(
        library_db,
        _record(key, taken_at="2020-01-01 00:00:00"),
        _record(key, f"/m/Photos/{SEOUL_NFC}"),
    )

    with db.transaction(library_db):
        pictures.update_rel_path(
            library_db, "/m/Photos", key, f"{SEOUL_NFD}/{SEOUL_NFD}.jpg", 4_294_967_296
        )

    columns = (
        "id, rel_path, file_name, extension, folder1, folder2, folder3, last_folder,"
        " folder2_cmp, last_folder_cmp, added_at, file_mtime, taken_at, file_size"
    )
    assert _row(library_db, key, columns) == {
        "id": outer_id, "rel_path": f"{SEOUL_NFD}/{SEOUL_NFD}.jpg",
        "file_name": f"{SEOUL_NFD}.jpg", "extension": ".jpg", "folder1": "Photos",
        "folder2": SEOUL_NFD, "folder3": None, "last_folder": SEOUL_NFD,
        "folder2_cmp": SEOUL_NFC, "last_folder_cmp": SEOUL_NFC, "added_at": ADDED,
        "file_mtime": "2024-05-03 11:58:21", "taken_at": "2020-01-01 00:00:00",
        "file_size": 4_294_967_296,
    }  # fmt: skip
    assert _row(
        library_db, key, "id, rel_path, file_name, file_size", f"/m/Photos/{SEOUL_NFC}"
    ) == {
        "id": inner_id,
        "rel_path": f"{SEOUL_NFC}.jpg",
        "file_name": f"{SEOUL_NFC}.jpg",
        "file_size": None,
    }


def test_update_place_sets_country_city_their_keys_and_state_of_one_record(
    library_db: sqlite3.Connection,
) -> None:
    """Country and city of a coordinates-only record (PRD §7.14) and its listed size; rest stays.

    The same file's record under the nested Source keeps its own location columns.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    outer_id, _ = _add(
        library_db,
        _record(
            key, taken_at="2020-01-01 00:00:00", latitude=37.5, longitude=127.0, location_state=1
        ),
        _record(key, "/m/Photos/trip", latitude=37.5, longitude=127.0, location_state=1),
    )

    with db.transaction(library_db):
        pictures.update_place(library_db, "/m/Photos", key, "대한민국", SEOUL_NFD, 2, 0)

    columns = (
        "id, latitude, longitude, country, city, country_cmp, city_cmp, location_state, taken_at,"
        " file_size"
    )
    assert _row(library_db, key, columns) == {
        "id": outer_id, "latitude": 37.5, "longitude": 127.0, "country": "대한민국",
        "city": SEOUL_NFD, "country_cmp": "대한민국", "city_cmp": SEOUL_NFC, "location_state": 2,
        "taken_at": "2020-01-01 00:00:00", "file_size": 0,
    }  # fmt: skip
    assert _row(
        library_db, key, "country, city_cmp, location_state, file_size", "/m/Photos/trip"
    ) == {
        "country": None,
        "city_cmp": None,
        "location_state": 1,
        "file_size": None,
    }


def test_upsert_stores_the_file_size_and_a_rewrite_replaces_it(
    library_db: sqlite3.Connection,
) -> None:
    """The listed size is stored as given, past 4 GiB too; a reread stores what it lists now.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/a.mov"
    _add(library_db, _record(key, file_size=4_294_967_296))
    first = _row(library_db, key, "file_size")

    _add(library_db, _record(key, file_size=0))

    assert first == {"file_size": 4_294_967_296}
    assert _row(library_db, key, "file_size") == {"file_size": 0}


def test_update_file_size_sets_only_the_size_of_one_record(
    library_db: sqlite3.Connection,
) -> None:
    """The record's size changes; its other values and the nested Source's record stay.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    outer_id, _ = _add(
        library_db,
        _record(key, taken_at="2020-01-01 00:00:00", width=4000),
        _record(key, "/m/Photos/trip"),
    )

    with db.transaction(library_db):
        pictures.update_file_size(library_db, "/m/Photos", key, 2_345_678)

    columns = "id, rel_path, file_mtime, taken_at, width, location_state, file_size"
    assert _row(library_db, key, columns) == {
        "id": outer_id, "rel_path": "trip/a.jpg", "file_mtime": "2024-05-03 11:58:21",
        "taken_at": "2020-01-01 00:00:00", "width": 4000, "location_state": 2,
        "file_size": 2_345_678,
    }  # fmt: skip
    assert _row(library_db, key, "file_size", "/m/Photos/trip") == {"file_size": None}


def test_path_sort_orders_paths_naturally_folder_by_folder(library_db: sqlite3.Connection) -> None:
    """``ORDER BY path_sort`` is the natural path order: numbers by value, case ignored.

    Args:
        library_db: A library connection.
    """
    keys = ["/m/Photos/b/x.jpg", "/m/Photos/IMG_10.jpg", "/m/Photos/a.jpg", "/m/Photos/IMG_9.jpg"]
    _add(library_db, *(_record(key) for key in keys))

    ordered = library_db.execute("SELECT identity_key FROM picture ORDER BY path_sort").fetchall()

    assert [key for (key,) in ordered] == [
        "/m/Photos/a.jpg",
        "/m/Photos/b/x.jpg",
        "/m/Photos/IMG_9.jpg",
        "/m/Photos/IMG_10.jpg",
    ]


def test_name_sort_orders_by_file_name_then_path(library_db: sqlite3.Connection) -> None:
    """``ORDER BY name_sort`` compares file names naturally across folders, then the path.

    A number sorts before any other character (research R7), so ``a9`` < ``a10`` < ``a.jpg``.

    Args:
        library_db: A library connection.
    """
    keys = ["/m/Photos/a/B.jpg", "/m/Photos/z/a.jpg", "/m/Photos/b/B.jpg", "/m/Photos/y/a10.jpg"]
    keys.append("/m/Photos/x/a9.jpg")
    _add(library_db, *(_record(key) for key in keys))

    ordered = library_db.execute("SELECT identity_key FROM picture ORDER BY name_sort").fetchall()

    assert [key for (key,) in ordered] == [
        "/m/Photos/x/a9.jpg",
        "/m/Photos/y/a10.jpg",
        "/m/Photos/z/a.jpg",
        "/m/Photos/a/B.jpg",
        "/m/Photos/b/B.jpg",
    ]


def test_upsert_stores_quotes_and_wildcards_as_plain_text(library_db: sqlite3.Connection) -> None:
    """Keys with ``'``, ``%``, ``_`` and ``"`` are bound as values, never spliced into SQL.

    Args:
        library_db: A library connection.
    """
    key = '/m/Photos/it\'s 50%_off "x"; DROP TABLE picture;--.jpg'
    _add(library_db, _record(key))

    found = pictures.get_by_key(library_db, key)

    assert [picture.identity_key for picture in found] == [key]
    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (1,)


# --- get_by_key, keys_under, iter_by_source, orphaned -------------------------------------------


def test_get_by_key_returns_the_stored_state(library_db: sqlite3.Connection) -> None:
    """A registered key gives its ID, owning Source, path, type, listing time, location and size.

    Args:
        library_db: A library connection.
    """
    (picture_id,) = _add(
        library_db,
        _record(
            "/m/Photos/a.mp4",
            media_type="video",
            file_mtime="t",
            location_state=1,
            latitude=37.5,
            longitude=127.0,
            file_size=4_294_967_296,
        ),
    )

    assert pictures.get_by_key(library_db, "/m/Photos/a.mp4") == [
        StoredPicture(
            picture_id, "/m/Photos/a.mp4", "/m/Photos", "a.mp4", "video", "t", 1, 37.5, 127.0,
            4_294_967_296,
        )
    ]  # fmt: skip


def test_get_by_key_returns_the_record_of_every_owning_source_by_id(
    library_db: sqlite3.Connection,
) -> None:
    """A file below nested Sources gives one record per owning root, oldest record first.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    inner_id, outer_id = _add(library_db, _record(key, "/m/Photos/trip"), _record(key))
    _add(library_db, _record("/m/Photos/trip/b.jpg"))

    assert pictures.get_by_key(library_db, key) == [
        StoredPicture(
            inner_id,
            key,
            "/m/Photos/trip",
            "a.jpg",
            "image",
            "2024-05-03 11:58:21",
            2,
            None,
            None,
            None,
        ),
        StoredPicture(
            outer_id,
            key,
            "/m/Photos",
            "trip/a.jpg",
            "image",
            "2024-05-03 11:58:21",
            2,
            None,
            None,
            None,
        ),
    ]


def test_get_by_key_of_an_unknown_key_is_empty(library_db: sqlite3.Connection) -> None:
    """An unregistered key (here: another case) gives no record.

    Args:
        library_db: A library connection.
    """
    _add(library_db, _record("/m/Photos/a.jpg"))

    assert pictures.get_by_key(library_db, "/m/Photos/A.jpg") == []


def test_keys_under_finds_everything_below_a_folder_by_whole_segments(
    library_db: sqlite3.Connection,
) -> None:
    """Records below the folder at any depth; not siblings, not the exclusive bound ``Photos0``.

    Args:
        library_db: A library connection.
    """
    keys = [
        "/m/Photos/a.jpg",
        "/m/Photos/sub/deep/b.jpg",
        "/m/Photos2/c.jpg",
        "/m/Photos-x/d.jpg",
        "/m/Photos0/e.jpg",
        "/m/Photos0",
        "/m/Photos.jpg",
    ]
    _add(library_db, *(_record(key, source_root="/m") for key in keys))

    found = pictures.keys_under(library_db, "/m/Photos")

    assert sorted(found) == [("/m", "/m/Photos/a.jpg"), ("/m", "/m/Photos/sub/deep/b.jpg")]
    assert found[("/m", "/m/Photos/a.jpg")].rel_path == "Photos/a.jpg"


def test_keys_under_gives_the_record_of_every_owning_source_of_a_file(
    library_db: sqlite3.Connection,
) -> None:
    """A file below nested Sources has a record per root; none of them is dropped (research R6).

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    inner_id, outer_id = _add(library_db, _record(key, "/m/Photos/trip"), _record(key))

    found = pictures.keys_under(library_db, "/m/Photos/trip")

    assert found == {
        ("/m/Photos/trip", key): StoredPicture(
            inner_id,
            key,
            "/m/Photos/trip",
            "a.jpg",
            "image",
            "2024-05-03 11:58:21",
            2,
            None,
            None,
            None,
        ),
        ("/m/Photos", key): StoredPicture(
            outer_id,
            key,
            "/m/Photos",
            "trip/a.jpg",
            "image",
            "2024-05-03 11:58:21",
            2,
            None,
            None,
            None,
        ),
    }


def test_keys_under_treats_wildcards_in_the_folder_as_plain_text(
    library_db: sqlite3.Connection,
) -> None:
    """``%`` and ``_`` in the folder key are not LIKE wildcards.

    Args:
        library_db: A library connection.
    """
    keys = ["/m/50%_off/a.jpg", "/m/50xyoff/b.jpg"]
    _add(library_db, *(_record(key, source_root="/m") for key in keys))

    assert list(pictures.keys_under(library_db, "/m/50%_off")) == [("/m", "/m/50%_off/a.jpg")]


def test_keys_under_an_empty_folder_is_empty(library_db: sqlite3.Connection) -> None:
    """A folder with no registered picture gives an empty mapping.

    Args:
        library_db: A library connection.
    """
    _add(library_db, _record("/m/Photos/a.jpg"))

    assert pictures.keys_under(library_db, "/m/Other") == {}


def test_iter_by_source_lists_only_records_owned_by_that_root(
    library_db: sqlite3.Connection,
) -> None:
    """Records whose ``source_root`` is the root, by key; a nested Source's own records are not.

    ``trip/c.jpg`` is below both roots: the outer root lists its own record of it.

    Args:
        library_db: A library connection.
    """
    _add(
        library_db,
        _record("/m/Photos/b.jpg"),
        _record("/m/Photos/trip/c.jpg", source_root="/m/Photos/trip"),
        _record("/m/Photos/trip/c.jpg"),
        _record("/m/Photos/trip/d.jpg", source_root="/m/Photos/trip"),
        _record("/m/Photos/a.jpg"),
    )

    outer = list(pictures.iter_by_source(library_db, "/m/Photos"))
    inner = list(pictures.iter_by_source(library_db, "/m/Photos/trip"))

    assert [(p.identity_key, p.source_root, p.rel_path) for p in outer] == [
        ("/m/Photos/a.jpg", "/m/Photos", "a.jpg"),
        ("/m/Photos/b.jpg", "/m/Photos", "b.jpg"),
        ("/m/Photos/trip/c.jpg", "/m/Photos", "trip/c.jpg"),
    ]
    assert [(p.identity_key, p.source_root, p.rel_path) for p in inner] == [
        ("/m/Photos/trip/c.jpg", "/m/Photos/trip", "c.jpg"),
        ("/m/Photos/trip/d.jpg", "/m/Photos/trip", "d.jpg"),
    ]


@pytest.mark.parametrize(
    ("root", "want"),
    [
        pytest.param("smb://nas/photos", True, id="owns-a-record"),
        pytest.param("/m/Photos/trip", True, id="nested-root-owning-its-record"),
        pytest.param("/m/Photos", False, id="outer-root-without-own-record"),
        pytest.param("smb://nas/photos2", False, id="sibling-sharing-a-prefix"),
        pytest.param("smb://nas", False, id="parent-of-a-root"),
        pytest.param("/m/" + SEOUL_NFC, False, id="unknown-cjk-root"),
    ],
)
def test_has_records_tells_whether_a_root_owns_a_record(
    library_db: sqlite3.Connection, root: str, want: bool
) -> None:
    """Only records whose ``source_root`` is exactly the root count.

    ``trip/c.jpg`` has a record of the nested root only, so the outer root owns none.

    Args:
        library_db: A library connection.
        root: The root's identity key.
        want: Hand-derived answer.
    """
    _add(
        library_db,
        _record("smb://nas/photos/a.jpg", source_root="smb://nas/photos"),
        _record("/m/Photos/trip/c.jpg", source_root="/m/Photos/trip"),
    )

    assert pictures.has_records(library_db, root) is want


def test_empty_library_has_no_records_of_any_root(library_db: sqlite3.Connection) -> None:
    """With no picture at all no root owns a record.

    Args:
        library_db: A library connection.
    """
    assert pictures.has_records(library_db, "smb://nas/photos") is False


def _orphaned_pairs(conn: sqlite3.Connection, roots: list[str]) -> list[tuple[str, str]]:
    """List the orphaned records as ``(source_root, identity_key)``.

    Args:
        conn: A library connection.
        roots: The current Source roots.

    Returns:
        The pairs, in the order ``orphaned`` gives them.
    """
    return [(p.source_root, p.identity_key) for p in pictures.orphaned(conn, roots)]


def test_orphaned_lists_records_whose_owning_source_is_gone(
    library_db: sqlite3.Connection,
) -> None:
    """After a nested Source is removed only its records are orphaned (PRD §7.4.1, research R6).

    The outer record of the same file stays current; the result is ordered by root, then key.

    Args:
        library_db: A library connection.
    """
    _add(
        library_db,
        _record("/m/Photos/trip/a.jpg"),
        _record("/m/Photos/trip/b.jpg", "/m/Photos/trip"),
        _record("/m/Photos/trip/a.jpg", "/m/Photos/trip"),
        _record("/m/Old/x.jpg", "/m/Old"),
        _record("/m/Photos/c.jpg"),
    )

    assert _orphaned_pairs(library_db, ["/m/Photos"]) == [
        ("/m/Old", "/m/Old/x.jpg"),
        ("/m/Photos/trip", "/m/Photos/trip/a.jpg"),
        ("/m/Photos/trip", "/m/Photos/trip/b.jpg"),
    ]


def test_orphaned_with_every_root_current_is_empty(library_db: sqlite3.Connection) -> None:
    """No record is orphaned while every owning root is a current Source.

    Args:
        library_db: A library connection.
    """
    _add(
        library_db,
        _record("/m/Photos/trip/a.jpg"),
        _record("/m/Photos/trip/a.jpg", "/m/Photos/trip"),
    )

    assert _orphaned_pairs(library_db, ["/m/Photos/trip", "/m/Other", "/m/Photos"]) == []


def test_orphaned_without_current_sources_is_every_record(library_db: sqlite3.Connection) -> None:
    """With no Source left, every record is orphaned.

    Args:
        library_db: A library connection.
    """
    _add(library_db, _record("/m/Photos/a.jpg"), _record("/m/Photos/a.jpg", "/m"))

    assert _orphaned_pairs(library_db, []) == [
        ("/m", "/m/Photos/a.jpg"),
        ("/m/Photos", "/m/Photos/a.jpg"),
    ]


def test_orphaned_compares_roots_exactly(library_db: sqlite3.Connection) -> None:
    """Roots match as whole values: no prefix, case folding, normal form or wildcard matching.

    Args:
        library_db: A library connection.
    """
    roots = [f"/m/{SEOUL_NFC}", "/m/Photos", "/m/50%_off", "/m/it's"]
    _add(library_db, *(_record(f"{root}/a.jpg", root) for root in roots))

    current = [f"/m/{SEOUL_NFD}", "/m/Photo", "/m/photos", "/m/50xyoff", "/m/it's"]
    assert _orphaned_pairs(library_db, current) == [
        ("/m/50%_off", "/m/50%_off/a.jpg"),
        ("/m/Photos", "/m/Photos/a.jpg"),
        (f"/m/{SEOUL_NFC}", f"/m/{SEOUL_NFC}/a.jpg"),
    ]


# --- delete_pictures ----------------------------------------------------------------------------


def test_delete_removes_records_and_their_members_and_clears_the_poster(
    library_db: sqlite3.Connection,
) -> None:
    """Picture members go (FK), emptied folder members go, the poster is cleared; others stay.

    ``trip`` keeps ``b.jpg``, so its folder member stays; ``trip/day1`` has nothing left.

    Args:
        library_db: A library connection.
    """
    a_id, b_id = _add(
        library_db, _record("/m/Photos/trip/day1/a.jpg"), _record("/m/Photos/trip/b.jpg")
    )
    with db.transaction(library_db):
        album = _album(library_db, "Trip")
        other = _album(library_db, "Other")
        _member(library_db, album, 1, picture_id=a_id)
        _member(library_db, album, 2, folder_path="/m/Photos/trip")
        _member(library_db, album, 3, folder_path="/m/Photos/trip/day1")
        _member(library_db, album, 4, member_album_id=other)
        _member(library_db, album, 5, picture_id=b_id)
        _member(library_db, other, 1, folder_path="/m/Photos/trip/day1")
        library_db.execute("UPDATE album SET poster_picture_id = ? WHERE id = ?", (a_id, album))

    with db.transaction(library_db):
        removed = pictures.delete_pictures(library_db, [a_id])

    assert removed == {album: 2, other: 1}
    assert _members(library_db, album) == [
        (2, None, "/m/Photos/trip", None),
        (4, None, None, other),
        (5, b_id, None, None),
    ]
    assert _members(library_db, other) == []
    poster = library_db.execute("SELECT poster_picture_id FROM album WHERE id = ?", (album,))
    assert poster.fetchone() == (None,)
    assert [key for (key,) in library_db.execute("SELECT identity_key FROM picture")] == [
        "/m/Photos/trip/b.jpg"
    ]


def test_delete_leaves_the_same_files_record_of_another_source(
    library_db: sqlite3.Connection,
) -> None:
    """Deleting the nested Source's record keeps the outer Source's record of that file.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    outer_id, inner_id = _add(library_db, _record(key), _record(key, "/m/Photos/trip"))

    with db.transaction(library_db):
        pictures.delete_pictures(library_db, [inner_id])

    assert pictures.get_by_key(library_db, key) == [
        StoredPicture(
            outer_id,
            key,
            "/m/Photos",
            "trip/a.jpg",
            "image",
            "2024-05-03 11:58:21",
            2,
            None,
            None,
            None,
        )
    ]


def test_delete_drops_members_of_the_deleted_record_without_moving_them(
    library_db: sqlite3.Connection,
) -> None:
    """A picture member goes with its record, though another record of the file stays (§7.4.1).

    The member is not moved to the surviving record. The folder member stays: the folder still
    holds a registered record. Members of the surviving record are untouched.

    Args:
        library_db: A library connection.
    """
    key = "/m/Photos/trip/a.jpg"
    outer_id, inner_id = _add(library_db, _record(key), _record(key, "/m/Photos/trip"))
    with db.transaction(library_db):
        album = _album(library_db, "Trip")
        other = _album(library_db, "Other")
        _member(library_db, album, 1, picture_id=inner_id)
        _member(library_db, album, 2, folder_path="/m/Photos/trip")
        _member(library_db, other, 1, picture_id=outer_id)

    with db.transaction(library_db):
        removed = pictures.delete_pictures(library_db, [inner_id])

    assert removed == {album: 1}
    assert _members(library_db, album) == [(2, None, "/m/Photos/trip", None)]
    assert _members(library_db, other) == [(1, outer_id, None, None)]


def test_delete_leaves_folder_members_it_did_not_empty(library_db: sqlite3.Connection) -> None:
    """A folder member that held none of the deleted pictures is neither deleted nor counted.

    Args:
        library_db: A library connection.
    """
    (a_id,) = _add(library_db, _record("/m/Photos/a/x.jpg"))
    with db.transaction(library_db):
        album = _album(library_db, "Trip")
        _member(library_db, album, 1, folder_path="/m/Photos/empty")
        _member(library_db, album, 2, folder_path="/m/Photos/a2")

    with db.transaction(library_db):
        removed = pictures.delete_pictures(library_db, [a_id])

    assert removed == {}
    assert _members(library_db, album) == [
        (1, None, "/m/Photos/empty", None),
        (2, None, "/m/Photos/a2", None),
    ]


def test_delete_of_no_ids_changes_nothing(library_db: sqlite3.Connection) -> None:
    """An empty ID list deletes nothing and reports no album.

    Args:
        library_db: A library connection.
    """
    _add(library_db, _record("/m/Photos/a.jpg"))

    with db.transaction(library_db):
        removed = pictures.delete_pictures(library_db, [])

    assert removed == {}
    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (1,)


def test_delete_of_more_ids_than_sqlite_binds_at_once(library_db: sqlite3.Connection) -> None:
    """1,200 IDs (above SQLite 3.31's 999 bound parameters) are all deleted with their members.

    Args:
        library_db: A library connection.
    """
    keys = [f"/m/Photos/{index:04d}.jpg" for index in range(1200)]
    ids = _add(library_db, *(_record(key) for key in keys))
    with db.transaction(library_db):
        album = _album(library_db, "All")
        for position, picture_id in enumerate(ids):
            _member(library_db, album, position, picture_id=picture_id)

    with db.transaction(library_db):
        removed = pictures.delete_pictures(library_db, ids)

    assert removed == {album: 1200}
    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (0,)


LINEAR_N = 400  # records of the smaller deletion; the larger one deletes twice as many
LINEAR_LIMIT = 2.6  # steps(2N) / steps(N): linear (with log-depth lookups) stays near 2, N² near 4


def _vm_steps(conn: sqlite3.Connection, ids: list[int]) -> int:
    """Delete records in one transaction and count the SQLite VM steps it took.

    The progress handler runs every 100 VM instructions, so the count is machine independent.

    Args:
        conn: A library connection.
        ids: The records to delete.

    Returns:
        Progress handler calls during ``delete_pictures``.
    """
    calls = [0]

    def tick() -> int:
        """Count one call and let SQLite go on.

        Returns:
            0, so the statement is not interrupted.
        """
        calls[0] += 1
        return 0

    with db.transaction(conn):
        conn.set_progress_handler(tick, 100)
        try:
            pictures.delete_pictures(conn, ids)
        finally:
            conn.set_progress_handler(None, 100)
    return calls[0]


def _picture_member_steps(conn: sqlite3.Connection, count: int) -> int:
    """Count the steps to delete ``count`` records that are each a picture member of an album.

    Args:
        conn: A library connection.
        count: How many records.

    Returns:
        The VM steps of the deletion.
    """
    ids = _add(conn, *(_record(f"/m/Photos/n{count}/{index:05d}.jpg") for index in range(count)))
    with db.transaction(conn):
        album = _album(conn, f"사진 {count}")
        for position, picture_id in enumerate(ids):
            _member(conn, album, position, picture_id=picture_id)
    steps = _vm_steps(conn, ids)
    assert conn.execute("SELECT count(*) FROM album_member").fetchone() == (0,)
    return steps


def _folder_member_steps(conn: sqlite3.Connection, count: int) -> int:
    """Count the steps to delete ``count`` records, each the only one in a folder member.

    Args:
        conn: A library connection.
        count: How many records and folders.

    Returns:
        The VM steps of the deletion.
    """
    folders = [f"/m/Photos/n{count}/폴더{index:05d}" for index in range(count)]
    ids = _add(conn, *(_record(f"{folder}/a.jpg") for folder in folders))
    with db.transaction(conn):
        album = _album(conn, f"폴더 {count}")
        for position, folder in enumerate(folders):
            _member(conn, album, position, folder_path=folder)
    steps = _vm_steps(conn, ids)
    assert conn.execute("SELECT count(*) FROM album_member").fetchone() == (0,)
    return steps


@pytest.mark.parametrize(
    "measure",
    [
        pytest.param(_picture_member_steps, id="picture-members"),
        pytest.param(_folder_member_steps, id="folder-members"),
    ],
)
def test_deleting_album_members_takes_linear_work(
    library_db: sqlite3.Connection, measure: Callable[[sqlite3.Connection, int], int]
) -> None:
    """Deleting twice the records takes about twice the VM steps, not four times (T267).

    The smaller deletion empties ``picture`` and ``album_member`` again, so the larger one does
    not see its rows.

    Args:
        library_db: A library connection.
        measure: Builds the records and members, deletes them and counts the steps.
    """
    small = measure(library_db, LINEAR_N)
    large = measure(library_db, 2 * LINEAR_N)

    assert large / small < LINEAR_LIMIT, (small, large)


def test_delete_is_undone_with_the_callers_transaction(library_db: sqlite3.Connection) -> None:
    """The deletion commits with the caller: a rollback brings records and members back.

    This is what the deletion summary relies on (tasks T061): run the deletion, then roll back.

    Args:
        library_db: A library connection.
    """
    (a_id,) = _add(library_db, _record("/m/Photos/a.jpg"))
    with db.transaction(library_db):
        album = _album(library_db, "Trip")
        _member(library_db, album, 1, picture_id=a_id)
        _member(library_db, album, 2, folder_path="/m/Photos")

    with pytest.raises(_RollBack), db.transaction(library_db):
        assert pictures.delete_pictures(library_db, [a_id]) == {album: 2}
        raise _RollBack

    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (1,)
    assert _members(library_db, album) == [(1, a_id, None, None), (2, None, "/m/Photos", None)]
