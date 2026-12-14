"""Tests for the system albums of ``storage/system_albums.py`` (tasks T068, AC 13, PRD §7.6).

| Public ID | Media | Order |
|---|---|---|
| ``system.all-pictures`` | images | representative date (``taken_at`` or ``added_at``) desc. |
| ``system.all-videos`` | videos | ``added_at`` descending |
| ``system.all-media`` | both | representative date descending |
| ``system.recently-added`` | images | ``added_at`` descending, the configured count |
| ``system.random`` | images | shuffled on every call, the configured count |

Equal sort values are ordered by natural path order (spec FR-053). Neither sort value can be
missing: ``added_at`` is ``NOT NULL`` and the representative date falls back to it, so "missing
values last" shows as a picture without ``taken_at`` sorting by its ``added_at``.

Only records of the current Sources count, one per file (PRD §7.2 representative record): a file
below nested Sources has a record per owning Source, and the albums list and count it once, by the
record with the smallest ID among those of current Sources. Its values decide the order.

Every expected order is a hand-written literal. The seeded random orders were read once from
``random.Random(7).shuffle`` over the image IDs in ID order; they are literals here, not computed.
"""

from __future__ import annotations

import datetime
import inspect
import random
import sqlite3
import sys
import time

import pytest
from picturelib.storage import db, system_albums

from integration.library_builder import add, add_records, record

COUNTS = (50, 100, 200, 500)
ROOTS = ("/m/P",)  # the current Source roots of most tests
OUTER, INNER = "/m/N", "/m/N/Trip"  # nested Sources
SYSTEM_IDS = (
    "system.all-pictures",
    "system.all-videos",
    "system.all-media",
    "system.recently-added",
    "system.random",
)

# Inserted in this order, so the IDs of a fresh library are 1-7 (images 1-4, videos 5-7). A
# capture time counts only before added_at + 1 day (PRD §7.2, T269), so img9 and v10 were taken
# within a day of being added.
MIXED = (
    record("/m/P/img10.jpg", added_at="2024-03-01 00:00:00"),
    record("/m/P/img9.jpg", added_at="2024-02-29 12:00:00", taken_at="2024-03-01 00:00:00"),
    record("/m/P/B.jpg", added_at="2024-01-01 00:00:00", taken_at="2021-01-01 00:00:00"),
    record("/m/P/a.jpg", added_at="2024-05-01 00:00:00", taken_at="2019-06-01 12:00:00"),
    record("/m/P/v2.mov", added_at="2024-04-01 00:00:00"),
    record("/m/P/v10.mkv", added_at="2024-04-01 00:00:00", taken_at="2024-04-01 12:00:00"),
    record("/m/P/v1.mp4", added_at="2023-01-01 00:00:00", taken_at="2018-01-01 00:00:00"),
)


def _names(conn: sqlite3.Connection, ids: list[int]) -> list[str]:
    """Turn picture IDs into their file names, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The file names.
    """
    by_id = dict(conn.execute("SELECT id, file_name FROM picture").fetchall())
    return [by_id[picture_id] for picture_id in ids]


def _ids(conn: sqlite3.Connection, public_id: str, count: int = 50, seed: int = 7) -> list[str]:
    """Resolve a system album and name its pictures.

    Args:
        conn: A library connection.
        public_id: The system album's public ID.
        count: The configured count.
        seed: The seed of the random source.

    Returns:
        The file names in album order.
    """
    found = system_albums.system_album_ids(conn, ROOTS, public_id, count, random.Random(seed))
    return _names(conn, found)


def _stamp(hours: int) -> str:
    """Give the local time some hours after 2000-01-01 00:00:00.

    Args:
        hours: Hours after the start.

    Returns:
        The time as ``YYYY-MM-DD HH:MM:SS``.
    """
    moment = datetime.datetime(2000, 1, 1) + datetime.timedelta(hours=hours)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _numbered_images(conn: sqlite3.Connection, total: int) -> None:
    """Add images ``p1.jpg`` … ``p<total>.jpg``, ``p<n>`` added ``n`` hours in (higher is newer).

    Args:
        conn: A library connection.
        total: How many images.
    """
    add(conn, *(record(f"/m/P/p{n}.jpg", added_at=_stamp(n)) for n in range(1, total + 1)))


