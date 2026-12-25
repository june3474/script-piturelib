"""Album entry points: resolving, listing and editing albums (tasks T075, T093, PRD §7.5, §7.7).

- :func:`resolve_album` gives an album's ordered picture IDs from the database, before the
  validity check (PRD §7.9). It dispatches on the album type to the resolver registered with
  :func:`register_resolver`: ``system`` (US2), ``standard`` (US3) and ``smart`` (US5) here. An
  unknown public ID gives an empty list and a log warning: external-lookup §3
  answers it with a successful empty listing. :func:`find_album` and :func:`resolve` are its two
  steps, for a caller that also needs the album itself (its name) without reading it twice.
- Both take the identity keys of the current Source roots: results and counts use one record per
  file of those Sources (PRD §7.2 representative record).
- :func:`album_list` gives every album as a :class:`~..storage.readmodels.AlbumView`: the system
  albums in the order of the PRD §7.6 table, then the user albums by name, naturally.
  :func:`album_entries` lists them in the same order with each standard album's list from the
  one expansion that counts it, for the posters of the lookup's album list (T203); given rows
  (such as an album node's, ``library.album_nodes``), it lists only those, in their order.
  :func:`listed_rows` gives the rows of those lists, without counting them.
- A user album whose public ID is not a lower-case UUID (a damaged database, data-model §5) is
  left out of the list and resolves to nothing, with a log warning each time.
- :func:`display_name` names system albums from ``strings.po`` and user albums by their name.

Standard albums (US3):

- :func:`save_standard` creates or overwrites a standard album from the album manager's edit.
  It checks the name (:class:`AlbumNameError`, :class:`DuplicateNameError`), then the dependency
  cycle (:class:`AlbumCycleError`), then refuses system album members
  (:class:`InvalidMemberError`). Members pointing at what was deleted since the edit began are
  left out and counted in :class:`SaveResult` (FR-054); if that leaves none, the save is refused
  (:class:`EmptyAlbumError`, carrying them), as is a save with no member (T259). Everything runs
  in one transaction, so a refused save changes nothing.
- :func:`check_members` refuses members that are not registered, for the edit to call as they are
  added (PRD §7.7).
- :func:`poster_candidates` expands the members as edited.
- :func:`plan_album_deletion` and :func:`delete_albums` name the albums that lose a member or a
  condition (PRD §8).
- An empty album (:func:`is_empty_album`, PRD §7.5, T258) is a standard album without members
  or a smart album without date, place, folder, album or path conditions, whatever its result count;
  a smart album whose definition cannot be read and the system albums never are.
- With the ``delete_empty_albums`` setting on, every picture deletion (``library.deletion``)
  deletes the empty standard and smart albums (FR-021, PRD §7.4.1). So does
  :func:`delete_albums`, in its transaction, and :func:`plan_album_deletion` names them in
  :class:`AlbumDeletionPlan` for the album list's confirmation (T189). A save deletes no album.

Smart albums (US5, T119):

- A smart album resolves to its definition's matches in its sort order, without its ``limit``:
  the limit applies to the pictures that pass the validity check (smart-album-query §5), so the
  callers that run the check cap the list with :func:`result_limit` (the lookup's pages, the
  slideshow). Its result count is the database count, capped by the limit.
- An ``album`` condition compares with its target's database result before the validity check:
  a smart target's cut at its limit. A smart album member of a standard album expands to that
  same result (``storage.albums.register_smart_result``).
- Country and city conditions compare the values stored in the database, whatever the location
  settings (PRD §7.8, T233): they have no value once the next scan clears them. ``within_days``
  counts back from the local date.
- A definition without date, place, folder, album or path conditions (none at all, or the media type
  alone) is an empty album (T227, user decision 2026-11-29): it loads, resolves to nothing and
  counts 0 (``storage.smart``), with no warning; saving one is refused (``no_conditions``).
- A damaged definition (data-model §5) resolves to nothing and counts 0, with a log warning. A
  smart album reached again while it is being evaluated (a cycle a damaged database holds)
  counts as empty there, with a log warning; no exception either way.
- :func:`check_smart` evaluates a definition as edited for the Check window;
  :func:`check_smart_album` first runs the checks of :func:`save_smart` on the edit, writing
  nothing (album-manager-ui §4). :func:`check_smart_album_listing` additionally returns immediate
  folder items for ``path in``.
- A ``path in`` album resolves to direct pictures for album consumers, but its album-list count
  also includes immediate subfolder items. :func:`path_in_recursive` gives its pictures at any
  depth for the recursive slideshow. Both lists are in the album's sort order.
- :func:`save_smart` creates or overwrites a smart album, checking name, conditions (T227),
  parentheses, cycle and value forms in that order. Conditions on albums deleted meanwhile are
  left out and counted (FR-054), before the conditions check: a definition whose only condition
  was on such an album is refused.
- Deleting an album a smart album refers to removes the condition and tidies the parentheses
  (``storage.albums.delete_albums``); "Delete empty albums automatically" covers smart albums,
  and one left without date, place, folder, album or path conditions is empty: deleted in the same
  cascade, and named beforehand (:func:`plan_album_deletion`, the picture deletion's summary).
  One left with a condition stays, even if its result count is 0.

The Recently added and the Random album are each capped by their own count setting, read on every
call; no count caps the other albums.
The service functions take the write job's connection; they never touch original files.
"""

from __future__ import annotations

import contextlib
import random
import threading
from typing import Callable, Collection, Iterator, List, Mapping, NamedTuple, Sequence

from ..domain import names, paths, times
from ..domain.albums import FolderCache, Member, MemberAlbum, Picture, find_cycle
from ..domain.smart import Category, SmartQuery, ValidationError, ValidationLocation, tidy_parens
from ..kodi import log, settings, ui
from ..storage import albums as album_repo
from ..storage import browse, db, readmodels, representative, smart, system_albums
from ..storage.albums import DuplicateNameError as DuplicateNameError
from ..storage.readmodels import AlbumRow, AlbumView, UnknownAlbumTypeError
from . import deletion, sources, validity
from .deletion import Album as Album

# The album ID ``poster_candidates`` expands a new album as: SQLite never gives the key 0.
_NEW_ALBUM = 0

Resolver = Callable[[db.Connection, Collection[str], AlbumRow, random.Random], List[int]]
"""Resolves one album to its ordered picture IDs: ``(conn, roots, album, rng) -> ids``.

``roots`` are the identity keys of the current Source roots; each file is listed once, by its
representative record (PRD §7.2). ``rng`` shuffles albums sorted at random.
"""

# The strings.po names of the system albums.
_SYSTEM_NAMES = {
    "system.all-pictures": 30200,
    "system.all-videos": 30201,
    "system.all-media": 30202,
    "system.recently-added": 30203,
    "system.random": 30204,
}
# The order of the PRD §7.6 table.
_SYSTEM_ORDER = list(system_albums.DEFINITIONS)
# The setting that caps each capped system album (PRD §7.14).
_COUNT_SETTINGS: dict[str, Callable[[], int]] = {
    "system.recently-added": settings.recent_album_count,
    "system.random": settings.random_album_count,
}

