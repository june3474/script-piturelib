"""The picture repository: the ``picture`` table (tasks T058, data-model §3, §6.1, PRD §7.2).

A record is one file under one owning Source (``source_root``): a file below nested Sources has a
record per root, unique by ``(source_root, identity_key)`` (research R6).

Callers write through :class:`PictureRecord`; the other columns are derived here so they always
agree with it: parent key, file name, lower-case extension, folder levels (PRD §4.3), the ``*_cmp``
comparison keys (NFC, case-folded) and the natural sort keys (research R7). The listed file size
is written with every change a scan makes, also the ones that read no file (T252). Every function
runs in the caller's transaction and binds every value as a parameter.
"""

from __future__ import annotations

import bisect
import collections
import posixpath
import sqlite3
from typing import Counter, Iterable, Iterator, NamedTuple, Sequence

from ..domain import names, paths

_LEVELS = ("folder1", "folder2", "folder3", "folder4", "folder5", "last_folder")
_RECORD_COLUMNS = [
    "identity_key",
    "source_root",
    "rel_path",
    "media_type",
    "added_at",
    "file_mtime",
    "taken_at",
    "orientation",
    "width",
    "height",
    "latitude",
    "longitude",
    "country",
    "city",
    "location_state",
    "file_size",
]
_DERIVED_COLUMNS = (
    ["parent_key", "file_name", "extension", "path_sort", "name_sort", "country_cmp", "city_cmp"]
    + list(_LEVELS)
    + [f"{level}_cmp" for level in _LEVELS]
)
_COLUMNS = _RECORD_COLUMNS + _DERIVED_COLUMNS
_KEPT_ON_UPDATE = ("source_root", "identity_key", "added_at")
_UPSERT = (
    f"INSERT INTO picture ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' for _ in _COLUMNS)})"
    " ON CONFLICT (source_root, identity_key) DO UPDATE SET "
    + ", ".join(
        f"{column} = excluded.{column}" for column in _COLUMNS if column not in _KEPT_ON_UPDATE
    )
)
# The most values one statement binds: SQLite before 3.32 allows 999.
_MAX_BOUND = 900
_STORED = (
    "id, identity_key, source_root, rel_path, media_type, file_mtime, location_state, latitude,"
    " longitude, file_size"
)


class PictureRecord(NamedTuple):
    """One picture as the scan writes it; the other stored columns are derived from it.

    Attributes:
        identity_key: The identity key (research R6), without credentials.
        source_root: The identity key of the owning Source root.
        rel_path: The ``/``-separated path below the root, in disk notation.
        media_type: ``image`` or ``video``.
        added_at: When it was first registered; kept by later upserts.
        file_mtime: The listing's ``lastmodified`` as UTC text (``jsonrpc.DirEntry``), compared
            as text (research R5, task T194).
        taken_at: The capture time, local and without timezone.
        orientation: The EXIF orientation, 1-8.
        width: The width in pixels.
        height: The height in pixels.
        latitude: Signed decimal degrees.
        longitude: Signed decimal degrees.
        country: The English country name.
        city: The city name.
        location_state: The location setting it was processed with: 0, 1 or 2.
        file_size: The listed size in bytes, or ``None`` if unknown (T252).
    """

    identity_key: str
    source_root: str
    rel_path: str
    media_type: str
    added_at: str
    file_mtime: str | None
    taken_at: str | None
    orientation: int | None
    width: int | None
    height: int | None
    latitude: float | None
    longitude: float | None
    country: str | None
    city: str | None
    location_state: int
    file_size: int | None


class StoredPicture(NamedTuple):
    """What a scan needs to know about a registered picture.

    Attributes:
        id: The internal key.
        identity_key: The identity key.
        source_root: The identity key of its owning Source root.
        rel_path: The path below the root, in disk notation.
        media_type: ``image`` or ``video``.
        file_mtime: The ``lastmodified`` UTC text it was last processed with.
        location_state: The location setting it was last processed with.
        latitude: The stored latitude, or ``None``.
        longitude: The stored longitude, or ``None``.
        file_size: The stored size in bytes, or ``None`` if unknown.
    """

    id: int
    identity_key: str
    source_root: str
    rel_path: str
    media_type: str
    file_mtime: str | None
    location_state: int
    latitude: float | None
    longitude: float | None
    file_size: int | None


def _cmp(text: str | None) -> str | None:
    """Build a comparison key, keeping a missing value missing.

    Args:
        text: A display value, or ``None``.

    Returns:
        The NFC, case-folded text, or ``None``.
    """
    return None if text is None else names.cmp_key(text)


