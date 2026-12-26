"""Tests for schema version 1 (tasks T025, data-model §3, §4, PRD §7.6).

Constraints are checked by real INSERT, UPDATE and DELETE statements on a library created by
``db.open_at``: a broken rule must raise ``sqlite3.IntegrityError``, an allowed row must go in.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Iterator

import fakekodi
import pytest
from picturelib.storage import db

CREATED = "2023-11-14 22:13:20"  # 1_700_000_000 in UTC
STAMP = "2024-01-02 03:04:05"


@pytest.fixture
def conn(tmp_path: Path, kodi: fakekodi.State) -> Iterator[sqlite3.Connection]:
    """Create a fresh library at a known moment (UTC, epoch 1 700 000 000).

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and timezone).

    Yields:
        The open connection; closed after the test.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(1_700_000_000)
    connection = db.open_at(str(tmp_path / "MyPictures.db"))
    yield connection
    connection.close()


def _insert(conn: sqlite3.Connection, table: str, row: dict[str, object]) -> int:
    """Insert one row with the given columns.

    Args:
        conn: The library.
        table: The table name.
        row: Column name to value.

    Returns:
        The new row's rowid.
    """
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    cursor = conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _picture(conn: sqlite3.Connection, name: str = "a.jpg", **columns: object) -> int:
    """Insert a valid picture under ``/pics``, with some columns overridden.

    Args:
        conn: The library.
        name: The file name; also makes the identity key unique.
        **columns: Columns to set instead of the defaults.

    Returns:
        The picture ID.
    """
    row: dict[str, object] = {
        "identity_key": f"/pics/{name}",
        "source_root": "/pics",
        "rel_path": name,
        "parent_key": "/pics",
        "file_name": name,
        "extension": ".jpg",
        "media_type": "image",
        "added_at": STAMP,
        "last_folder": "pics",
        "last_folder_cmp": "pics",
        "path_sort": f"pics\x01{name}",
        "name_sort": name,
        "location_state": 0,
    }
    row.update(columns)
    return _insert(conn, "picture", row)


def _album(conn: sqlite3.Connection, kind: str, name: str | None = None, **columns: object) -> int:
    """Insert a valid album of a type, with some columns overridden.

    Args:
        conn: The library.
        kind: ``"system"``, ``"standard"`` or ``"smart"``.
        name: The user album name; its ``name_key`` is its casefold. ``None`` for system albums.
        **columns: Columns to set instead of the defaults.

    Returns:
        The album ID.
    """
    row: dict[str, object] = {
        "public_id": f"system.test-{uuid.uuid4()}" if kind == "system" else str(uuid.uuid4()),
        "type": kind,
        "name": name,
        "name_key": None if name is None else name.casefold(),
        "created_at": STAMP,
        "modified_at": STAMP,
        "system_def_version": 1 if kind == "system" else None,
    }
    row.update(columns)
    return _insert(conn, "album", row)


def _smart(conn: sqlite3.Connection, **columns: object) -> int:
    """Insert a smart album with its definition row.

    Args:
        conn: The library.
        **columns: ``smart_album`` columns to set besides ``album_id``.

    Returns:
        The album ID.
    """
    album_id = _album(conn, "smart", f"smart {uuid.uuid4()}")
    _insert(conn, "smart_album", {"album_id": album_id, **columns})
    return album_id


def _category(conn: sqlite3.Connection, album_id: int, category: str, **columns: object) -> None:
    """Insert one category row of a smart album, at its fixed position.

    Args:
        conn: The library.
        album_id: The smart album.
        category: The category name.
        **columns: Columns to set instead of the defaults.
    """
    positions = {"media": 0, "date": 1, "place": 2, "folder": 3, "album": 4, "path": 5}
    row: dict[str, object] = {
        "album_id": album_id,
        "category": category,
        "position": positions.get(category, 0),
        "joiner": "and",
        "open_parens": 0,
        "close_parens": 0,
    }
    row.update(columns)
    _insert(conn, "smart_category", row)


