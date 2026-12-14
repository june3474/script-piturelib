"""Tests for the browse queries of ``storage/browse.py`` (tasks T073, external-lookup §2).

What each query lists and how it sorts (contracts/external-lookup.md §2):

- Source root folders and child folders: by name, naturally. A folder counts its pictures at any
  depth, and its representative is the first image in natural path order (external-lookup §4).
- Pictures of a folder: directly in it, or at any depth, in natural path order.
- Last folders: grouped by ``last_folder_cmp`` (NFC, case-folded), named by the first spelling in
  natural path order (in NFC), sorted by name naturally. Their pictures: natural path order.
- Years: the years of the representative date (``rep_date``: the valid capture time, else the
  earlier of the valid file time and the time it was added; PRD §7.2) descending; there is no
  "no date" bucket (PRD §7.6.1). Pictures of a year: representative date descending.
- Cities: one folder per (country, city) of the records that have both, sorted by city name then
  country name; same-named cities of different countries are marked ambiguous. No country level,
  no "no city" bucket. Pictures of a city: representative date descending.
- Counts for the album nodes: the number of year folders and of city folders, each one query.

Ties always fall back to natural path order (spec FR-053). Group buckets and folder-like entries
carry a picture count and a representative image. Every expected value is a hand-written literal.

Every query takes the current Source roots. A file below nested Sources has a record per owning
Source, and every list and count uses one record per file, its representative (PRD §7.2): the
smallest ID among the records of current Sources, whose values decide groups and order. Records of
Sources no longer current are left out. Browsing is by path: the roots are the current Sources that
own records, so a nested Source is a root and also a folder of the outer one.
"""

from __future__ import annotations

import sqlite3
import sys
import time
import unicodedata
from typing import Callable

import pytest
from picturelib.storage import browse
from picturelib.storage.browse import City, Group, Year
from picturelib.storage.readmodels import FolderView

from integration.library_builder import add, add_records, record

ROOTS = ("/m/P", "/m/P2", "/m/P10", "/m/Q", "smb://nas/photos")  # the current Source roots
OUTER, INNER = "/m/N", "/m/N/Trip"  # nested Sources
SEOUL = "서울"  # "Seoul", precomposed Hangul (NFC)
SEOUL_NFD = unicodedata.normalize("NFD", SEOUL)
BUSAN = "부산"  # "Busan"; U+BD80 sorts before 서 U+C11C


def _names(conn: sqlite3.Connection, ids: list[int]) -> list[str]:
    """Turn picture IDs into the part of their identity key below ``/m/``, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The shortened keys.
    """
    by_id = dict(conn.execute("SELECT id, identity_key FROM picture").fetchall())
    return [by_id[picture_id][len("/m/") :] for picture_id in ids]


# --- folders ---------------------------------------------------------------------------------


def _folders(conn: sqlite3.Connection) -> dict[str, int]:
    """Add a tree below ``/m/P`` with numbered and Korean folders, and a neighbour ``/m/P2``.

    Args:
        conn: A library connection.

    Returns:
        The IDs by identity key.
    """
    return add(
        conn,
        record("/m/P/IMG_10.jpg"),
        record("/m/P/IMG_9.jpg"),
        record("/m/P/a.mp4"),
        record("/m/P/sub10/x.jpg"),
        record("/m/P/sub2/clip.mov"),
        record("/m/P/sub2/deep/y.jpg"),
        record(f"/m/P/{SEOUL}/s.jpg", rel_path=f"{SEOUL_NFD}/s.jpg"),
        record(f"/m/P/{BUSAN}/b.jpg"),
        record("/m/P2/sub3/z.jpg", "/m/P2"),
    )


def test_source_roots_are_sorted_by_name_naturally(library_db: sqlite3.Connection) -> None:
    """Roots ``P2``, ``P10``, ``photos``: numbers by value, before letters (code points differ).

    Args:
        library_db: A library connection.
    """
    ids = add(
        library_db,
        record("smb://nas/photos/a.jpg", "smb://nas/photos"),
        record("/m/P10/b.mp4", "/m/P10"),
        record("/m/P10/c.jpg", "/m/P10"),
        record("/m/P2/d.jpg", "/m/P2"),
    )

    assert browse.source_root_folders(library_db, ROOTS) == [
        FolderView("/m/P2", "P2", None, 1, ids["/m/P2/d.jpg"], ids["/m/P2/d.jpg"]),
        FolderView("/m/P10", "P10", None, 2, ids["/m/P10/c.jpg"], ids["/m/P10/b.mp4"]),
        FolderView(
            "smb://nas/photos",
            "photos",
            None,
            1,
            ids["smb://nas/photos/a.jpg"],
            ids["smb://nas/photos/a.jpg"],
        ),
    ]


