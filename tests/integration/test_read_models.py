"""Tests for the read models of ``storage/readmodels.py`` (tasks T069, AC 19, data-model §4).

- ``picture_rows``: the ``picture_view`` columns of given IDs, in the given order. Unknown IDs are
  left out. The location columns follow the location mode (PRD §7.14): off hides all four,
  coordinates-only hides country and city.
- ``folder_view``: one folder with its registered pictures at any depth (``identity_key`` range by
  whole segments, data-model §3). The representative picture is the first image in natural path
  order (videos excluded); the recent picture has the largest ``added_at``.
- ``album_view``: an album's common properties, designated poster and database result count. The
  count is delegated to the function registered for the album type, with the current Source roots.
  US2 registers ``system``.

``folder_view`` and the counts take the current Source roots and use one record per file, its
representative (PRD §7.2): the smallest ID among the records of current Sources. A folder that is a
current Source root has no parent; a nested Source removed from ``sources.xml`` is a plain
subfolder of the outer one.

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import sys
import unicodedata
from typing import Collection, Iterator

import pytest
from picturelib.storage import db, readmodels
from picturelib.storage.readmodels import (
    AlbumRow,
    AlbumView,
    FolderView,
    LocationMode,
    PictureRow,
    UnknownAlbumTypeError,
)

from integration.library_builder import add, add_records, record, user_album

ROOTS = ("/m/P", "/m/P2", "/m/P 1", "/m")  # the current Source roots
OUTER, INNER = "/m/N", "/m/N/Trip"  # nested Sources
SEOUL = "서울"  # "Seoul", precomposed Hangul (NFC)
TAKEN = "2024-05-03 11:58:21"
MTIME = "2024-05-04 09:00:00"
# After TAKEN: a capture time more than a day after added_at is not valid for rep_date (T269).
FULL_ADDED = "2024-06-01 00:00:00"


@pytest.fixture
def counts(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Let a test register result counts without leaking them into other tests.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
        Nothing; the registry is restored after the test.
    """
    monkeypatch.setattr(readmodels, "_RESULT_COUNTS", dict(readmodels._RESULT_COUNTS))
    yield


def _full(conn: sqlite3.Connection) -> int:
    """Add one image with every metadata field set.

    Args:
        conn: A library connection.

    Returns:
        Its ID.
    """
    key = f"/m/P/2024/{SEOUL}/IMG_1.jpg"
    ids = add(
        conn,
        record(
            key,
            added_at=FULL_ADDED,
            file_mtime=MTIME,
            taken_at=TAKEN,
            orientation=6,
            width=4000,
            height=3000,
            latitude=37.5665,
            longitude=126.978,
            country="South Korea",
            city="Seoul",
            file_size=4_294_967_296,
        ),
    )
    return ids[key]


# --- picture_rows ----------------------------------------------------------------------------


def test_picture_row_has_the_picture_view_columns(library_db: sqlite3.Connection) -> None:
    """A row carries every public column, with the folder levels and dates as stored.

    Args:
        library_db: A library connection.
    """
    picture_id = _full(library_db)

    rows = readmodels.picture_rows(library_db, [picture_id], LocationMode.PLACES)

    assert rows == [
        PictureRow(
            id=picture_id,
            identity_key=f"/m/P/2024/{SEOUL}/IMG_1.jpg",
            source_root="/m/P",
            rel_path=f"2024/{SEOUL}/IMG_1.jpg",
            parent_key=f"/m/P/2024/{SEOUL}",
            file_name="IMG_1.jpg",
            extension=".jpg",
            media_type="image",
            added_at=FULL_ADDED,
            file_mtime=MTIME,
            folder1="P",
            folder2="2024",
            folder3=SEOUL,
            folder4=None,
            folder5=None,
            last_folder=SEOUL,
            taken_at=TAKEN,
            rep_date=TAKEN,
            orientation=6,
            width=4000,
            height=3000,
            latitude=37.5665,
            longitude=126.978,
            country="South Korea",
            city="Seoul",
            file_size=4_294_967_296,
        )
    ]