def _member(conn: sqlite3.Connection, album_id: int, position: int, **member: object) -> None:
    """Insert one standard album member.

    Args:
        conn: The library.
        album_id: The album that gets the member.
        position: The member's position.
        **member: ``picture_id``, ``folder_path`` and/or ``member_album_id``.
    """
    _insert(conn, "album_member", {"album_id": album_id, "position": position, **member})


def _indexed_columns(conn: sqlite3.Connection, table: str) -> set[tuple[str, ...]]:
    """List the column tuples a table has indexes on (primary keys and UNIQUE included).

    Args:
        conn: The library.
        table: The table name.

    Returns:
        One tuple of column names per index.
    """
    found = set()
    for index in conn.execute(f"PRAGMA index_list({table})").fetchall():
        info = conn.execute(f"PRAGMA index_info({index[1]})").fetchall()
        found.add(tuple(column[2] for column in info))
    return found


def test_all_tables_exist(conn: sqlite3.Connection) -> None:
    """A new library has exactly the nine tables of data-model §3 (``folder_art`` by version 8).

    Args:
        conn: The library.
    """
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()

    assert {name for (name,) in rows} == {
        "picture",
        "album",
        "album_member",
        "smart_album",
        "smart_category",
        "smart_condition",
        "exclusion_path",
        "folder_art",
        "write_job",
    }


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (
            "picture",
            {
                ("source_root", "identity_key"),
                ("identity_key",),
                ("source_root",),
                ("parent_key",),
                ("path_sort",),
                ("media_type", "rep_date"),
                ("added_at",),
                ("taken_at",),
                ("folder1_cmp",),
                ("folder2_cmp",),
                ("folder3_cmp",),
                ("folder4_cmp",),
                ("folder5_cmp",),
                ("last_folder_cmp",),
                ("country_cmp", "city_cmp"),
            },
        ),
        ("album", {("public_id",), ("name_key",)}),
        (
            "album_member",
            {
                ("album_id", "position"),
                ("album_id", "picture_id"),
                ("album_id", "folder_path"),
                ("album_id", "member_album_id"),
                ("picture_id",),  # schema version 5 (T267)
                ("folder_path",),  # schema version 5 (T267)
            },
        ),
        ("smart_album", set()),
        ("smart_category", {("album_id", "category")}),
        ("smart_condition", set()),
        ("exclusion_path", {("identity_key",)}),
        ("write_job", {("status", "id")}),
    ],
)
def test_indexes_exist(
    conn: sqlite3.Connection, table: str, expected: set[tuple[str, ...]]
) -> None:
    """Each table has the keys, UNIQUE constraints and indexes data-model §3 lists.

    Args:
        conn: The library.
        table: The table.
        expected: Its indexed column tuples.
    """
    assert _indexed_columns(conn, table) == expected


def test_same_file_has_one_record_per_owning_source(conn: sqlite3.Connection) -> None:
    """A file below nested Sources gets a record under each root (data-model §3, research R6).

    Args:
        conn: The library.
    """
    key = "/pics/서울/a.jpg"
    _picture(conn, identity_key=key, source_root="/pics", rel_path="서울/a.jpg")
    _picture(conn, identity_key=key, source_root="/pics/서울", rel_path="a.jpg")

    rows = conn.execute(
        "SELECT source_root, rel_path FROM picture WHERE identity_key = ? ORDER BY id", (key,)
    ).fetchall()
    assert rows == [("/pics", "서울/a.jpg"), ("/pics/서울", "a.jpg")]


def test_same_file_twice_under_one_source_is_refused(conn: sqlite3.Connection) -> None:
    """``(source_root, identity_key)`` is unique: one record per file and owning Source.

    Args:
        conn: The library.
    """
    _picture(conn, "a.jpg")

    with pytest.raises(sqlite3.IntegrityError):
        _picture(conn, "a.jpg")