def test_nested_source_is_a_root_and_counts_in_its_parent(
    library_db: sqlite3.Connection,
) -> None:
    """A Source inside another is listed as a root; its parent counts its file once.

    ``in/b.jpg`` has a record of each Source (research R6).

    Args:
        library_db: A library connection.
    """
    add_records(
        library_db,
        record("/m/P/a.jpg"),
        record("/m/P/in/b.jpg"),
        record("/m/P/in/b.jpg", "/m/P/in"),
    )

    roots = browse.source_root_folders(library_db, ("/m/P", "/m/P/in"))

    # By name: "in" before "P".
    assert [(root.key, root.picture_count) for root in roots] == [("/m/P/in", 1), ("/m/P", 2)]


def test_source_roots_are_the_current_sources_that_own_records(
    library_db: sqlite3.Connection,
) -> None:
    """``/m/P2`` left the Sources and ``/m/P10`` owns no record: only ``/m/P`` is a root.

    Args:
        library_db: A library connection.
    """
    add(library_db, record("/m/P/a.jpg"), record("/m/P2/b.jpg", "/m/P2"))

    roots = browse.source_root_folders(library_db, ("/m/P", "/m/P10"))

    assert [(root.key, root.picture_count) for root in roots] == [("/m/P", 1)]


def test_empty_library_has_no_folders(library_db: sqlite3.Connection) -> None:
    """No pictures, no root folders.

    Args:
        library_db: A library connection.
    """
    assert browse.source_root_folders(library_db, ROOTS) == []


def test_child_folders_are_the_direct_subfolders_by_name(library_db: sqlite3.Connection) -> None:
    """``sub2``, ``sub10``, ``부산``, ``서울``; not ``deep`` or ``/m/P2/sub3``; counts at any depth.

    Args:
        library_db: A library connection.
    """
    ids = _folders(library_db)

    children = browse.child_folders(library_db, ROOTS, "/m/P")

    assert children == [
        FolderView(
            "/m/P/sub2", "sub2", "/m/P", 2, ids["/m/P/sub2/deep/y.jpg"], ids["/m/P/sub2/clip.mov"]
        ),
        FolderView(
            "/m/P/sub10", "sub10", "/m/P", 1, ids["/m/P/sub10/x.jpg"], ids["/m/P/sub10/x.jpg"]
        ),
        FolderView(
            f"/m/P/{BUSAN}",
            BUSAN,
            "/m/P",
            1,
            ids[f"/m/P/{BUSAN}/b.jpg"],
            ids[f"/m/P/{BUSAN}/b.jpg"],
        ),
        FolderView(
            f"/m/P/{SEOUL}",
            SEOUL,
            "/m/P",
            1,
            ids[f"/m/P/{SEOUL}/s.jpg"],
            ids[f"/m/P/{SEOUL}/s.jpg"],
        ),
    ]


def test_child_folders_of_an_nfd_key(library_db: sqlite3.Connection) -> None:
    """An NFD folder key finds the NFC-stored folder's children.

    Args:
        library_db: A library connection.
    """
    add(library_db, record(f"/m/P/{SEOUL}/2024/a.jpg"))

    children = browse.child_folders(library_db, ROOTS, f"/m/P/{SEOUL_NFD}")

    assert [child.key for child in children] == [f"/m/P/{SEOUL}/2024"]


@pytest.mark.parametrize("key", ["/m/P/sub10", "/m/P/none", "/m/P/su"])
def test_folder_without_subfolders_has_no_children(
    library_db: sqlite3.Connection, key: str
) -> None:
    """A leaf folder, an unknown folder and a name prefix have no child folders.

    Args:
        library_db: A library connection.
        key: The folder asked for.
    """
    _folders(library_db)

    assert browse.child_folders(library_db, ROOTS, key) == []


def test_pictures_directly_in_a_folder(library_db: sqlite3.Connection) -> None:
    """Only the folder's own files, images and videos, in natural order.

    Args:
        library_db: A library connection.
    """
    _folders(library_db)

    found = browse.pictures_in(library_db, ROOTS, "/m/P")

    assert _names(library_db, found) == ["P/a.mp4", "P/IMG_9.jpg", "P/IMG_10.jpg"]