def _folder_values(source_root: str, rel_path: str) -> dict[str, str | None]:
    """Derive the folder level columns and their comparison keys.

    Args:
        source_root: The identity key of the owning Source root.
        rel_path: The path below it, in disk notation.

    Returns:
        ``folder1``-``folder5``, ``last_folder`` and their ``*_cmp`` columns by name.
    """
    levels = paths.folder_levels(source_root, rel_path)
    values: dict[str, str | None] = dict(zip(_LEVELS, levels))
    values.update({f"{level}_cmp": _cmp(value) for level, value in zip(_LEVELS, levels)})
    return values


def _path_values(source_root: str, identity_key: str, rel_path: str) -> dict[str, object]:
    """Derive the columns that follow a record's disk path below its owning Source root.

    Args:
        source_root: The identity key of the owning Source root.
        identity_key: The record's identity key.
        rel_path: The path below the root, in disk notation.

    Returns:
        ``rel_path``, file name, extension, name sort key and the folder level columns by name.
    """
    file_name = rel_path.rsplit("/", 1)[-1]
    values: dict[str, object] = {
        "rel_path": rel_path,
        "file_name": file_name,
        "extension": posixpath.splitext(file_name)[1].lower(),
        "name_sort": paths.name_sort_key(file_name, identity_key),
    }
    values.update(_folder_values(source_root, rel_path))
    return values


def _row_values(record: PictureRecord) -> list[object]:
    """Give the values of every stored column of a record, in :data:`_COLUMNS` order.

    Args:
        record: The record.

    Returns:
        The values.
    """
    values: dict[str, object] = dict(record._asdict())
    values.update(
        parent_key=record.identity_key.rsplit("/", 1)[0],
        path_sort=paths.path_sort_key(record.identity_key),
        country_cmp=_cmp(record.country),
        city_cmp=_cmp(record.city),
    )
    values.update(_path_values(record.source_root, record.identity_key, record.rel_path))
    return [values[column] for column in _COLUMNS]


def upsert_picture(conn: sqlite3.Connection, record: PictureRecord) -> None:
    """Insert a record, or rewrite the one with the same owning Source and identity key.

    The same file under another owning Source is another record (research R6). A rewrite keeps
    the record's ID (so album members stay) and its first ``added_at``.

    Args:
        conn: A library connection, in the caller's transaction.
        record: The record.
    """
    conn.execute(_UPSERT, _row_values(record))


def update_rel_path(
    conn: sqlite3.Connection,
    source_root: str,
    identity_key: str,
    rel_path: str,
    file_size: int | None,
) -> None:
    """Store a record's new disk path, such as a folder renamed to another normal form.

    Only the columns that follow the path change (file name, extension, name sort key, folder
    levels), with the listed size; the metadata stays, so the file need not be read again. The
    same file's records under other owning Sources are not changed.

    Args:
        conn: A library connection, in the caller's transaction.
        source_root: The identity key of the record's owning Source root.
        identity_key: The record's identity key.
        rel_path: The new path below the root, in disk notation, with the same identity.
        file_size: The listed size in bytes, or ``None`` if unknown.
    """
    values = _path_values(source_root, identity_key, rel_path)
    values["file_size"] = file_size
    assignments = ", ".join(f"{column} = ?" for column in values)
    conn.execute(
        f"UPDATE picture SET {assignments} WHERE source_root = ? AND identity_key = ?",
        [*values.values(), source_root, identity_key],
    )


def update_place(
    conn: sqlite3.Connection,
    source_root: str,
    identity_key: str,
    country: str | None,
    city: str | None,
    location_state: int,
    file_size: int | None,
) -> None:
    """Store a record's country and city, such as ones found for its stored coordinates.

    The comparison keys and the listed size follow; the coordinates and the other metadata stay,
    so the file need not be read again (PRD §7.14). The same file's records under other owning
    Sources are not changed.

    Args:
        conn: A library connection, in the caller's transaction.
        source_root: The identity key of the record's owning Source root.
        identity_key: The record's identity key.
        country: The English country name, or ``None``.
        city: The city name, or ``None``.
        location_state: The location setting it is now processed with.
        file_size: The listed size in bytes, or ``None`` if unknown.
    """
    conn.execute(
        "UPDATE picture SET country = ?, city = ?, country_cmp = ?, city_cmp = ?,"
        " location_state = ?, file_size = ? WHERE source_root = ? AND identity_key = ?",
        (
            country,
            city,
            _cmp(country),
            _cmp(city),
            location_state,
            file_size,
            source_root,
            identity_key,
        ),
    )


def update_file_size(
    conn: sqlite3.Connection, source_root: str, identity_key: str, file_size: int | None
) -> None:
    """Store a record's listed size alone, such as for a record migrated without one (T252).

    The metadata stays, so the file need not be read. The same file's records under other owning
    Sources are not changed.

    Args:
        conn: A library connection, in the caller's transaction.
        source_root: The identity key of the record's owning Source root.
        identity_key: The record's identity key.
        file_size: The listed size in bytes, or ``None`` if unknown.
    """
    conn.execute(
        "UPDATE picture SET file_size = ? WHERE source_root = ? AND identity_key = ?",
        (file_size, source_root, identity_key),
    )