# --- media filter and order per album --------------------------------------------------------


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        # img9 and img10 share 2024-03-01: natural path order puts img9 first.
        ("system.all-pictures", ["img9.jpg", "img10.jpg", "B.jpg", "a.jpg"]),
        # v2 and v10 share 2024-04-01: natural path order puts v2 first.
        ("system.all-videos", ["v2.mov", "v10.mkv", "v1.mp4"]),
        (
            "system.all-media",
            ["v10.mkv", "v2.mov", "img9.jpg", "img10.jpg", "B.jpg", "a.jpg", "v1.mp4"],
        ),
        ("system.recently-added", ["a.jpg", "img10.jpg", "img9.jpg", "B.jpg"]),
    ],
)
def test_album_lists_its_media_in_its_order(
    library_db: sqlite3.Connection, public_id: str, expected: list[str]
) -> None:
    """Each sorted system album keeps only its media type and orders it as PRD §7.6 says.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: The file names in album order.
    """
    add(library_db, *MIXED)

    assert _ids(library_db, public_id) == expected


def test_picture_without_capture_time_sorts_by_its_added_time(
    library_db: sqlite3.Connection,
) -> None:
    """The representative date of a picture without ``taken_at`` is its ``added_at``.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/old.jpg", added_at="2020-01-01 00:00:00"),
        record("/m/P/taken.jpg", added_at="2024-01-01 00:00:00", taken_at="2022-01-01 00:00:00"),
        record("/m/P/new.jpg", added_at="2023-01-01 00:00:00"),
    )

    assert _ids(library_db, "system.all-pictures") == ["new.jpg", "taken.jpg", "old.jpg"]


def test_equal_dates_follow_natural_path_order_across_folders(
    library_db: sqlite3.Connection,
) -> None:
    """Ties compare whole paths naturally: folder ``2`` before ``10``, ``a.jpg`` before ``B.jpg``.

    Code point order would give ``10/x.jpg``, ``2/B.jpg``, ``2/a.jpg``.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/10/x.jpg"),
        record("/m/P/2/B.jpg"),
        record("/m/P/2/a.jpg"),
    )

    assert _ids(library_db, "system.all-pictures") == ["a.jpg", "B.jpg", "x.jpg"]


def test_dates_compare_to_the_second(library_db: sqlite3.Connection) -> None:
    """Pictures of the same day are ordered by their time, not only by the day.

    Both were added after they were taken, so their capture times are valid (PRD §7.2, T269).

    Args:
        library_db: A library connection.
    """
    added = "2024-05-03 09:00:00"
    add(
        library_db,
        record("/m/P/a.jpg", taken_at="2024-05-03 08:00:00", added_at=added),
        record("/m/P/b.jpg", taken_at="2024-05-03 08:00:01", added_at=added),
    )

    assert _ids(library_db, "system.all-pictures") == ["b.jpg", "a.jpg"]


@pytest.mark.parametrize(
    "public_id",
    [
        "system.all-pictures",
        "system.all-videos",
        "system.all-media",
        "system.recently-added",
        "system.random",
    ],
)
def test_empty_library_gives_empty_album(library_db: sqlite3.Connection, public_id: str) -> None:
    """Every system album of an empty library is empty, without an error.

    Args:
        library_db: A library connection.
        public_id: The system album.
    """
    assert system_albums.system_album_ids(library_db, ROOTS, public_id, 50, random.Random(7)) == []


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        ("system.all-pictures", []),
        ("system.all-videos", ["only.mp4"]),
        ("system.all-media", ["only.mp4"]),
        ("system.recently-added", []),
        ("system.random", []),
    ],
)
def test_library_of_one_video(
    library_db: sqlite3.Connection, public_id: str, expected: list[str]
) -> None:
    """A single video shows only in the albums that take videos.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: The file names.
    """
    add(library_db, record("/m/P/only.mp4"))

    assert _ids(library_db, public_id) == expected


def test_unknown_system_album_is_refused(library_db: sqlite3.Connection) -> None:
    """A public ID with no definition raises instead of returning some other album.

    Args:
        library_db: A library connection.
    """
    with pytest.raises(ValueError, match="system.favourites"):
        system_albums.system_album_ids(library_db, ROOTS, "system.favourites", 50, random.Random(7))


# --- current Sources -------------------------------------------------------------------------


