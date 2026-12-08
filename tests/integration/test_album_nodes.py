"""Tests for the album nodes of ``library/album_nodes.py`` (tasks T210, PRD §7.6.1, FR-058).

The seven album nodes are fixed definitions in code, not albums: All albums, System albums, User
albums, Recently added albums, Random albums, Albums by years, Albums by places.

- ``shown(mode)``: the nodes in their fixed order; Albums by places only while places are shown
  (``LocationMode.PLACES``, PRD §7.14).
- ``system_nodes(mode)``: the nodes among the "system items" after the five system albums:
  Recently added albums, Random albums, Albums by years and (while shown) Albums by places. Never
  All, System or User: a list would then contain itself.
- ``user_albums(conn, node, rng)``: the user albums (standard and smart) a node lists: ``user`` by
  name naturally; ``recent`` by ``created_at`` newest first (ties by name), at most the
  ``recent_album_count`` setting; ``random`` shuffled by the given random source, at most the
  ``random_album_count`` setting.
- ``counts(conn, roots, mode)``: each shown node's entry count (albums, years or cities, not
  pictures), from a few queries whatever the library's size.

Every expected value is a hand-written literal; seeded random orders were read once from
``random.Random(7)`` and ``random.Random(1)`` shuffling the albums in name order.
"""

from __future__ import annotations

import random
import sqlite3
from typing import Sequence

import fakekodi
import pytest
from picturelib.library import album_nodes, albums
from picturelib.storage import schema
from picturelib.storage.readmodels import AlbumRow, LocationMode

from integration.library_builder import add, record, user_album

ROOTS = ("/m/P",)  # the current Source roots
SEOUL = "서울"  # "Seoul"
ALL_NODES = ["all", "system", "user", "recent", "random", "years", "places"]


def _three_albums(conn: sqlite3.Connection) -> None:
    """Add three standard albums created at different times.

    By name: ``Trip 9``, ``Trip 10``, ``가족`` ("family"). By creation, newest first: ``Trip 9``
    (March), ``가족`` (February), ``Trip 10`` (January). The five system albums were created when
    the library was, later than all of them.

    Args:
        conn: A library connection.
    """
    user_album(conn, "Trip 10", created_at="2024-01-01 00:00:00")
    user_album(conn, "가족", created_at="2024-02-01 00:00:00")
    user_album(conn, "Trip 9", created_at="2024-03-01 00:00:00")


def _names(rows: Sequence[AlbumRow]) -> list[str]:
    """Give the names of album rows.

    Args:
        rows: The rows.

    Returns:
        Their names, in order.
    """
    return [str(row.name) for row in rows]


# --- which nodes are shown -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (LocationMode.PLACES, ALL_NODES),
        (LocationMode.COORDINATES, ALL_NODES[:-1]),
        (LocationMode.OFF, ALL_NODES[:-1]),
    ],
    ids=["places", "coordinates", "off"],
)
def test_shown_nodes_leave_out_places_unless_places_are_shown(
    mode: LocationMode, expected: list[str]
) -> None:
    """The fixed order; Albums by places only while countries and cities are shown.

    Args:
        mode: The location mode.
        expected: The nodes.
    """
    assert album_nodes.shown(mode) == expected


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (LocationMode.PLACES, ["recent", "random", "years", "places"]),
        (LocationMode.OFF, ["recent", "random", "years"]),
    ],
    ids=["places", "off"],
)
def test_system_items_hold_four_nodes_but_never_all_system_or_user(
    mode: LocationMode, expected: list[str]
) -> None:
    """The nodes listed after the five system albums: no node that would contain itself.

    Args:
        mode: The location mode.
        expected: The nodes.
    """
    assert album_nodes.system_nodes(mode) == expected