def test_representative_date_of_a_picture_without_capture_time_is_its_added_time(
    library_db: sqlite3.Connection,
) -> None:
    """``rep_date`` falls back to ``added_at``.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg", added_at="2023-02-03 04:05:06"))

    (row,) = readmodels.picture_rows(library_db, [ids["/m/P/a.jpg"]], LocationMode.PLACES)

    assert (row.taken_at, row.rep_date) == (None, "2023-02-03 04:05:06")


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (LocationMode.OFF, (None, None, None, None)),
        (LocationMode.COORDINATES, (37.5665, 126.978, None, None)),
        (LocationMode.PLACES, (37.5665, 126.978, "South Korea", "Seoul")),
    ],
)
def test_location_columns_follow_the_location_mode(
    library_db: sqlite3.Connection,
    mode: LocationMode,
    expected: tuple[float | None, float | None, str | None, str | None],
) -> None:
    """The stored location is hidden as the current settings ask (PRD §7.14).

    Args:
        library_db: A library connection.
        mode: The location mode.
        expected: Latitude, longitude, country and city of the row.
    """
    picture_id = _full(library_db)

    (row,) = readmodels.picture_rows(library_db, [picture_id], mode)

    assert (row.latitude, row.longitude, row.country, row.city) == expected


@pytest.mark.parametrize(
    ("enabled", "geocode", "expected"),
    [
        (False, False, LocationMode.OFF),
        (False, True, LocationMode.OFF),
        (True, False, LocationMode.COORDINATES),
        (True, True, LocationMode.PLACES),
    ],
)
def test_location_mode_of_the_settings(enabled: bool, geocode: bool, expected: int) -> None:
    """The country/city setting counts only while locations are used (PRD §7.14).

    Args:
        enabled: The ``location_enabled`` setting.
        geocode: The ``location_geocode`` setting.
        expected: The mode.
    """
    assert readmodels.location_mode(enabled, geocode) == expected


def test_rows_come_in_the_order_of_the_ids(library_db: sqlite3.Connection) -> None:
    """The given order wins over ID and path order.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg"), record("/m/P/b.jpg"), record("/m/P/c.jpg"))
    order = [ids["/m/P/b.jpg"], ids["/m/P/c.jpg"], ids["/m/P/a.jpg"]]

    rows = readmodels.picture_rows(library_db, order, LocationMode.PLACES)

    assert [row.file_name for row in rows] == ["b.jpg", "c.jpg", "a.jpg"]


