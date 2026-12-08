"""Export the library to a file: format v2 of contracts/export-format.md (tasks T135, PRD §7.13).

Format v2 (T260) holds the smart definitions in query format v2, with the ``path`` category.

- Every picture record is written as stored, valid or not, whatever the current Sources and the
  current location settings (export-format §2, user decision 2026-12-03). Optional fields without
  a value are left out, such as ``file_size`` (T252) of a record not scanned since the migration.
  All paths are identity keys, so the file holds no credentials.
- Standard and smart albums are written; system albums are not. Damaged albums (a malformed
  public ID, or a smart definition that cannot be read) are left out with a log warning and
  counted; so are standard album members pointing at an album whose public ID is malformed.
- Everything is read in one read transaction (a WAL snapshot), so a write job running meanwhile
  does not show. The export is not a write job and changes nothing in the library.
- Progress is one stage, "Writing", counting the records written (pictures, then albums) of all
  of them; cancel is asked before each record (research R15).
"""

from __future__ import annotations

import json
import time
from typing import Iterable, Iterator, NamedTuple

from ..domain import names, times
from ..domain.albums import Folder, Picture
from ..kodi import log, settings, ui, vfs
from ..storage import albums, db, migrations, pictures, smart

_FORMAT = "picturelib-export"
_FORMAT_VERSION = 2
_STAMP = "%Y%m%d-%H%M%S"
_WRITING = 30500


class ExportResult(NamedTuple):
    """What an export wrote.

    Attributes:
        path: The written file, in the folder as given: it may carry credentials, so show or log
            it only through ``redact``.
        pictures: The picture records written.
        albums: The albums written.
        damaged: The albums left out because they are damaged.
    """

    path: str
    pictures: int
    albums: int
    damaged: int


class _Cancelled(Exception):
    """The user cancelled the export."""


def _picture_entry(record: pictures.PictureRecord) -> dict[str, object]:
    """Build a record's entry: its stored values, without the optional fields that have none.

    Args:
        record: The record.

    Returns:
        The entry, in the contract's field order. The required fields are never ``NULL``.
    """
    entry: dict[str, object] = {
        "key": record.identity_key,
        "source_root": record.source_root,
        "rel_path": record.rel_path,
        "media_type": record.media_type,
        "added_at": record.added_at,
        "file_mtime": record.file_mtime,
        "file_size": record.file_size,
        "taken_at": record.taken_at,
        "orientation": record.orientation,
        "width": record.width,
        "height": record.height,
        "location_state": record.location_state,
        "latitude": record.latitude,
        "longitude": record.longitude,
        "country": record.country,
        "city": record.city,
    }
    return {field: value for field, value in entry.items() if value is not None}


def _members(
    conn: db.Connection, album_id: int, public_ids: dict[int, str]
) -> list[dict[str, str]]:
    """Build a standard album's members in the order added.

    Args:
        conn: A library connection, in the export's read transaction.
        album_id: The album.
        public_ids: The public ID of every user album, by internal ID.

    Returns:
        ``{"kind", "ref"}`` per member, each once at its first place: the two records of one
        file are one picture member. Members pointing at an album with a malformed public ID
        are left out.
    """
    refs: list[tuple[str, str]] = []
    for member in albums.members(conn, album_id):
        if isinstance(member, Picture):
            refs.append(("picture", member.identity_key))
        elif isinstance(member, Folder):
            refs.append(("folder", member.path))
        elif names.is_user_id(public_ids[member.album_id]):
            refs.append(("album", public_ids[member.album_id]))
    return [{"kind": kind, "ref": ref} for kind, ref in dict.fromkeys(refs)]


def _album_entry(
    conn: db.Connection, album: albums.UserAlbum, public_ids: dict[int, str]
) -> dict[str, object] | None:
    """Build an album's entry.

    Args:
        conn: A library connection, in the export's read transaction.
        album: The album.
        public_ids: The public ID of every user album, by internal ID.

    Returns:
        The entry, in the contract's field order; ``None`` if the album is damaged: its public
        ID is malformed, or it is a smart album whose definition cannot be read.
    """
    if not names.is_user_id(album.public_id):
        return None
    entry: dict[str, object] = {
        "public_id": album.public_id,
        "type": album.type,
        "name": album.name,
        "created_at": album.created_at,
        "modified_at": album.modified_at,
        "poster": album.poster,
    }
    if album.type == "standard":
        entry["members"] = _members(conn, album.id, public_ids)
        return entry
    query = smart.load_smart(conn, album.id)
    if query is None:
        return None
    entry["query"] = query.to_json()
    return entry


