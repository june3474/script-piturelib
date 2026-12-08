"""Import an export file (format v2, or v1) into the library (tasks T136, export-format.md §3-§5).

The settings action reads and checks the file first, then runs one ``import`` write job: preview,
confirmation, import (PRD §7.13, research R15, R16).

1. :func:`load_and_validate`, before the job, writing nothing (cancel changes nothing):

   - *Checking the file* (no total): a file that is not a readable PictureLib export, has a newer
     ``format_version``, or breaks a rule of export-format §3 raises :class:`ImportRejected`
     with a machine-readable kind and where it failed, and is logged. A hand-edited file is
     untrusted: ``bool`` is no integer, ``NaN`` and ``Infinity`` are no numbers, a too deep or
     not UTF-8 file is no export. Unknown fields are ignored, except in a smart ``query``.
     ``system.*`` album rows are not checked; the merge ignores them. An older version goes
     through :data:`UPGRADES` first. A smart ``query`` breaking query format v2, such as an
     ``in`` path condition that is not the only condition, rejects the file like any other
     format violation; a path condition's folder is not checked (PRD §7.13).
   - *Checking access*, counting folders: records of roots that are not current Sources are not
     listed; each current root is listed first (one that does not open makes its records
     inaccessible), then each folder of the file's pictures once. A record is accessible if its
     stored file name is a file of the listing. No picture is read, no exclusion rule applies,
     no Source is added.

2. :func:`preview` runs the merge in the job's connection and rolls it back: the
   :class:`ImportReport` is exactly what the import then does.
3. :func:`apply_import` backs the library up (reason ``import``), then merges in one transaction
   that also ends the job ``succeeded``, and logs what it did. Cancel rolls the merge back; the
   backup stays.

The merge, counting the file's pictures and album rows:

- Records: skipped if not accessible; an existing one (same root and key) keeps its ID and values
  and fills only its empty fields (``file_size`` included, T252); a new one keeps ``added_at``,
  ``file_mtime`` and ``file_size``, which a file written before T252 does not have. Location
  values follow the lower of the record's (an existing one) or the file's (a new one) location
  state and the current settings' (export-format §4 "위치"); coordinates go only as a pair.
- Albums, matched by public ID: a new one keeps its times and gets a free name (`` (2)``, ...);
  the library's standard album keeps its name and order and gets the file's new members after
  its own; a smart album or one of the other type is skipped. Members, ``album`` conditions and
  posters resolve against the merged library and the current Sources (pictures by their
  representative record); what resolves to nothing is left out, and so is an album edge that
  closes a cycle of the merged graph, in file order. A poster is set only if the merged album's
  result holds it, judged once every album is merged; then the new empty albums (no member, no
  date, place, folder, album or path condition; PRD §7.5) are named. No album is ever deleted,
  whatever "Delete empty albums automatically" says.

Every path stored or logged is an identity key, without credentials (constitution III).
"""

from __future__ import annotations

import collections
import datetime
import json
import math
import re
from typing import Any, Callable, Dict, NamedTuple

from ..domain import names, paths
from ..domain.albums import Folder, Member, MemberAlbum, Picture, find_cycle
from ..domain.smart import Category, SmartQuery, SmartQueryFormatError, tidy_parens
from ..kodi import jsonrpc, log, settings, ui, vfs
from ..library import albums as library_albums
from ..library import sources, writer
from ..storage import albums as album_repo
from ..storage import backup, db, jobs, pictures, readmodels, representative, smart
from ..storage.pictures import PictureRecord

# Why a file is rejected before anything starts (export-format §3).
NOT_EXPORT = "not_export"
NEWER_VERSION = "newer_version"
INVALID = "invalid"

FORMAT_VERSION = 2
JsonObject = Dict[str, object]


def _upgrade_1(document: JsonObject) -> JsonObject:
    """Bring a format 1 file to format 2 (T260, export-format §5).

    Version 2 changed only the smart ``query``, to query format v2; ``SmartQuery.from_json``
    reads a v1 query as v2, with an empty ``path`` category, so nothing else changes.

    Args:
        document: The version 1 file's top-level object.

    Returns:
        The same content as a version 2 file.
    """
    return {**document, "format_version": 2}


# The conversion of a file of an older format version ``n`` to version ``n + 1``, by ``n``.
UPGRADES: dict[int, Callable[[JsonObject], JsonObject]] = {1: _upgrade_1}

# What the access check found for a picture entry.
ACCESSIBLE, NO_SOURCE, INACCESSIBLE = "accessible", "no_source", "inaccessible"

_FORMAT = "picturelib-export"
_CHECKING_FILE = 30501
_CHECKING_ACCESS = 30502
_MERGING = 30503
_FOLDERS = 30403
_LOCAL_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")
_UTC_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# The largest SQLite INTEGER.
_MAX_INTEGER = 2**63 - 1
_MEMBER_KINDS = ("picture", "folder", "album")


class ImportRejected(Exception):
    """The file is not imported: nothing started (export-format §3).

    Attributes:
        kind: :data:`NOT_EXPORT`, :data:`NEWER_VERSION` or :data:`INVALID`.
        where: Where in the file it failed, such as ``pictures[2].key``; ``$`` for the whole file.
    """

    def __init__(self, kind: str, where: str) -> None:
        """Keep why and where.

        Args:
            kind: Why the file is rejected.
            where: Where in the file.
        """
        super().__init__(kind, where)
        self.kind = kind
        self.where = where


class ImportPicture(NamedTuple):
    """A picture entry of the file and what the access check found.

    Attributes:
        record: The entry's values.
        status: ``accessible``, ``no_source`` or ``inaccessible``.
    """

    record: PictureRecord
    status: str


