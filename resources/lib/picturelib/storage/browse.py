"""The browse queries behind the folder, last folder, date and place paths (tasks T073).

contracts/external-lookup.md §2 says what each path lists and how it sorts:

- Folders: :func:`source_root_folders` and :func:`child_folders` give
  :class:`~.readmodels.FolderView` entries by name, naturally. The roots are the current Sources
  that own records (and, where restricted roots are hidden, those nested in one). A folder holds
  the pictures in its ``identity_key`` range (data-model §3): browsing is by path, so a Source
  nested in another is a root and also a folder of its parent, with the same pictures.
  :func:`pictures_in` lists a folder's pictures.
- Last folders: :class:`Group` entries. A group is keyed by the comparison column (NFC,
  case-folded) and named by its first spelling in natural path order, in NFC. Groups sort by name
  naturally.
- Years (PRD §7.6.1): :class:`Year` entries of the year of the representative date
  (``rep_date``: the valid capture time, else the earlier of the valid file time and the time the
  picture was added; PRD §7.2, T269), newest first. Every picture is in exactly one year; there
  is no "no date" bucket.
- Cities (PRD §7.6.1): :class:`City` entries, one per (``country_cmp``, ``city_cmp``) of the records
  that have both; country and city are named like groups. Records without a city, country-only
  ones included, are in no city. A city is ``ambiguous`` when a city of another country compares
  equal, for the lookup to name it "city, country". Cities sort by city name naturally, then by
  country name. There is no country level and no "no city" bucket.
- :func:`year_count` and :func:`city_count` count those folders with one query each, for the album
  nodes (no representative picked, no row per picture read into Python).

:func:`direct_images` counts the images directly in each of several folders and picks the first,
for the folder art of ``/v2/`` (external-lookup §8.2), in one query for all of them.

Picture lists are IDs ordered by the stored sort keys (``path_sort``, ``rep_date``); ties fall
back to ``path_sort`` (spec FR-053). Folder and group names are sorted
in Python by the same natural keys (``domain.paths``) the stored columns hold. Every entry's
``picture_count`` is the registered file count (images and videos). Its ``thumb_id`` is the first
image in natural path order, or ``None``. Entries are not hidden by the validity check, and the
location mode is not applied here: the lookup layer hides places when locations are off.

Every query takes the current Source roots and reads one record per file, its representative
(``storage.representative``, PRD §7.2), whose values decide the group and the order. Records of
Sources no longer in ``sources.xml`` are left out.
"""

from __future__ import annotations

import collections
import sqlite3
import unicodedata
from typing import Collection, Iterable, NamedTuple, Sequence, Tuple

from ..domain import names, paths
from . import readmodels, representative
from .readmodels import FolderView


class Group(NamedTuple):
    """Pictures grouped by a name: a last folder.

    Attributes:
        name: The name to show and to ask for the pictures with.
        picture_count: The registered files in the group.
        thumb_id: The first image in natural path order, or ``None``.
    """

    name: str
    picture_count: int
    thumb_id: int | None


class Year(NamedTuple):
    """Pictures grouped by the year of their representative date.

    Attributes:
        year: The year of ``rep_date``.
        picture_count: The registered files of the year.
        thumb_id: The first image in natural path order, or ``None``.
    """

    year: int
    picture_count: int
    thumb_id: int | None


class City(NamedTuple):
    """Pictures of one city of one country.

    Attributes:
        country: The country, named by its first spelling in natural path order (NFC).
        city: The city, named the same way.
        picture_count: The registered files of the city.
        thumb_id: The first image in natural path order, or ``None``.
        ambiguous: Whether a city of another country has a name that compares equal.
    """

    country: str
    city: str
    picture_count: int
    thumb_id: int | None
    ambiguous: bool


class DirectImages(NamedTuple):
    """The images directly in a folder, videos and subfolders left out (external-lookup §8.2).

    Attributes:
        total: How many files.
        first_id: The first one in natural path order.
    """

    total: int
    first_id: int