_RNG = random.Random()
# How many picture rows the Check window's validity check reads at a time.
_ROW_CHUNK = 500
# The smart albums each thread is evaluating, against cycles in a damaged database.
_EVALUATING = threading.local()


def _configured_count(public_id: str) -> int:
    """Read the configured count of an album.

    Args:
        public_id: The album's public ID.

    Returns:
        The Recently added or Random album's own count setting; 0 for any other album, which no
        count caps.
    """
    read = _COUNT_SETTINGS.get(public_id)
    return 0 if read is None else read()


def _resolve_system(
    conn: db.Connection, roots: Collection[str], album: AlbumRow, rng: random.Random
) -> list[int]:
    """Resolve a system album with its configured count.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The system album.
        rng: The random source.

    Returns:
        The picture IDs.
    """
    count = _configured_count(album.public_id)
    return system_albums.system_album_ids(conn, roots, album.public_id, count, rng)


def _resolve_standard(
    conn: db.Connection, roots: Collection[str], album: AlbumRow, rng: random.Random
) -> list[int]:
    """Resolve a standard album: its members expanded (FR-026, FR-028).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The standard album.
        rng: Unused: standard albums keep their own order.

    Returns:
        The picture IDs.
    """
    return album_repo.expand_standard(conn, roots, album.id)


def _count_standard(
    conn: db.Connection, roots: Collection[str], album: AlbumRow, system_count: int
) -> int:
    """Count a standard album's result pictures in the database (PRD §7.5).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The standard album.
        system_count: Unused: it caps system albums only.

    Returns:
        The length of its resolved list.
    """
    return len(album_repo.expand_standard(conn, roots, album.id))


def _today() -> str:
    """Give the device-local date that ``within_days`` counts back from.

    Returns:
        ``YYYY-MM-DD``.
    """
    return times.now_local()[:10]


def _definition(conn: db.Connection, album: AlbumRow) -> SmartQuery | None:
    """Load a smart album's definition, logging a warning if it is damaged.

    Args:
        conn: A library connection.
        album: The smart album.

    Returns:
        The definition; ``None`` if it is missing or damaged (data-model §5): such an album
        resolves to nothing and counts 0.
    """
    query = smart.load_smart(conn, album.id)
    if query is None:
        log.warning(f"skipping smart album {album.public_id}: damaged definition")
    return query


def _chain() -> set[int]:
    """Give the smart albums this thread is evaluating.

    Returns:
        Their internal IDs; the set lives as long as the thread.
    """
    chain: set[int] | None = getattr(_EVALUATING, "albums", None)
    if chain is None:
        chain = _EVALUATING.albums = set()
    return chain


@contextlib.contextmanager
def _evaluating(conn: db.Connection, album: AlbumRow) -> Iterator[SmartQuery | None]:
    """Evaluate a smart album's definition once per call chain.

    A save refuses dependency cycles (FR-026), but a damaged database can hold one: a smart
    album reached again while it is being evaluated, through ``album`` conditions or standard
    album members, counts as empty there, with a warning, so the evaluation ends.

    Args:
        conn: A library connection.
        album: The smart album.

    Yields:
        Its definition; ``None`` if it is damaged or already being evaluated in this thread.
    """
    chain = _chain()
    if album.id in chain:
        log.warning(f"smart album {album.public_id} depends on itself: counted as empty there")
        yield None
        return
    chain.add(album.id)
    try:
        yield _definition(conn, album)
    finally:
        chain.discard(album.id)


def _database_result(
    conn: db.Connection, roots: Collection[str], public_id: str, rng: random.Random
) -> list[int]:
    """Give an album's current database result, as an ``album`` condition compares it.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album's public ID.
        rng: The random source.

    Returns:
        Its picture IDs before the validity check; a smart album's cut at its ``limit``
        (smart-album-query §4). Empty, with a warning, for an unknown album.
    """
    album = find_album(conn, public_id)
    if album is None:
        return []
    if album.type == "smart":
        ids, limit = _smart_matches(conn, roots, album, rng)
        return ids if limit is None else ids[:limit]
    return resolve(conn, roots, album, rng)


def _targets(
    conn: db.Connection, roots: Collection[str], query: SmartQuery, rng: random.Random
) -> dict[str, list[int]]:
    """Resolve the albums a definition's ``album`` conditions refer to.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        query: The definition.
        rng: The random source.

    Returns:
        Each referenced public ID with its album's database result.
    """
    targets: dict[str, list[int]] = {}
    for value in _album_values(query):
        public_id = str(value)
        if public_id not in targets:
            targets[public_id] = _database_result(conn, roots, public_id, rng)
    return targets


def _smart_matches(
    conn: db.Connection, roots: Collection[str], album: AlbumRow, rng: random.Random
) -> tuple[list[int], int | None]:
    """Evaluate a smart album's definition.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The smart album.
        rng: The random source, for a definition sorted at random.

    Returns:
        Its matches in its sort order, without its ``limit``, and that ``limit``; nothing for a
        damaged definition.
    """
    with _evaluating(conn, album) as query:
        if query is None:
            return [], None
        return _evaluate(conn, roots, query, rng), query.limit


def _evaluate(
    conn: db.Connection, roots: Collection[str], query: SmartQuery, rng: random.Random
) -> list[int]:
    """Evaluate a valid definition with its targets.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        query: The definition.
        rng: The random source, for a definition sorted at random.

    Returns:
        Its matches in its sort order, before the validity check and without its ``limit``.
    """
    targets = _targets(conn, roots, query, rng)
    return smart.smart_ids(conn, roots, query, targets, today=_today(), rng=rng)


def path_in(query: SmartQuery) -> tuple[str, str | None] | None:
    """Give the folder and media type of a path ``in`` definition.

    Args:
        query: A valid smart definition.

    Returns:
        Folder identity key and optional media type, or ``None`` without path ``in``.
    """
    folder: str | None = None
    media_type: str | None = None
    for category in query.categories:
        for condition in category.conditions:
            if category.category == "path" and condition.op == "in":
                folder = str(condition.value)
            elif category.category == "media":
                media_type = str(condition.value)
    return None if folder is None else (folder, media_type)


def path_in_recursive(conn: db.Connection, roots: Collection[str], query: SmartQuery) -> list[int]:
    """List the pictures at any depth below the folder of a path ``in`` definition.

    The definition is evaluated with ``under`` in place of ``in``, so its media type, its sort
    (missing values last, random shuffled) and the hiding of restricted Sources work as in any
    other smart album, without a sorted folder query of their own.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        query: A valid path ``in`` definition; ``in`` is its only condition but the media type.

    Returns:
        The picture IDs in the definition's sort order, before the validity check.
    """
    categories = tuple(
        category._replace(conditions=tuple(c._replace(op="under") for c in category.conditions))
        if category.category == "path"
        else category
        for category in query.categories
    )
    return _evaluate(conn, roots, query._replace(categories=categories), _RNG)