class ImportAlbum(NamedTuple):
    """A user album entry of the file.

    Attributes:
        public_id: Its public ID, a lower-case UUID.
        type: ``standard`` or ``smart``.
        name: Its name, normalised.
        created_at: When it was created.
        modified_at: When it was last changed.
        poster: The poster's identity key, or ``None``.
        members: A standard album's ``(kind, ref)`` members in order; empty for a smart album.
        query: A smart album's definition; ``None`` for a standard album.
    """

    public_id: str
    type: str
    name: str
    created_at: str
    modified_at: str
    poster: str | None
    members: tuple[tuple[str, str], ...]
    query: SmartQuery | None


class ImportPlan(NamedTuple):
    """A checked file, ready to preview or import.

    Attributes:
        pictures: The picture entries in file order.
        albums: The user album entries in file order.
        system_albums: How many ``system.*`` album rows the file has; they are ignored.
        roots: The identity keys of the current Source roots when the file was checked.
        missing_roots: The Source roots of the file that are not current Sources, each once.
    """

    pictures: tuple[ImportPicture, ...]
    albums: tuple[ImportAlbum, ...]
    system_albums: int
    roots: tuple[str, ...]
    missing_roots: tuple[str, ...]


class ImportReport(NamedTuple):
    """What an import does (export-format §4 "결과").

    Attributes:
        records_added: New picture records.
        records_filled: Existing records whose empty fields were filled in.
        records_unchanged: Records already present with nothing to fill in.
        records_no_source: Records whose Source root is not a current Source.
        records_inaccessible: Records whose file could not be found.
        albums_added: New albums.
        albums_changed: Existing standard albums that got members or a poster.
        albums_unchanged: Existing standard albums with nothing to add.
        albums_smart_kept: Smart albums whose public ID a smart album already has.
        albums_other_type: Albums whose public ID an album of the other type has.
        albums_system: ``system.*`` album rows, ignored.
        missing_roots: The Source roots to register to import their records, each once.
        renamed: ``(name in the file, name given)`` of the new albums renamed.
        members_left_out: Members that point at nothing in the merged library or close a cycle.
        conditions_left_out: ``album`` conditions that do the same.
        albums_with_left_out: Albums merged that lose at least one member or ``album``
            condition (the preview's count); a poster left out does not count.
        posters_left_out: Posters not found, or not in their album's result.
        empty_albums: The names of the new empty albums (``library.albums.is_empty_album``).
    """

    records_added: int
    records_filled: int
    records_unchanged: int
    records_no_source: int
    records_inaccessible: int
    albums_added: int
    albums_changed: int
    albums_unchanged: int
    albums_smart_kept: int
    albums_other_type: int
    albums_system: int
    missing_roots: tuple[str, ...]
    renamed: tuple[tuple[str, str], ...]
    members_left_out: int
    conditions_left_out: int
    albums_with_left_out: int
    posters_left_out: int
    empty_albums: tuple[str, ...]

    @property
    def records_imported(self) -> int:
        """Give N: the records added or filled in.

        Returns:
            The count.
        """
        return self.records_added + self.records_filled

    @property
    def albums_imported(self) -> int:
        """Give M: the albums added, or changed by members or a poster.

        Returns:
            The count.
        """
        return self.albums_added + self.albums_changed

    @property
    def records_skipped(self) -> int:
        """Give K: the file's records not in N.

        Returns:
            The count.
        """
        return self.records_unchanged + self.records_no_source + self.records_inaccessible

    @property
    def albums_skipped(self) -> int:
        """Give L: the file's album rows not in M.

        Returns:
            The count.
        """
        return (
            self.albums_unchanged
            + self.albums_smart_kept
            + self.albums_other_type
            + self.albums_system
        )


# --- reading and checking the file (export-format §3) --------------------------------------------


def _not_a_number(text: str) -> float:
    """Refuse ``NaN`` and ``Infinity``, which Python's JSON reader would take.

    Args:
        text: The constant as written.

    Raises:
        ValueError: Always.
    """
    raise ValueError(f"not a JSON number: {text}")


def _finite(text: str) -> float:
    """Read a JSON number with a fraction or exponent, refusing what overflows to infinity.

    Args:
        text: The number as written.

    Returns:
        The number.

    Raises:
        ValueError: If it is not finite, such as ``1e400``.
    """
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"not a finite number: {text}")
    return value


def _parsed(data: bytes) -> object:
    """Decode a file's bytes as UTF-8 JSON.

    A byte order mark is skipped. Lone surrogates (escaped UTF-16 halves) are refused here: they
    decode, but no UTF-8 text, and so no database value, can hold them.

    Args:
        data: The file's bytes.

    Returns:
        The JSON value.

    Raises:
        ImportRejected: :data:`NOT_EXPORT` at ``$`` if the bytes are not such JSON, or nest too
            deeply to read.
    """
    try:
        value = json.loads(
            data.decode("utf-8-sig"), parse_constant=_not_a_number, parse_float=_finite
        )
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as error:
        raise ImportRejected(NOT_EXPORT, "$") from error
    return value


def _upgraded(document: JsonObject) -> JsonObject:
    """Bring a file of an older format version to the current one.

    Args:
        document: The file's top-level object.

    Returns:
        The file in the current format version.

    Raises:
        ImportRejected: :data:`NEWER_VERSION` for a version above :data:`FORMAT_VERSION`;
            :data:`INVALID` for no version, one below 1, or one without an upgrade.
    """
    version = document.get("format_version")
    if type(version) is not int:
        raise ImportRejected(INVALID, "format_version")
    if version > FORMAT_VERSION:
        raise ImportRejected(NEWER_VERSION, "format_version")
    while version < FORMAT_VERSION:
        upgrade = UPGRADES.get(version)
        if upgrade is None:
            raise ImportRejected(INVALID, "format_version")
        document, version = upgrade(document), version + 1
    return document