@pytest.mark.parametrize(
    ("taken_at", "rep_date"),
    [(None, STAMP), ("2020-05-06 07:08:09", "2020-05-06 07:08:09")],
)
def test_rep_date_is_taken_at_else_added_at(
    conn: sqlite3.Connection, taken_at: str | None, rep_date: str
) -> None:
    """Without a file time, ``rep_date`` is the valid ``taken_at``, else ``added_at`` (T269).

    Args:
        conn: The library.
        taken_at: The capture time, or ``None``.
        rep_date: The expected representative date.
    """
    picture_id = _picture(conn, taken_at=taken_at)

    row = conn.execute("SELECT rep_date FROM picture WHERE id = ?", (picture_id,)).fetchone()

    assert row == (rep_date,)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("media_type", "audio"),
        ("location_state", 3),
        ("location_state", -1),
        ("orientation", 0),
        ("orientation", 9),
        ("width", 0),
        ("height", 0),
        ("latitude", 90.5),
        ("latitude", -90.5),
        ("longitude", 180.5),
        ("longitude", -180.5),
    ],
)
def test_picture_checks_reject(conn: sqlite3.Connection, column: str, value: object) -> None:
    """Out-of-range picture values are refused.

    Args:
        conn: The library.
        column: The column to set.
        value: The bad value.
    """
    with pytest.raises(sqlite3.IntegrityError):
        _picture(conn, "a.jpg", **{column: value})


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("media_type", "video"),
        ("location_state", 1),
        ("location_state", 2),
        ("orientation", 1),
        ("orientation", 8),
        ("width", 1),
        ("height", 1),
        ("latitude", 90.0),
        ("latitude", -90.0),
        ("longitude", 180.0),
        ("longitude", -180.0),
    ],
)
def test_picture_checks_accept_boundaries(
    conn: sqlite3.Connection, column: str, value: object
) -> None:
    """Values at the edges of the allowed ranges are stored.

    Args:
        conn: The library.
        column: The column to set.
        value: The edge value.
    """
    picture_id = _picture(conn, "a.jpg", **{column: value})

    stored = conn.execute(f"SELECT {column} FROM picture WHERE id = ?", (picture_id,)).fetchone()
    assert stored == (value,)


@pytest.mark.parametrize(
    "row",
    [
        {"type": "system", "name": "x", "name_key": "x", "system_def_version": 1},
        {"type": "standard", "name": None, "name_key": None},
        {"type": "smart", "name": None, "name_key": None},
        {"type": "standard", "name": "Trip", "name_key": None},
        {"type": "system", "name": None, "name_key": "x", "system_def_version": 1},
        {"type": "system", "name": None, "name_key": None, "system_def_version": None},
        {"type": "folder", "name": "x", "name_key": "x"},
    ],
)
def test_album_checks_reject(conn: sqlite3.Connection, row: dict[str, object]) -> None:
    """System albums have no name and a definition version; user albums a name and a name key.

    Args:
        conn: The library.
        row: Album columns that break a rule.
    """
    album: dict[str, object] = {
        "public_id": str(uuid.uuid4()),
        "created_at": STAMP,
        "modified_at": STAMP,
        "system_def_version": None,
    }
    album.update(row)

    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, "album", album)


@pytest.mark.parametrize("kind", ["standard", "smart"])
def test_user_album_name_round_trips(conn: sqlite3.Connection, kind: str) -> None:
    """A Korean name with an emoji is stored and read back unchanged.

    Args:
        conn: The library.
        kind: The user album type.
    """
    album_id = _album(conn, kind, "가족 여행 🎉 2024")

    row = conn.execute("SELECT name, name_key FROM album WHERE id = ?", (album_id,)).fetchone()

    assert row == ("가족 여행 🎉 2024", "가족 여행 🎉 2024")


def test_user_album_name_key_is_unique(conn: sqlite3.Connection) -> None:
    """Two user albums cannot share a name key.

    Args:
        conn: The library.
    """
    _album(conn, "standard", "Trip")

    with pytest.raises(sqlite3.IntegrityError):
        _album(conn, "smart", "TRIP")