def _resolve_smart(
    conn: db.Connection, roots: Collection[str], album: AlbumRow, rng: random.Random
) -> list[int]:
    """Resolve a smart album: its definition's matches in its sort order (PRD §7.8).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The smart album.
        rng: The random source, for a definition sorted at random.

    Returns:
        The picture IDs, without the ``limit``: it applies after the validity check.
    """
    return _smart_matches(conn, roots, album, rng)[0]


def _count_smart(
    conn: db.Connection, roots: Collection[str], album: AlbumRow, system_count: int
) -> int:
    """Count a smart album's result pictures in the database, capped by its ``limit``.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The smart album.
        system_count: Unused: it caps system albums only.

    Returns:
        The count.
    """
    with _evaluating(conn, album) as query:
        if query is None:
            return 0
        targets = _targets(conn, roots, query, _RNG)
        picture_count = smart.smart_count(conn, roots, query, targets, today=_today())
        path_definition = path_in(query)
        if path_definition is None:
            return picture_count
        folder, media_type = path_definition
        return picture_count + len(browse.child_folders(conn, roots, folder, media_type))


_RESOLVERS: dict[str, Resolver] = {
    "system": _resolve_system,
    "standard": _resolve_standard,
    "smart": _resolve_smart,
}
readmodels.register_result_count("standard", _count_standard)
readmodels.register_result_count("smart", _count_smart)


def _smart_member_result(conn: db.Connection, roots: Collection[str], public_id: str) -> list[int]:
    """Give what a smart album member of a standard album expands to (``storage.albums``).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The smart album.

    Returns:
        Its database result, cut at its ``limit``, in its order.
    """
    return _database_result(conn, roots, public_id, _RNG)


album_repo.register_smart_result(_smart_member_result)


class SmartQueryInvalid(ValueError):
    """A smart album definition breaks the query contract (smart-album-query, PRD §7.8).

    Attributes:
        errors: The validation errors, in control order.
    """

    def __init__(self, errors: list[ValidationError]) -> None:
        """Keep the errors.

        Args:
            errors: The validation errors.
        """
        super().__init__(errors)
        self.errors = errors


CheckListing = NamedTuple(  # noqa: UP014 - class form cannot type a field named tuple.count
    "CheckListing",
    [
        ("folders", List[readmodels.FolderView]),
        ("picture_ids", List[int]),
        ("count", int),
    ],
)
CheckListing.__doc__ = """The folder and picture items shown by the smart-album Check window.

Attributes:
    folders: Immediate subfolders, only for a path ``in`` definition.
    picture_ids: Accessible pictures in list order.
    count: Folder and picture item count.
"""


def _rows_to_check(conn: db.Connection, ids: Sequence[int]) -> Iterator[readmodels.PictureRow]:
    """Read the rows of pictures lazily, in order, for the validity check.

    Args:
        conn: A library connection.
        ids: The picture IDs.

    Yields:
        The rows, one chunk read at a time; location columns hidden, as the check reads none.
    """
    for start in range(0, len(ids), _ROW_CHUNK):
        chunk = ids[start : start + _ROW_CHUNK]
        yield from readmodels.picture_rows(conn, chunk, readmodels.LocationMode.OFF)


def check_smart(conn: db.Connection, roots: Collection[str], query: SmartQuery) -> list[int]:
    """Give the pictures a definition shows now, for the album manager's Check window.

    The definition need not be saved. A definition without date, place, folder, album or path
    conditions is refused first (T227), then it is validated; then evaluated as a smart album
    would be, the validity check runs (PRD §7.9) and the ``limit`` applies to the pictures that
    pass it (smart-album-query §5).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        query: The definition as edited.

    Returns:
        The accessible picture IDs in the definition's order, at most ``limit`` of them.

    Raises:
        SmartQueryInvalid: With only the ``no_conditions`` error for a definition without date,
            place, folder, album or path conditions (T227); else with every validation error, if
            there is any.
    """
    _refuse_no_conditions(query)
    errors = query.validate()
    if errors:
        raise SmartQueryInvalid(errors)
    ids = _evaluate(conn, roots, query, _RNG)
    limit = len(ids) if query.limit is None else query.limit
    rows = validity.filter_accessible(_rows_to_check(conn, ids), limit=limit, offset=0)
    return [row.id for row in rows]


def register_resolver(album_type: str, resolver: Resolver) -> None:
    """Register the resolver of one album type.

    Args:
        album_type: ``standard`` or ``smart``; a later registration replaces an earlier one.
        resolver: The resolver.
    """
    _RESOLVERS[album_type] = resolver


def resolve_album(
    conn: db.Connection,
    roots: Collection[str],
    public_id: str,
    rng: random.Random | None = None,
) -> list[int]:
    """Resolve an album to its ordered picture IDs, before the validity check.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album's public ID.
        rng: The random source for albums sorted at random; a module-wide one if ``None``.

    Returns:
        The picture IDs in album order. Empty, with a warning in the log, if no album has this
        public ID (external-lookup §3: a successful empty list).

    Raises:
        UnknownAlbumTypeError: If no resolver is registered for the album's type.
    """
    album = find_album(conn, public_id)
    return [] if album is None else resolve(conn, roots, album, rng)


def find_album(conn: db.Connection, public_id: str) -> AlbumRow | None:
    """Read the album to resolve for a public ID, as :func:`resolve_album` does.

    Args:
        conn: A library connection.
        public_id: The album's public ID.

    Returns:
        The album; ``None``, with a warning in the log, if no album has this public ID or it is
        a user album with a malformed one.
    """
    album = readmodels.album_row(conn, public_id)
    if album is None:
        log.warning(f"no album with public ID {public_id!r}")
        return None
    return None if _damaged(album) else album


def find_user_album(conn: db.Connection, name: str) -> AlbumRow | None:
    """Read the user album to resolve for a name, compared as album names are (PRD §7.5, T265).

    Args:
        conn: A library connection.
        name: The name as requested: stripped, put in NFC and case-folded before comparing.

    Returns:
        The standard or smart album; ``None``, with a warning in the log that leaves out the name
        (user content), if none has it or the one that has it has a malformed public ID.
    """
    album = readmodels.user_album_row(conn, names.cmp_key(names.normalize_name(name)))
    if album is None:
        log.warning("no user album with the requested name")
        return None
    return None if _damaged(album) else album


def resolve(
    conn: db.Connection,
    roots: Collection[str],
    album: AlbumRow,
    rng: random.Random | None = None,
) -> list[int]:
    """Resolve an album read by :func:`find_album` to its ordered picture IDs.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album: The album.
        rng: The random source for albums sorted at random; a module-wide one if ``None``.

    Returns:
        The picture IDs in album order, before the validity check.

    Raises:
        UnknownAlbumTypeError: If no resolver is registered for the album's type.
    """
    resolver = _RESOLVERS.get(album.type)
    if resolver is None:
        raise UnknownAlbumTypeError(f"no resolver for album type {album.type!r}")
    return resolver(conn, roots, album, _RNG if rng is None else rng)