def _read(path: str) -> JsonObject:
    """Read a file and check that it is a PictureLib export of a version this add-on reads.

    Args:
        path: The file.

    Returns:
        Its top-level object, in the current format version.

    Raises:
        ImportRejected: If it is not, with :data:`NOT_EXPORT` or :data:`NEWER_VERSION`.
    """
    with vfs.RangeReader(path) as reader:
        data = reader.read_range(0, reader.size)
    document = _parsed(data)
    if not isinstance(document, dict):
        raise ImportRejected(NOT_EXPORT, "$")
    if document.get("format") != _FORMAT:
        raise ImportRejected(NOT_EXPORT, "format")
    return _upgraded(document)


def _object(value: object, where: str) -> dict[str, Any]:
    """Require a JSON object.

    Args:
        value: The value.
        where: Its place in the file.

    Returns:
        The object.

    Raises:
        ImportRejected: :data:`INVALID` at ``where`` if it is not one.
    """
    if not isinstance(value, dict):
        raise ImportRejected(INVALID, where)
    return value


def _array(value: object, where: str) -> list[Any]:
    """Require a JSON array.

    Args:
        value: The value.
        where: Its place in the file.

    Returns:
        The array.

    Raises:
        ImportRejected: :data:`INVALID` at ``where`` if it is not one.
    """
    if not isinstance(value, list):
        raise ImportRejected(INVALID, where)
    return value


def _field(
    entry: dict[str, Any],
    where: str,
    name: str,
    valid: Callable[[Any], bool],
    *,
    required: bool = True,
) -> Any:
    """Read a field of an entry and check it.

    Args:
        entry: The entry.
        where: The entry's place in the file.
        name: The field.
        valid: Whether a value is allowed; never given ``None``.
        required: Whether the field must have a value; ``null`` or a missing optional field
            reads as ``None`` (export-format §2).

    Returns:
        The value, or ``None`` for an optional field without one.

    Raises:
        ImportRejected: :data:`INVALID` at ``<where>.<name>``.
    """
    value = entry.get(name)
    if value is None and not required:
        return None
    if value is None or not valid(value):
        raise ImportRejected(INVALID, f"{where}.{name}")
    return value


def _is_text(value: Any) -> bool:
    """Tell whether a value is a string.

    Args:
        value: The value.

    Returns:
        True for a string.
    """
    return isinstance(value, str)


def _is_time(value: Any, form: re.Pattern[str], parse: str) -> bool:
    """Tell whether a value is a real date and time written in one form.

    Args:
        value: The value.
        form: The exact form.
        parse: The ``strptime`` format of that form.

    Returns:
        True for a string of that form naming a real moment.
    """
    if not isinstance(value, str) or form.fullmatch(value) is None:
        return False
    try:
        datetime.datetime.strptime(value, parse)
    except ValueError:
        return False
    return True


def _is_local_time(value: Any) -> bool:
    """Tell whether a value is a stored local time ``YYYY-MM-DD HH:MM:SS`` (data-model §2).

    Args:
        value: The value.

    Returns:
        True for a real local time in that form.
    """
    return _is_time(value, _LOCAL_TIME, "%Y-%m-%d %H:%M:%S")


def _is_utc_time(value: Any) -> bool:
    """Tell whether a value is a stored file time ``YYYY-MM-DDTHH:MM:SSZ`` (UTC, T194).

    Args:
        value: The value.

    Returns:
        True for a real time in that form.
    """
    return _is_time(value, _UTC_TIME, "%Y-%m-%dT%H:%M:%SZ")


def _integer_in(low: int, high: int) -> Callable[[Any], bool]:
    """Make the check of an integer range; ``bool`` is not an integer here.

    Args:
        low: The lowest value allowed.
        high: The highest value allowed.

    Returns:
        The check.
    """
    return lambda value: type(value) is int and low <= value <= high


def _number_in(low: float, high: float) -> Callable[[Any], bool]:
    """Make the check of a number range; ``bool`` is not a number here.

    Args:
        low: The lowest value allowed.
        high: The highest value allowed.

    Returns:
        The check.
    """
    return lambda value: type(value) in (int, float) and low <= value <= high


def _is_key(value: Any) -> bool:
    """Tell whether a value is an identity key: normalised, so it has no credentials (R6).

    Args:
        value: The value.

    Returns:
        True for a non-empty string that is its own identity key.
    """
    return isinstance(value, str) and value != "" and paths.identity_key(value) == value


def _is_relative(value: Any) -> bool:
    """Tell whether a value is a path below a Source root (export-format §3).

    Args:
        value: The value.

    Returns:
        True for a string whose ``/``-separated segments are none of empty, ``.`` and ``..``.
    """
    return isinstance(value, str) and all(
        segment not in ("", ".", "..") for segment in value.split("/")
    )


def _picture_entry(value: object, where: str) -> PictureRecord:
    """Check a picture entry.

    Args:
        value: The entry.
        where: Its place in the file.

    Returns:
        Its values.

    Raises:
        ImportRejected: :data:`INVALID` at the first field that breaks a rule.
    """
    entry = _object(value, where)
    root = _field(entry, where, "source_root", _is_key)
    rel_path = _field(entry, where, "rel_path", _is_relative)

    def is_own_key(key: Any) -> bool:
        """Tell whether the key is the record's: its root and relative path, normalised.

        Args:
            key: The value.

        Returns:
            True if it is, and lies below the root by a relative path.
        """
        expected = paths.identity_key(f"{root}/{rel_path}")
        return key == expected and paths.is_under(root, key) and _is_relative(key[len(root) + 1 :])

    def optional(name: str, valid: Callable[[Any], bool]) -> Any:
        """Read an optional field.

        Args:
            name: The field.
            valid: Whether a value is allowed.

        Returns:
            The value, or ``None``.
        """
        return _field(entry, where, name, valid, required=False)

    return PictureRecord(
        identity_key=_field(entry, where, "key", is_own_key),
        source_root=root,
        rel_path=rel_path,
        media_type=_field(entry, where, "media_type", lambda v: v in ("image", "video")),
        added_at=_field(entry, where, "added_at", _is_local_time),
        file_mtime=optional("file_mtime", _is_utc_time),
        taken_at=optional("taken_at", _is_local_time),
        orientation=optional("orientation", _integer_in(1, 8)),
        width=optional("width", _integer_in(1, _MAX_INTEGER)),
        height=optional("height", _integer_in(1, _MAX_INTEGER)),
        latitude=optional("latitude", _number_in(-90, 90)),
        longitude=optional("longitude", _number_in(-180, 180)),
        country=optional("country", _is_text),
        city=optional("city", _is_text),
        location_state=_field(entry, where, "location_state", _integer_in(0, 2)),
        file_size=optional("file_size", _integer_in(0, _MAX_INTEGER)),
    )