def test_unknown_ids_are_left_out(library_db: sqlite3.Connection) -> None:
    """IDs without a record (deleted meanwhile) are skipped without an error.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg"), record("/m/P/b.jpg"))

    rows = readmodels.picture_rows(
        library_db, [ids["/m/P/b.jpg"], 999, ids["/m/P/a.jpg"]], LocationMode.PLACES
    )

    assert [row.file_name for row in rows] == ["b.jpg", "a.jpg"]


def test_no_ids_give_no_rows(library_db: sqlite3.Connection) -> None:
    """An empty ID list is an empty result.

    Args:
        library_db: A library connection.
    """
    assert readmodels.picture_rows(library_db, [], LocationMode.PLACES) == []


def test_more_ids_than_sqlite_binds_at_once_keep_their_order(
    library_db: sqlite3.Connection,
) -> None:
    """2,000 IDs on a connection limited to 999 bound values (SQLite 3.31) all come back in order.

    Args:
        library_db: A library connection.
    """
    if sys.version_info >= (3, 11):
        library_db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
    else:  # pragma: no cover - the development tools run on 3.11 or later
        pytest.skip("Connection.setlimit needs Python 3.11")
    ids = add(library_db, *(record(f"/m/P/{n:04d}.jpg") for n in range(2000)))
    order = [ids[f"/m/P/{n:04d}.jpg"] for n in range(2000)][::-1]

    rows = readmodels.picture_rows(library_db, order, LocationMode.PLACES)

    assert [row.id for row in rows] == order


# --- folder_view -----------------------------------------------------------------------------


def _tree(conn: sqlite3.Connection) -> dict[str, int]:
    """Add a folder tree with neighbours that share the folder name's prefix.

    Natural path order below ``/m/P``: ``a.mp4``, ``sub/deep/z.mov``, ``sub/IMG_9.jpg``,
    ``sub/IMG_10.jpg``, ``z.jpg``. Code point order would put ``IMG_10`` before ``IMG_9``.

    Args:
        conn: A library connection.

    Returns:
        The IDs by identity key.
    """
    return add(
        conn,
        record("/m/P/a.mp4", added_at="2024-01-05 00:00:00"),
        record("/m/P/sub/IMG_10.jpg", added_at="2024-01-03 00:00:00"),
        record("/m/P/sub/IMG_9.jpg", added_at="2024-01-03 00:00:00"),
        record("/m/P/sub/deep/z.mov", added_at="2024-01-02 00:00:00"),
        record("/m/P/z.jpg", added_at="2024-01-01 00:00:00"),
        record("/m/P2/x.jpg", "/m/P2", added_at="2025-01-01 00:00:00"),
        record("/m/P 1/y.jpg", "/m/P 1", added_at="2025-01-01 00:00:00"),
        record("/m/P.jpg", "/m", added_at="2025-01-01 00:00:00"),
    )


def test_folder_view_of_a_source_root(library_db: sqlite3.Connection) -> None:
    """The root counts its five pictures at any depth, none of ``/m/P2``, ``/m/P 1``, ``/m/P.jpg``.

    Representative: ``sub/IMG_9.jpg``, the first image (``a.mp4`` is a video, ``IMG_9`` sorts
    before ``IMG_10``). Recent: ``a.mp4``, the largest ``added_at``. A root has no parent.

    Args:
        library_db: A library connection.
    """
    ids = _tree(library_db)

    assert readmodels.folder_view(library_db, ROOTS, "/m/P") == FolderView(
        key="/m/P",
        name="P",
        parent_key=None,
        picture_count=5,
        thumb_id=ids["/m/P/sub/IMG_9.jpg"],
        recent_id=ids["/m/P/a.mp4"],
    )


def test_folder_view_of_a_subfolder(library_db: sqlite3.Connection) -> None:
    """``sub`` counts its three pictures; its recent tie on ``added_at`` goes to path order.

    Args:
        library_db: A library connection.
    """
    ids = _tree(library_db)

    assert readmodels.folder_view(library_db, ROOTS, "/m/P/sub") == FolderView(
        key="/m/P/sub",
        name="sub",
        parent_key="/m/P",
        picture_count=3,
        thumb_id=ids["/m/P/sub/IMG_9.jpg"],
        recent_id=ids["/m/P/sub/IMG_9.jpg"],
    )


def test_folder_of_only_videos_has_no_representative(library_db: sqlite3.Connection) -> None:
    """Videos are never the representative picture.

    Args:
        library_db: A library connection.
    """
    ids = _tree(library_db)

    view = readmodels.folder_view(library_db, ROOTS, "/m/P/sub/deep")

    assert view is not None
    assert (view.picture_count, view.thumb_id, view.recent_id) == (
        1,
        None,
        ids["/m/P/sub/deep/z.mov"],
    )


@pytest.mark.parametrize("key", ["/m/P/none", "/m/P/sub/IMG_9.jpg", "/m/P/su"])
def test_folder_without_pictures_has_no_view(library_db: sqlite3.Connection, key: str) -> None:
    """An unknown folder, a picture's own key and a name prefix are not folders.

    Args:
        library_db: A library connection.
        key: The key asked for.
    """
    _tree(library_db)

    assert readmodels.folder_view(library_db, ROOTS, key) is None


def test_folder_view_of_a_korean_folder_from_nfd_input(library_db: sqlite3.Connection) -> None:
    """A folder key in NFD finds the NFC-stored folder (identity keys are NFC, research R6).

    Args:
        library_db: A library connection.
    """
    picture_id = _full(library_db)

    nfd = unicodedata.normalize("NFD", f"/m/P/2024/{SEOUL}")

    view = readmodels.folder_view(library_db, ROOTS, nfd)

    assert view == FolderView(
        key=f"/m/P/2024/{SEOUL}",
        name=SEOUL,
        parent_key="/m/P/2024",
        picture_count=1,
        thumb_id=picture_id,
        recent_id=picture_id,
    )


def _nested(conn: sqlite3.Connection) -> dict[str, int]:
    """Add ``Trip/b.jpg`` and ``Trip/c.jpg`` under both nested Sources.

    The inner Source was added later: its records have larger IDs and a later ``added_at``.

    Args:
        conn: A library connection.

    Returns:
        The record IDs, ``b@outer``, ``b@inner``, ``c@outer``, ``c@inner``.
    """
    ids = add_records(
        conn,
        record(f"{INNER}/b.jpg", OUTER, added_at="2024-01-01 00:00:00"),
        record(f"{INNER}/b.jpg", INNER, added_at="2024-06-01 00:00:00"),
        record(f"{INNER}/c.jpg", OUTER, added_at="2024-03-01 00:00:00"),
        record(f"{INNER}/c.jpg", INNER, added_at="2024-06-01 00:00:00"),
    )
    return dict(zip(["b@outer", "b@inner", "c@outer", "c@inner"], ids))


@pytest.mark.parametrize(("key", "name"), [(OUTER, "N"), (INNER, "Trip")])
def test_folder_view_counts_files_and_uses_their_representatives(
    library_db: sqlite3.Connection, key: str, name: str
) -> None:
    """Four records of two files: the outer and the inner root each count 2, by the outer records.

    Representative: ``b`` by its outer record. Recent: ``c`` (outer 03-01), not an inner record
    (06-01). Both folders are current roots, so neither has a parent.

    Args:
        library_db: A library connection.
        key: The folder asked for.
        name: Its name.
    """
    ids = _nested(library_db)

    view = readmodels.folder_view(library_db, (OUTER, INNER), key)

    assert view == FolderView(key, name, None, 2, ids["b@outer"], ids["c@outer"])


def test_nested_source_removed_from_the_sources_is_a_subfolder_of_the_outer_one(
    library_db: sqlite3.Connection,
) -> None:
    """With only the outer root current, ``Trip`` keeps its files and gets the outer as parent.

    Args:
        library_db: A library connection.
    """
    ids = _nested(library_db)

    view = readmodels.folder_view(library_db, (OUTER,), INNER)

    assert view == FolderView(INNER, "Trip", OUTER, 2, ids["b@outer"], ids["c@outer"])


def test_folder_of_only_non_current_records_has_no_view(library_db: sqlite3.Connection) -> None:
    """``/m/P2`` is no longer a Source: its records make no folder.

    Args:
        library_db: A library connection.
    """
    _tree(library_db)

    assert readmodels.folder_view(library_db, ("/m/P",), "/m/P2") is None


# --- album_view ------------------------------------------------------------------------------


def _album(conn: sqlite3.Connection, public_id: str) -> AlbumRow:
    """Read an album row that must exist.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        The row.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return row


