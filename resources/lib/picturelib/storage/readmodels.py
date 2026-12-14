"""The read models ``picture_view``, ``folder_view`` and ``album_view`` (tasks T072, data-model §4).

- :func:`picture_rows` reads the ``picture_view`` columns of given picture IDs, in the given
  order. It hides location columns as the location mode asks (PRD §7.14).
- :func:`folder_view` derives one folder from the pictures below it at any depth: the
  ``identity_key`` range of data-model §3, by whole segments, so ``/Photos`` never holds
  ``/Photos2``. Browsing is by path, not by Source: a nested Source root is also a folder of the
  outer one. :func:`folder_views` derives several, loading the current Source roots once.
- :func:`album_view` gives an album's common properties and its database result count (PRD §7.5).
  The count is delegated to the function registered for the album type: ``system`` here;
  ``standard`` (US3) and ``smart`` (US5) register theirs with :func:`register_result_count`.

Folders and counts take the current Source roots and use one record per file, its representative
(``storage.representative``, PRD §7.2): counts are file counts, and records of Sources no longer
in ``sources.xml`` are left out.

Display names of system albums live in ``strings.po``; this layer returns ``name=None`` for them
and the library layer translates. The poster here is the designated one. The fallback to the
first accessible picture of the final list (PRD §7.5) needs the validity check, so the lookup
layer does it.
"""

from __future__ import annotations

import enum
import sqlite3
import unicodedata
from typing import Callable, Collection, Iterable, Iterator, NamedTuple, Sequence

from ..domain import paths
from . import representative, system_albums

# The most values one statement binds: SQLite before 3.32 allows 999.
_MAX_BOUND = 900


class LocationMode(enum.IntEnum):
    """Which stored location columns the current settings show (PRD §7.14).

    The values match ``picture.location_state``.

    Attributes:
        OFF: Locations are not used: latitude, longitude, country and city are hidden.
        COORDINATES: Latitude and longitude only: country and city are hidden.
        PLACES: All four are shown.
    """

    OFF = 0
    COORDINATES = 1
    PLACES = 2


def location_mode(enabled: bool, geocode: bool) -> LocationMode:
    """Give the location mode of the two location settings.

    Args:
        enabled: The ``location_enabled`` setting ("Use Exif location").
        geocode: The ``location_geocode`` setting; it counts only while ``enabled`` is on.

    Returns:
        The mode.
    """
    if not enabled:
        return LocationMode.OFF
    return LocationMode.PLACES if geocode else LocationMode.COORDINATES


class PictureRow(NamedTuple):
    """One row of ``picture_view``: the public columns of a picture (data-model §3, §4).

    Attributes:
        id: The internal key.
        identity_key: The identity key, without credentials.
        source_root: The identity key of the owning Source root.
        rel_path: The ``/``-separated path below the root, in disk notation.
        parent_key: The identity key of the folder that holds it.
        file_name: The file name, in disk notation.
        extension: Lower-case, with the dot.
        media_type: ``image`` or ``video``.
        added_at: When it was registered, ``YYYY-MM-DD HH:MM:SS``.
        file_mtime: The listing's modification time text, or ``None``.
        folder1: The 1st folder level (the Source root folder).
        folder2: The 2nd folder level, or ``None``.
        folder3: The 3rd folder level, or ``None``.
        folder4: The 4th folder level, or ``None``.
        folder5: The 5th folder level, or ``None``.
        last_folder: The name of the folder that holds it.
        taken_at: The capture time, or ``None``.
        rep_date: The representative date: the valid ``taken_at``, else the earlier of the
            valid ``file_mtime`` in local time and ``added_at`` (PRD §7.2, T269).
        orientation: The EXIF orientation 1-8, or ``None``.
        width: The width in pixels, or ``None``.
        height: The height in pixels, or ``None``.
        latitude: Signed decimal degrees; ``None`` if missing or hidden.
        longitude: Signed decimal degrees; ``None`` if missing or hidden.
        country: The country name; ``None`` if missing or hidden.
        city: The city name; ``None`` if missing or hidden.
        file_size: The listed size in bytes, or ``None`` if unknown (T252).
    """

    id: int
    identity_key: str
    source_root: str
    rel_path: str
    parent_key: str
    file_name: str
    extension: str
    media_type: str
    added_at: str
    file_mtime: str | None
    folder1: str
    folder2: str | None
    folder3: str | None
    folder4: str | None
    folder5: str | None
    last_folder: str
    taken_at: str | None
    rep_date: str
    orientation: int | None
    width: int | None
    height: int | None
    latitude: float | None
    longitude: float | None
    country: str | None
    city: str | None
    file_size: int | None


_PICTURE_COLUMNS = ", ".join(PictureRow._fields)