# The most values one statement binds: SQLite before 3.32 allows 999.
_MAX_BOUND = 900
# A grouping row: comparison key, shown value, picture ID, media type.
_Row = Tuple[object, object, int, str]
# The records that have a city (a city is only stored with its country).
_PLACED = "country_cmp IS NOT NULL AND city_cmp IS NOT NULL"
# The year of the representative date; ``rep_date`` is never missing (``added_at`` is required).
_REP_YEAR = "substr(rep_date, 1, 4)"


def _nfc(text: str) -> str:
    """Normalise a key or name to NFC, as identity keys and comparison keys are stored.

    Args:
        text: The text.

    Returns:
        The text in NFC.
    """
    return unicodedata.normalize("NFC", text)


def _ids(
    conn: sqlite3.Connection,
    roots: Collection[str],
    where: str,
    order: str,
    params: Iterable[object],
) -> list[int]:
    """List the representative records of pictures.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        where: A fixed condition of this module, with ``?`` for every value.
        order: A fixed ``ORDER BY`` list of this module.
        params: The values.

    Returns:
        The IDs.
    """
    representative.use_roots(conn, roots)
    shown = representative.visible(conn)
    query = f"SELECT id FROM picture WHERE {shown} AND {where} ORDER BY {order}"
    return [int(picture_id) for (picture_id,) in conn.execute(query, tuple(params))]


def _root_order(key: str) -> str:
    """Give the sort key of a Source root folder: its name naturally, then its path.

    Args:
        key: The root's identity key.

    Returns:
        The sort key.
    """
    return paths.name_sort_key(key.rsplit("/", 1)[-1], key)


def source_root_folders(conn: sqlite3.Connection, roots: Collection[str]) -> list[FolderView]:
    """List the current Source roots that own registered pictures.

    On a connection that hides restricted roots (``representative.hide_below``) a root below a
    folder that is not there, spelled as the library spells it, is listed whenever pictures below
    it are shown, owned by it or not: it cannot be reached through the folders above it.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The root folders by name, naturally; a nested Source is one of them.
    """
    representative.use_roots(conn, roots)
    query = f"SELECT DISTINCT source_root FROM picture WHERE {representative.CURRENT}"
    owners = {str(key) for (key,) in conn.execute(query)}
    owners.update(representative.nested_in_hidden(conn))
    return readmodels.folder_views(conn, roots, sorted(owners, key=_root_order))


def child_folders(
    conn: sqlite3.Connection,
    roots: Collection[str],
    folder_key: str,
    media_type: str | None = None,
) -> list[FolderView]:
    """List the direct subfolders of a folder that hold registered pictures.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_key: The folder's identity key (NFD is accepted).
        media_type: Optional picture type counted by each folder; folders remain listed.

    Returns:
        The subfolders by name, naturally; none for an unknown folder.
    """
    key = _nfc(folder_key)
    low, high = paths.folder_range(key)
    rows = conn.execute(
        "SELECT DISTINCT parent_key FROM picture WHERE parent_key >= ? AND parent_key < ?",
        (low, high),
    )
    children = {low + str(parent)[len(low) :].split("/", 1)[0] for (parent,) in rows}
    return readmodels.folder_views(
        conn, roots, sorted(children, key=paths.path_sort_key), media_type
    )


def pictures_in(
    conn: sqlite3.Connection,
    roots: Collection[str],
    folder_key: str,
    direct_only: bool = True,
    media_type: str | None = None,
) -> list[int]:
    """List the pictures of a folder.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_key: The folder's identity key (NFD is accepted).
        direct_only: Only the pictures directly in the folder; otherwise those at any depth.
        media_type: Optional picture type to include.

    Returns:
        The picture IDs in natural path order; none for an unknown folder.
    """
    key = _nfc(folder_key)
    media_clause = "" if media_type is None else " AND media_type = ?"
    if direct_only:
        return _ids(
            conn,
            roots,
            "parent_key = ?" + media_clause,
            "path_sort",
            (key,) if media_type is None else (key, media_type),
        )
    low, high = paths.folder_range(key)
    return _ids(
        conn,
        roots,
        "identity_key >= ? AND identity_key < ?" + media_clause,
        "path_sort",
        (low, high) if media_type is None else (low, high, media_type),
    )