def result_limit(conn: db.Connection, album: AlbumRow) -> int | None:
    """Give the limit that caps an album's list once the validity check has run.

    A smart album's ``limit`` applies to the pictures that pass the validity check, in sort
    order (smart-album-query §5, PRD §7.9), so :func:`resolve` leaves it to the caller that
    runs the check: the lookup's pages and the slideshow.

    Args:
        conn: A library connection.
        album: The album.

    Returns:
        A smart album's ``limit``; ``None`` for no limit, other albums and damaged definitions
        (which resolve to nothing).
    """
    if album.type != "smart":
        return None
    query = smart.load_smart(conn, album.id)
    return None if query is None else query.limit


def _damaged(album: AlbumRow) -> bool:
    """Tell whether a user album has a malformed public ID, logging a warning if so.

    Args:
        album: The album.

    Returns:
        True for a user album whose public ID is not a lower-case UUID (data-model §5).
    """
    if album.type == "system" or names.is_user_id(album.public_id):
        return False
    log.warning(f"skipping album {album.id}: malformed public ID {album.public_id!r}")
    return True


def _list_order(view: AlbumRow | AlbumView) -> tuple[int, str]:
    """Give the album list position of an album.

    Args:
        view: The album.

    Returns:
        System albums by their table position, then user albums by name, naturally.
    """
    if view.type == "system":
        return _SYSTEM_ORDER.index(view.public_id), ""
    name = str(view.name)
    return len(_SYSTEM_ORDER), paths.name_sort_key(name, name)


def album_list(conn: db.Connection, roots: Collection[str]) -> list[AlbumView]:
    """List every album with its database result count (external-lookup §2 ``/v1/albums``).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The system albums in PRD §7.6 order, then the user albums by name, naturally.

    Raises:
        UnknownAlbumTypeError: If no count function is registered for an album's type.
    """
    return [view for view, _ in album_entries(conn, roots)]


def _counted_by_expansion(album_type: str) -> bool:
    """Tell whether an album type is counted and resolved by the standard album expansion.

    Then one expansion gives both its count and its list. A count or resolver registered in
    their place is called as registered.

    Args:
        album_type: The album type.

    Returns:
        True while both the standard count and the standard resolver are registered for it.
    """
    return (
        _RESOLVERS.get(album_type) is _resolve_standard
        and readmodels.registered_count(album_type) is _count_standard
    )


def listed_rows(conn: db.Connection) -> list[AlbumRow]:
    """Read the albums the album lists show, without counting their results.

    Args:
        conn: A library connection.

    Returns:
        The system albums in PRD §7.6 order, then the user albums by name, naturally; a user
        album with a malformed public ID is left out, with a log warning.
    """
    rows = [row for row in readmodels.album_rows(conn) if not _damaged(row)]
    return sorted(rows, key=_list_order)


def album_entries(
    conn: db.Connection, roots: Collection[str], rows: Sequence[AlbumRow] | None = None
) -> Iterator[tuple[AlbumView, list[int] | None]]:
    """List albums with their database result counts, and each standard album's list (T203).

    One expansion gives a standard album's count and its list, for the caller to pick the
    poster from before the next album is expanded: only one album's list is held at a time.
    The album list's posters (``lookup.v1``) come from it; :func:`album_list` drops the lists.
    The expansions of one call share a folder cache, so each folder member is read and sorted
    once per call (T205); it is made afresh for every call and freed with the generator.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        rows: The albums to list, in order; ``None`` for every album (:func:`listed_rows`).

    Yields:
        Each album in list order with its database result count, and for a standard album the
        picture IDs that count is the length of, in album order before the validity check;
        ``None`` for other albums, which :func:`resolve_album` resolves.

    Raises:
        UnknownAlbumTypeError: If no count function is registered for an album's type.
    """
    folder_cache: FolderCache = {}
    for row in listed_rows(conn) if rows is None else rows:
        if _counted_by_expansion(row.type):
            ids = album_repo.expand_standard(conn, roots, row.id, folder_cache=folder_cache)
            yield AlbumView(*row, picture_count=len(ids)), ids
        else:
            yield readmodels.album_view(conn, roots, row, _configured_count(row.public_id)), None


def display_name(album: AlbumRow | AlbumView) -> str:
    """Give the name shown for an album.

    Args:
        album: The album.

    Returns:
        The localised name of a system album, or the user album's name.
    """
    if album.type == "system":
        return ui.tr(_SYSTEM_NAMES[album.public_id])
    return str(album.name)


# --- standard albums (US3) -------------------------------------------------------------------


class AlbumNameError(ValueError):
    """An album name breaks a rule that needs no database (PRD §7.5).

    Attributes:
        reason: ``domain.names.NAME_EMPTY`` or ``domain.names.NAME_TOO_WIDE``.
    """

    def __init__(self, reason: str) -> None:
        """Keep the reason.

        Args:
            reason: Why the name is refused.
        """
        super().__init__(reason)
        self.reason = reason


class AlbumCycleError(ValueError):
    """Saving would make an album depend on itself (FR-026).

    Attributes:
        names: The album names along the cycle, from the edited album (with its new name) back
            to the album where it closes: ``[a, b, a]``.
    """

    def __init__(self, names: list[str]) -> None:
        """Keep the names.

        Args:
            names: The album names along the cycle.
        """
        super().__init__(names)
        self.names = names


class InvalidMemberError(ValueError):
    """Members that cannot be members: not registered, or system albums (PRD §7.7, FR-027).

    Attributes:
        members: The refused members, in the given order.
    """

    def __init__(self, members: list[Member]) -> None:
        """Keep the members.

        Args:
            members: The refused members.
        """
        super().__init__(members)
        self.members = members


class UnknownAlbumError(LookupError):
    """No standard album has the public ID being edited (deleted meanwhile, or another type)."""


class EmptyAlbumError(Exception):
    """A standard album save would leave the album without members: an empty album, not saved.

    Either no member was given, or every member given points at what was deleted since the edit
    began and was left out (FR-054; PRD §7.4.1, T258, T259).

    Attributes:
        members: The members left out, in the given order; empty if none was given.
    """

    def __init__(self, members: list[Member]) -> None:
        """Keep the members left out.

        Args:
            members: The members left out.
        """
        super().__init__(members)
        self.members = members


class SaveResult(NamedTuple):
    """What :func:`save_standard` saved.

    Attributes:
        public_id: The album's public ID; new albums get a new UUID.
        dropped: How many members were left out because what they point at was deleted since
            the edit began (FR-054).
    """

    public_id: str
    dropped: int


def _checked_name(name: str) -> str:
    """Normalise a name and check the rules that need no database.

    Args:
        name: The name as typed.

    Returns:
        The name to store: stripped, NFC.

    Raises:
        AlbumNameError: If it is empty or wider than 40 columns.
    """
    reason = names.validate_album_name(name)
    if reason is not None:
        raise AlbumNameError(reason)
    return names.normalize_name(name)