def _member(value: object, where: str) -> tuple[str, str]:
    """Check a standard album member.

    Args:
        value: The member.
        where: Its place in the file.

    Returns:
        ``(kind, ref)``.

    Raises:
        ImportRejected: :data:`INVALID` at its ``kind`` or ``ref`` if either breaks a rule.
    """
    entry = _object(value, where)
    kind = _field(entry, where, "kind", lambda v: v in _MEMBER_KINDS)

    def is_ref(ref: Any) -> bool:
        """Tell whether the reference fits the kind.

        Args:
            ref: The value.

        Returns:
            An identity key for a picture or folder; for an album, a user album's public ID or a
            system album's, which the merge leaves out (export-format §3, §4).
        """
        if kind == "album":
            return isinstance(ref, str) and (names.is_user_id(ref) or names.is_system_id(ref))
        return _is_key(ref)

    return kind, _field(entry, where, "ref", is_ref)


def _query(value: object, where: str) -> SmartQuery:
    """Check a smart album's definition: query format v2 or v1, read strictly (export-format §5).

    The ``in`` path rule (``path_in_not_alone``) is part of the check; a path condition's folder
    is taken as written, without asking the Sources or the file system (PRD §7.13).

    Args:
        value: The definition.
        where: Its place in the file.

    Returns:
        The definition.

    Raises:
        ImportRejected: :data:`INVALID` at ``where`` if it cannot be read or breaks a rule,
            unknown keys and unmatched parentheses included.
    """
    try:
        query = SmartQuery.from_json(value)
    except SmartQueryFormatError as error:
        raise ImportRejected(INVALID, where) from error
    if query.validate():
        raise ImportRejected(INVALID, where)
    return query


def _is_name(value: Any) -> bool:
    """Tell whether a value is an allowed album name (data-model §5).

    Args:
        value: The value.

    Returns:
        True for a string that is not empty once stripped and at most 40 columns wide.
    """
    return isinstance(value, str) and names.validate_album_name(value) is None


def _album_entry(value: object, where: str) -> ImportAlbum | None:
    """Check a user album entry.

    Args:
        value: The entry.
        where: Its place in the file.

    Returns:
        The album; ``None`` for a ``system.*`` row, which is not checked (export-format §3).

    Raises:
        ImportRejected: :data:`INVALID` at the first field that breaks a rule.
    """
    entry = _object(value, where)
    public_id = entry.get("public_id")
    if isinstance(public_id, str) and public_id.startswith("system."):
        return None
    public_id = _field(
        entry, where, "public_id", lambda v: isinstance(v, str) and names.is_user_id(v)
    )
    album_type = _field(entry, where, "type", lambda v: v in ("standard", "smart"))
    name = _field(entry, where, "name", _is_name)
    created_at = _field(entry, where, "created_at", _is_local_time)
    modified_at = _field(entry, where, "modified_at", _is_local_time)
    poster = _field(entry, where, "poster", _is_key, required=False)
    members: tuple[tuple[str, str], ...] = ()
    query = None
    if album_type == "standard":
        listed = _array(entry.get("members"), f"{where}.members")
        members = tuple(_member(m, f"{where}.members[{i}]") for i, m in enumerate(listed))
    else:
        query = _query(entry.get("query"), f"{where}.query")
    normalized = names.normalize_name(name)
    return ImportAlbum(
        public_id, album_type, normalized, created_at, modified_at, poster, members, query
    )


def _pictures(document: JsonObject) -> list[PictureRecord]:
    """Check the picture entries.

    Args:
        document: The file.

    Returns:
        Their values, in file order.

    Raises:
        ImportRejected: :data:`INVALID` at the first entry that breaks a rule or repeats a
            ``(source_root, key)``.
    """
    records: list[PictureRecord] = []
    seen: set[tuple[str, str]] = set()
    for index, value in enumerate(_array(document.get("pictures"), "pictures")):
        where = f"pictures[{index}]"
        record = _picture_entry(value, where)
        if (record.source_root, record.identity_key) in seen:
            raise ImportRejected(INVALID, where)
        seen.add((record.source_root, record.identity_key))
        records.append(record)
    return records


def _albums(document: JsonObject) -> tuple[list[ImportAlbum], int]:
    """Check the album entries.

    Args:
        document: The file.

    Returns:
        The user albums in file order, and how many ``system.*`` rows there are.

    Raises:
        ImportRejected: :data:`INVALID` at the first entry that breaks a rule or repeats a
            public ID.
    """
    albums: list[ImportAlbum] = []
    system = 0
    seen: set[str] = set()
    for index, value in enumerate(_array(document.get("albums"), "albums")):
        where = f"albums[{index}]"
        album = _album_entry(value, where)
        if album is None:
            system += 1
            continue
        if album.public_id in seen:
            raise ImportRejected(INVALID, f"{where}.public_id")
        seen.add(album.public_id)
        albums.append(album)
    return albums, system