def direct_images(
    conn: sqlite3.Connection, roots: Collection[str], folder_keys: Sequence[str]
) -> dict[str, DirectImages]:
    """Count the images directly in each folder and find the first one.

    One statement serves up to :data:`_MAX_BOUND` folders, so a list of folders costs no query of
    its own per folder.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_keys: The folders' identity keys, NFC.

    Returns:
        The images by folder key; folders without a direct image are left out.
    """
    representative.use_roots(conn, roots)
    shown = representative.visible(conn)
    found: dict[str, DirectImages] = {}
    for start in range(0, len(folder_keys), _MAX_BOUND):
        chunk = folder_keys[start : start + _MAX_BOUND]
        marks = ", ".join("?" for _ in chunk)
        # With a single min() SQLite takes the bare ``id`` from the row that has the minimum.
        rows = conn.execute(
            f"SELECT parent_key, count(*), id, min(path_sort) FROM picture WHERE {shown}"
            f" AND media_type = 'image' AND parent_key IN ({marks}) GROUP BY parent_key",
            tuple(chunk),
        )
        found.update((str(key), DirectImages(int(n), int(first))) for key, n, first, _ in rows)
    return found


def _grouped(rows: Iterable[_Row]) -> dict[object, Group]:
    """Group rows that come in natural path order.

    Args:
        rows: Comparison key, shown value, picture ID and media type per picture.

    Returns:
        The groups by comparison key, each named by its first shown value (NFC) and represented
        by its first image.
    """
    groups: dict[object, Group] = {}
    for key, shown, picture_id, media in rows:
        group = groups.get(key)
        if group is None:
            group = Group(_nfc(str(shown)), 0, None)
        if group.thumb_id is None and media == "image":
            group = group._replace(thumb_id=int(picture_id))
        groups[key] = group._replace(picture_count=group.picture_count + 1)
    return groups


def _by_name(groups: Sequence[Group]) -> list[Group]:
    """Sort groups by name naturally.

    Args:
        groups: The groups.

    Returns:
        The sorted groups.
    """
    return sorted(groups, key=lambda group: paths.name_sort_key(group.name, group.name))


def _group_rows(
    conn: sqlite3.Connection,
    roots: Collection[str],
    key: str,
    shown: str,
    where: str,
    params: Iterable[object],
) -> list[_Row]:
    """Read the grouping rows of the representative records in natural path order.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        key: The fixed column or expression grouped by.
        shown: The fixed column shown as the group's name.
        where: A fixed condition of this module, with ``?`` for every value.
        params: The values.

    Returns:
        The rows.
    """
    representative.use_roots(conn, roots)
    query = (
        f"SELECT {key}, {shown}, id, media_type FROM picture"
        f" WHERE {representative.visible(conn)} AND {where} ORDER BY path_sort"
    )
    return list(conn.execute(query, tuple(params)))


def last_folders(conn: sqlite3.Connection, roots: Collection[str]) -> list[Group]:
    """List the last folder names, folders whose names compare equal grouped together.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The groups by name, naturally. ``picture_count`` is the files directly in those folders.
    """
    rows = _group_rows(conn, roots, "last_folder_cmp", "last_folder", "1", ())
    return _by_name(list(_grouped(rows).values()))


def pictures_in_last_folder(
    conn: sqlite3.Connection, roots: Collection[str], name: str
) -> list[int]:
    """List the pictures directly in the folders of a name.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        name: The last folder name, compared in NFC and case-folded.

    Returns:
        The picture IDs in natural path order.
    """
    return _ids(conn, roots, "last_folder_cmp = ?", "path_sort", (names.cmp_key(name),))