@pytest.mark.parametrize(
    ("node", "english"),
    [
        ("all", "All albums"),
        ("system", "System albums"),
        ("user", "User albums"),
        ("recent", "Recently added albums"),
        ("random", "Random albums"),
        ("years", "Albums by years"),
        ("places", "Albums by places"),
    ],
)
def test_nodes_are_named_from_the_strings(node: str, english: str) -> None:
    """Each node shows its localised name (strings 30250-30256).

    Args:
        node: The node.
        english: Its English name.
    """
    assert album_nodes.name(node) == english


# --- the public IDs of the nodes -------------------------------------------------------------

NODE_IDS = [
    ("all", "system.all-albums"),
    ("system", "system.system-albums"),
    ("user", "system.user-albums"),
    ("recent", "system.recently-added-albums"),
    ("random", "system.random-albums"),
    ("years", "system.albums-by-years"),
    ("places", "system.albums-by-places"),
]


@pytest.mark.parametrize(("node", "public_id"), NODE_IDS)
def test_each_node_has_its_public_id(node: str, public_id: str) -> None:
    """The node is opened by ``albums?id=<public id>``: the ID is the literal of the contract.

    Args:
        node: The node.
        public_id: Its public ID.
    """
    assert album_nodes.public_id(node) == public_id


@pytest.mark.parametrize(("node", "public_id"), NODE_IDS)
def test_a_node_public_id_finds_its_node(node: str, public_id: str) -> None:
    """``node_of`` is the inverse of ``public_id`` for each of the seven nodes.

    Args:
        node: The node.
        public_id: Its public ID.
    """
    assert album_nodes.node_of(public_id) == node


@pytest.mark.parametrize(
    "value",
    [
        "system.all-pictures",
        "system.recently-added",
        "00000000-0000-0000-0000-000000000000",
        "",
        "all",
        "system.all-albums ",
        "SYSTEM.ALL-ALBUMS",
    ],
    ids=[
        "system-album",
        "recently-added",
        "uuid",
        "blank",
        "internal-name",
        "trailing-space",
        "upper",
    ],
)
def test_node_of_finds_no_node_for_any_other_value(value: str) -> None:
    """Album IDs, internal node names and near misses are not node IDs.

    Args:
        value: The ``id`` value.
    """
    assert album_nodes.node_of(value) is None


def test_node_public_ids_are_distinct_and_never_system_album_ids() -> None:
    """Seven distinct IDs, none of them one of the five system albums of the schema."""
    found = {album_nodes.public_id(node) for node in album_nodes.NODES}

    assert len(found) == 7
    assert found.isdisjoint(schema.SYSTEM_ALBUMS)


# --- the user albums of a node ---------------------------------------------------------------


def test_user_node_lists_the_user_albums_by_name_without_system_albums(
    library_db: sqlite3.Connection,
) -> None:
    """Standard and smart albums alike, naturally by name (``Trip 9`` before ``Trip 10``).

    Args:
        library_db: A library connection.
    """
    _three_albums(library_db)
    user_album(library_db, "Sea", "smart")

    found = album_nodes.user_albums(library_db, "user")

    assert _names(found) == ["Sea", "Trip 9", "Trip 10", "가족"]


@pytest.mark.parametrize(
    ("count", "expected"),
    [(2, ["Trip 9", "가족"]), (50, ["Trip 9", "가족", "Trip 10"])],
    ids=["two-newest", "fewer-albums-than-the-count"],
)
def test_recent_node_lists_the_newest_user_albums_up_to_the_count(
    library_db: sqlite3.Connection, kodi: fakekodi.State, count: int, expected: list[str]
) -> None:
    """By creation time, newest first, capped by ``recent_album_count``; system albums never.

    The system albums were created after every user album here, so they would come first.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        count: The ``recent_album_count`` setting.
        expected: The albums listed.
    """
    _three_albums(library_db)
    kodi.settings["recent_album_count"] = count

    assert _names(album_nodes.user_albums(library_db, "recent")) == expected


