"""The album nodes: built-in entries that list albums or folders (tasks T213, PRD §7.6.1, FR-058).

A node is not an album: it has no database row, cannot be a member of an album and is never
exported. Its definition is fixed here; its name comes from ``strings.po``.

- Each node has a public ID (:func:`public_id`) and is opened by ``/v1/albums?id=<public id>``,
  like the five system albums. The code names a node by its internal name (:data:`ALL` ...);
  :func:`node_of` gives the node of a public ID. Once public, an ID never changes meaning and is
  never reused.

- :data:`NODES` in their fixed order: All albums, System albums, User albums, Recently added
  albums, Random albums, Albums by years, Albums by places. :func:`shown` leaves out Albums by
  places unless places are shown (``LocationMode.PLACES``, PRD §7.14).
- The "system items" are the five system albums followed by :func:`system_nodes`: Recently added
  albums, Random albums, Albums by years and (while shown) Albums by places. All, System and User
  albums are never among them, so no list contains itself.
- :func:`user_albums` gives the user albums (standard and smart) the ``user``, ``recent`` and
  ``random`` nodes list: by name naturally; by creation time newest first (ties by name), at most
  the ``recent_album_count`` setting; shuffled by the caller's random source, at most the
  ``random_album_count`` setting. The counts are the settings of the Recently added and Random
  system albums (PRD §7.14), read on every call. Fewer albums than the count: all of them.
- :func:`counts` gives each shown node's entry count (albums, years or cities; never pictures)
  with three queries: the albums, the years, the cities (``storage.browse``), whatever the size
  of the library (no representative is picked, no row per picture is read).
"""

from __future__ import annotations

import random
from typing import Collection, Mapping

from ..kodi import settings, ui
from ..storage import browse, db
from ..storage.readmodels import AlbumRow, LocationMode
from . import albums

ALL = "all"
SYSTEM = "system"
USER = "user"
RECENT = "recent"
RANDOM = "random"
YEARS = "years"
PLACES = "places"
NODES = (ALL, SYSTEM, USER, RECENT, RANDOM, YEARS, PLACES)

# The strings.po names of the nodes (30250-30256).
_NAMES: Mapping[str, int] = {
    ALL: 30250,
    SYSTEM: 30251,
    USER: 30252,
    RECENT: 30253,
    RANDOM: 30254,
    YEARS: 30255,
    PLACES: 30256,
}
# The public IDs of the nodes: the ``id`` that opens them (never changed or reused).
_PUBLIC_IDS: Mapping[str, str] = {
    ALL: "system.all-albums",
    SYSTEM: "system.system-albums",
    USER: "system.user-albums",
    RECENT: "system.recently-added-albums",
    RANDOM: "system.random-albums",
    YEARS: "system.albums-by-years",
    PLACES: "system.albums-by-places",
}
_NODES_BY_ID: Mapping[str, str] = {value: node for node, value in _PUBLIC_IDS.items()}
# The nodes among the system items, in their order.
_SYSTEM_ITEMS = (RECENT, RANDOM, YEARS, PLACES)

_RNG = random.Random()


def _hidden(mode: LocationMode) -> frozenset[str]:
    """Give the nodes the location settings hide.

    Args:
        mode: The location mode of the current settings.

    Returns:
        Albums by places unless places are shown; else none.
    """
    return frozenset() if mode == LocationMode.PLACES else frozenset({PLACES})


def shown(mode: LocationMode) -> list[str]:
    """List the nodes shown.

    Args:
        mode: The location mode of the current settings.

    Returns:
        The nodes in their fixed order.
    """
    return [node for node in NODES if node not in _hidden(mode)]


def system_nodes(mode: LocationMode) -> list[str]:
    """List the nodes among the system items, after the five system albums.

    Args:
        mode: The location mode of the current settings.

    Returns:
        Recently added albums, Random albums, Albums by years and, while shown, Albums by places.
    """
    return [node for node in _SYSTEM_ITEMS if node not in _hidden(mode)]


def name(node: str) -> str:
    """Give the name shown for a node.

    Args:
        node: The node.

    Returns:
        Its localised name.
    """
    return ui.tr(_NAMES[node])


def public_id(node: str) -> str:
    """Give the public ID a node is opened by.

    Args:
        node: The node.

    Returns:
        Its public ID, such as ``"system.all-albums"``.
    """
    return _PUBLIC_IDS[node]


def node_of(value: str) -> str | None:
    """Find the node a public ID names.

    Args:
        value: An ``id`` value.

    Returns:
        The node, or ``None`` if the value is not a node's public ID (an album's, for example).
    """
    return _NODES_BY_ID.get(value)


def _user_rows(conn: db.Connection) -> list[AlbumRow]:
    """Read the user albums the lists show.

    Args:
        conn: A library connection.

    Returns:
        The user albums by name, naturally.
    """
    return [row for row in albums.listed_rows(conn) if row.type != "system"]


def user_albums(conn: db.Connection, node: str, rng: random.Random | None = None) -> list[AlbumRow]:
    """List the user albums of the ``user``, ``recent`` or ``random`` node.

    Args:
        conn: A library connection.
        node: :data:`USER`, :data:`RECENT` or :data:`RANDOM`.
        rng: The random source that shuffles :data:`RANDOM`; a module-wide one if ``None``.

    Returns:
        The albums in the node's order, at most its configured count.
    """
    rows = _user_rows(conn)
    if node == RECENT:
        # A stable sort: albums created together keep their name order.
        rows.sort(key=lambda row: row.created_at, reverse=True)
        del rows[settings.recent_album_count() :]
    elif node == RANDOM:
        (_RNG if rng is None else rng).shuffle(rows)
        del rows[settings.random_album_count() :]
    return rows


def counts(conn: db.Connection, roots: Collection[str], mode: LocationMode) -> dict[str, int]:
    """Count the entries each shown node lists (PRD §7.6.1).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        mode: The location mode of the current settings.

    Returns:
        The count by node, for the nodes :func:`shown` lists.
    """
    rows = albums.listed_rows(conn)
    user = sum(1 for row in rows if row.type != "system")
    system = len(rows) - user + len(system_nodes(mode))
    found = {
        ALL: system + user,
        SYSTEM: system,
        USER: user,
        RECENT: min(settings.recent_album_count(), user),
        RANDOM: min(settings.random_album_count(), user),
        YEARS: browse.year_count(conn, roots),
    }
    if PLACES in shown(mode):
        found[PLACES] = browse.city_count(conn, roots)
    return found