def _standard(conn: db.Connection, public_id: str, album_type: str = "standard") -> AlbumRow:
    """Find the standard (or smart) album being edited.

    Args:
        conn: A library connection.
        public_id: Its public ID.
        album_type: The type it must have.

    Returns:
        The album.

    Raises:
        UnknownAlbumError: If no album of that type has this public ID.
    """
    album = readmodels.album_row(conn, public_id)
    if album is None or album.type != album_type:
        raise UnknownAlbumError(public_id)
    return album


# How each user album type writes a new album row.
_CREATE = {"standard": album_repo.create_standard, "smart": album_repo.create_smart}


def _write_album(
    conn: db.Connection,
    public_id: str | None,
    name: str,
    poster_id: int | None,
    album_type: str = "standard",
) -> tuple[int, str]:
    """Create the album row, or rename the edited album and set its poster.

    Args:
        conn: A library connection, in a transaction.
        public_id: The album being edited, or ``None`` for a new one.
        name: The normalised name.
        poster_id: The designated poster, or ``None`` for the first picture.
        album_type: ``standard`` or ``smart``.

    Returns:
        The album's internal and public IDs.

    Raises:
        UnknownAlbumError: If no album of that type has ``public_id``.
        DuplicateNameError: If another album's name compares equal.
    """
    if public_id is None:
        public_id = names.new_public_id()
        return _CREATE[album_type](conn, public_id, name, poster_id), public_id
    album_id = _standard(conn, public_id, album_type).id
    album_repo.update_album(conn, album_id, name, poster_id)
    return album_id, public_id


def _check_cycle(conn: db.Connection, album_id: int, members: Sequence[Member]) -> None:
    """Refuse members that would close a dependency cycle, in the state after saving.

    Args:
        conn: A library connection, with the album row already written.
        album_id: The album being saved.
        members: Its members as edited.

    Raises:
        AlbumCycleError: If the dependency graph would have a cycle through or below it.
    """
    new_edges = [member.album_id for member in members if isinstance(member, MemberAlbum)]
    _refuse_cycle(conn, album_id, new_edges)


def _refuse_cycle(
    conn: db.Connection, album_id: int, new_edges: Sequence[int], name: str | None = None
) -> None:
    """Refuse new dependency edges that would close a cycle, in the state after saving.

    Args:
        conn: A library connection, with the album row already written unless ``name`` is
            given.
        album_id: The album being saved.
        new_edges: The albums it will depend on, in order.
        name: The album's name after saving, if its row is not written (the Check of
            :func:`check_smart_album`); ``None`` to read it from the row.

    Raises:
        AlbumCycleError: If the dependency graph would have a cycle through or below it.
    """
    cycle = find_cycle(album_repo.dependency_edges(conn), album_id, new_edges)
    if cycle is not None:
        by_id = {row.id: str(row.name) for row in readmodels.album_rows(conn)}
        if name is not None:
            by_id[album_id] = name
        raise AlbumCycleError([by_id[i] for i in cycle])


def _check_not_system(conn: db.Connection, members: Sequence[Member]) -> None:
    """Refuse system albums as members (FR-027).

    Args:
        conn: A library connection.
        members: The members as edited.

    Raises:
        InvalidMemberError: With the system album members.
    """
    system: list[Member] = [
        member
        for member in members
        if isinstance(member, MemberAlbum)
        and album_repo.album_type(conn, member.album_id) == "system"
    ]
    if system:
        raise InvalidMemberError(system)


def _without_own_id(members: Sequence[Member], album_id: int) -> tuple[Sequence[Member], int]:
    """Leave out of a new album's members the album that had its ID.

    A new album has no ID while it is edited, so a member album with the ID it got is an album
    deleted meanwhile whose ID SQLite gave to the new one (``INTEGER PRIMARY KEY`` reuses the
    largest ID).

    Args:
        members: The new album's members as edited.
        album_id: The ID the new album got.

    Returns:
        The other members, and 1 if that album was left out, else 0.
    """
    own = MemberAlbum(album_id)
    kept = [member for member in members if member != own]
    return kept, int(len(kept) != len(members))


def save_standard(
    conn: db.Connection,
    public_id: str | None,
    name: str,
    poster_id: int | None,
    members: Sequence[Member],
) -> SaveResult:
    """Create or overwrite a standard album with the album manager's edit (FR-054).

    The checks run in this order: name, cycle, members. The album keeps its public ID when
    renamed. Members given twice are stored once; members whose picture, folder or album was
    deleted since the edit began are left out and counted. A designated poster that was deleted,
    or that the saved members no longer reach with the Sources in ``sources.xml``, is saved as
    none (the first picture shows) and not counted. A save that gave members but leaves none,
    all of them left out, is refused: the album would be empty (T258); so is a save with no
    member (T259). A save deletes no album.
    The transaction takes the write lock at its start: it reads before it writes, and another
    interpreter queuing a job in between would make its first write fail (T242).

    Args:
        conn: The write job's connection, not in a transaction.
        public_id: The album being edited, or ``None`` to create one.
        name: The name as typed; stored stripped and in NFC.
        poster_id: The designated poster picture, or ``None`` for the first picture.
        members: The members in the order added.

    Returns:
        The public ID and the count of members left out.

    Raises:
        AlbumNameError: If the name is empty or wider than 40 columns.
        DuplicateNameError: If another album's name compares equal (NFC, case-folded).
        AlbumCycleError: If the album would depend on itself, directly or not.
        InvalidMemberError: If a member is a system album.
        UnknownAlbumError: If no standard album has ``public_id``.
        EmptyAlbumError: If no member was given, or every member given was left out.
    """
    normalized = _checked_name(name)
    with db.transaction(conn, immediate=True):
        return _save_in_transaction(conn, public_id, normalized, poster_id, members)


class _DryRun(Exception):
    """Raised inside the dry run's transaction to roll it back (:func:`plan_album_deletion`)."""


def _save_in_transaction(
    conn: db.Connection,
    public_id: str | None,
    name: str,
    poster_id: int | None,
    members: Sequence[Member],
) -> SaveResult:
    """Save the edit, as :func:`save_standard` does, in the caller's transaction.

    Args:
        conn: A library connection, in a transaction.
        public_id: The album being edited, or ``None`` to create one.
        name: The normalised name.
        poster_id: The designated poster picture, or ``None`` for the first picture.
        members: The members in the order added.

    Returns:
        The public ID and the count of members left out.

    Raises:
        DuplicateNameError: If another album's name compares equal (NFC, case-folded).
        AlbumCycleError: If the album would depend on itself, directly or not.
        InvalidMemberError: If a member is a system album.
        UnknownAlbumError: If no standard album has ``public_id``.
        EmptyAlbumError: If no member was given, or every member given was left out.
    """
    album_id, saved_id = _write_album(conn, public_id, name, poster_id)
    new = public_id is None
    edited, reused = _without_own_id(members, album_id) if new else (members, 0)
    _check_cycle(conn, album_id, edited)
    _check_not_system(conn, edited)
    dropped = album_repo.replace_members(conn, album_id, edited)
    if is_empty_album(conn, album_id):
        raise EmptyAlbumError(list(members))
    if poster_id is not None:
        _reset_unreached_poster(conn, album_id, name, poster_id)
    return SaveResult(saved_id, dropped + reused)