def test_recent_node_orders_albums_created_together_by_name(
    library_db: sqlite3.Connection,
) -> None:
    """Equal creation times: ``B 2`` before ``b 10`` (natural name order), after the newest.

    Args:
        library_db: A library connection.
    """
    user_album(library_db, "b 10", created_at="2024-01-01 00:00:00")
    user_album(library_db, "Old", created_at="2023-01-01 00:00:00")
    user_album(library_db, "B 2", created_at="2024-01-01 00:00:00")
    user_album(library_db, "New", created_at="2024-05-01 00:00:00")

    assert _names(album_nodes.user_albums(library_db, "recent")) == ["New", "B 2", "b 10", "Old"]


def test_recent_node_is_not_ordered_by_modification(library_db: sqlite3.Connection) -> None:
    """An old album edited lately stays old: the order is by creation, not ``modified_at``.

    Args:
        library_db: A library connection.
    """
    _three_albums(library_db)
    library_db.execute(
        "UPDATE album SET modified_at = '2025-01-01 00:00:00' WHERE name = 'Trip 10'"
    )
    library_db.commit()

    assert _names(album_nodes.user_albums(library_db, "recent")) == ["Trip 9", "가족", "Trip 10"]


@pytest.mark.parametrize(
    ("seed", "expected"),
    [(7, ["가족", "Trip 9", "Trip 10"]), (1, ["Trip 10", "가족", "Trip 9"])],
)
def test_random_node_shuffles_the_user_albums_with_the_given_source(
    library_db: sqlite3.Connection, seed: int, expected: list[str]
) -> None:
    """Two seeds, two orders; every user album once and no system album.

    Args:
        library_db: A library connection.
        seed: The seed of the random source.
        expected: The order it gives.
    """
    _three_albums(library_db)

    found = album_nodes.user_albums(library_db, "random", random.Random(seed))

    assert _names(found) == expected


def test_random_node_draws_a_new_order_on_every_call(library_db: sqlite3.Connection) -> None:
    """One random source used three times: the third call differs from the first two.

    Args:
        library_db: A library connection.
    """
    _three_albums(library_db)
    rng = random.Random(7)

    calls = [_names(album_nodes.user_albums(library_db, "random", rng)) for _ in range(3)]

    assert calls == [
        ["가족", "Trip 9", "Trip 10"],
        ["가족", "Trip 9", "Trip 10"],
        ["Trip 10", "가족", "Trip 9"],
    ]