def test_name_key_index_is_partial(conn: sqlite3.Connection) -> None:
    """The ``name_key`` UNIQUE index covers only rows that have a key.

    Args:
        conn: The library.
    """
    indexes = conn.execute("PRAGMA index_list(album)").fetchall()

    partial = [
        index
        for index in indexes
        if _index_columns(conn, index[1]) == ("name_key",) and index[2] == 1 and index[4] == 1
    ]
    assert len(partial) == 1


def _index_columns(conn: sqlite3.Connection, index: str) -> tuple[str, ...]:
    """List the columns of one index.

    Args:
        conn: The library.
        index: The index name.

    Returns:
        Its column names in order.
    """
    return tuple(row[2] for row in conn.execute(f"PRAGMA index_info({index})").fetchall())


@pytest.mark.parametrize(
    "member",
    [
        {},
        {"picture_id": "P", "folder_path": "/pics"},
        {"picture_id": "P", "member_album_id": "A"},
        {"folder_path": "/pics", "member_album_id": "A"},
        {"picture_id": "P", "folder_path": "/pics", "member_album_id": "A"},
    ],
)
def test_member_must_be_exactly_one_thing(
    conn: sqlite3.Connection, member: dict[str, object]
) -> None:
    """A member row is a picture, a folder or an album: never none, never two.

    Args:
        conn: The library.
        member: Member columns; ``"P"`` and ``"A"`` stand for a real picture and album.
    """
    standard = _album(conn, "standard", "Holder")
    real = {"P": _picture(conn), "A": _album(conn, "standard", "Member"), "/pics": "/pics"}

    with pytest.raises(sqlite3.IntegrityError):
        _member(conn, standard, 1, **{column: real[str(v)] for column, v in member.items()})


@pytest.mark.parametrize("which", ["picture_id", "folder_path", "member_album_id"])
def test_member_of_one_kind_is_accepted(conn: sqlite3.Connection, which: str) -> None:
    """Each single kind of member goes into a standard album.

    Args:
        conn: The library.
        which: The member column to fill.
    """
    standard = _album(conn, "standard", "Holder")
    values = {
        "picture_id": _picture(conn),
        "folder_path": "/pics",
        "member_album_id": _album(conn, "smart", "Member"),
    }

    _member(conn, standard, 1, **{which: values[which]})

    assert conn.execute("SELECT count(*) FROM album_member").fetchone() == (1,)


def test_member_must_reference_an_existing_picture(conn: sqlite3.Connection) -> None:
    """Foreign keys are enforced on insert.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")

    with pytest.raises(sqlite3.IntegrityError):
        _member(conn, standard, 1, picture_id=999)


@pytest.mark.parametrize("kind", ["system", "smart"])
def test_only_standard_albums_have_members(conn: sqlite3.Connection, kind: str) -> None:
    """The trigger refuses members for system and smart albums.

    Args:
        conn: The library.
        kind: The album type that must not get members.
    """
    album_id = _album(conn, kind, None if kind == "system" else "Not standard")

    with pytest.raises(sqlite3.IntegrityError):
        _member(conn, album_id, 1, folder_path="/pics")


def test_member_cannot_move_to_a_smart_album(conn: sqlite3.Connection) -> None:
    """The ``album_id`` rule also holds on UPDATE.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")
    smart = _album(conn, "smart", "Smart")
    _member(conn, standard, 1, folder_path="/pics")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE album_member SET album_id = ? WHERE album_id = ?", (smart, standard))


def test_system_album_cannot_be_a_member(conn: sqlite3.Connection) -> None:
    """A member album must be standard or smart.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")
    system = conn.execute("SELECT id FROM album WHERE type = 'system'").fetchone()[0]

    with pytest.raises(sqlite3.IntegrityError):
        _member(conn, standard, 1, member_album_id=system)


def test_album_cannot_contain_itself(conn: sqlite3.Connection) -> None:
    """A member album must differ from the album that holds it.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")

    with pytest.raises(sqlite3.IntegrityError):
        _member(conn, standard, 1, member_album_id=standard)