def years(conn: sqlite3.Connection, roots: Collection[str]) -> list[Year]:
    """List the years of the representative dates.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The years, newest first.
    """
    rows = _group_rows(conn, roots, _REP_YEAR, _REP_YEAR, "1", ())
    found = [
        Year(int(group.name), group.picture_count, group.thumb_id)
        for group in _grouped(rows).values()
    ]
    return sorted(found, reverse=True)


def pictures_in_year(conn: sqlite3.Connection, roots: Collection[str], year: int) -> list[int]:
    """List the pictures whose representative date is in a year.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        year: The year.

    Returns:
        The picture IDs of the year by representative date, newest first.
    """
    # Every date of the year starts with "YYYY-"; "." follows "-".
    prefix = f"{year:04d}"
    between = "rep_date >= ? AND rep_date < ?"
    return _ids(conn, roots, between, "rep_date DESC, path_sort", (prefix + "-", prefix + "."))


def year_count(conn: sqlite3.Connection, roots: Collection[str]) -> int:
    """Count the years :func:`years` lists.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The number of years.
    """
    representative.use_roots(conn, roots)
    query = f"SELECT count(DISTINCT {_REP_YEAR}) FROM picture WHERE {representative.visible(conn)}"
    (count,) = conn.execute(query).fetchone()
    return int(count)


def cities(conn: sqlite3.Connection, roots: Collection[str]) -> list[City]:
    """List the cities of the registered pictures, each of one country.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The cities by city name, then country name, naturally; pictures without a city are not
        listed.
    """
    representative.use_roots(conn, roots)
    query = (
        "SELECT country_cmp, city_cmp, country, city, id, media_type FROM picture"
        f" WHERE {representative.visible(conn)} AND {_PLACED} ORDER BY path_sort"
    )
    found: dict[tuple[str, str], City] = {}
    for country_key, city_key, country, city, picture_id, media in conn.execute(query):
        key = (str(country_key), str(city_key))
        entry = found.get(key) or City(_nfc(str(country)), _nfc(str(city)), 0, None, False)
        if entry.thumb_id is None and media == "image":
            entry = entry._replace(thumb_id=int(picture_id))
        found[key] = entry._replace(picture_count=entry.picture_count + 1)
    names = collections.Counter(city_key for _, city_key in found)
    listed = [entry._replace(ambiguous=names[key[1]] > 1) for key, entry in found.items()]
    return sorted(listed, key=_city_order)


def _city_order(city: City) -> tuple[str, str]:
    """Give the sort key of a city: its name naturally, then its country's name.

    Args:
        city: The city.

    Returns:
        The sort key.
    """
    return paths.name_sort_key(city.city, city.city), paths.name_sort_key(
        city.country, city.country
    )


def city_count(conn: sqlite3.Connection, roots: Collection[str]) -> int:
    """Count the cities :func:`cities` lists.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.

    Returns:
        The number of cities.
    """
    representative.use_roots(conn, roots)
    query = (
        "SELECT count(*) FROM (SELECT DISTINCT country_cmp, city_cmp FROM picture"
        f" WHERE {representative.visible(conn)} AND {_PLACED})"
    )
    (count,) = conn.execute(query).fetchone()
    return int(count)


def pictures_in_city(
    conn: sqlite3.Connection, roots: Collection[str], country: str, city: str
) -> list[int]:
    """List the pictures of a city of a country.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        country: The country, compared in NFC and case-folded.
        city: The city, compared the same way.

    Returns:
        The picture IDs by representative date, newest first.
    """
    return _ids(
        conn,
        roots,
        "country_cmp = ? AND city_cmp = ?",
        "rep_date DESC, path_sort",
        (names.cmp_key(country), names.cmp_key(city)),
    )