def test_random_node_is_capped_by_its_own_count(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """``random_album_count`` 2 keeps the first two of the shuffle; the recent count is not used.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _three_albums(library_db)
    kodi.settings["random_album_count"] = 2
    kodi.settings["recent_album_count"] = 1

    found = album_nodes.user_albums(library_db, "random", random.Random(7))

    assert _names(found) == ["가족", "Trip 9"]


def test_node_lists_without_user_albums_are_empty(library_db: sqlite3.Connection) -> None:
    """Only the five system albums: every user album list is empty.

    Args:
        library_db: A library connection.
    """
    found = [album_nodes.user_albums(library_db, node) for node in ("user", "recent", "random")]

    assert found == [[], [], []]


# --- counts ----------------------------------------------------------------------------------


def _counted_library(conn: sqlite3.Connection) -> None:
    """Add three user albums and three pictures in two years and two cities.

    ``a`` and ``b`` (Seoul) are of 2024, ``c`` (Tokyo) of 2023; ``d`` is a country-only record of
    2023. Four pictures, two years, two cities.

    Args:
        conn: A library connection.
    """
    _three_albums(conn)
    add(
        conn,
        record("/m/P/a.jpg", taken_at="2024-01-01 00:00:00", country="Korea", city=SEOUL),
        record("/m/P/b.jpg", taken_at="2024-02-01 00:00:00", country="Korea", city=SEOUL),
        record("/m/P/c.jpg", taken_at="2023-01-01 00:00:00", country="Japan", city="Tokyo"),
        record("/m/P/d.jpg", taken_at="2023-05-01 00:00:00", country="Japan"),
    )


def test_counts_are_the_entries_each_node_lists(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """All: 9 system items and 3 user albums; System: 5 albums and 4 nodes; years and cities: 2.

    Recently added is capped at 2 by its setting; Random (100) shows all 3.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _counted_library(library_db)
    kodi.settings["recent_album_count"] = 2

    found = album_nodes.counts(library_db, ROOTS, LocationMode.PLACES)

    assert found == {
        "all": 12,
        "system": 9,
        "user": 3,
        "recent": 2,
        "random": 3,
        "years": 2,
        "places": 2,
    }


@pytest.mark.parametrize("mode", [LocationMode.OFF, LocationMode.COORDINATES])
def test_counts_without_places_count_one_node_less_in_the_system_items(
    library_db: sqlite3.Connection, mode: LocationMode
) -> None:
    """Places hidden: no ``places`` count, and System and All hold one node less.

    Args:
        library_db: A library connection.
        mode: A location mode that hides places.
    """
    _counted_library(library_db)

    found = album_nodes.counts(library_db, ROOTS, mode)

    assert found == {"all": 11, "system": 8, "user": 3, "recent": 3, "random": 3, "years": 2}


def test_counts_of_an_empty_library(library_db: sqlite3.Connection) -> None:
    """No user album, no picture: only the system items are counted.

    Args:
        library_db: A library connection.
    """
    found = album_nodes.counts(library_db, ROOTS, LocationMode.PLACES)

    assert found == {
        "all": 9,
        "system": 9,
        "user": 0,
        "recent": 0,
        "random": 0,
        "years": 0,
        "places": 0,
    }


def _selects(conn: sqlite3.Connection) -> int:
    """Count the ``SELECT`` statements :func:`album_nodes.counts` runs.

    Args:
        conn: A library connection.

    Returns:
        How many statements starting with ``SELECT`` it ran.
    """
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        album_nodes.counts(conn, ROOTS, LocationMode.PLACES)
    finally:
        conn.set_trace_callback(None)
    return sum(1 for statement in statements if statement.lstrip().upper().startswith("SELECT"))


def test_counts_take_three_queries_whatever_the_library_size(
    library_db: sqlite3.Connection,
) -> None:
    """Albums, years, cities: three queries for 3 albums and 4 pictures, and for 40 and 400.

    Counting must not pick representatives or read a row per picture or album (T217).

    Args:
        library_db: A library connection.
    """
    _counted_library(library_db)
    small = _selects(library_db)
    for n in range(37):
        user_album(library_db, f"Album {n}")
    add(
        library_db,
        *(record(f"/m/P/x/{n}.jpg", country="Korea", city=f"City {n % 9}") for n in range(400)),
    )

    assert (small, _selects(library_db)) == (3, 3)


def test_counts_skip_a_damaged_user_album_as_the_lists_do(
    library_db: sqlite3.Connection,
) -> None:
    """A user album with a malformed public ID is in no list, so it is not counted either.

    Args:
        library_db: A library connection.
    """
    _three_albums(library_db)
    library_db.execute("UPDATE album SET public_id = 'BROKEN' WHERE name = 'Trip 10'")
    library_db.commit()

    found = album_nodes.counts(library_db, ROOTS, LocationMode.OFF)

    assert (found["user"], _names(album_nodes.user_albums(library_db, "user"))) == (
        2,
        ["Trip 9", "가족"],
    )


def test_user_albums_are_the_albums_album_entries_list(library_db: sqlite3.Connection) -> None:
    """``album_entries`` with the rows of a node lists just those albums, in that order.

    Args:
        library_db: A library connection.
    """
    _three_albums(library_db)
    rows = album_nodes.user_albums(library_db, "recent")

    listed = [view.name for view, _ in albums.album_entries(library_db, ROOTS, rows)]

    assert listed == ["Trip 9", "가족", "Trip 10"]