def _checked(path: str) -> tuple[list[PictureRecord], list[ImportAlbum], int]:
    """Read and check a whole file, logging a rejection.

    Args:
        path: The file.

    Returns:
        The picture entries, the user albums and the count of ``system.*`` rows.

    Raises:
        ImportRejected: If the file is not imported.
    """
    try:
        document = _read(path)
        records = _pictures(document)
        albums, system = _albums(document)
    except ImportRejected as rejection:
        log.warning(f"import: rejected {path}: {rejection.kind} at {rejection.where}")
        raise
    return records, albums, system


class _Folder(NamedTuple):
    """A folder of the file's pictures below one current Source root.

    Attributes:
        root: The owning Source root.
        rel: The folder below the root, ``/``-separated in disk notation; ``""`` for the root.
    """

    root: sources.SourceRoot
    rel: str

    def access(self) -> str:
        """Build the folder's path for Kodi now, credentials included (never show it).

        Returns:
            The access path, ending with a separator.
        """
        return paths.access_path(self.root.access_root, self.rel + "/" if self.rel else "")

    def name(self) -> str:
        """Give the folder name the progress dialog shows.

        Returns:
            The last segment of the folder's identity key (no credentials).
        """
        key = paths.identity_key(f"{self.root.identity_root}/{self.rel}")
        return key.rsplit("/", 1)[-1]


class _Listings:
    """The folder listings of one access check: each folder is listed once."""

    def __init__(self) -> None:
        """Start with nothing listed."""
        self._files: dict[str, frozenset[str] | None] = {}

    def files(self, access: str) -> frozenset[str] | None:
        """List a folder's file names, on first use only.

        Args:
            access: The folder's access path.

        Returns:
            The names of its files (not its subfolders); ``None`` if it cannot be listed.
        """
        if access not in self._files:
            try:
                entries = jsonrpc.get_directory(access)
            except jsonrpc.DirectoryUnavailable as error:
                log.debug(f"import: {error}")
                self._files[access] = None
            else:
                self._files[access] = frozenset(e.name for e in entries if not e.is_dir)
        return self._files[access]

    def holds(self, folder: _Folder, name: str) -> bool:
        """Tell whether a file is in its folder, its Source root opening first (export-format §4).

        Args:
            folder: The folder.
            name: The file name as stored (disk spelling).

        Returns:
            True if the root opens and the folder lists a file of that name.
        """
        if self.files(paths.access_path(folder.root.access_root, "")) is None:
            return False
        return name in (self.files(folder.access()) or frozenset())


def _check_access(
    records: list[PictureRecord], roots: list[sources.SourceRoot], progress: ui.Progress
) -> list[str] | None:
    """Find which records' files are in their folders, listing each folder once.

    Records of Sources that are not current Sources are not listed. No exclusion rule applies.

    Args:
        records: The file's records.
        roots: The current Source roots.
        progress: Where to count the folders checked and ask for cancel.

    Returns:
        Each record's status, in order; ``None`` if the user cancelled.
    """
    by_identity = {root.identity_root: root for root in roots}
    folders: dict[_Folder, list[int]] = {}
    statuses = [NO_SOURCE] * len(records)
    for index, record in enumerate(records):
        root = by_identity.get(record.source_root)
        if root is not None:
            folders.setdefault(_Folder(root, record.rel_path.rpartition("/")[0]), []).append(index)
    progress.stage(_CHECKING_ACCESS, len(folders), unit_id=_FOLDERS)
    listings = _Listings()
    for folder, indexes in folders.items():
        if progress.cancelled():
            return None
        for index in indexes:
            name = records[index].rel_path.rpartition("/")[2]
            statuses[index] = ACCESSIBLE if listings.holds(folder, name) else INACCESSIBLE
        progress.advance(1, folder.name())
    return statuses


def load_and_validate(path: str, progress: ui.Progress) -> ImportPlan | None:
    """Read and check a file, then check which of its pictures can be reached.

    1. Checking the file (no total): the file must be a PictureLib export this add-on reads and
       keep every rule of export-format §3; a rejection is logged and raised.
    2. Checking access, counting folders: each current Source root is listed first, then each
       folder of the file's pictures once; a record is accessible if its file name, as stored,
       is a file of that listing (as ``library.validity`` decides). No picture is read.

    Nothing is written, so cancel changes nothing.

    Args:
        path: The file, as Kodi's file browser gives it; it may carry credentials.
        progress: Where to report the stages and ask for cancel.

    Returns:
        The plan; ``None`` if the user cancelled.

    Raises:
        ImportRejected: If the file is not imported (export-format §3).
    """
    progress.stage(_CHECKING_FILE)
    records, albums, system = _checked(path)
    if progress.cancelled():
        return None
    roots = sources.load_sources().roots
    statuses = _check_access(records, roots, progress)
    if statuses is None:
        return None
    current = {root.identity_root for root in roots}
    missing = dict.fromkeys(r.source_root for r in records if r.source_root not in current)
    return ImportPlan(
        tuple(ImportPicture(record, status) for record, status in zip(records, statuses)),
        tuple(albums),
        system,
        tuple(root.identity_root for root in roots),
        tuple(missing),
    )


# --- merging (export-format §4) ------------------------------------------------------------------

# What the merge did with an entry, besides the access check's statuses. An existing album that
# got members or a poster is changed; one that got none is unchanged.
_ADDED, _FILLED, _UNCHANGED = "added", "filled", "unchanged"
_CHANGED, _SMART_KEPT, _OTHER_TYPE = "changed", "smart_kept", "other_type"
# What the merge leaves out of albums.
_MEMBERS, _CONDITIONS, _POSTERS = "members", "conditions", "posters"
# The fields an existing record takes from the file only while it has no value.
_FILLABLE = ("file_mtime", "taken_at", "orientation", "width", "height", "file_size")


class _Cancelled(Exception):
    """The user cancelled the merge; its transaction rolls back."""