def _reset_unreached_poster(conn: db.Connection, album_id: int, name: str, poster_id: int) -> None:
    """Store no poster if the album's saved members no longer reach the designated one.

    Args:
        conn: A library connection, in the save's transaction, with the members written.
        album_id: The album.
        name: Its normalised name, written again unchanged.
        poster_id: The designated poster.
    """
    roots = [root.identity_root for root in sources.load_sources().roots]
    if not _reaches(conn, roots, poster_id, album_repo.expand_standard(conn, roots, album_id)):
        album_repo.update_album(conn, album_id, name, None)


def _reaches(
    conn: db.Connection, roots: Collection[str], poster_id: int, picture_ids: Sequence[int]
) -> bool:
    """Tell whether an album's pictures hold a poster, by the rules of a picture member.

    The poster's record must belong to a current Source; its file then stands as its
    representative record (PRD §7.2), which the album's expansion lists.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        poster_id: The designated poster.
        picture_ids: The album's expanded pictures.

    Returns:
        True if the poster's file is among them through a record of a current Source.
    """
    rows = readmodels.picture_rows(conn, [poster_id], readmodels.LocationMode.OFF)
    as_member: list[Member] = [Picture(row.id, row.identity_key) for row in rows]
    shown = album_repo.expand_standard(conn, roots, _NEW_ALBUM, as_member)
    return any(picture_id in picture_ids for picture_id in shown)


def poster_in_result(
    conn: db.Connection, roots: Collection[str], album_id: int, poster_id: int
) -> bool:
    """Tell whether a user album's result holds a poster, as saving the album decides.

    For the import, which sets a poster only if the merged album reaches it (export-format §4).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        album_id: A standard or smart album.
        poster_id: The poster's record.

    Returns:
        True if the poster's file is in a standard album's expansion, or in a smart album's
        database result cut at its ``limit``, through a record of a current Source.
    """
    public_id = album_repo.smart_public_id(conn, album_id)
    if public_id is None:
        result = album_repo.expand_standard(conn, roots, album_id)
    else:
        result = _database_result(conn, roots, public_id, _RNG)
    return _reaches(conn, roots, poster_id, result)


def check_members(conn: db.Connection, members: Sequence[Member]) -> None:
    """Refuse members that cannot be added (PRD §7.7, FR-027).

    For the edit to call when members are added. :func:`save_standard` does not refuse members
    that are gone: by then they were deleted after being added (FR-054).

    Args:
        conn: A library connection.
        members: The members to add.

    Raises:
        InvalidMemberError: With the pictures not registered, the folders without a registered
            picture below them, and the albums that are unknown or system albums.
    """
    refused = album_repo.unregistered(conn, members)
    if refused:
        raise InvalidMemberError(refused)


def poster_candidates(
    conn: db.Connection,
    roots: Collection[str],
    public_id: str | None,
    members: Sequence[Member],
) -> list[int]:
    """List the pictures a poster can be chosen from: the members as edited, expanded.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album being edited, or ``None`` for a new one.
        members: Its members as edited.

    Returns:
        The picture IDs in album order, before the validity check.

    Raises:
        UnknownAlbumError: If no standard album has ``public_id``.
    """
    album_id = _NEW_ALBUM if public_id is None else _standard(conn, public_id).id
    return album_repo.expand_standard(conn, roots, album_id, members)


def poster_reached(
    conn: db.Connection,
    roots: Collection[str],
    public_id: str | None,
    poster_id: int,
    members: Sequence[Member],
) -> bool:
    """Tell whether the members as edited still reach a poster, as :func:`save_standard` does.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album being edited, or ``None`` for a new one.
        poster_id: The designated poster.
        members: Its members as edited.

    Returns:
        True if the poster is among :func:`poster_candidates`, by the picture member rules.

    Raises:
        UnknownAlbumError: If no standard album has ``public_id``.
    """
    return _reaches(conn, roots, poster_id, poster_candidates(conn, roots, public_id, members))


# --- smart albums: saving (US5) ---------------------------------------------------------------


def save_smart(
    conn: db.Connection,
    public_id: str | None,
    name: str,
    poster_id: int | None,
    query: SmartQuery,
) -> SaveResult:
    """Create or overwrite a smart album with the album manager's edit (PRD §7.8).

    The checks run in this order (tasks T119, T227): name, conditions, parentheses, cycle, value
    forms. Before the conditions check, ``album`` conditions on albums deleted since the edit
    began are left out, the parentheses tidied (data-model §6.3), and counted (FR-054); a value
    that never named a user album (a system album, a malformed ID) stays and fails the value
    check. A definition then without date, place, folder, album or path conditions is refused: the
    album would be empty. The album keeps
    its public ID when edited. A designated poster that was deleted, or that the saved
    definition's database result (cut at its ``limit``) no longer reaches with the Sources in
    ``sources.xml``, is saved as none and not counted. A save deletes no album (T258).
    Everything runs in one transaction, so a refused save changes nothing. The transaction takes
    the write lock at its start: it reads before it writes, and another interpreter queuing a job
    in between would make its first write fail (T242).

    Args:
        conn: The write job's connection, not in a transaction.
        public_id: The album being edited, or ``None`` to create one.
        name: The name as typed; stored stripped and in NFC.
        poster_id: The designated poster picture, or ``None`` for the first picture.
        query: The definition as edited.

    Returns:
        The public ID and the count of conditions left out.

    Raises:
        AlbumNameError: If the name is empty or wider than 40 columns.
        DuplicateNameError: If another album's name compares equal (NFC, case-folded).
        SmartQueryInvalid: With only the ``no_conditions`` error for a definition without date,
            place, folder, album or path conditions; else with only the bracket errors if there are
            any; else, after the cycle check, with the value form errors.
        AlbumCycleError: If the album would depend on itself, directly or not.
        UnknownAlbumError: If no smart album has ``public_id``.
    """
    normalized = _checked_name(name)
    with db.transaction(conn, immediate=True):
        return _save_smart_in_transaction(conn, public_id, normalized, poster_id, query)


def check_smart_album(
    conn: db.Connection,
    roots: Collection[str],
    public_id: str | None,
    name: str,
    query: SmartQuery,
) -> list[int]:
    """Check an edit as :func:`save_smart` would, then give its result, for the Check window.

    The checks are the save's, in its order (tasks T119, T227, album-manager-ui §4): name,
    conditions, parentheses, cycle, value forms; then the definition is evaluated as
    :func:`check_smart` does. Nothing is written. Conditions on albums deleted since the edit
    began stay (the save leaves them out, FR-054), except to the conditions check, which judges
    the definition as the save will store it; an edited album deleted meanwhile is checked as a
    new one (the save reports it).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album being edited, or ``None`` for a new one.
        name: The name as typed.
        query: The definition as edited.

    Returns:
        The accessible picture IDs in the definition's order, at most ``limit`` of them.

    Raises:
        AlbumNameError: If the name is empty or wider than 40 columns.
        DuplicateNameError: If another album's name compares equal (NFC, case-folded).
        SmartQueryInvalid: With only the ``no_conditions`` error for a definition without date,
            place, folder, album or path conditions; else with only the bracket errors if there are
            any; else, after the cycle check, with the value form errors.
        AlbumCycleError: If the album would depend on itself, directly or not.
    """
    normalized = _checked_name(name)
    album_id = _edited_smart_id(conn, public_id)
    _refuse_duplicate(conn, album_id, normalized)
    _refuse_no_conditions(_without_gone_references(conn, query)[0])
    value_errors = _refuse_brackets(query)
    _refuse_cycle(conn, album_id, _referenced_ids(conn, query), normalized)
    if value_errors:
        raise SmartQueryInvalid(value_errors)
    return check_smart(conn, roots, query)