def _with_gone_source(conn: sqlite3.Connection) -> None:
    """Add an image and a video of ``/m/P`` and of ``/m/Gone``, a root not in ``ROOTS``.

    Args:
        conn: A library connection.
    """
    add(
        conn,
        record("/m/Gone/c.jpg", "/m/Gone"),
        record("/m/P/a.jpg"),
        record("/m/Gone/d.mp4", "/m/Gone"),
        record("/m/P/b.mp4"),
    )


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        ("system.all-pictures", ["a.jpg"]),
        ("system.all-videos", ["b.mp4"]),
        ("system.all-media", ["a.jpg", "b.mp4"]),
        ("system.recently-added", ["a.jpg"]),
        ("system.random", ["a.jpg"]),
    ],
)
def test_records_of_a_source_that_is_not_current_are_in_no_album(
    library_db: sqlite3.Connection, public_id: str, expected: list[str]
) -> None:
    """Records owned by ``/m/Gone``, no longer a Source, wait for Clean but are never listed.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: The file names in album order.
    """
    _with_gone_source(library_db)

    assert _ids(library_db, public_id) == expected


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        ("system.all-pictures", 1),
        ("system.all-videos", 1),
        ("system.all-media", 2),
        ("system.recently-added", 1),
        ("system.random", 1),
    ],
)
def test_records_of_a_source_that_is_not_current_are_not_counted(
    library_db: sqlite3.Connection, public_id: str, expected: int
) -> None:
    """The result count leaves out the records owned by ``/m/Gone`` too.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: Its count.
    """
    _with_gone_source(library_db)

    assert system_albums.result_count(library_db, ROOTS, public_id, 50) == expected


@pytest.mark.parametrize("public_id", SYSTEM_IDS)
def test_no_current_source_gives_empty_albums(
    library_db: sqlite3.Connection, public_id: str
) -> None:
    """With no Source defined, every album is empty and counts 0 though records remain.

    Args:
        library_db: A library connection.
        public_id: The system album.
    """
    _with_gone_source(library_db)

    found = system_albums.system_album_ids(library_db, (), public_id, 50, random.Random(7))

    assert (found, system_albums.result_count(library_db, (), public_id, 50)) == ([], 0)


def test_more_current_roots_than_sqlite_binds_at_once(library_db: sqlite3.Connection) -> None:
    """1,201 current roots on a connection limited to 999 bound values (SQLite 3.31) still work.

    Args:
        library_db: A library connection.
    """
    if sys.version_info >= (3, 11):
        library_db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
    else:  # pragma: no cover - the development tools run on 3.11 or later
        pytest.skip("Connection.setlimit needs Python 3.11")
    _with_gone_source(library_db)
    roots = ("/m/P", *(f"/m/other{n}" for n in range(1200)))

    found = system_albums.system_album_ids(
        library_db, roots, "system.all-media", 50, random.Random()
    )

    assert _names(library_db, found) == ["a.jpg", "b.mp4"]
    assert system_albums.result_count(library_db, roots, "system.all-media", 50) == 2


# --- nested Sources: one file, a record per owning Source ------------------------------------

NESTED = ("x@outer", "x@inner", "v@outer", "v@inner", "y")


def _nested(conn: sqlite3.Connection) -> dict[str, int]:
    """Add ``Trip/x.jpg`` and ``Trip/v.mp4`` under both nested Sources, ``y.jpg`` under the outer.

    The inner Source was added later: its records have larger IDs and a later ``added_at``.

    Args:
        conn: A library connection.

    Returns:
        The record IDs by the names of :data:`NESTED`.
    """
    ids = add_records(
        conn,
        record(f"{INNER}/x.jpg", OUTER, added_at="2024-01-01 00:00:00"),
        record(f"{INNER}/x.jpg", INNER, added_at="2024-06-01 00:00:00"),
        record(f"{INNER}/v.mp4", OUTER, added_at="2024-01-01 00:00:00"),
        record(f"{INNER}/v.mp4", INNER, added_at="2024-06-01 00:00:00"),
        record(f"{OUTER}/y.jpg", OUTER, added_at="2024-03-01 00:00:00"),
    )
    return dict(zip(NESTED, ids))


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        # By the outer records' dates: y (03-01), then x (01-01); the inner x (06-01) is not used.
        ("system.all-pictures", ["y", "x@outer"]),
        ("system.all-videos", ["v@outer"]),
        # v and x share 01-01: natural path order puts Trip/v.mp4 first.
        ("system.all-media", ["y", "v@outer", "x@outer"]),
        ("system.recently-added", ["y", "x@outer"]),
    ],
)
def test_file_with_two_records_is_listed_once_by_its_representative(
    library_db: sqlite3.Connection, public_id: str, expected: list[str]
) -> None:
    """Each sorted album lists a file of both Sources once, ordered by its smaller-ID record.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: The records in album order, by name.
    """
    ids = _nested(library_db)

    found = system_albums.system_album_ids(
        library_db, (OUTER, INNER), public_id, 50, random.Random(7)
    )

    assert found == [ids[name] for name in expected]