def _chunks(ids: Sequence[int]) -> Iterator[Sequence[int]]:
    """Split IDs so a statement binds at most :data:`_MAX_BOUND` of them.

    Args:
        ids: The IDs.

    Yields:
        Consecutive slices.
    """
    for start in range(0, len(ids), _MAX_BOUND):
        yield ids[start : start + _MAX_BOUND]


def _hide_location(row: PictureRow, mode: LocationMode) -> PictureRow:
    """Hide the location columns the mode does not show.

    Args:
        row: The stored row.
        mode: The location mode.

    Returns:
        The row as shown.
    """
    if mode == LocationMode.OFF:
        return row._replace(latitude=None, longitude=None, country=None, city=None)
    if mode == LocationMode.COORDINATES:
        return row._replace(country=None, city=None)
    return row


def picture_rows(
    conn: sqlite3.Connection, ids: Sequence[int], location_mode: LocationMode
) -> list[PictureRow]:
    """Read the ``picture_view`` rows of pictures, in the given order.

    Args:
        conn: A library connection.
        ids: Picture IDs in the order wanted. IDs without a record are left out without an error.
        location_mode: Which location columns to show; hidden ones are ``None``.

    Returns:
        One row per known ID, in the order of ``ids``.
    """
    by_id: dict[int, PictureRow] = {}
    for chunk in _chunks(ids):
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT {_PICTURE_COLUMNS} FROM picture_view WHERE id IN ({marks})", chunk
        )
        for values in rows:
            row = PictureRow(*values)
            by_id[row.id] = _hide_location(row, location_mode)
    return [by_id[picture_id] for picture_id in ids if picture_id in by_id]


class FolderView(NamedTuple):
    """One picture folder, derived from the pictures below it (data-model §4, PRD §4.3).

    Attributes:
        key: The folder's identity key (``picturelib.folder_path`` of external-lookup §4).
        name: Its last segment, NFC.
        parent_key: The identity key of its parent folder; ``None`` for a current Source root.
        picture_count: The registered files at any depth below it, optionally of one media type.
        thumb_id: The representative picture: the first image in natural path order at any
            depth; ``None`` if it holds only videos.
        recent_id: The picture with the largest ``added_at``, the first in natural path order
            among equal ones; images and videos.
    """

    key: str
    name: str
    parent_key: str | None
    picture_count: int
    thumb_id: int | None
    recent_id: int


def folder_view(
    conn: sqlite3.Connection,
    roots: Collection[str],
    folder_key: str,
    media_type: str | None = None,
) -> FolderView | None:
    """Derive one folder from the pictures below it.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_key: The folder's identity key; normalised to NFC like every identity key.
        media_type: Optional picture type counted by the folder.

    Returns:
        The folder, or ``None`` if no registered picture of a current Source is below it or the
        folder is not there for the connection (``representative.folder_hidden``).
    """
    views = folder_views(conn, roots, [folder_key], media_type)
    return views[0] if views else None


def folder_views(
    conn: sqlite3.Connection,
    roots: Collection[str],
    folder_keys: Iterable[str],
    media_type: str | None = None,
) -> list[FolderView]:
    """Derive several folders, reading the current Source roots once.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_keys: The folders' identity keys; normalised to NFC like every identity key.
        media_type: Optional picture type counted by each folder.

    Returns:
        The folders in the order of ``folder_keys``; those without a registered picture of a
        current Source, and those not there for the connection, are left out.
    """
    representative.use_roots(conn, roots)
    views = (_folder_view(conn, roots, key, media_type) for key in folder_keys)
    return [view for view in views if view is not None]


def _folder_view(
    conn: sqlite3.Connection,
    roots: Collection[str],
    folder_key: str,
    media_type: str | None,
) -> FolderView | None:
    """Derive one folder, the current Source roots already loaded.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_key: The folder's identity key.
        media_type: Optional picture type counted by the folder.

    Returns:
        The folder, or ``None``.
    """
    key = unicodedata.normalize("NFC", folder_key)
    if representative.folder_hidden(conn, key):
        return None
    low, high = paths.folder_range(key)
    rows = conn.execute(
        f"SELECT id, media_type, added_at FROM picture WHERE {representative.visible(conn)}"
        " AND identity_key >= ? AND identity_key < ? ORDER BY path_sort",
        (low, high),
    ).fetchall()
    if not rows:
        return None
    selected = rows if media_type is None else [row for row in rows if row[1] == media_type]
    thumb_id = next((int(i) for i, media, _ in rows if media == "image"), None)
    recent_id, _, recent_at = rows[0]
    for picture_id, _, added_at in rows:
        if added_at > recent_at:
            recent_id, recent_at = picture_id, added_at
    parent = None if key in roots else key.rsplit("/", 1)[0]
    return FolderView(key, key.rsplit("/", 1)[-1], parent, len(selected), thumb_id, int(recent_id))