def check_smart_album_listing(
    conn: db.Connection,
    roots: Collection[str],
    public_id: str | None,
    name: str,
    query: SmartQuery,
) -> CheckListing:
    """Check an edit and give its folder and picture items for the Check window.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album being edited, or ``None`` for a new one.
        name: The name as typed.
        query: The definition as edited.

    Returns:
        Its accessible listing; folders are empty unless the definition uses path ``in``.

    Raises:
        AlbumNameError: If the name is invalid.
        DuplicateNameError: If another album has the same normalized name.
        SmartQueryInvalid: If the definition is empty or invalid.
        AlbumCycleError: If the album would depend on itself.
    """
    representative.hide_below(conn, sources.restricted_roots(), roots)
    picture_ids = check_smart_album(conn, roots, public_id, name, query)
    path_definition = path_in(query)
    if path_definition is None:
        return CheckListing([], picture_ids, len(picture_ids))
    folder, media_type = path_definition
    folders = browse.child_folders(conn, roots, folder, media_type)
    return CheckListing(folders, picture_ids, len(folders) + len(picture_ids))


def _edited_smart_id(conn: db.Connection, public_id: str | None) -> int:
    """Give the internal ID of the smart album being edited.

    Args:
        conn: A library connection.
        public_id: Its public ID, or ``None`` for a new album.

    Returns:
        Its ID; for a new album, or one no smart album has, an ID no album has.
    """
    album = None if public_id is None else readmodels.album_row(conn, public_id)
    return album.id if album is not None and album.type == "smart" else _NEW_ALBUM


def _refuse_duplicate(conn: db.Connection, album_id: int, name: str) -> None:
    """Refuse a name another album has, compared as the ``name_key`` index compares (NFC, folded).

    Args:
        conn: A library connection.
        album_id: The album being saved, whose own name does not count.
        name: The normalised name.

    Raises:
        DuplicateNameError: If another album's name compares equal.
    """
    key = names.cmp_key(name)
    for album in readmodels.album_rows(conn):
        if album.id != album_id and album.name is not None and names.cmp_key(album.name) == key:
            raise DuplicateNameError(name)


def _save_smart_in_transaction(
    conn: db.Connection,
    public_id: str | None,
    name: str,
    poster_id: int | None,
    query: SmartQuery,
) -> SaveResult:
    """Save a smart album, as :func:`save_smart` does, in the caller's transaction.

    Args:
        conn: A library connection, in a transaction.
        public_id: The album being edited, or ``None`` to create one.
        name: The normalised name.
        poster_id: The designated poster picture, or ``None`` for the first picture.
        query: The definition as edited.

    Returns:
        The public ID and the count of conditions left out.

    Raises:
        DuplicateNameError: If another album's name compares equal (NFC, case-folded).
        SmartQueryInvalid: With the ``no_conditions`` error, or else the bracket errors, or else
            the value form errors.
        AlbumCycleError: If the album would depend on itself, directly or not.
        UnknownAlbumError: If no smart album has ``public_id``.
    """
    album_id, saved_id = _write_album(conn, public_id, name, poster_id, "smart")
    query, dropped = _without_gone_references(conn, query)
    _refuse_no_conditions(query)
    value_errors = _refuse_brackets(query)
    _refuse_cycle(conn, album_id, _referenced_ids(conn, query))
    if value_errors:
        raise SmartQueryInvalid(value_errors)
    smart.save_smart(conn, album_id, query)
    if poster_id is not None:
        _reset_unreached_smart_poster(conn, album_id, saved_id, name, poster_id)
    return SaveResult(saved_id, dropped)


def _reset_unreached_smart_poster(
    conn: db.Connection, album_id: int, public_id: str, name: str, poster_id: int
) -> None:
    """Store no poster if the saved definition's database result no longer reaches it.

    The result is the one an ``album`` condition compares with: before the validity check, cut
    at the ``limit``; the poster's file must be in it through a record of a current Source.

    Args:
        conn: A library connection, in the save's transaction, with the definition written.
        album_id: The album.
        public_id: Its public ID.
        name: Its normalised name, written again unchanged.
        poster_id: The designated poster.
    """
    roots = _current_roots()
    if not _reaches(conn, roots, poster_id, _database_result(conn, roots, public_id, _RNG)):
        album_repo.update_album(conn, album_id, name, None)


def _gone(conn: db.Connection, value: object) -> bool:
    """Tell whether an ``album`` condition names a user album deleted since the edit began.

    Args:
        conn: A library connection.
        value: The condition's value.

    Returns:
        True for a well-formed user album ID that no album has; a system album's ID or a
        malformed value is never gone, it fails the value check.
    """
    return (
        isinstance(value, str)
        and names.is_user_id(value)
        and readmodels.album_row(conn, value) is None
    )


def _without_gone_references(conn: db.Connection, query: SmartQuery) -> tuple[SmartQuery, int]:
    """Leave out the ``album`` conditions on albums deleted since the edit began (FR-054).

    The parentheses are then tidied as after a referenced album's deletion (data-model §6.3);
    with nothing left out the definition is kept as edited, so the bracket check sees it.

    Args:
        conn: A library connection.
        query: The definition as edited.

    Returns:
        The definition to check and save, and how many conditions were left out.
    """
    categories: list[Category] = []
    dropped = 0
    for category in query.categories:
        if category.category == "album":
            kept = tuple(c for c in category.conditions if not _gone(conn, c.value))
            dropped += len(category.conditions) - len(kept)
            category = category._replace(conditions=kept)
        categories.append(category)
    if not dropped:
        return query, 0
    return query._replace(categories=tidy_parens(categories)), dropped


# The code of the refusal of a definition without date, place, folder, album or path conditions
# (T227).
NO_CONDITIONS = "no_conditions"


def _refuse_no_conditions(query: SmartQuery) -> None:
    """Refuse a definition that selects nothing: the album would be empty (T227).

    Not part of ``SmartQuery.validate``: a stored definition without conditions still loads,
    shows nothing and is an empty album for "Delete empty albums automatically".

    Args:
        query: The definition, without the conditions on albums deleted meanwhile.

    Raises:
        SmartQueryInvalid: With one ``no_conditions`` error located at the date category's
            conditions, where the window focuses the ``+``.
    """
    if query.is_empty_definition():
        location = ValidationLocation(1, None, "conditions")
        raise SmartQueryInvalid([ValidationError(location, NO_CONDITIONS)])