def test_random_album_draws_a_file_with_two_records_once(library_db: sqlite3.Connection) -> None:
    """The random album shuffles the representative records only: x and y, once each.

    Args:
        library_db: A library connection.
    """
    ids = _nested(library_db)

    found = system_albums.system_album_ids(
        library_db, (OUTER, INNER), "system.random", 50, random.Random(7)
    )

    assert sorted(found) == sorted([ids["x@outer"], ids["y"]])


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        ("system.all-pictures", 2),
        ("system.all-videos", 1),
        ("system.all-media", 3),
        ("system.recently-added", 2),
        ("system.random", 2),
    ],
)
def test_result_count_counts_files_not_records(
    library_db: sqlite3.Connection, public_id: str, expected: int
) -> None:
    """Five records of three files: each album counts its files.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: Its count.
    """
    _nested(library_db)

    assert system_albums.result_count(library_db, (OUTER, INNER), public_id, 50) == expected


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [("system.recently-added", ["c@outer", "b@outer"]), ("system.random", None)],
)
def test_configured_count_counts_files_not_records(
    library_db: sqlite3.Connection, public_id: str, expected: list[str] | None
) -> None:
    """Three files with two records each and a count of 2: two different files, by outer record.

    Cutting before one record per file is chosen would keep a file twice or drop one.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: The records in album order, by name; ``None`` for any two of the outer ones.
    """
    names = ["a@outer", "a@inner", "b@outer", "b@inner", "c@outer", "c@inner"]
    records = [
        record(f"{INNER}/{name[0]}.jpg", root, added_at=added)
        for name, root, added in zip(
            names,
            [OUTER, INNER] * 3,
            ["2024-01-01 00:00:00", "2024-06-01 00:00:00", "2024-01-02 00:00:00"]
            + ["2024-06-01 00:00:00", "2024-01-03 00:00:00", "2024-06-01 00:00:00"],
        )
    ]
    ids = dict(zip(names, add_records(library_db, *records)))

    # Twenty draws, so a shuffle of all six records cannot pass by luck.
    draws = [
        system_albums.system_album_ids(library_db, (OUTER, INNER), public_id, 2, random.Random(n))
        for n in range(20)
    ]

    if expected is None:
        outer = {ids["a@outer"], ids["b@outer"], ids["c@outer"]}
        assert [(len(set(found)), set(found) <= outer) for found in draws] == [(2, True)] * 20
    else:
        assert draws[0] == [ids[name] for name in expected]


@pytest.mark.parametrize(
    ("roots", "expected"),
    [((OUTER, INNER), "x@inner"), ((OUTER,), "x@outer"), ((INNER,), "x@inner")],
    ids=["both-current", "inner-removed", "outer-removed"],
)
def test_representative_is_the_smallest_id_among_current_sources(
    library_db: sqlite3.Connection, roots: tuple[str, ...], expected: str
) -> None:
    """The inner record is older here; once its Source is removed the outer record shows the file.

    Args:
        library_db: A library connection.
        roots: The current Source roots.
        expected: The record listed, by name.
    """
    inner, outer = add_records(
        library_db, record(f"{INNER}/x.jpg", INNER), record(f"{INNER}/x.jpg", OUTER)
    )
    ids = {"x@inner": inner, "x@outer": outer}

    found = system_albums.system_album_ids(
        library_db, roots, "system.all-pictures", 50, random.Random(7)
    )

    assert found == [ids[expected]]