class _Merge:
    """One merge of a plan into the library, in the caller's transaction."""

    def __init__(self, conn: db.Connection, plan: ImportPlan, progress: ui.Progress) -> None:
        """Prepare the merge.

        Args:
            conn: The job's connection, in a transaction.
            plan: The checked file.
            progress: Where to count the entries merged and ask for cancel.
        """
        self._conn = conn
        self._plan = plan
        self._progress = progress
        self._outcomes: collections.Counter[str] = collections.Counter()
        # The location_state the current settings ask for (PRD §7.14).
        self._location = int(
            readmodels.location_mode(settings.location_enabled(), settings.location_geocode())
        )

    def run(self) -> ImportReport:
        """Merge the pictures, then the albums.

        Returns:
            What the merge did.

        Raises:
            _Cancelled: If the user cancelled.
        """
        plan = self._plan
        self._progress.stage(_MERGING, len(plan.pictures) + len(plan.albums) + plan.system_albums)
        for picture in plan.pictures:
            self._check_cancel()
            self._outcomes[self._picture(picture)] += 1
            self._progress.advance(1)
        albums = _Albums(self._conn, plan.roots)
        targets = [albums.place(album) for album in plan.albums]
        albums.connect()
        for target in targets:
            self._check_cancel()
            if target is not None:
                albums.fill(target)
            self._progress.advance(1)
        self._check_cancel()
        self._progress.advance(plan.system_albums)
        empty = albums.finish([target for target in targets if target is not None])
        return self._report(albums, empty)

    def _check_cancel(self) -> None:
        """Stop if the user cancelled, before the next entry.

        Raises:
            _Cancelled: If the user cancelled.
        """
        if self._progress.cancelled():
            raise _Cancelled

    def _picture(self, picture: ImportPicture) -> str:
        """Merge one picture entry.

        Args:
            picture: The entry and its access status.

        Returns:
            The access status if it is not accessible, else ``_ADDED``, ``_FILLED`` or
            ``_UNCHANGED``.
        """
        if picture.status != ACCESSIBLE:
            return picture.status
        record = picture.record
        stored = pictures.get_record(self._conn, record.source_root, record.identity_key)
        if stored is None:
            pictures.upsert_picture(self._conn, _new_record(record, self._location))
            return _ADDED
        filled = _filled(stored, record, self._location)
        if filled == stored:
            return _UNCHANGED
        pictures.upsert_picture(self._conn, filled)
        return _FILLED

    def _report(self, albums: _Albums, empty: list[str]) -> ImportReport:
        """Build the report.

        Args:
            albums: The merged albums.
            empty: The names of the new empty albums.

        Returns:
            What the merge did.
        """
        outcomes, merged, left_out = self._outcomes, albums.outcomes, albums.left_out
        return ImportReport(
            records_added=outcomes[_ADDED],
            records_filled=outcomes[_FILLED],
            records_unchanged=outcomes[_UNCHANGED],
            records_no_source=outcomes[NO_SOURCE],
            records_inaccessible=outcomes[INACCESSIBLE],
            albums_added=merged[_ADDED],
            albums_changed=merged[_CHANGED],
            albums_unchanged=merged[_UNCHANGED],
            albums_smart_kept=merged[_SMART_KEPT],
            albums_other_type=merged[_OTHER_TYPE],
            albums_system=self._plan.system_albums,
            missing_roots=self._plan.missing_roots,
            renamed=tuple(albums.renamed),
            members_left_out=left_out[_MEMBERS],
            conditions_left_out=left_out[_CONDITIONS],
            albums_with_left_out=len(albums.losing),
            posters_left_out=left_out[_POSTERS],
            empty_albums=tuple(empty),
        )


class _Target(NamedTuple):
    """A file album the merge adds to: a new album, or the library's standard album of its ID.

    Attributes:
        album: The file's entry.
        id: The library album's internal ID.
        name: Its name in the library.
        existing: The library's album as it was; ``None`` for a new album.
    """

    album: ImportAlbum
    id: int
    name: str
    existing: readmodels.AlbumRow | None


