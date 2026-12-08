"""Builders of library content for the read-side tests (system albums, read models, browsing).

Records are written through the real picture repository (``storage.pictures.upsert_picture``), so
every derived column (folder levels, comparison and sort keys) is what a scan would store.

A file below nested Sources has one record per owning Source (research R6). :func:`add` gives IDs
by identity key and refuses a library where a file has several records; :func:`add_records` gives
one ID per record.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Mapping, Sequence

from picturelib.domain import names
from picturelib.domain.smart import Category, Condition, SmartQuery, Sort
from picturelib.storage import albums, db, pictures, readmodels, smart
from picturelib.storage.pictures import PictureRecord

ADDED = "2024-01-01 00:00:00"
ROOT = "/m/P"


def record(identity_key: str, source_root: str = ROOT, **fields: object) -> PictureRecord:
    """Build a record below ``source_root``: an image without metadata unless fields are given.

    Args:
        identity_key: The picture's identity key.
        source_root: The owning Source root; the relative path is the rest of the key.
        **fields: Other ``PictureRecord`` fields to set.

    Returns:
        The record.
    """
    values: dict[str, object] = {
        "identity_key": identity_key,
        "source_root": source_root,
        "rel_path": identity_key[len(source_root) + 1 :],
        "media_type": "video" if identity_key.endswith((".mp4", ".mov", ".mkv")) else "image",
        "added_at": ADDED,
        "file_mtime": None,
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


def add_records(conn: sqlite3.Connection, *records: PictureRecord) -> list[int]:
    """Upsert records in one transaction.

    Args:
        conn: A library connection.
        *records: The records; a file may have one per owning Source.

    Returns:
        The ID of each record, in the order given.
    """
    with db.transaction(conn):
        for item in records:
            pictures.upsert_picture(conn, item)
    query = "SELECT id FROM picture WHERE source_root = ? AND identity_key = ?"
    return [
        int(conn.execute(query, (item.source_root, item.identity_key)).fetchone()[0])
        for item in records
    ]


def add(conn: sqlite3.Connection, *records: PictureRecord) -> dict[str, int]:
    """Upsert records in one transaction, at most one per file.

    Args:
        conn: A library connection.
        *records: The records.

    Returns:
        The record IDs of the whole library by identity key.

    Raises:
        ValueError: If a file of the library has several records; use :func:`add_records`.
    """
    add_records(conn, *records)
    rows = conn.execute("SELECT identity_key, id FROM picture").fetchall()
    ids = {str(key): int(picture_id) for key, picture_id in rows}
    if len(ids) != len(rows):
        raise ValueError("a file has several records; use add_records")
    return ids


def user_album(
    conn: sqlite3.Connection,
    name: str,
    album_type: str = "standard",
    poster: int | None = None,
    created_at: str = ADDED,
) -> str:
    """Create a user album row directly (the album repository arrives with US3).

    Args:
        conn: A library connection.
        name: The album name, already normalised.
        album_type: ``standard`` or ``smart``.
        poster: The designated poster picture ID.
        created_at: When it was created (also its ``modified_at``).

    Returns:
        The album's public ID.
    """
    public_id = str(uuid.uuid4())
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at,"
            " poster_picture_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (public_id, album_type, name, name.casefold(), created_at, created_at, poster),
        )
    return public_id


def empty_standard_album(conn: sqlite3.Connection, name: str) -> str:
    """Create a standard album without members through the album repository.

    ``library.albums.save_standard`` refuses an empty member list (T259); an import or the
    deletion of every member still leaves such albums, which these tests stand in for. The row is
    what the save would write: name normalised, comparison key, creation time now.

    Args:
        conn: A library connection.
        name: The album name, as typed.

    Returns:
        The album's public ID.

    Raises:
        DuplicateNameError: If another album's name compares equal.
    """
    public_id = names.new_public_id()
    with db.transaction(conn):
        albums.create_standard(conn, public_id, names.normalize_name(name), None)
    return public_id


def rename_standard_album(conn: sqlite3.Connection, public_id: str, name: str) -> None:
    """Rename a standard album through the album repository, members untouched, poster none.

    Stands in for a manager save of an album without members, which the save refuses (T259).

    Args:
        conn: A library connection.
        public_id: The album.
        name: The new name, as typed.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    with db.transaction(conn):
        albums.update_album(conn, row.id, names.normalize_name(name), None)


def smart_album(conn: sqlite3.Connection, name: str, query: SmartQuery) -> str:
    """Create a smart album row and store its definition (the smart save arrives with T119).

    Args:
        conn: A library connection.
        name: The album name, already normalised.
        query: A valid definition; its album conditions name existing user albums.

    Returns:
        The album's public ID.
    """
    public_id = user_album(conn, name, "smart")
    (album_id,) = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()
    with db.transaction(conn):
        smart.save_smart(conn, int(album_id), query)
    return public_id


SMART_CATEGORIES = ("media", "date", "place", "folder", "album", "path")
PATH_ASC = Sort("path", "asc")
# A condition every record meets: ``folder1`` is the Source root folder, never empty. A
# definition without date, place, folder or album conditions is empty (T227), so a test that
# needs "every file" says so with this.
EVERY_FILE = Condition("folder1", "not_empty", None)


def smart_query(
    conditions: Mapping[str, Sequence[Condition]] | None = None,
    sort: Sort = PATH_ASC,
    limit: int | None = None,
) -> SmartQuery:
    """Build a definition whose categories are joined by AND, without parentheses.

    Args:
        conditions: The conditions of each category that has any, by category name; ``None``
            gives every file (``EVERY_FILE``), ``{}`` no condition at all (an empty album).
        sort: The sort order.
        limit: The definition's limit.

    Returns:
        The definition.
    """
    given = {"folder": [EVERY_FILE]} if conditions is None else conditions
    return SmartQuery(
        tuple(Category(name, "and", 0, 0, tuple(given.get(name, ()))) for name in SMART_CATEGORIES),
        sort,
        limit,
    )