def test_album_cannot_be_updated_to_contain_itself(conn: sqlite3.Connection) -> None:
    """The member album rule also holds on UPDATE.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")
    other = _album(conn, "standard", "Other")
    _member(conn, standard, 1, member_album_id=other)

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE album_member SET member_album_id = album_id")


@pytest.mark.parametrize("kind", ["system", "standard"])
def test_smart_definition_needs_a_smart_album(conn: sqlite3.Connection, kind: str) -> None:
    """``smart_album`` rows belong to smart albums only.

    Args:
        conn: The library.
        kind: An album type that is not smart.
    """
    album_id = _album(conn, kind, None if kind == "system" else "Not smart")

    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, "smart_album", {"album_id": album_id})


def test_smart_definition_defaults_to_taken_at_ascending(conn: sqlite3.Connection) -> None:
    """Without a sort, a smart album sorts by capture time, ascending, with no limit.

    Args:
        conn: The library.
    """
    album_id = _smart(conn)

    row = conn.execute(
        "SELECT sort_field, sort_dir, limit_count FROM smart_album WHERE album_id = ?",
        (album_id,),
    ).fetchone()

    assert row == ("taken_at", "asc", None)


@pytest.mark.parametrize(
    "columns",
    [
        {"limit_count": 0},
        {"limit_count": 10001},
        {"sort_field": "size"},
        {"sort_field": "random", "sort_dir": "asc"},
        {"sort_field": "taken_at", "sort_dir": None},
        {"sort_field": "path", "sort_dir": "up"},
        {"sort_field": "rep_date", "sort_dir": None},
    ],
)
def test_smart_album_checks_reject(conn: sqlite3.Connection, columns: dict[str, object]) -> None:
    """Limits stay within 1-10000; random has no direction, every other sort has one.

    Args:
        conn: The library.
        columns: ``smart_album`` columns that break a rule.
    """
    with pytest.raises(sqlite3.IntegrityError):
        _smart(conn, **columns)


@pytest.mark.parametrize(
    "columns",
    [
        {"limit_count": 1},
        {"limit_count": 10000},
        {"limit_count": None},
        {"sort_field": "random", "sort_dir": None},
        {"sort_field": "file_name", "sort_dir": "desc"},
        {"sort_field": "added_at", "sort_dir": "asc"},
        {"sort_field": "rep_date", "sort_dir": "desc"},  # schema version 7
    ],
)
def test_smart_album_checks_accept(conn: sqlite3.Connection, columns: dict[str, object]) -> None:
    """Edge limits and each kind of sort are stored.

    Args:
        conn: The library.
        columns: Valid ``smart_album`` columns.
    """
    _smart(conn, **columns)

    assert conn.execute("SELECT count(*) FROM smart_album").fetchone() == (1,)


@pytest.mark.parametrize(
    ("category", "columns"),
    [
        ("date", {"position": 0}),
        ("album", {"position": 3}),
        ("path", {"position": 4}),
        ("album", {"position": 5}),
        ("colour", {"position": 0}),
        ("media", {"joiner": "xor"}),
        ("media", {"open_parens": -1}),
        ("media", {"open_parens": 5}),
        ("media", {"close_parens": -1}),
        ("media", {"close_parens": 5}),
    ],
)
def test_smart_category_checks_reject(
    conn: sqlite3.Connection, category: str, columns: dict[str, object]
) -> None:
    """Each category has its fixed position; joiners are and/or; parentheses are 0-4.

    Args:
        conn: The library.
        category: The category name.
        columns: Columns that break a rule.
    """
    album_id = _smart(conn)

    with pytest.raises(sqlite3.IntegrityError):
        _category(conn, album_id, category, **columns)


def test_smart_category_accepts_all_six_and_edge_parentheses(conn: sqlite3.Connection) -> None:
    """The six categories at positions 0-5, with 0 and 4 parentheses and both joiners (v4).

    Args:
        conn: The library.
    """
    album_id = _smart(conn)

    _category(conn, album_id, "media", open_parens=4)
    _category(conn, album_id, "date", joiner="or", close_parens=4)
    _category(conn, album_id, "place")
    _category(conn, album_id, "folder")
    _category(conn, album_id, "album")
    _category(conn, album_id, "path", joiner="or")

    rows = conn.execute(
        "SELECT category, position FROM smart_category WHERE album_id = ? ORDER BY position",
        (album_id,),
    ).fetchall()
    assert rows == [
        ("media", 0),
        ("date", 1),
        ("place", 2),
        ("folder", 3),
        ("album", 4),
        ("path", 5),
    ]


@pytest.mark.parametrize(
    ("category", "with_ref"), [("album", False), ("date", True), ("path", True)]
)
def test_condition_ref_album_only_in_album_category(
    conn: sqlite3.Connection, category: str, with_ref: bool
) -> None:
    """``ref_album_id`` is set exactly for conditions of the ``album`` category.

    Args:
        conn: The library.
        category: The condition's category.
        with_ref: Whether the row sets ``ref_album_id``.
    """
    album_id = _smart(conn)
    _category(conn, album_id, category)
    ref = _album(conn, "standard", "Ref") if with_ref else None

    with pytest.raises(sqlite3.IntegrityError):
        _condition(conn, album_id, category, ref)


def test_condition_with_ref_album_is_accepted(conn: sqlite3.Connection) -> None:
    """An ``album`` condition that names its album is stored.

    Args:
        conn: The library.
    """
    album_id = _smart(conn)
    _category(conn, album_id, "album")

    _condition(conn, album_id, "album", _album(conn, "standard", "Ref"))

    assert conn.execute("SELECT count(*) FROM smart_condition").fetchone() == (1,)


def _condition(conn: sqlite3.Connection, album_id: int, category: str, ref: int | None) -> int:
    """Insert one smart album condition.

    Args:
        conn: The library.
        album_id: The smart album.
        category: The condition's category (its category row must exist).
        ref: The referenced album for ``album`` conditions, else ``None``.

    Returns:
        The condition ID.
    """
    row: dict[str, object] = {
        "album_id": album_id,
        "category": category,
        "seq": 0,
        "field": "album" if category == "album" else "taken",
        "op": "in" if category == "album" else "empty",
        "ref_album_id": ref,
    }
    return _insert(conn, "smart_condition", row)


def _count(conn: sqlite3.Connection, table: str) -> int:
    """Count a table's rows.

    Args:
        conn: The library.
        table: The table name.

    Returns:
        The row count.
    """
    count: int = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return count


def test_deleting_a_picture_removes_its_members(conn: sqlite3.Connection) -> None:
    """Picture members cascade; folder members of the same album stay.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")
    picture_id = _picture(conn)
    _member(conn, standard, 1, picture_id=picture_id)
    _member(conn, standard, 2, folder_path="/pics")

    conn.execute("DELETE FROM picture WHERE id = ?", (picture_id,))

    rows = conn.execute("SELECT position, folder_path FROM album_member").fetchall()
    assert rows == [(2, "/pics")]