class _Albums:
    """The albums of one merge (export-format §4 conflict table), in the merge's transaction.

    1. :meth:`place`: each file album is matched by public ID, or created with its own times
       and a free name, so that every album reference can resolve, forwards too.
    2. :meth:`fill`: members and ``album`` conditions are added in file order, resolved against
       the merged library; an edge that closes a cycle of the merged graph is left out.
    3. :meth:`finish`: posters, once every album is complete; then the new empty albums.
    """

    def __init__(self, conn: db.Connection, roots: tuple[str, ...]) -> None:
        """Start with the library's album names.

        Args:
            conn: The job's connection, in the merge's transaction, the pictures merged.
            roots: The identity keys of the current Source roots.
        """
        self._conn = conn
        self._roots = roots
        self._names = {names.cmp_key(r.name) for r in readmodels.album_rows(conn) if r.name}
        self._ids: dict[str, int] = {}
        self._graph: dict[int, list[int]] = {}
        self._grown: set[int] = set()
        self.outcomes: collections.Counter[str] = collections.Counter()
        self.left_out: collections.Counter[str] = collections.Counter()
        # The albums that lost a member or an ``album`` condition.
        self.losing: set[int] = set()
        self.renamed: list[tuple[str, str]] = []

    def place(self, album: ImportAlbum) -> _Target | None:
        """Match a file album with the library's album of its public ID, or create it.

        Args:
            album: The file's entry.

        Returns:
            What to add to; ``None`` if the album is skipped: the library's album of that ID
            is a smart album, or of the other type.
        """
        existing = readmodels.album_row(self._conn, album.public_id)
        if existing is None:
            name = self._free_name(album.name)
            album_id = album_repo.create_imported(
                self._conn, album.type, album.public_id, name, album.created_at, album.modified_at
            )
            self.outcomes[_ADDED] += 1
            return _Target(album, album_id, name, None)
        if existing.type != album.type:
            self.outcomes[_OTHER_TYPE] += 1
        elif album.type == "smart":
            self.outcomes[_SMART_KEPT] += 1
        else:
            return _Target(album, existing.id, str(existing.name), existing)
        return None

    def _free_name(self, wanted: str) -> str:
        """Find the first name no album has: the name, then `` (2)``, `` (3)``, ...

        Args:
            wanted: The file's name.

        Returns:
            The name to store, cut to width 40 with its suffix; taken from now on.
        """
        name, number = wanted, 1
        while names.cmp_key(name) in self._names:
            number += 1
            name = names.with_suffix(wanted, number)
        self._names.add(names.cmp_key(name))
        if name != wanted:
            self.renamed.append((wanted, name))
        return name

    def connect(self) -> None:
        """Read the user albums and the dependency graph once every file album is placed."""
        rows = readmodels.album_rows(self._conn)
        self._ids = {row.public_id: row.id for row in rows if row.type != "system"}
        self._graph = album_repo.dependency_edges(self._conn)

    def fill(self, target: _Target) -> None:
        """Add a file album's members, or store its definition.

        Args:
            target: The album.
        """
        query = target.album.query
        if query is None:
            self._add_members(target)
        else:
            smart.save_smart(self._conn, target.id, self._resolved(target.id, query))

    def _add_members(self, target: _Target) -> None:
        """Add a standard album's members after the ones it has, in file order, each once.

        Args:
            target: The album.
        """
        held = [] if target.existing is None else album_repo.members(self._conn, target.id)
        seen = {_member_key(member) for member in held}
        added: list[Member] = []
        for kind, ref in target.album.members:
            member = self._resolve(kind, ref)
            if member is not None and _member_key(member) in seen:
                continue
            if member is None or not self._may_hold(target.id, member):
                self.left_out[_MEMBERS] += 1
                self.losing.add(target.id)
                continue
            seen.add(_member_key(member))
            added.append(member)
        album_repo.append_members(self._conn, target.id, added)
        if added:
            self._grown.add(target.id)

    def _resolve(self, kind: str, ref: str) -> Member | None:
        """Find what a member points at in the merged library (export-format §4).

        Args:
            kind: ``picture``, ``folder`` or ``album``.
            ref: The identity key, or the album's public ID.

        Returns:
            A picture by its file's representative record, a folder with a current Source's
            record below it, or a user album; ``None`` if there is no such thing.
        """
        if kind == "album":
            album_id = self._ids.get(ref)
            return None if album_id is None else MemberAlbum(album_id)
        if kind == "folder":
            return Folder(ref) if representative.any_below(self._conn, self._roots, ref) else None
        picture_id = representative.record_of(self._conn, self._roots, ref)
        return None if picture_id is None else Picture(picture_id, ref)

    def _may_hold(self, holder: int, member: Member) -> bool:
        """Tell whether an album may hold a member: an album member must close no cycle.

        Args:
            holder: The standard album.
            member: The resolved member, not held yet.

        Returns:
            True for a picture or folder; for an album, whether its edge was added.
        """
        return not isinstance(member, MemberAlbum) or self._edge(holder, member.album_id)

    def _edge(self, holder: int, target: int) -> bool:
        """Add a dependency edge unless it closes a cycle of the merged graph.

        Args:
            holder: The album that would depend on ``target``.
            target: The album it would depend on.

        Returns:
            Whether the edge was added.
        """
        edges = [*self._graph.get(holder, ()), target]
        if find_cycle(self._graph, holder, edges) is not None:
            return False
        self._graph[holder] = edges
        return True

    def _resolved(self, album_id: int, query: SmartQuery) -> SmartQuery:
        """Leave out the ``album`` conditions on missing albums or closing a cycle.

        Args:
            album_id: The smart album.
            query: Its definition, values as public IDs.

        Returns:
            The definition to store; parentheses tidied if a condition went (data-model §6.3).
        """
        categories: list[Category] = []
        dropped = 0
        for category in query.categories:
            if category.category == "album":
                kept = tuple(c for c in category.conditions if self._refers(album_id, c.value))
                dropped += len(category.conditions) - len(kept)
                category = category._replace(conditions=kept)
            categories.append(category)
        self.left_out[_CONDITIONS] += dropped
        if dropped:
            self.losing.add(album_id)
        return query._replace(categories=tidy_parens(categories)) if dropped else query

    def _refers(self, album_id: int, value: object) -> bool:
        """Tell whether an ``album`` condition can stay, adding its edge.

        Args:
            album_id: The smart album.
            value: The condition's public ID.

        Returns:
            True if a user album has that ID and depending on it closes no cycle.
        """
        target = self._ids.get(str(value))
        return target is not None and self._edge(album_id, target)

    def finish(self, targets: list[_Target]) -> list[str]:
        """Set the posters, change the grown library albums, and find the new empty albums.

        Args:
            targets: The albums added to, in file order.

        Returns:
            The names of the new empty albums (``library.albums.is_empty_album``).
        """
        empty: list[str] = []
        for target in targets:
            poster = self._poster(target)
            if target.existing is None:
                if poster is not None:
                    album_repo.set_poster(self._conn, target.id, poster)
                if library_albums.is_empty_album(self._conn, target.id):
                    empty.append(target.name)
            elif poster is not None or target.id in self._grown:
                kept = target.existing.poster_id if poster is None else poster
                album_repo.update_album(self._conn, target.id, target.name, kept)
                self.outcomes[_CHANGED] += 1
            else:
                self.outcomes[_UNCHANGED] += 1
        return empty

    def _poster(self, target: _Target) -> int | None:
        """Find the file's poster for an album, if the album takes one.

        Args:
            target: The album.

        Returns:
            The poster's record: the representative record of its file, if the merged album's
            result holds it; ``None`` if the file has none, the library album has one already,
            or it is left out.
        """
        poster = target.album.poster
        if poster is None or (
            target.existing is not None and target.existing.poster_id is not None
        ):
            return None
        picture_id = representative.record_of(self._conn, self._roots, poster)
        if picture_id is None or not library_albums.poster_in_result(
            self._conn, self._roots, target.id, picture_id
        ):
            self.left_out[_POSTERS] += 1
            return None
        return picture_id