def _album_entries(conn: db.Connection) -> tuple[list[dict[str, object]], int]:
    """Build the entries of the albums to export.

    Args:
        conn: A library connection, in the export's read transaction.

    Returns:
        The entries and the number of damaged albums left out.
    """
    listed = albums.user_albums(conn)
    public_ids = {album.id: album.public_id for album in listed}
    entries: list[dict[str, object]] = []
    damaged = 0
    for album in listed:
        entry = _album_entry(conn, album, public_ids)
        if entry is None:
            log.warning(f"export: left out damaged album {album.public_id!r} ({album.type})")
            damaged += 1
        else:
            entries.append(entry)
    return entries, damaged


def _records(entries: Iterable[dict[str, object]], progress: ui.Progress) -> Iterator[str]:
    """Write entries as the items of a JSON array, counting each one written.

    Args:
        entries: The entries.
        progress: Where to count the records and ask for cancel, before each one.

    Yields:
        One piece of text per entry.

    Raises:
        _Cancelled: If the user cancelled.
    """
    separator = "\n"
    for entry in entries:
        if progress.cancelled():
            raise _Cancelled
        yield separator + json.dumps(entry, ensure_ascii=False)
        separator = ",\n"
        progress.advance(1)


def _chunks(
    conn: db.Connection,
    header: dict[str, object],
    album_entries: list[dict[str, object]],
    progress: ui.Progress,
) -> Iterator[str]:
    """Write the whole file, reading the pictures as it goes.

    Args:
        conn: A library connection, in the export's read transaction.
        header: The top-level fields before the arrays.
        album_entries: The albums' entries.
        progress: Where to count the records and ask for cancel.

    Yields:
        The file's text in pieces.
    """
    # The header object without its closing brace, so the arrays follow inside it.
    yield json.dumps(header, ensure_ascii=False)[:-1] + ', "pictures": ['
    entries = (_picture_entry(record) for record in pictures.iter_records(conn))
    yield from _records(entries, progress)
    yield '\n], "albums": ['
    yield from _records(album_entries, progress)
    yield "\n]}\n"


def _write(dest_folder: str, now: float, progress: ui.Progress) -> ExportResult:
    """Read the library in one read transaction and write it to the file.

    Args:
        dest_folder: The folder the user chose.
        now: The export time.
        progress: Where to report the records written and ask for cancel.

    Returns:
        What was written.

    Raises:
        _Cancelled: If the user cancelled; nothing is left in the folder.
    """
    conn = db.open_library()
    try:
        with db.transaction(conn):
            album_entries, damaged = _album_entries(conn)
            count = pictures.count(conn)
            header: dict[str, object] = {
                "format": _FORMAT,
                "format_version": _FORMAT_VERSION,
                "schema_version": migrations.user_version(conn),
                "addon_version": settings.addon_version(),
                "exported_at": times.format_local(now),
            }
            progress.stage(_WRITING, count + len(album_entries))
            name = f"picturelib-export-{time.strftime(_STAMP, time.localtime(now))}.json"
            chunks = _chunks(conn, header, album_entries, progress)
            path = vfs.write_text_atomic(dest_folder, name, chunks)
    finally:
        conn.close()
    return ExportResult(path, count, len(album_entries), damaged)


def export_library(dest_folder: str, progress: ui.Progress) -> ExportResult | None:
    """Write the library's records and user albums to a new file in a folder.

    The file is ``picturelib-export-YYYYMMDD-HHMMSS.json`` in local time, ``-2``, ``-3``, ... if
    that name is taken. Everything is read in one read transaction, a snapshot of the library;
    nothing in the library changes and no picture is read. It is written to a temporary file
    renamed when complete, so a cancel or an error leaves nothing in the folder.

    Args:
        dest_folder: The folder the user chose; it may carry credentials.
        progress: Where to report the records written and ask for cancel, once per record.

    Returns:
        What was written; ``None`` if the user cancelled.

    Raises:
        OSError: If the file could not be written.
    """
    try:
        result = _write(dest_folder, time.time(), progress)
    except _Cancelled:
        return None
    log.info(
        f"export: wrote {result.path}: {result.pictures} pictures, {result.albums} albums,"
        f" {result.damaged} damaged albums left out"
    )
    return result