def test_media_filters_folder_counts_and_pictures_but_never_removes_subfolders(
    library_db: sqlite3.Connection,
) -> None:
    """Filtering folders themselves or counting both media types breaks filtered navigation.

    Args:
        library_db: A library connection.
    """
    ids = add(
        library_db,
        record("/m/P/direct.jpg"),
        record("/m/P/direct.mp4"),
        record("/m/P/ImageOnly/a.jpg"),
        record("/m/P/VideoOnly/a.mp4"),
        record("/m/P/Mixed/a.jpg"),
        record("/m/P/Mixed/b.mp4"),
    )

    children = browse.child_folders(library_db, ROOTS, "/m/P", media_type="image")
    pictures = browse.pictures_in(library_db, ROOTS, "/m/P", media_type="image")
    video_children = browse.child_folders(library_db, ROOTS, "/m/P", media_type="video")

    assert children == [
        FolderView(
            "/m/P/ImageOnly",
            "ImageOnly",
            "/m/P",
            1,
            ids["/m/P/ImageOnly/a.jpg"],
            ids["/m/P/ImageOnly/a.jpg"],
        ),
        FolderView(
            "/m/P/Mixed",
            "Mixed",
            "/m/P",
            1,
            ids["/m/P/Mixed/a.jpg"],
            ids["/m/P/Mixed/a.jpg"],
        ),
        FolderView(
            "/m/P/VideoOnly",
            "VideoOnly",
            "/m/P",
            0,
            None,
            ids["/m/P/VideoOnly/a.mp4"],
        ),
    ]
    assert _names(library_db, pictures) == ["P/direct.jpg"]
    assert [(view.name, view.picture_count, view.thumb_id) for view in video_children] == [
        ("ImageOnly", 0, ids["/m/P/ImageOnly/a.jpg"]),
        ("Mixed", 1, ids["/m/P/Mixed/a.jpg"]),
        ("VideoOnly", 1, None),
    ]


def test_pictures_at_any_depth_below_a_folder(library_db: sqlite3.Connection) -> None:
    """``direct_only=False`` takes the whole subtree in natural path order, not ``/m/P2``.

    Args:
        library_db: A library connection.
    """
    _folders(library_db)

    found = browse.pictures_in(library_db, ROOTS, "/m/P", direct_only=False)

    assert _names(library_db, found) == [
        "P/a.mp4",
        "P/IMG_9.jpg",
        "P/IMG_10.jpg",
        "P/sub2/clip.mov",
        "P/sub2/deep/y.jpg",
        "P/sub10/x.jpg",
        f"P/{BUSAN}/b.jpg",
        f"P/{SEOUL}/s.jpg",
    ]


@pytest.mark.parametrize("direct_only", [True, False])
def test_pictures_of_an_unknown_folder(library_db: sqlite3.Connection, direct_only: bool) -> None:
    """An unknown folder lists nothing, without an error.

    Args:
        library_db: A library connection.
        direct_only: Whether to list only direct pictures.
    """
    _folders(library_db)

    assert browse.pictures_in(library_db, ROOTS, "/m/P/none", direct_only=direct_only) == []


def test_pictures_of_an_nfd_folder_key(library_db: sqlite3.Connection) -> None:
    """An NFD folder key lists the pictures of the NFC-stored folder.

    Args:
        library_db: A library connection.
    """
    _folders(library_db)

    found = browse.pictures_in(library_db, ROOTS, f"/m/P/{SEOUL_NFD}")

    assert _names(library_db, found) == [f"P/{SEOUL}/s.jpg"]


# --- last folders ----------------------------------------------------------------------------


def _last_folders(conn: sqlite3.Connection) -> dict[str, int]:
    """Add pictures whose last folders differ in case, normalisation and number width.

    Args:
        conn: A library connection.

    Returns:
        The IDs by identity key.
    """
    return add(
        conn,
        record("/m/P/2024/Trip/a.jpg"),
        record("/m/P/2023/trip/b.mp4"),
        record("/m/Q/TRIP/c.jpg", "/m/Q"),
        record(f"/m/P/{SEOUL}/d.jpg"),
        record(f"/m/P/x/{SEOUL}/e.jpg", rel_path=f"x/{SEOUL_NFD}/e.jpg"),
        record("/m/P/10/f.jpg"),
        record("/m/P/2/g.jpg"),
        record("/m/P/top.jpg"),
    )


def test_last_folders_group_equal_names_and_sort_naturally(
    library_db: sqlite3.Connection,
) -> None:
    """``Trip``/``trip``/``TRIP`` are one group, NFC and NFD ``서울`` another; ``2`` before ``10``.

    A group is named by its first spelling in natural path order (``2023/trip`` before
    ``2024/Trip``; ``x/서울`` before ``서울``, given in NFC). Its representative is its first image.

    Args:
        library_db: A library connection.
    """
    ids = _last_folders(library_db)

    assert browse.last_folders(library_db, ROOTS) == [
        Group("2", 1, ids["/m/P/2/g.jpg"]),
        Group("10", 1, ids["/m/P/10/f.jpg"]),
        Group("P", 1, ids["/m/P/top.jpg"]),
        Group("trip", 3, ids["/m/P/2024/Trip/a.jpg"]),
        Group(SEOUL, 2, ids[f"/m/P/x/{SEOUL}/e.jpg"]),
    ]