def _member_key(member: Member) -> tuple[str, object]:
    """Give what makes two members the same: the file, the folder, or the album.

    Args:
        member: The member.

    Returns:
        The kind and the identity key, folder key or album ID.
    """
    if isinstance(member, Picture):
        return "picture", member.identity_key
    if isinstance(member, Folder):
        return "folder", member.path
    return "album", member.album_id


def _location_values(state: int, record: PictureRecord) -> dict[str, Any]:
    """Give the file's location values a location state allows (export-format §4 "위치").

    Args:
        state: 0 (none), 1 (coordinates) or 2 (coordinates and place).
        record: The file's entry.

    Returns:
        ``latitude``, ``longitude``, ``country`` and ``city``; the coordinates only as a pair,
        and not (0, 0), which is no value (data-model §5, as ``media.exif`` reads it).
    """
    values: dict[str, Any] = dict.fromkeys(("latitude", "longitude", "country", "city"))
    latitude, longitude = record.latitude, record.longitude
    if state >= 1 and latitude is not None and longitude is not None and (latitude or longitude):
        values.update(latitude=record.latitude, longitude=record.longitude)
    if state == 2:
        values.update(country=record.country, city=record.city)
    return values


def _new_record(record: PictureRecord, setting: int) -> PictureRecord:
    """Give a new record the lower of the file's and the settings' location state.

    Args:
        record: The file's entry.
        setting: The location state the current settings ask for.

    Returns:
        The record to store, with only the location values its state allows.
    """
    state = min(record.location_state, setting)
    return record._replace(location_state=state, **_location_values(state, record))


def _filled(stored: PictureRecord, record: PictureRecord, setting: int) -> PictureRecord:
    """Fill a stored record's empty fields from the file; its values win (export-format §4).

    Its location state stays; the lower of it and the settings' decides which empty location
    values are filled, the coordinates only both at once.

    Args:
        stored: The record as stored.
        record: The file's entry for it.
        setting: The location state the current settings ask for.

    Returns:
        The record to store; equal to ``stored`` if there is nothing to fill.
    """
    empty = {f: getattr(record, f) for f in _FILLABLE if getattr(stored, f) is None}
    offered = _location_values(min(stored.location_state, setting), record)
    if stored.latitude is None and stored.longitude is None:
        empty.update(latitude=offered["latitude"], longitude=offered["longitude"])
    empty.update({f: offered[f] for f in ("country", "city") if getattr(stored, f) is None})
    return stored._replace(**empty)


class _DryRun(Exception):
    """Raised inside the preview's transaction to roll it back."""


def preview(conn: db.Connection, plan: ImportPlan, progress: ui.Progress) -> ImportReport | None:
    """Find what importing would do, by running the merge and rolling it back.

    The preview runs inside the ``import`` job, so no other write changes the library before the
    user confirms (export-format §4). Its transaction takes the write lock at once: a deferred
    one could read, then fail at its first write because another interpreter committed (such as
    queueing a job) in between. Nothing is written, backed up or logged.

    Args:
        conn: The running ``import`` job's connection, not in a transaction.
        plan: The checked file.
        progress: Where to report the merge and ask for cancel.

    Returns:
        What the import would do now; ``None`` if the user cancelled.
    """
    reports: list[ImportReport] = []
    try:
        with db.transaction(conn, immediate=True):
            reports.append(_Merge(conn, plan, progress).run())
            raise _DryRun
    except _DryRun:
        return reports[0]
    except _Cancelled:
        return None


def apply_import(
    job: writer.WriteJob, plan: ImportPlan, progress: ui.Progress
) -> ImportReport | None:
    """Back up the library, then merge in one transaction that also ends the job ``succeeded``.

    The backup (reason ``import``, research R16) is taken through the job's connection before
    its transaction, so it copies the library as it was. The transaction takes the write lock at
    once, as the preview's does. Cancel rolls the merge back whole; the backup stays. What was
    done is logged (export-format §4 "결과").

    Args:
        job: The running ``import`` job.
        plan: The checked file.
        progress: Where to report the merge and ask for cancel.

    Returns:
        What the import did; ``None`` if the user cancelled (nothing merged).

    Raises:
        backup.BackupError: If the backup could not be written; nothing is merged.
    """
    backup.backup(job.conn, "import")
    try:
        with db.transaction(job.conn, immediate=True):
            report = _Merge(job.conn, plan, progress).run()
            jobs.finish(job.conn, job.id, "succeeded")
    except _Cancelled:
        return None
    _log(report)
    return report


def _log(report: ImportReport) -> None:
    """Log what an import did: skips by reason, Sources to register, new empty albums.

    Every path is an identity key, so no line holds credentials (constitution III).

    Args:
        report: What the import did.
    """
    log.info(
        f"import: ran: {report.records_added} records added, {report.records_filled} filled in,"
        f" {report.albums_added} albums added, {report.albums_changed} changed;"
        f" records skipped: unchanged {report.records_unchanged},"
        f" no current source {report.records_no_source},"
        f" inaccessible {report.records_inaccessible};"
        f" albums skipped: unchanged {report.albums_unchanged},"
        f" smart kept {report.albums_smart_kept}, other type {report.albums_other_type},"
        f" system {report.albums_system};"
        f" left out: members {report.members_left_out},"
        f" conditions {report.conditions_left_out}, posters {report.posters_left_out}"
    )
    for old, new in report.renamed:
        log.info(f"import: renamed album {old!r} to {new!r}")
    if report.missing_roots:
        log.info(f"import: add these Sources to import their records: {report.missing_roots}")
    if report.empty_albums:
        log.info(f"import: created {len(report.empty_albums)} empty albums: {report.empty_albums}")