def _stored(row: tuple[object, ...]) -> StoredPicture:
    """Convert a row of the :data:`_STORED` columns.

    Args:
        row: The row.

    Returns:
        The stored picture.
    """
    return StoredPicture(*row)  # type: ignore[arg-type]


def get_by_key(conn: sqlite3.Connection, identity_key: str) -> list[StoredPicture]:
    """Find the records of a file, one per owning Source (research R6).

    Args:
        conn: A library connection.
        identity_key: The identity key, compared exactly.

    Returns:
        The records by ID; empty if the file is not registered.
    """
    rows = conn.execute(
        f"SELECT {_STORED} FROM picture WHERE identity_key = ? ORDER BY id", (identity_key,)
    )
    return [_stored(row) for row in rows]


def direct_image_paths(conn: sqlite3.Connection, folder_key: str) -> list[tuple[str, str]]:
    """List where the images directly in a folder are, under every owning Source (T277).

    Args:
        conn: A library connection.
        folder_key: The folder's identity key.

    Returns:
        ``(source_root, rel_path)`` of each record, those of Sources no longer defined included.
    """
    rows = conn.execute(
        "SELECT source_root, rel_path FROM picture WHERE parent_key = ? AND media_type = 'image'",
        (folder_key,),
    )
    return [(str(root), str(rel_path)) for root, rel_path in rows]


def keys_under(conn: sqlite3.Connection, folder_key: str) -> dict[tuple[str, str], StoredPicture]:
    """Find the records below a folder, at any depth, by whole path segments (data-model §3).

    Args:
        conn: A library connection.
        folder_key: The folder's identity key.

    Returns:
        The records by ``(source_root, identity_key)``, so a file below nested Sources gives
        every owning Source's record; a record whose key is the folder itself is not included.
    """
    low, high = paths.folder_range(folder_key)
    rows = conn.execute(
        f"SELECT {_STORED} FROM picture WHERE identity_key >= ? AND identity_key < ?", (low, high)
    )
    return {(str(row[2]), str(row[1])): _stored(row) for row in rows}


def count(conn: sqlite3.Connection) -> int:
    """Count the registered pictures.

    Args:
        conn: A library connection.

    Returns:
        The number of records.
    """
    return int(conn.execute("SELECT count(*) FROM picture").fetchone()[0])


def iter_records(conn: sqlite3.Connection) -> Iterator[PictureRecord]:
    """List every record as stored, whatever its Source or file (export-format §2).

    Args:
        conn: A library connection.

    Yields:
        The records by identity key, then owning Source root, both in code point order (SQLite's
        binary order of UTF-8 text).
    """
    rows = conn.execute(
        f"SELECT {', '.join(_RECORD_COLUMNS)} FROM picture ORDER BY identity_key, source_root"
    )
    for row in rows:
        yield PictureRecord(*row)


def get_record(
    conn: sqlite3.Connection, source_root: str, identity_key: str
) -> PictureRecord | None:
    """Read one record as stored (export-format §4: an import fills its empty fields).

    Args:
        conn: A library connection.
        source_root: The identity key of its owning Source root, compared exactly.
        identity_key: Its identity key, compared exactly.

    Returns:
        The record, or ``None`` if that Source has no record of the file.
    """
    row = conn.execute(
        f"SELECT {', '.join(_RECORD_COLUMNS)} FROM picture"
        " WHERE source_root = ? AND identity_key = ?",
        (source_root, identity_key),
    ).fetchone()
    return None if row is None else PictureRecord(*row)


def has_records(conn: sqlite3.Connection, source_root: str) -> bool:
    """Tell whether a root owns at least one record (one indexed lookup).

    Args:
        conn: A library connection.
        source_root: The root's identity key, compared exactly. A file below a nested Source
            counts for the outer root only through its record of the outer root.

    Returns:
        True if a record's ``source_root`` is the root.
    """
    row = conn.execute("SELECT 1 FROM picture WHERE source_root = ? LIMIT 1", (source_root,))
    return row.fetchone() is not None


def iter_by_source(conn: sqlite3.Connection, source_root: str) -> Iterator[StoredPicture]:
    """List the records whose owning Source is a root.

    Args:
        conn: A library connection.
        source_root: The root's identity key. Only records owned by it are listed: a file below a
            nested Source is listed through its record of this root, not the nested one's.

    Yields:
        The records, by identity key.
    """
    rows = conn.execute(
        f"SELECT {_STORED} FROM picture WHERE source_root = ? ORDER BY identity_key",
        (source_root,),
    )
    for row in rows:
        yield _stored(row)


