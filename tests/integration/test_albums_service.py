"""Tests for the album entry points of ``library/albums.py`` (tasks T075, PRD §7.5, §7.6).

- ``resolve_album(conn, roots, public_id)``: the ordered picture IDs of an album, from the database
  and before the validity check. It dispatches on the album type to a registered resolver, with the
  current Source roots; US2 registers ``system``. An unknown public ID is a successful empty list
  with a log warning (external-lookup §3). A type without a resolver raises.
- ``album_list(conn, roots)``: the system albums in the order of the PRD §7.6 table, then the user
  albums by name, naturally (external-lookup §2), each with its database result count.

Both use one record per file of the current Sources (PRD §7.2 representative record).
- ``display_name``: system albums are named from ``strings.po``, user albums by their name.

The configured counts are read from the addon settings: ``recent_album_count`` caps Recently
added and ``random_album_count`` caps Random, each on its own; the other system albums are not
capped. Every expected value is a hand-written literal; seeded random orders were read once from
``random.Random(7)``.
"""

from __future__ import annotations

import random
import sqlite3
from typing import Collection, Iterator

import fakekodi
import pytest
import xbmc
from picturelib.domain.albums import Folder, Member, MemberAlbum, Picture
from picturelib.library import albums
from picturelib.storage import albums as album_repo
from picturelib.storage import db, pictures, readmodels
from picturelib.storage.readmodels import AlbumRow, UnknownAlbumTypeError

from integration.library_builder import add, add_records, record, user_album

ROOTS = ("/m/P",)  # the current Source roots
OUTER, INNER = "/m/N", "/m/N/Trip"  # nested Sources
SYSTEM_IDS = [
    "system.all-pictures",
    "system.all-videos",
    "system.all-media",
    "system.recently-added",
    "system.random",
]


@pytest.fixture
def registries(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Let a test register resolvers and counts without leaking them into other tests.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
        Nothing; both registries are restored after the test.
    """
    monkeypatch.setattr(albums, "_RESOLVERS", dict(albums._RESOLVERS))
    monkeypatch.setattr(readmodels, "_RESULT_COUNTS", dict(readmodels._RESULT_COUNTS))
    yield


def _names(conn: sqlite3.Connection, ids: list[int]) -> list[str]:
    """Turn picture IDs into file names, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The file names.
    """
    by_id = dict(conn.execute("SELECT id, file_name FROM picture").fetchall())
    return [by_id[picture_id] for picture_id in ids]


def _images(conn: sqlite3.Connection, total: int) -> None:
    """Add images ``0.jpg`` … with increasing ``added_at`` seconds.

    Args:
        conn: A library connection.
        total: How many (at most 60).
    """
    add(
        conn, *(record(f"/m/P/{n}.jpg", added_at=f"2024-01-01 00:00:{n:02d}") for n in range(total))
    )


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning-level log lines.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


# --- resolve_album ---------------------------------------------------------------------------


def test_system_album_resolves_to_its_ordered_pictures(library_db: sqlite3.Connection) -> None:
    """``system.all-pictures`` lists the images by representative date, newest first.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/old.jpg", taken_at="2001-01-01 00:00:00"),
        record("/m/P/new.jpg", taken_at="2024-01-01 00:00:00"),
        record("/m/P/clip.mp4"),
    )

    found = albums.resolve_album(library_db, ROOTS, "system.all-pictures")

    assert _names(library_db, found) == ["new.jpg", "old.jpg"]


@pytest.mark.parametrize(("setting", "expected"), [(50, 50), (100, 60)])
def test_recently_added_follows_the_count_setting(
    library_db: sqlite3.Connection, kodi: fakekodi.State, setting: int, expected: int
) -> None:
    """The configured count caps the album: 50 of 60 images, or all 60 under 100.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        setting: The ``recent_album_count`` setting.
        expected: The album's length.
    """
    _images(library_db, 60)
    kodi.settings["recent_album_count"] = setting

    found = albums.resolve_album(library_db, ROOTS, "system.recently-added")

    assert len(found) == expected
    assert _names(library_db, found[:2]) == ["59.jpg", "58.jpg"]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (
            "recent_album_count",
            {"system.all-pictures": 60, "system.recently-added": 50, "system.random": 60},
        ),
        (
            "random_album_count",
            {"system.all-pictures": 60, "system.recently-added": 60, "system.random": 50},
        ),
    ],
)
def test_each_count_setting_caps_only_its_own_album(
    library_db: sqlite3.Connection, kodi: fakekodi.State, key: str, expected: dict[str, int]
) -> None:
    """With 60 images, setting one count to 50 shortens only its album; the other stays at 100.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        key: The count setting changed from its default of 100.
        expected: The length of each album.
    """
    _images(library_db, 60)
    kodi.settings[key] = 50

    found = {
        public_id: len(albums.resolve_album(library_db, ROOTS, public_id)) for public_id in expected
    }

    assert found == expected