def test_deleting_a_picture_clears_it_as_poster(conn: sqlite3.Connection) -> None:
    """The poster reference is set to NULL; the album stays.

    Args:
        conn: The library.
    """
    picture_id = _picture(conn)
    album_id = _album(conn, "standard", "Holder", poster_picture_id=picture_id)

    conn.execute("DELETE FROM picture WHERE id = ?", (picture_id,))

    row = conn.execute("SELECT poster_picture_id FROM album WHERE id = ?", (album_id,)).fetchone()
    assert row == (None,)


def test_deleting_an_album_removes_its_members(conn: sqlite3.Connection) -> None:
    """The album's own member rows go with it; the picture stays.

    Args:
        conn: The library.
    """
    standard = _album(conn, "standard", "Holder")
    _member(conn, standard, 1, picture_id=_picture(conn))

    conn.execute("DELETE FROM album WHERE id = ?", (standard,))

    assert (_count(conn, "album_member"), _count(conn, "picture")) == (0, 1)


def test_deleting_an_album_removes_rows_that_reference_it(conn: sqlite3.Connection) -> None:
    """Member rows naming it in other albums, and conditions referring to it, go with it.

    Args:
        conn: The library.
    """
    target = _album(conn, "standard", "Target")
    holder = _album(conn, "standard", "Holder")
    _member(conn, holder, 1, member_album_id=target)
    _member(conn, holder, 2, folder_path="/pics")
    smart = _smart(conn)
    _category(conn, smart, "album")
    _condition(conn, smart, "album", target)

    conn.execute("DELETE FROM album WHERE id = ?", (target,))

    remaining = conn.execute("SELECT album_id, position FROM album_member").fetchall()
    assert remaining == [(holder, 2)]
    assert _count(conn, "smart_condition") == 0
    assert _count(conn, "smart_category") == 1