def test_system_album_view(library_db: sqlite3.Connection) -> None:
    """A system album has no stored name or poster and counts its pictures, capped by the setting.

    Args:
        library_db: A library connection.
    """
    add(library_db, *(record(f"/m/P/{n}.jpg") for n in range(60)))
    album = _album(library_db, "system.recently-added")

    view = readmodels.album_view(library_db, ROOTS, album, 50)

    assert view == AlbumView(
        id=album.id,
        public_id="system.recently-added",
        type="system",
        name=None,
        created_at=album.created_at,
        modified_at=album.modified_at,
        poster_id=None,
        picture_count=50,
    )


def test_system_album_count_counts_its_media_type(library_db: sqlite3.Connection) -> None:
    """``system.all-videos`` counts the two videos, not the image.

    Args:
        library_db: A library connection.
    """
    add(library_db, record("/m/P/a.jpg"), record("/m/P/b.mp4"), record("/m/P/c.mov"))

    view = readmodels.album_view(library_db, ROOTS, _album(library_db, "system.all-videos"), 50)

    assert view.picture_count == 2


def test_system_album_view_counts_files_of_the_current_sources(
    library_db: sqlite3.Connection,
) -> None:
    """Four records of two files count 2; with no current Source they count 0.

    Args:
        library_db: A library connection.
    """
    _nested(library_db)
    album = _album(library_db, "system.all-pictures")

    counts = [
        readmodels.album_view(library_db, roots, album, 50).picture_count
        for roots in ((OUTER, INNER), ())
    ]

    assert counts == [2, 0]