# The validation errors the bracket check reports; the others are value forms, checked last.
_BRACKET_ERRORS = ("unbalanced_parens", "empty_category_parens")


def _refuse_brackets(query: SmartQuery) -> list[ValidationError]:
    """Refuse a definition whose parentheses do not match (smart-album-query §3).

    Args:
        query: The definition.

    Returns:
        Its other validation errors, for the value check after the cycle check.

    Raises:
        SmartQueryInvalid: With only the bracket errors, if there is any.
    """
    errors = query.validate()
    brackets = [error for error in errors if error.code in _BRACKET_ERRORS]
    if brackets:
        raise SmartQueryInvalid(brackets)
    return errors


def _album_values(query: SmartQuery) -> Iterator[object]:
    """List the values of a definition's ``album`` conditions.

    Args:
        query: The definition.

    Yields:
        Each value, in order.
    """
    for category in query.categories:
        if category.category == "album":
            yield from (condition.value for condition in category.conditions)


def _referenced_ids(conn: db.Connection, query: SmartQuery) -> list[int]:
    """Give the user albums a definition's ``album`` conditions refer to.

    Args:
        conn: A library connection.
        query: The definition.

    Returns:
        Their internal IDs, in condition order; values that name no user album are left to the
        value check.
    """
    rows = (
        readmodels.album_row(conn, value)
        for value in _album_values(query)
        if isinstance(value, str)
    )
    return [row.id for row in rows if row is not None and row.type != "system"]


def _user_album_ids(conn: db.Connection, public_ids: Sequence[str]) -> list[int]:
    """Find the user albums among public IDs.

    Args:
        conn: A library connection.
        public_ids: Public IDs; system albums and unknown IDs are left out.

    Returns:
        The internal IDs.
    """
    rows = (readmodels.album_row(conn, public_id) for public_id in public_ids)
    return [row.id for row in rows if row is not None and row.type != "system"]


class AlbumDeletionPlan(NamedTuple):
    """What deleting albums does (or would do).

    Attributes:
        shrinking: The other albums that lose a member or a condition and stay, by case-folded
            name: over the whole operation, cascade included (an album losing a member album
            the ``delete_empty_albums`` setting deletes is one).
        also_deleted: The albums the ``delete_empty_albums`` setting deletes with them, by
            case-folded name; empty with the setting off.
    """

    shrinking: list[Album]
    also_deleted: list[Album]


def plan_album_deletion(conn: db.Connection, public_ids: Sequence[str]) -> AlbumDeletionPlan:
    """Find what :func:`delete_albums` would do by doing it and rolling it back (PRD §8, T189).

    For the confirmation, which names the albums deleted too and those losing members. Like the
    deletion, the transaction takes the write lock at its start (T242).

    Args:
        conn: A library connection, not in a transaction.
        public_ids: The albums to delete; system albums and unknown IDs are ignored.

    Returns:
        What the deletion would do now; the library is unchanged.
    """
    plans: list[AlbumDeletionPlan] = []
    try:
        with db.transaction(conn, immediate=True):
            plans.append(_delete_in_transaction(conn, public_ids))
            raise _DryRun
    except _DryRun:
        pass
    return plans[0]


def delete_albums(conn: db.Connection, public_ids: Sequence[str]) -> list[Album]:
    """Delete user albums with their members and the references to them (PRD §8).

    Picture records, other albums and files are kept. System albums are never deleted (FR-027).
    With the ``delete_empty_albums`` setting on, every album the deletion leaves empty
    (:func:`is_empty_album`: its last member album or the album of its last condition deleted,
    in a chain) and every album empty already is deleted too, in the same transaction (T189,
    T258, PRD §7.4.1); a deletion of no album deletes none. The transaction takes the write lock
    at its start: it reads before it writes, and another interpreter queuing a job in between
    would make its first write fail (T242).

    Args:
        conn: The write job's connection, not in a transaction.
        public_ids: The albums to delete; system albums and unknown IDs are ignored.

    Returns:
        The other albums that lost a member or a condition and still exist, by case-folded name:
        over the whole operation, cascade included.
    """
    with db.transaction(conn, immediate=True):
        return _delete_in_transaction(conn, public_ids).shrinking


def _delete_in_transaction(conn: db.Connection, public_ids: Sequence[str]) -> AlbumDeletionPlan:
    """Delete albums, as :func:`delete_albums` does, in the caller's transaction.

    Args:
        conn: A library connection, in a transaction.
        public_ids: The albums to delete; system albums and unknown IDs are ignored.

    Returns:
        What was deleted.
    """
    ids = _user_album_ids(conn, public_ids)
    counted = album_repo.reference_counts(conn)
    album_repo.delete_albums(conn, ids)
    also_deleted = _delete_empty_albums(conn, {}) if ids else []
    shrinking = [Album(*album) for album in album_repo.shrunk_since(conn, counted)]
    return AlbumDeletionPlan(shrinking, also_deleted)


def _current_roots() -> list[str]:
    """Read the identity keys of the current Source roots from ``sources.xml``.

    Returns:
        The identity keys.
    """
    return [root.identity_root for root in sources.load_sources().roots]


def _delete_empty_albums(conn: db.Connection, removed: Mapping[int, int]) -> list[Album]:
    """Delete the empty standard and smart albums, if the setting is on (PRD §7.4.1).

    "Empty" is :func:`is_empty_album` after the deletion: albums that lost their last member or
    condition to it, the albums that then lose their last member album or condition, and albums
    that were empty already. An album whose result count is 0 but that has a member or a
    condition stays (T258). An album deletion runs it too (:func:`delete_albums`).

    Args:
        conn: A library connection, in the picture (or album) deletion's transaction.
        removed: Unused: every album is checked, not only those that lost members.

    Returns:
        The deleted albums, by case-folded name.
    """
    if not settings.delete_empty_albums():
        return []
    deleted = album_repo.delete_empty_user_albums_cascade(
        conn, lambda album_id: is_empty_album(conn, album_id)
    )
    return [Album(*album) for album in deleted]


def is_empty_album(conn: db.Connection, album_id: int) -> bool:
    """Tell whether an album is empty (PRD §7.5, user decision 2026-12-07, T258).

    The rule of "Delete empty albums automatically"; the import names the new albums it holds
    (export-format §4). The result count does not matter.

    Args:
        conn: A library connection.
        album_id: An album.

    Returns:
        True for a standard album without members (no picture, folder or album member), or a
        smart album without date, place, folder, album or path conditions (the media type alone does
        not count, T227). A smart album whose definition cannot be read is never empty: deleting
        it automatically would lose it without the user ever seeing why. Neither is a system
        album, nor an ID no album has.
    """
    album_type = album_repo.album_type(conn, album_id)
    if album_type == "standard":
        return not album_repo.members(conn, album_id)
    if album_type != "smart":
        return False
    query = smart.load_smart(conn, album_id)
    return query is not None and query.is_empty_definition()


deletion.register_post_delete(_delete_empty_albums)