def test_last_folder_name_is_given_in_nfc(library_db: sqlite3.Connection) -> None:
    """A group first spelt in NFD on disk is named in NFC.

    Args:
        library_db: A library connection.
    """
    add(library_db, record(f"/m/P/{SEOUL}/a.jpg", rel_path=f"{SEOUL_NFD}/a.jpg"))

    (group,) = browse.last_folders(library_db, ROOTS)

    assert group.name == SEOUL


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("TRIP", ["P/2023/trip/b.mp4", "P/2024/Trip/a.jpg", "Q/TRIP/c.jpg"]),
        (SEOUL_NFD, [f"P/x/{SEOUL}/e.jpg", f"P/{SEOUL}/d.jpg"]),
        ("2", ["P/2/g.jpg"]),
        ("nowhere", []),
    ],
)
def test_pictures_in_a_last_folder(
    library_db: sqlite3.Connection, name: str, expected: list[str]
) -> None:
    """A last folder name in any case or normalisation lists its pictures in path order.

    Args:
        library_db: A library connection.
        name: The last folder name asked for.
        expected: The pictures.
    """
    _last_folders(library_db)

    found = browse.pictures_in_last_folder(library_db, ROOTS, name)

    assert _names(library_db, found) == expected


# --- years -----------------------------------------------------------------------------------


def _dated(conn: sqlite3.Connection) -> dict[str, int]:
    """Add pictures of 2024, 2023 (one in its last second) and 2022 by representative date.

    ``d.jpg`` has no capture time: its representative date is its ``added_at`` of 2022. ``e.mp4``
    is a video clip of 2024. ``a.jpg`` was added on 2024-07-01, after it was taken: a capture time
    counts only before ``added_at`` + 1 day (PRD §7.2, T269). The other records keep the builder's
    ``added_at`` of 2024-01-01.

    Args:
        conn: A library connection.

    Returns:
        The IDs by identity key.
    """
    return add(
        conn,
        record("/m/P/a.jpg", taken_at="2024-06-01 00:00:00", added_at="2024-07-01 00:00:00"),
        record("/m/P/b.jpg", taken_at="2023-12-31 23:59:59"),
        record("/m/P/c.jpg", taken_at="2023-03-01 00:00:00"),
        record("/m/P/d.jpg", added_at="2022-05-05 00:00:00"),
        record("/m/P/e.mp4", taken_at="2024-01-01 00:00:00"),
    )


def test_years_are_the_representative_date_years_newest_first(
    library_db: sqlite3.Connection,
) -> None:
    """2024 (``a``, ``e``), 2023 (``b``, ``c``), 2022 (``d`` by its ``added_at``); no bucket.

    Args:
        library_db: A library connection.
    """
    ids = _dated(library_db)

    assert browse.years(library_db, ROOTS) == [
        Year(2024, 2, ids["/m/P/a.jpg"]),
        Year(2023, 2, ids["/m/P/b.jpg"]),
        Year(2022, 1, ids["/m/P/d.jpg"]),
    ]