def test_random_album_uses_the_given_random_source(library_db: sqlite3.Connection) -> None:
    """Seed 7 orders the image IDs 1-4 as 4, 2, 1, 3.

    Args:
        library_db: A library connection.
    """
    add(library_db, *(record(f"/m/P/{name}.jpg") for name in ("a", "b", "c", "d")))

    found = albums.resolve_album(library_db, ROOTS, "system.random", random.Random(7))

    assert _names(library_db, found) == ["d.jpg", "b.jpg", "a.jpg", "c.jpg"]


def test_random_album_without_a_source_holds_every_image(library_db: sqlite3.Connection) -> None:
    """Without an injected source the album still draws each image once.

    Args:
        library_db: A library connection.
    """
    add(library_db, *(record(f"/m/P/{name}.jpg") for name in ("a", "b", "c", "d")))

    found = albums.resolve_album(library_db, ROOTS, "system.random")

    assert sorted(_names(library_db, found)) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]


@pytest.mark.parametrize("public_id", ["system.favourites", "4f1c2b8e-0000-4000-8000-000000000000"])
def test_unknown_public_id_is_an_empty_list_with_a_warning(
    library_db: sqlite3.Connection, kodi: fakekodi.State, public_id: str
) -> None:
    """External-lookup §3: an unknown public ID is a successful empty list, logged as a warning.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        public_id: The unknown ID.
    """
    add(library_db, record("/m/P/a.jpg"))

    assert albums.resolve_album(library_db, ROOTS, public_id) == []
    assert [line for line in _warnings(kodi) if public_id in line] != []