def test_deleting_a_smart_album_removes_its_definition(conn: sqlite3.Connection) -> None:
    """``smart_album``, its categories and their conditions cascade from the album.

    Args:
        conn: The library.
    """
    smart = _smart(conn)
    _category(conn, smart, "date")
    _condition(conn, smart, "date", None)

    conn.execute("DELETE FROM album WHERE id = ?", (smart,))

    counts = [_count(conn, t) for t in ("smart_album", "smart_category", "smart_condition")]
    assert counts == [0, 0, 0]


def test_picture_view_lists_pictures(conn: sqlite3.Connection) -> None:
    """The ``picture_view`` read model shows each picture with its representative date.

    Args:
        conn: The library.
    """
    picture_id = _picture(conn, "b.jpg", taken_at="2020-05-06 07:08:09")

    rows = conn.execute("SELECT id, identity_key, rep_date FROM picture_view").fetchall()

    assert rows == [(picture_id, "/pics/b.jpg", "2020-05-06 07:08:09")]


def test_system_albums_are_created(conn: sqlite3.Connection) -> None:
    """The five albums of PRD §7.6 exist with their public IDs and definition version 1.

    Args:
        conn: The library.
    """
    rows = conn.execute(
        "SELECT public_id, type, name, name_key, system_def_version, created_at, modified_at"
        " FROM album ORDER BY id"
    ).fetchall()

    assert rows == [
        ("system.all-pictures", "system", None, None, 1, CREATED, CREATED),
        ("system.all-videos", "system", None, None, 1, CREATED, CREATED),
        ("system.all-media", "system", None, None, 1, CREATED, CREATED),
        ("system.recently-added", "system", None, None, 1, CREATED, CREATED),
        ("system.random", "system", None, None, 1, CREATED, CREATED),
    ]


@pytest.mark.parametrize(
    "columns",
    [{"status": "paused"}, {"session": None}],
)
def test_write_job_checks_reject(conn: sqlite3.Connection, columns: dict[str, object]) -> None:
    """Job status is one of the six states, and every job carries its session.

    Args:
        conn: The library.
        columns: Columns that break a rule.
    """
    row: dict[str, object] = {
        "kind": "scan",
        "label": "사진 스캔",
        "session": "s1",
        "status": "queued",
        "requested_at": STAMP,
    }
    row.update(columns)

    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, "write_job", row)


def test_exclusion_kind_is_file_or_folder(conn: sqlite3.Connection) -> None:
    """Exclusion paths are files or folders, nothing else.

    Args:
        conn: The library.
    """
    _insert(conn, "exclusion_path", {"identity_key": "/a", "kind": "file", "added_at": STAMP})
    _insert(conn, "exclusion_path", {"identity_key": "/b", "kind": "folder", "added_at": STAMP})

    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, "exclusion_path", {"identity_key": "/c", "kind": "glob", "added_at": STAMP})