def test_picture_without_a_capture_time_is_in_the_year_it_was_added(
    library_db: sqlite3.Connection,
) -> None:
    """Every picture is in exactly one year folder: no "no date" bucket exists any more.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg", added_at="2022-05-05 00:00:00"))

    assert browse.years(library_db, ROOTS) == [Year(2022, 1, ids["/m/P/a.jpg"])]


def test_year_of_video_clips_only_has_no_representative(library_db: sqlite3.Connection) -> None:
    """A year holding only a video clip has no ``thumb`` picture.

    Args:
        library_db: A library connection.
    """
    add(library_db, record("/m/P/a.mp4", taken_at="2020-01-01 00:00:00"))

    assert browse.years(library_db, ROOTS) == [Year(2020, 1, None)]


def test_empty_library_has_no_years(library_db: sqlite3.Connection) -> None:
    """No pictures, no years.

    Args:
        library_db: A library connection.
    """
    assert browse.years(library_db, ROOTS) == []


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        # Representative date descending, images and video clips alike.
        (2024, ["P/a.jpg", "P/e.mp4"]),
        # The last second of 2023 stays in 2023 and comes first.
        (2023, ["P/b.jpg", "P/c.jpg"]),
        (2022, ["P/d.jpg"]),
        (1999, []),
    ],
)
def test_pictures_in_a_year(library_db: sqlite3.Connection, year: int, expected: list[str]) -> None:
    """A year lists its pictures by representative date, newest first; edges stay apart.

    Args:
        library_db: A library connection.
        year: The year.
        expected: The pictures.
    """
    _dated(library_db)

    found = browse.pictures_in_year(library_db, ROOTS, year)

    assert _names(library_db, found) == expected


@pytest.mark.parametrize(("year", "expected"), [(9999, ["P/z.jpg"]), (10000, []), (0, [])])
def test_pictures_in_extreme_years(
    library_db: sqlite3.Connection, year: int, expected: list[str]
) -> None:
    """Year 9999 is found; years without four digits find nothing.

    Args:
        library_db: A library connection.
        year: The year.
        expected: The pictures.
    """
    add(library_db, record("/m/P/z.jpg", added_at="9999-12-31 23:59:59"))

    assert _names(library_db, browse.pictures_in_year(library_db, ROOTS, year)) == expected


@pytest.mark.parametrize(
    ("build", "expected"),
    [(_dated, 3), (lambda conn: {}, 0)],
    ids=["three-years", "empty"],
)
def test_year_count_is_the_number_of_year_folders(
    library_db: sqlite3.Connection, build: Callable[[sqlite3.Connection], object], expected: int
) -> None:
    """The count the "Albums by years" node shows: 2024, 2023, 2022; none for an empty library.

    Args:
        library_db: A library connection.
        build: Fills the library.
        expected: The count.
    """
    build(library_db)

    assert browse.year_count(library_db, ROOTS) == expected


# --- places ----------------------------------------------------------------------------------


def _placed(conn: sqlite3.Connection) -> dict[str, int]:
    """Add pictures in four countries, with case and normalisation variants and missing values.

    ``서울``, ``부산`` (South Korea) and ``Tokyo`` (Japan) are three cities in two countries.
    ``Paris`` is a city of France and of the United States. ``d.jpg`` has a country but no city,
    ``e.jpg`` no location at all.

    Args:
        conn: A library connection.

    Returns:
        The IDs by identity key.
    """
    return add(
        conn,
        record("/m/P/a.jpg", country="South Korea", city=SEOUL, taken_at="2024-01-01 00:00:00"),
        record("/m/P/b.mp4", country="south korea", city=SEOUL_NFD, taken_at="2024-01-01 12:00:00"),
        record("/m/P/c.jpg", country="South Korea", city=BUSAN),
        record("/m/P/d.jpg", country="SOUTH KOREA", city=None, taken_at="2020-01-01 00:00:00"),
        record("/m/P/e.jpg"),
        record("/m/P/f.jpg", country="Japan", city="Tokyo"),
        record("/m/P/g.jpg", country="Japan", city="tokyo"),
        record("/m/P/i.jpg", country="France", city="Paris"),
        record("/m/P/j.jpg", country="United States", city="Paris"),
    )


def test_cities_are_folders_of_country_and_city_sorted_by_city_then_country(
    library_db: sqlite3.Connection,
) -> None:
    """One folder per (country, city); NFC/NFD and case variants are one; the two Paris clash.

    ``d.jpg`` (country only) and ``e.jpg`` (no location) are in no folder. Latin names sort before
    Hangul; ``부산`` (U+BD80) before ``서울`` (U+C11C).

    Args:
        library_db: A library connection.
    """
    ids = _placed(library_db)

    assert browse.cities(library_db, ROOTS) == [
        City("France", "Paris", 1, ids["/m/P/i.jpg"], True),
        City("United States", "Paris", 1, ids["/m/P/j.jpg"], True),
        City("Japan", "Tokyo", 2, ids["/m/P/f.jpg"], False),
        City("South Korea", BUSAN, 1, ids["/m/P/c.jpg"], False),
        City("South Korea", SEOUL, 2, ids["/m/P/a.jpg"], False),
    ]


def test_same_city_name_in_one_country_does_not_clash(library_db: sqlite3.Connection) -> None:
    """``Paris`` twice in France (case variants) is one folder and not ambiguous.

    Args:
        library_db: A library connection.
    """
    ids = add(
        library_db,
        record("/m/P/a.jpg", country="France", city="Paris"),
        record("/m/P/b.jpg", country="FRANCE", city="PARIS"),
    )

    assert browse.cities(library_db, ROOTS) == [
        City("France", "Paris", 2, ids["/m/P/a.jpg"], False)
    ]


def test_records_without_a_city_make_no_city_folder(library_db: sqlite3.Connection) -> None:
    """A country without a city, or no location at all, gives no folder.

    Args:
        library_db: A library connection.
    """
    add(library_db, record("/m/P/a.jpg", country="Japan"), record("/m/P/b.jpg"))

    assert (browse.cities(library_db, ROOTS), browse.city_count(library_db, ROOTS)) == ([], 0)


@pytest.mark.parametrize(
    ("country", "city", "expected"),
    [
        # Representative date descending: b (2024-01-01 12:00) before a (2024-01-01 00:00). A
        # capture time counts only before added_at (the builder's 2024-01-01) + 1 day (T269).
        ("South Korea", SEOUL, ["P/b.mp4", "P/a.jpg"]),
        ("south korea", SEOUL_NFD, ["P/b.mp4", "P/a.jpg"]),
        # Equal representative dates: natural path order.
        ("Japan", "TOKYO", ["P/f.jpg", "P/g.jpg"]),
        # The same city name in another country is another folder.
        ("France", "Paris", ["P/i.jpg"]),
        ("United States", "paris", ["P/j.jpg"]),
        ("Japan", BUSAN, []),
        # No "no city" bucket: a blank city finds nothing, not the country-only d.jpg.
        ("South Korea", "", []),
    ],
)
def test_pictures_in_a_city(
    library_db: sqlite3.Connection, country: str, city: str, expected: list[str]
) -> None:
    """A city lists its pictures newest first.

    Args:
        library_db: A library connection.
        country: The country asked for.
        city: The city asked for.
        expected: The pictures.
    """
    _placed(library_db)

    found = browse.pictures_in_city(library_db, ROOTS, country, city)

    assert _names(library_db, found) == expected


@pytest.mark.parametrize(
    ("build", "expected"),
    [(_placed, 5), (lambda conn: {}, 0)],
    ids=["five-cities", "empty"],
)
def test_city_count_is_the_number_of_city_folders(
    library_db: sqlite3.Connection, build: Callable[[sqlite3.Connection], object], expected: int
) -> None:
    """The count the "Albums by places" node shows: the five folders above; none when empty.

    Args:
        library_db: A library connection.
        build: Fills the library.
        expected: The count.
    """
    build(library_db)

    assert browse.city_count(library_db, ROOTS) == expected


# --- current Sources -------------------------------------------------------------------------

BrowseCall = Callable[[sqlite3.Connection], object]


def _gone(conn: sqlite3.Connection) -> int:
    """Add ``/m/P/a.jpg`` and ``/m/P2/x/b.jpg``, whose Source ``/m/P2`` is no longer current.

    Args:
        conn: A library connection.

    Returns:
        The ID of ``a.jpg``.
    """
    ids = add(
        conn,
        record(
            "/m/P2/x/b.jpg", "/m/P2", taken_at="2023-01-01 00:00:00", country="Korea", city="Busan"
        ),
        record("/m/P/a.jpg", taken_at="2024-01-01 00:00:00", country="Japan", city="Tokyo"),
    )
    return ids["/m/P/a.jpg"]


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda conn: browse.pictures_in(conn, ("/m/P",), "/m/P2"), []),
        (lambda conn: browse.child_folders(conn, ("/m/P",), "/m/P2"), []),
        (lambda conn: browse.pictures_in_last_folder(conn, ("/m/P",), "x"), []),
        (lambda conn: browse.pictures_in_year(conn, ("/m/P",), 2023), []),
        (lambda conn: browse.pictures_in_city(conn, ("/m/P",), "Korea", "Busan"), []),
    ],
    ids=["folder", "child-folders", "last-folder", "year", "city"],
)
def test_records_of_a_source_that_is_not_current_are_not_listed(
    library_db: sqlite3.Connection, call: BrowseCall, expected: list[object]
) -> None:
    """Records owned by ``/m/P2`` wait for Clean but show in no list.

    Args:
        library_db: A library connection.
        call: The query, with only ``/m/P`` current.
        expected: Its result.
    """
    _gone(library_db)

    assert call(library_db) == expected


def test_groups_leave_out_records_of_a_source_that_is_not_current(
    library_db: sqlite3.Connection,
) -> None:
    """Last folders, years and cities are built from ``/m/P`` only: no ``x``, 2023 or Busan.

    Args:
        library_db: A library connection.
    """
    a = _gone(library_db)
    roots = ("/m/P",)

    groups = (
        browse.last_folders(library_db, roots),
        browse.years(library_db, roots),
        browse.cities(library_db, roots),
        browse.year_count(library_db, roots),
        browse.city_count(library_db, roots),
    )

    assert groups == (
        [Group("P", 1, a)],
        [Year(2024, 1, a)],
        [City("Japan", "Tokyo", 1, a, False)],
        1,
        1,
    )


def test_more_current_roots_than_sqlite_binds_at_once(library_db: sqlite3.Connection) -> None:
    """1,201 current roots on a connection limited to 999 bound values (SQLite 3.31) still work.

    Args:
        library_db: A library connection.
    """
    if sys.version_info >= (3, 11):
        library_db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
    else:  # pragma: no cover - the development tools run on 3.11 or later
        pytest.skip("Connection.setlimit needs Python 3.11")
    a = _gone(library_db)
    roots = ("/m/P", *(f"/m/other{n}" for n in range(1200)))

    assert browse.pictures_in(library_db, roots, "/m/P") == [a]
    assert [root.key for root in browse.source_root_folders(library_db, roots)] == ["/m/P"]


# --- nested Sources: one file, a record per owning Source ------------------------------------


def _nested(conn: sqlite3.Connection) -> dict[str, int]:
    """Add ``a.jpg`` of the outer Source and ``Trip/b.jpg``, ``Trip/c.mp4`` of both Sources.

    The inner Source was added later, so its records have larger IDs, and they were read with
    other values (another capture time, locations turned on): the two records of ``b`` differ.

    Args:
        conn: A library connection.

    Returns:
        The record IDs: ``a``, ``b@outer``, ``b@inner``, ``c@outer``, ``c@inner``.
    """
    ids = add_records(
        conn,
        record(f"{OUTER}/a.jpg", OUTER, taken_at="2021-01-01 00:00:00", country="Japan"),
        record(f"{INNER}/b.jpg", OUTER, taken_at="2020-05-05 00:00:00"),
        record(
            f"{INNER}/b.jpg",
            INNER,
            taken_at="2024-05-05 00:00:00",
            country="South Korea",
            city=BUSAN,
        ),
        record(f"{INNER}/c.mp4", OUTER),
        record(f"{INNER}/c.mp4", INNER),
    )
    return dict(zip(["a", "b@outer", "b@inner", "c@outer", "c@inner"], ids))


def test_nested_source_is_a_root_and_a_folder_of_the_outer_one(
    library_db: sqlite3.Connection,
) -> None:
    """Both Sources are roots; ``Trip`` under ``N`` is the same folder, its two files counted once.

    ``N`` holds three files (five records). Representatives come from the outer records.

    Args:
        library_db: A library connection.
    """
    ids = _nested(library_db)
    trip = FolderView(INNER, "Trip", None, 2, ids["b@outer"], ids["b@outer"])

    roots = browse.source_root_folders(library_db, (OUTER, INNER))
    children = browse.child_folders(library_db, (OUTER, INNER), OUTER)

    assert roots == [FolderView(OUTER, "N", None, 3, ids["a"], ids["a"]), trip]
    assert children == [trip]


@pytest.mark.parametrize(
    ("key", "direct_only", "expected"),
    [
        (OUTER, False, ["a", "b@outer", "c@outer"]),
        (OUTER, True, ["a"]),
        (INNER, True, ["b@outer", "c@outer"]),
        (INNER, False, ["b@outer", "c@outer"]),
    ],
)
def test_pictures_of_nested_sources_list_each_file_once(
    library_db: sqlite3.Connection, key: str, direct_only: bool, expected: list[str]
) -> None:
    """Each folder lists its files once, by their outer records, however it is reached.

    Args:
        library_db: A library connection.
        key: The folder.
        direct_only: Whether to list only direct pictures.
        expected: The records, by name.
    """
    ids = _nested(library_db)

    found = browse.pictures_in(library_db, (OUTER, INNER), key, direct_only=direct_only)

    assert found == [ids[name] for name in expected]


def test_removing_the_inner_source_keeps_its_files_through_the_outer_records(
    library_db: sqlite3.Connection,
) -> None:
    """With only the outer root current, ``Trip`` is no root but still a folder of ``N``.

    Args:
        library_db: A library connection.
    """
    ids = _nested(library_db)
    roots = (OUTER,)

    listed = (
        browse.source_root_folders(library_db, roots),
        browse.child_folders(library_db, roots, OUTER),
        browse.pictures_in(library_db, roots, INNER),
    )

    assert listed == (
        [FolderView(OUTER, "N", None, 3, ids["a"], ids["a"])],
        [FolderView(INNER, "Trip", OUTER, 2, ids["b@outer"], ids["b@outer"])],
        [ids["b@outer"], ids["c@outer"]],
    )


def test_last_folders_of_nested_sources_count_each_file_once(
    library_db: sqlite3.Connection,
) -> None:
    """``Trip`` holds two files (four records); its pictures are the outer records.

    Args:
        library_db: A library connection.
    """
    ids = _nested(library_db)
    roots = (OUTER, INNER)

    groups = browse.last_folders(library_db, roots)
    found = browse.pictures_in_last_folder(library_db, roots, "Trip")

    assert groups == [Group("N", 1, ids["a"]), Group("Trip", 2, ids["b@outer"])]
    assert found == [ids["b@outer"], ids["c@outer"]]


@pytest.mark.parametrize(
    ("year", "expected"), [(2020, ["b@outer"]), (2024, ["c@outer"]), (2021, ["a"])]
)
def test_years_follow_the_representative_record(
    library_db: sqlite3.Connection, year: int, expected: list[str]
) -> None:
    """``b`` is in 2020 by its outer record; its inner record's 2024 is not used.

    ``c`` has no capture time: it is in 2024, the year its outer record was added, once.

    Args:
        library_db: A library connection.
        year: The year asked for.
        expected: Its pictures, by name.
    """
    ids = _nested(library_db)
    roots = (OUTER, INNER)

    years = browse.years(library_db, roots)
    found = browse.pictures_in_year(library_db, roots, year)

    assert years == [Year(2024, 1, None), Year(2021, 1, ids["a"]), Year(2020, 1, ids["b@outer"])]
    assert browse.year_count(library_db, roots) == 3
    assert found == [ids[name] for name in expected]


def test_places_follow_the_representative_record(library_db: sqlite3.Connection) -> None:
    """``b`` has no location by its outer record, so Busan is not listed; ``a`` has no city.

    Args:
        library_db: A library connection.
    """
    _nested(library_db)
    roots = (OUTER, INNER)

    places = (
        browse.cities(library_db, roots),
        browse.city_count(library_db, roots),
        browse.pictures_in_city(library_db, roots, "South Korea", BUSAN),
    )

    assert places == ([], 0, [])


@pytest.mark.parametrize(
    ("roots", "expected"),
    [((OUTER, INNER), "b@inner"), ((OUTER,), "b@outer")],
    ids=["both-current", "inner-removed"],
)
def test_older_record_of_a_removed_source_is_no_representative(
    library_db: sqlite3.Connection, roots: tuple[str, ...], expected: str
) -> None:
    """The inner record is older here; with its Source removed the outer record stands in.

    Args:
        library_db: A library connection.
        roots: The current Source roots.
        expected: The record listed, by name.
    """
    inner, outer = add_records(
        library_db, record(f"{INNER}/b.jpg", INNER), record(f"{INNER}/b.jpg", OUTER)
    )
    ids = {"b@inner": inner, "b@outer": outer}

    found = browse.pictures_in(library_db, roots, INNER)
    (group,) = browse.last_folders(library_db, roots)

    assert (found, group) == ([ids[expected]], Group("Trip", 1, ids[expected]))


# --- scale -----------------------------------------------------------------------------------


def test_ten_thousand_pictures_in_a_hundred_folders_browse_quickly(
    library_db: sqlite3.Connection,
) -> None:
    """Child folders and last folders of 10,000 pictures in 100 folders take well under a second.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        *(record(f"/m/P/f{n // 100}/{n % 100}.jpg") for n in range(10000)),
    )

    started = time.perf_counter()
    children = browse.child_folders(library_db, ROOTS, "/m/P")
    groups = browse.last_folders(library_db, ROOTS)
    elapsed = time.perf_counter() - started

    assert [child.name for child in children[:3]] == ["f0", "f1", "f2"]
    assert (len(children), children[-1].name, children[-1].picture_count) == (100, "f99", 100)
    assert (len(groups), groups[10].name) == (100, "f10")
    assert elapsed < 1.0