def test_known_album_logs_no_warning(library_db: sqlite3.Connection, kodi: fakekodi.State) -> None:
    """Resolving an existing album writes no warning.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    albums.resolve_album(library_db, ROOTS, "system.all-media")

    assert _warnings(kodi) == []


@pytest.mark.usefixtures("registries")
def test_registered_resolver_resolves_its_album_type(library_db: sqlite3.Connection) -> None:
    """A resolver registered for ``standard`` gets the album row and the random source.

    Args:
        library_db: A library connection.
    """
    public_id = user_album(library_db, "Trip")
    source = random.Random(1)
    calls: list[tuple[str, str, Collection[str], random.Random]] = []

    def standard(
        conn: db.Connection, roots: Collection[str], album: AlbumRow, rng: random.Random
    ) -> list[int]:
        """Resolve every standard album to pictures 3 and 1, noting the call.

        Args:
            conn: The connection.
            roots: The current Source roots.
            album: The album.
            rng: The random source.

        Returns:
            ``[3, 1]``.
        """
        calls.append((album.public_id, album.type, roots, rng))
        return [3, 1]

    albums.register_resolver("standard", standard)

    assert albums.resolve_album(library_db, ROOTS, public_id, source) == [3, 1]
    assert calls == [(public_id, "standard", ROOTS, source)]


@pytest.mark.usefixtures("registries")
def test_album_type_without_a_resolver_is_refused(library_db: sqlite3.Connection) -> None:
    """With no resolver registered for ``smart``, resolving a smart album raises a clear error.

    Args:
        library_db: A library connection.
    """
    del albums._RESOLVERS["smart"]  # the fixture's copy
    public_id = user_album(library_db, "Smart", "smart")

    with pytest.raises(UnknownAlbumTypeError, match="smart"):
        albums.resolve_album(library_db, ROOTS, public_id)


# --- album_list and display names ------------------------------------------------------------


@pytest.mark.usefixtures("registries")
def test_album_list_puts_system_albums_first_then_user_albums_by_name(
    library_db: sqlite3.Connection,
) -> None:
    """System albums in PRD §7.6 order; then ``alpha``, ``Beta``, ``앨범 9``, ``앨범 10``.

    Args:
        library_db: A library connection.
    """
    readmodels.register_result_count("standard", lambda conn, roots, album, system_count: 0)
    ten = user_album(library_db, "앨범 10")
    beta = user_album(library_db, "Beta")
    nine = user_album(library_db, "앨범 9")
    alpha = user_album(library_db, "alpha")

    listed = albums.album_list(library_db, ROOTS)

    assert [view.public_id for view in listed] == SYSTEM_IDS + [alpha, beta, nine, ten]


@pytest.mark.parametrize(
    ("recent", "random_count", "expected"),
    [(50, 50, [60, 0, 60, 50, 50]), (50, 100, [60, 0, 60, 50, 60]), (100, 50, [60, 0, 60, 60, 50])],
    ids=["both-50", "recent-50", "random-50"],
)
def test_album_list_counts_each_capped_album_with_its_own_setting(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    recent: int,
    random_count: int,
    expected: list[int],
) -> None:
    """60 images: pictures, videos and media are never capped; recent and random each by theirs.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        recent: The ``recent_album_count`` setting.
        random_count: The ``random_album_count`` setting.
        expected: The listed counts in PRD §7.6 order.
    """
    _images(library_db, 60)
    kodi.settings["recent_album_count"] = recent
    kodi.settings["random_album_count"] = random_count

    listed = albums.album_list(library_db, ROOTS)

    assert [view.picture_count for view in listed] == expected


# --- album_entries (T203) --------------------------------------------------------------------


def _entries(conn: sqlite3.Connection) -> list[tuple[str, int, list[int] | None]]:
    """Read :func:`albums.album_entries` as public IDs, counts and lists.

    Args:
        conn: A library connection.

    Returns:
        ``(public_id, picture_count, ids)`` of every album, in list order.
    """
    return [
        (view.public_id, view.picture_count, ids) for view, ids in albums.album_entries(conn, ROOTS)
    ]


def test_album_entries_give_each_standard_albums_expansion_with_its_count(
    library_db: sqlite3.Connection,
) -> None:
    """Folder ``f`` naturally (``f/2`` before ``f/10``); Top holds One and ``a`` once more.

    System albums come with ``None``: their list is resolved when needed.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, *(record(f"/m/P/{rel}") for rel in ("a.jpg", "f/10.jpg", "f/2.jpg")))
    a, f10, f2 = ids["/m/P/a.jpg"], ids["/m/P/f/10.jpg"], ids["/m/P/f/2.jpg"]
    one = albums.save_standard(library_db, None, "One", None, [Picture(a, "/m/P/a.jpg")])
    one_row = readmodels.album_row(library_db, one.public_id)
    assert one_row is not None
    top_members: list[Member] = [
        Folder("/m/P/f"),
        MemberAlbum(one_row.id),
        Picture(a, "/m/P/a.jpg"),
    ]
    top = albums.save_standard(library_db, None, "Top", None, top_members)

    found = _entries(library_db)

    assert [(public_id, ids) for public_id, _, ids in found[:5]] == [
        (public_id, None) for public_id in SYSTEM_IDS
    ]
    assert found[5:] == [(one.public_id, 1, [a]), (top.public_id, 3, [f2, f10, a])]


@pytest.mark.usefixtures("registries")
def test_album_entries_call_a_standard_count_registered_in_place_of_the_expansion(
    library_db: sqlite3.Connection,
) -> None:
    """A replaced count is shown as registered; the list is left to the resolver.

    Args:
        library_db: A library connection.
    """
    readmodels.register_result_count("standard", lambda conn, roots, album, system_count: 7)
    trip = user_album(library_db, "Trip")

    assert _entries(library_db)[5:] == [(trip, 7, None)]


@pytest.mark.usefixtures("registries")
def test_album_entries_leave_a_standard_resolver_registered_in_place_to_resolve(
    library_db: sqlite3.Connection,
) -> None:
    """A replaced resolver gives the list later: the count is the registered one, 0 here.

    Args:
        library_db: A library connection.
    """
    albums.register_resolver("standard", lambda conn, roots, album, rng: [3, 1])
    trip = user_album(library_db, "Trip")

    assert _entries(library_db)[5:] == [(trip, 0, None)]