@pytest.mark.usefixtures("counts")
def test_user_album_view_uses_the_registered_count_and_poster(
    library_db: sqlite3.Connection,
) -> None:
    """A standard album's count comes from the function registered for ``standard``.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg"))
    public_id = user_album(library_db, "여행", poster=ids["/m/P/a.jpg"])
    calls: list[tuple[str, Collection[str], int]] = []

    def standard_count(
        conn: db.Connection, roots: Collection[str], album: AlbumRow, system_count: int
    ) -> int:
        """Count a standard album as 7 and note the call.

        Args:
            conn: The connection.
            roots: The current Source roots.
            album: The album.
            system_count: The configured system album count.

        Returns:
            7.
        """
        calls.append((album.public_id, roots, system_count))
        return 7

    readmodels.register_result_count("standard", standard_count)
    album = _album(library_db, public_id)

    view = readmodels.album_view(library_db, ROOTS, album, 100)

    assert (view.type, view.name, view.poster_id, view.picture_count) == (
        "standard",
        "여행",
        ids["/m/P/a.jpg"],
        7,
    )
    assert calls == [(public_id, ROOTS, 100)]


@pytest.mark.usefixtures("counts")
def test_album_type_without_a_count_function_is_refused(library_db: sqlite3.Connection) -> None:
    """With no count function registered for ``smart``, a smart album view raises a clear error.

    Args:
        library_db: A library connection.
    """
    readmodels._RESULT_COUNTS.pop("smart", None)  # the fixture's copy; set once US5 is imported
    album = _album(library_db, user_album(library_db, "Smart", "smart"))

    with pytest.raises(UnknownAlbumTypeError, match="smart"):
        readmodels.album_view(library_db, ROOTS, album, 50)


def test_deleted_poster_picture_clears_the_poster(library_db: sqlite3.Connection) -> None:
    """Deleting the poster's record leaves the album without a designated poster (PRD §7.5).

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, record("/m/P/a.jpg"))
    public_id = user_album(library_db, "Trip", poster=ids["/m/P/a.jpg"])
    with db.transaction(library_db):
        library_db.execute("DELETE FROM picture")

    assert _album(library_db, public_id).poster_id is None


def test_album_row_of_unknown_public_id_is_none(library_db: sqlite3.Connection) -> None:
    """An unknown public ID has no row.

    Args:
        library_db: A library connection.
    """
    assert readmodels.album_row(library_db, "system.favourites") is None


def test_album_rows_list_every_album(library_db: sqlite3.Connection) -> None:
    """The five system albums and the user albums are all listed, by internal ID.

    Args:
        library_db: A library connection.
    """
    public_id = user_album(library_db, "Trip")

    rows = readmodels.album_rows(library_db)

    assert [row.public_id for row in rows] == [
        "system.all-pictures",
        "system.all-videos",
        "system.all-media",
        "system.recently-added",
        "system.random",
        public_id,
    ]
    assert rows[-1].name == "Trip"