# --- natural path order where code point order differs ---------------------------------------


def test_group_name_and_representative_follow_natural_path_order(
    library_db: sqlite3.Connection,
) -> None:
    """Folder ``9`` comes before ``10``, so ``9/Trip`` names the group and gives its image.

    Code point order would pick ``10/trip/a.jpg``.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/10/trip/a.jpg"), record("/m/P/9/Trip/b.jpg"))

    assert browse.last_folders(library_db, ROOTS) == [Group("Trip", 2, ids["/m/P/9/Trip/b.jpg"])]


def test_pictures_of_a_year_with_equal_times_follow_natural_path_order(
    library_db: sqlite3.Connection,
) -> None:
    """Equal capture times: ``c9`` before ``c10`` (code point order would swap them).

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/c10.jpg", taken_at="2024-01-01 00:00:00"),
        record("/m/P/c9.jpg", taken_at="2024-01-01 00:00:00"),
    )

    found = browse.pictures_in_year(library_db, ROOTS, 2024)

    assert _names(library_db, found) == ["P/c9.jpg", "P/c10.jpg"]


def test_pictures_of_a_city_with_equal_dates_follow_natural_path_order(
    library_db: sqlite3.Connection,
) -> None:
    """Equal representative dates: ``t9`` before ``t10`` (code point order would swap them).

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/t10.jpg", country="Japan", city="Tokyo"),
        record("/m/P/t9.jpg", country="Japan", city="Tokyo"),
    )

    found = browse.pictures_in_city(library_db, ROOTS, "Japan", "Tokyo")

    assert _names(library_db, found) == ["P/t9.jpg", "P/t10.jpg"]