def _shared_folders(conn: sqlite3.Connection) -> list[int]:
    """Save four albums that reach folders ``f``, ``f/sub`` and ``g`` many times over.

    - A: folder ``f``, picture ``top``.
    - B: folder ``f/sub`` (inside ``f``), album A, folder ``g``.
    - C: album A, album B (a diamond: B holds A too), picture ``f/2`` (also in ``f``).
    - D: picture ``f/sub/s1``, then folder ``f/sub`` holding it.

    Args:
        conn: A library connection.

    Returns:
        The internal IDs of A, B, C and D.
    """
    files = ("top.jpg", "f/2.jpg", "f/10.jpg", "f/sub/s1.jpg", "f/sub/s2.jpg", "g/x.jpg")
    ids = add(conn, *(record(f"/m/P/{rel}") for rel in files))

    def save(name: str, members: list[Member]) -> int:
        """Save a standard album.

        Args:
            name: Its name.
            members: Its members.

        Returns:
            Its internal ID.
        """
        row = readmodels.album_row(
            conn, albums.save_standard(conn, None, name, None, members).public_id
        )
        assert row is not None
        return row.id

    a = save("A", [Folder("/m/P/f"), Picture(ids["/m/P/top.jpg"], "/m/P/top.jpg")])
    b = save("B", [Folder("/m/P/f/sub"), MemberAlbum(a), Folder("/m/P/g")])
    c = save("C", [MemberAlbum(a), MemberAlbum(b), Picture(ids["/m/P/f/2.jpg"], "/m/P/f/2.jpg")])
    d = save("D", [Picture(ids["/m/P/f/sub/s1.jpg"], "/m/P/f/sub/s1.jpg"), Folder("/m/P/f/sub")])
    return [a, b, c, d]


def _user_entries(conn: sqlite3.Connection) -> list[tuple[int, list[str]]]:
    """Read the user albums of one :func:`albums.album_entries` call as counts and file names.

    Args:
        conn: A library connection.

    Returns:
        ``(picture_count, file names in album order)`` of each user album, in list order.
    """
    return [(count, _names(conn, ids or [])) for _, count, ids in _entries(conn)[5:]]


SHARED_ENTRIES = [
    (5, ["2.jpg", "10.jpg", "s1.jpg", "s2.jpg", "top.jpg"]),
    (6, ["s1.jpg", "s2.jpg", "2.jpg", "10.jpg", "top.jpg", "x.jpg"]),
    (6, ["2.jpg", "10.jpg", "s1.jpg", "s2.jpg", "top.jpg", "x.jpg"]),
    (2, ["s1.jpg", "s2.jpg"]),
]  # A, B, C, D of _shared_folders, worked out by hand