class AlbumRow(NamedTuple):
    """The stored properties of an album (data-model §3 ``album``).

    Attributes:
        id: The internal key.
        public_id: The public ID: ``system.*`` or a lower-case UUID.
        type: ``system``, ``standard`` or ``smart``.
        name: The user album's name; ``None`` for a system album (its name is in ``strings.po``).
        created_at: When it was created.
        modified_at: When it was last changed.
        poster_id: The designated poster picture, or ``None``.
    """

    id: int
    public_id: str
    type: str
    name: str | None
    created_at: str
    modified_at: str
    poster_id: int | None


class AlbumView(NamedTuple):
    """An album with its result count (data-model §4 ``album_view``, PRD §7.5).

    Attributes:
        id: The internal key.
        public_id: The public ID.
        type: ``system``, ``standard`` or ``smart``.
        name: The user album's name; ``None`` for a system album.
        created_at: When it was created.
        modified_at: When it was last changed.
        poster_id: The designated poster picture, or ``None``.
        picture_count: The result picture count in the database, before the validity check.
    """

    id: int
    public_id: str
    type: str
    name: str | None
    created_at: str
    modified_at: str
    poster_id: int | None
    picture_count: int


ResultCount = Callable[[sqlite3.Connection, Collection[str], AlbumRow, int], int]
"""Counts an album's result pictures: ``(conn, roots, album, system_count) -> count``.

``roots`` are the identity keys of the current Source roots; the count is of files (PRD §7.2).
``system_count`` is the album's own configured count if it is Recently added or Random; other
albums ignore it.
"""


class UnknownAlbumTypeError(LookupError):
    """No function is registered for the album type."""


_ALBUM_COLUMNS = "id, public_id, type, name, created_at, modified_at, poster_picture_id"


def _system_count(
    conn: sqlite3.Connection, roots: Collection[str], album: AlbumRow, system_count: int
) -> int:
    """Count a system album's result pictures.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The system album.
        system_count: The configured count.

    Returns:
        The count.
    """
    return system_albums.result_count(conn, roots, album.public_id, system_count)


_RESULT_COUNTS: dict[str, ResultCount] = {"system": _system_count}


def register_result_count(album_type: str, count: ResultCount) -> None:
    """Register the function that counts the results of one album type.

    Args:
        album_type: ``standard`` or ``smart``; a later registration replaces an earlier one.
        count: The function.
    """
    _RESULT_COUNTS[album_type] = count


def registered_count(album_type: str) -> ResultCount | None:
    """Give the function registered to count the results of one album type.

    Args:
        album_type: The album type.

    Returns:
        The function :func:`album_view` calls for it, or ``None`` if none is registered.
    """
    return _RESULT_COUNTS.get(album_type)


def album_row(conn: sqlite3.Connection, public_id: str) -> AlbumRow | None:
    """Read an album by public ID.

    Args:
        conn: A library connection.
        public_id: The public ID, compared exactly.

    Returns:
        The album, or ``None`` if there is none with this ID.
    """
    row = conn.execute(
        f"SELECT {_ALBUM_COLUMNS} FROM album WHERE public_id = ?", (public_id,)
    ).fetchone()
    return None if row is None else AlbumRow(*row)


def user_album_row(conn: sqlite3.Connection, name_key: str) -> AlbumRow | None:
    """Read the user album whose name compares equal (external-lookup §2 ``name``, T265).

    System albums have no name, so they never match (schema ``CHECK``).

    Args:
        conn: A library connection.
        name_key: The comparison key of the name (``domain.names.cmp_key``), compared exactly.

    Returns:
        The album, or ``None`` if no album's ``name_key`` is this one (it is unique).
    """
    row = conn.execute(
        f"SELECT {_ALBUM_COLUMNS} FROM album WHERE name_key = ?", (name_key,)
    ).fetchone()
    return None if row is None else AlbumRow(*row)


def album_rows(conn: sqlite3.Connection) -> list[AlbumRow]:
    """Read every album.

    Args:
        conn: A library connection.

    Returns:
        The albums by internal ID.
    """
    rows = conn.execute(f"SELECT {_ALBUM_COLUMNS} FROM album ORDER BY id")
    return [AlbumRow(*row) for row in rows]


def album_view(
    conn: sqlite3.Connection, roots: Collection[str], album: AlbumRow, system_count: int
) -> AlbumView:
    """Give an album with its database result count.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The album.
        system_count: The album's own configured count if it is Recently added or Random.

    Returns:
        The album view.

    Raises:
        UnknownAlbumTypeError: If no count function is registered for the album's type.
    """
    count = _RESULT_COUNTS.get(album.type)
    if count is None:
        raise UnknownAlbumTypeError(f"no result count for album type {album.type!r}")
    return AlbumView(*album, picture_count=count(conn, roots, album, system_count))