def orphaned(conn: sqlite3.Connection, roots: Iterable[str]) -> list[StoredPicture]:
    """List the records whose owning Source is not a current Source (PRD §7.4.1, research R6).

    These are what Clean and the automatic update delete. Records of the same file owned by a
    current Source are not included.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots, compared exactly.

    Returns:
        The records, by owning root, then identity key.
    """
    current = set(roots)
    owners = conn.execute("SELECT DISTINCT source_root FROM picture ORDER BY source_root")
    gone = [str(root) for (root,) in owners.fetchall() if root not in current]
    return [record for root in gone for record in iter_by_source(conn, root)]


def _chunks(ids: Sequence[int]) -> Iterator[Sequence[int]]:
    """Split IDs so a statement binds at most :data:`_MAX_BOUND` of them (SQLite 3.31: 999).

    Args:
        ids: The IDs.

    Yields:
        Consecutive slices.
    """
    for start in range(0, len(ids), _MAX_BOUND):
        yield ids[start : start + _MAX_BOUND]


def _delete_records(
    conn: sqlite3.Connection, ids: Sequence[int], removed: Counter[int]
) -> list[str]:
    """Delete records; the foreign keys delete their picture members and clear posters.

    Args:
        conn: A library connection, in the caller's transaction.
        ids: The record IDs.
        removed: Removed members by album, counted up here.

    Returns:
        The identity keys of the deleted records.
    """
    keys: list[str] = []
    for chunk in _chunks(ids):
        marks = ", ".join("?" for _ in chunk)
        members = conn.execute(
            f"SELECT album_id, count(*) FROM album_member WHERE picture_id IN ({marks})"
            " GROUP BY album_id",
            chunk,
        )
        removed.update(dict(members.fetchall()))
        rows = conn.execute(f"SELECT identity_key FROM picture WHERE id IN ({marks})", chunk)
        keys.extend(str(key) for (key,) in rows)
        conn.execute(f"DELETE FROM picture WHERE id IN ({marks})", chunk)
    return keys


def _held_any(folder_key: str, sorted_keys: Sequence[str]) -> bool:
    """Tell whether one of the deleted pictures was below a folder.

    Args:
        folder_key: The folder's identity key.
        sorted_keys: The deleted pictures' identity keys, sorted.

    Returns:
        Whether a key lies in the folder's range.
    """
    low, high = paths.folder_range(folder_key)
    index = bisect.bisect_left(sorted_keys, low)
    return index < len(sorted_keys) and sorted_keys[index] < high


def _is_empty(conn: sqlite3.Connection, folder_key: str) -> bool:
    """Tell whether no registered picture is left below a folder.

    Args:
        conn: A library connection.
        folder_key: The folder's identity key.

    Returns:
        Whether the folder holds no record.
    """
    low, high = paths.folder_range(folder_key)
    row = conn.execute(
        "SELECT 1 FROM picture WHERE identity_key >= ? AND identity_key < ? LIMIT 1", (low, high)
    ).fetchone()
    return row is None


def _delete_emptied_folders(
    conn: sqlite3.Connection, deleted_keys: list[str], removed: Counter[int]
) -> None:
    """Delete the folder members that held a deleted picture and now hold none (PRD §7.4.1).

    Args:
        conn: A library connection, in the caller's transaction.
        deleted_keys: The deleted pictures' identity keys.
        removed: Removed members by album, counted up here.
    """
    sorted_keys = sorted(deleted_keys)
    folders = conn.execute(
        "SELECT DISTINCT folder_path FROM album_member WHERE folder_path IS NOT NULL"
    ).fetchall()
    for (folder,) in folders:
        if not _held_any(folder, sorted_keys) or not _is_empty(conn, folder):
            continue
        rows = conn.execute("SELECT album_id FROM album_member WHERE folder_path = ?", (folder,))
        removed.update(album_id for (album_id,) in rows.fetchall())
        conn.execute("DELETE FROM album_member WHERE folder_path = ?", (folder,))


def delete_pictures(conn: sqlite3.Connection, ids: Iterable[int]) -> dict[int, int]:
    """Delete records with their album members, in the caller's transaction (data-model §6.1).

    - The foreign keys delete the records' picture members and clear posters that showed them.
    - Folder members that held a deleted record and now hold no record are deleted here.

    Nothing commits here, so a caller can run the deletion and roll it back to summarise it.

    Args:
        conn: A library connection, in a transaction.
        ids: The record IDs; unknown IDs are ignored.

    Returns:
        How many members each album lost, by album ID; albums that lost none are absent.
    """
    removed: Counter[int] = collections.Counter()
    deleted_keys = _delete_records(conn, list(ids), removed)
    if deleted_keys:
        _delete_emptied_folders(conn, deleted_keys, removed)
    return dict(removed)