def test_album_entries_read_each_distinct_folder_once_per_call(
    library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three distinct folders are read once each, not once per album that reaches them (T205).

    Without the cache A, B, C and D read ``f`` 3 times, ``f/sub`` 3 times and ``g`` twice.

    Args:
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _shared_folders(library_db)
    reads: list[str] = []
    real = album_repo._folder_pictures

    def counting(conn: sqlite3.Connection, folder: str) -> list[Picture]:
        """Record the folder, then read it from the database.

        Args:
            conn: A library connection.
            folder: The folder's identity key.

        Returns:
            The real read.
        """
        reads.append(folder)
        return real(conn, folder)

    monkeypatch.setattr(album_repo, "_folder_pictures", counting)

    found = _user_entries(library_db)

    assert found == SHARED_ENTRIES
    assert sorted(reads) == ["/m/P/f", "/m/P/f/sub", "/m/P/g"]


def test_album_entries_show_folder_changes_made_after_an_earlier_call(
    library_db: sqlite3.Connection,
) -> None:
    """A later call reads the folders again: an added and a removed file show in every album.

    Args:
        library_db: A library connection.
    """
    _shared_folders(library_db)
    assert _user_entries(library_db) == SHARED_ENTRIES

    add(library_db, record("/m/P/f/3.jpg"))
    added = _user_entries(library_db)
    s2 = library_db.execute("SELECT id FROM picture WHERE file_name = 's2.jpg'").fetchone()[0]
    with db.transaction(library_db):
        pictures.delete_pictures(library_db, [s2])
    removed = _user_entries(library_db)

    assert added == [
        (6, ["2.jpg", "3.jpg", "10.jpg", "s1.jpg", "s2.jpg", "top.jpg"]),
        (7, ["s1.jpg", "s2.jpg", "2.jpg", "3.jpg", "10.jpg", "top.jpg", "x.jpg"]),
        (7, ["2.jpg", "3.jpg", "10.jpg", "s1.jpg", "s2.jpg", "top.jpg", "x.jpg"]),
        (2, ["s1.jpg", "s2.jpg"]),
    ]
    assert removed == [
        (5, ["2.jpg", "3.jpg", "10.jpg", "s1.jpg", "top.jpg"]),
        (6, ["s1.jpg", "2.jpg", "3.jpg", "10.jpg", "top.jpg", "x.jpg"]),
        (6, ["2.jpg", "3.jpg", "10.jpg", "s1.jpg", "top.jpg", "x.jpg"]),
        (1, ["s1.jpg"]),
    ]


def test_album_entries_equal_each_albums_own_expansion(library_db: sqlite3.Connection) -> None:
    """The shared cache changes no count or list: each equals the album expanded on its own.

    Args:
        library_db: A library connection.
    """
    user_ids = _shared_folders(library_db)

    found = _user_entries(library_db)
    alone = [
        _names(library_db, album_repo.expand_standard(library_db, ROOTS, album_id))
        for album_id in user_ids
    ]

    assert found == SHARED_ENTRIES
    assert alone == [names for _, names in SHARED_ENTRIES]


def _nested(conn: sqlite3.Connection) -> list[int]:
    """Add ``Trip/a.jpg`` and ``Trip/b.mp4`` with a record of each of the nested Sources.

    Args:
        conn: A library connection.

    Returns:
        The record IDs: ``a`` outer, ``a`` inner, ``b`` outer, ``b`` inner.
    """
    return add_records(
        conn,
        record(f"{INNER}/a.jpg", OUTER),
        record(f"{INNER}/a.jpg", INNER),
        record(f"{INNER}/b.mp4", OUTER),
        record(f"{INNER}/b.mp4", INNER),
    )


@pytest.mark.parametrize(
    ("roots", "expected"),
    [((OUTER, INNER), [0, 2]), ((INNER,), [1, 3]), ((), [])],
    ids=["both-current", "outer-removed", "none-current"],
)
def test_album_resolves_to_one_record_per_file_of_the_current_sources(
    library_db: sqlite3.Connection, roots: tuple[str, ...], expected: list[int]
) -> None:
    """``system.all-media`` lists each file once, by a record of a current Source.

    Args:
        library_db: A library connection.
        roots: The current Source roots.
        expected: Positions in the :func:`_nested` IDs of the records listed, in path order.
    """
    ids = _nested(library_db)

    found = albums.resolve_album(library_db, roots, "system.all-media")

    assert found == [ids[position] for position in expected]


def test_album_list_counts_files_of_the_current_sources(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Four records of an image and a video: 1 picture, 1 video, 2 media, 1 recent, 1 random.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _nested(library_db)
    kodi.settings["recent_album_count"] = 50
    kodi.settings["random_album_count"] = 50

    listed = albums.album_list(library_db, (OUTER, INNER))

    assert [view.picture_count for view in listed] == [1, 1, 2, 1, 1]


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        ("system.all-pictures", "All pictures"),
        ("system.all-videos", "All video clips"),
        ("system.all-media", "All pictures and video clips"),
        ("system.recently-added", "Recently added pictures"),
        ("system.random", "Random pictures"),
    ],
)
def test_system_album_is_named_from_the_strings(
    library_db: sqlite3.Connection, public_id: str, expected: str
) -> None:
    """Each system album shows its own ``strings.po`` name (the fake reads ``en_gb``).

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: Its English name.
    """
    album = readmodels.album_row(library_db, public_id)
    assert album is not None

    assert albums.display_name(album) == expected


def test_user_album_is_named_by_its_name(library_db: sqlite3.Connection) -> None:
    """A user album shows its stored name.

    Args:
        library_db: A library connection.
    """
    album = readmodels.album_row(library_db, user_album(library_db, "가족 여행"))
    assert album is not None

    assert albums.display_name(album) == "가족 여행"