# --- configured count ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "oldest_kept"),
    [(50, "p452.jpg"), (100, "p402.jpg"), (200, "p302.jpg"), (500, "p2.jpg")],
)
def test_recently_added_holds_the_newest_configured_count(
    library_db: sqlite3.Connection, count: int, oldest_kept: str
) -> None:
    """Of 501 images, the album holds exactly the ``count`` newest, newest first.

    Args:
        library_db: A library connection.
        count: The configured count.
        oldest_kept: The last image of the album.
    """
    _numbered_images(library_db, 501)

    found = _ids(library_db, "system.recently-added", count)

    assert len(found) == count
    assert (found[0], found[-1]) == ("p501.jpg", oldest_kept)


@pytest.mark.parametrize("count", COUNTS)
def test_random_holds_the_configured_count_of_distinct_images(
    library_db: sqlite3.Connection, count: int
) -> None:
    """Of 501 images and a video, the album holds ``count`` different images.

    Args:
        library_db: A library connection.
        count: The configured count.
    """
    _numbered_images(library_db, 501)
    add(library_db, record("/m/P/clip.mp4"))

    found = _ids(library_db, "system.random", count)

    assert len(set(found)) == count
    assert "clip.mp4" not in found


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [("system.all-pictures", 60), ("system.all-videos", 60), ("system.all-media", 120)],
)
def test_full_albums_ignore_the_count(
    library_db: sqlite3.Connection, public_id: str, expected: int
) -> None:
    """The albums without a count setting are not cut to it: 60 images and 60 videos, count 50.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: The album's length.
    """
    add(
        library_db,
        *(record(f"/m/P/{n}.{'jpg' if n % 2 else 'mp4'}") for n in range(120)),
    )

    assert len(_ids(library_db, public_id, 50)) == expected


# --- random ----------------------------------------------------------------------------------


def test_random_shuffles_images_with_the_given_source(library_db: sqlite3.Connection) -> None:
    """Seed 7 orders the image IDs 1-4 as 4, 2, 1, 3; the videos 5-7 are not drawn.

    Args:
        library_db: A library connection.
    """
    add(library_db, *MIXED)

    assert _ids(library_db, "system.random", seed=7) == ["a.jpg", "img9.jpg", "img10.jpg", "B.jpg"]


def test_random_is_shuffled_again_on_every_call(library_db: sqlite3.Connection) -> None:
    """Two calls with one source give two orders: seed 7 gives 4, 2, 1, 3 and then 2, 3, 4, 1.

    Args:
        library_db: A library connection.
    """
    add(library_db, *MIXED)
    source = random.Random(7)

    first = system_albums.system_album_ids(library_db, ROOTS, "system.random", 50, source)
    second = system_albums.system_album_ids(library_db, ROOTS, "system.random", 50, source)

    assert _names(library_db, first) == ["a.jpg", "img9.jpg", "img10.jpg", "B.jpg"]
    assert _names(library_db, second) == ["img9.jpg", "B.jpg", "a.jpg", "img10.jpg"]


def test_random_cuts_after_shuffling(library_db: sqlite3.Connection) -> None:
    """With a count of 2 the album keeps the first two shuffled images, not the first two IDs.

    Args:
        library_db: A library connection.
    """
    add(library_db, *MIXED)

    assert _ids(library_db, "system.random", count=2, seed=7) == ["a.jpg", "img9.jpg"]


# --- current library state -------------------------------------------------------------------


def test_album_reflects_records_added_and_deleted_since_the_last_call(
    library_db: sqlite3.Connection,
) -> None:
    """Each call reads the library as it is now.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg", added_at="2024-01-01 00:00:00"))
    assert _ids(library_db, "system.recently-added") == ["a.jpg"]

    add(library_db, record("/m/P/b.jpg", added_at="2024-02-01 00:00:00"))
    with db.transaction(library_db):
        library_db.execute("DELETE FROM picture WHERE id = ?", (ids["/m/P/a.jpg"],))

    assert _ids(library_db, "system.recently-added") == ["b.jpg"]


# --- result count ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [
        ("system.all-pictures", 4),
        ("system.all-videos", 3),
        ("system.all-media", 7),
        ("system.recently-added", 4),
        ("system.random", 4),
    ],
)
def test_result_count_is_the_number_of_pictures_in_the_album(
    library_db: sqlite3.Connection, public_id: str, expected: int
) -> None:
    """The result count of each system album counts its media type in the database.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: Its count.
    """
    add(library_db, *MIXED)

    assert system_albums.result_count(library_db, ROOTS, public_id, 50) == expected


@pytest.mark.parametrize("public_id", ["system.recently-added", "system.random"])
def test_result_count_is_capped_by_the_configured_count(
    library_db: sqlite3.Connection, public_id: str
) -> None:
    """With 120 images and a count of 100 the counted albums hold 100.

    Args:
        library_db: A library connection.
        public_id: The system album.
    """
    _numbered_images(library_db, 120)

    assert system_albums.result_count(library_db, ROOTS, public_id, 100) == 100


@pytest.mark.parametrize(
    ("public_id", "expected"),
    [("system.all-pictures", 60), ("system.all-videos", 60), ("system.all-media", 120)],
)
def test_result_count_of_full_albums_ignores_the_count(
    library_db: sqlite3.Connection, public_id: str, expected: int
) -> None:
    """60 images and 60 videos with a count of 50: the uncounted albums are not capped.

    Args:
        library_db: A library connection.
        public_id: The system album.
        expected: Its count.
    """
    add(
        library_db,
        *(record(f"/m/P/{n}.{'jpg' if n % 2 else 'mp4'}") for n in range(120)),
    )

    assert system_albums.result_count(library_db, ROOTS, public_id, 50) == expected


def test_result_count_of_unknown_album_is_refused(library_db: sqlite3.Connection) -> None:
    """A public ID with no definition raises.

    Args:
        library_db: A library connection.
    """
    with pytest.raises(ValueError, match="system.favourites"):
        system_albums.result_count(library_db, ROOTS, "system.favourites", 50)


# --- definitions -----------------------------------------------------------------------------


def test_every_installed_system_album_has_a_definition_of_its_version(
    library_db: sqlite3.Connection,
) -> None:
    """Each system album row of a new library resolves, at the definition version it records.

    Args:
        library_db: A library connection.
    """
    rows = library_db.execute(
        "SELECT public_id, system_def_version FROM album WHERE type = 'system'"
    ).fetchall()

    assert len(rows) == 5
    for public_id, version in rows:
        assert version == system_albums.VERSION
        assert (
            system_albums.system_album_ids(library_db, ROOTS, public_id, 50, random.Random(1)) == []
        )


def test_module_offers_no_way_to_rename_or_redefine_a_system_album() -> None:
    """The only functions are the two reads; the definitions cannot be assigned (PRD §7.6)."""
    functions = sorted(
        name
        for name, value in vars(system_albums).items()
        if inspect.isfunction(value)
        and value.__module__ == system_albums.__name__
        and not name.startswith("_")
    )

    assert functions == ["result_count", "system_album_ids"]
    with pytest.raises(TypeError):
        system_albums.DEFINITIONS["system.random"] = system_albums.DEFINITIONS[  # type: ignore[index]
            "system.all-pictures"
        ]


# --- scale -----------------------------------------------------------------------------------


def test_ten_thousand_images_are_ordered_newest_first_quickly(
    library_db: sqlite3.Connection,
) -> None:
    """10,000 images with distinct capture times come back newest first in well under a second.

    Image ``n`` was taken ``n`` hours after the first, so the album is the insertion order
    reversed.

    Args:
        library_db: A library connection.
    """
    ids = add(
        library_db,
        *(record(f"/m/P/{n:05d}.jpg", taken_at=_stamp(n)) for n in range(10000)),
    )
    inserted = [ids[f"/m/P/{n:05d}.jpg"] for n in range(10000)]

    started = time.perf_counter()
    found = system_albums.system_album_ids(
        library_db, ROOTS, "system.all-pictures", 50, random.Random()
    )
    elapsed = time.perf_counter() - started

    assert found == inserted[::-1]
    assert elapsed < 1.0


def test_ten_thousand_images_of_many_current_sources_are_listed_and_counted_quickly(
    library_db: sqlite3.Connection,
) -> None:
    """With 1,201 current Source roots the album and its count still take well under a second.

    A dedupe probe that tried every current root per record would make 12 million look-ups.

    Args:
        library_db: A library connection.
    """
    add(library_db, *(record(f"/m/P/{n:05d}.jpg") for n in range(10000)))
    roots = ("/m/P", *(f"/m/other{n}" for n in range(1200)))

    started = time.perf_counter()
    found = system_albums.system_album_ids(
        library_db, roots, "system.all-media", 50, random.Random()
    )
    total = system_albums.result_count(library_db, roots, "system.all-media", 50)
    elapsed = time.perf_counter() - started

    assert (len(found), total) == (10000, 10000)
    assert elapsed < 1.0
