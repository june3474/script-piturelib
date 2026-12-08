"""Tests for the "a Source may be unreachable" notice of an opened album (tasks T166, PRD §7.11.1).

An album's result count is a database count (PRD §7.5); the final-stage validity check (PRD §7.9)
leaves out pictures whose files cannot be reached, so an album can open empty although its count
is above 0. ``/v1/albums?id=`` then shows one Kodi notification that a Source may be unreachable,
every time, but only when the list opens in a media window (``Window.IsMedia``, such as Pictures):
skin widgets and other callers on Home see nothing. An album that is empty in the database, an
empty page past the end of a list, and a list with pictures never ask Kodi for the window (the
query waits for Kodi's GUI lock).

The library is the real SQLite file of the fake ``addon_data``, filled by real scans of fake
Sources. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Callable, List, Optional, Tuple, cast

import fakekodi
import pytest
from fakekodi import Source
from picturelib import entry
from picturelib.domain.albums import Folder, Member, Picture
from picturelib.library import albums
from picturelib.library.scan import scan

from integration.library_builder import empty_standard_album

UNREACHABLE_NOTICE = "No pictures to show. A source may be unreachable."
BROWSE_NOTICE = "Lists with pictures from a network source can take a long time to open."
RECENTLY_ADDED = "/v1/albums?id=system.recently-added"
ALL_MEDIA = "/v1/albums?id=system.all-media"
HANDLE = 7

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]
# Invokes the plug-in for a URL; gives its notifications and item count (None if it failed).
Requester = Callable[[str], Tuple[List[str], Optional[int]]]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(1_700_000_000)


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [
        str(call.args["message"]) for call in kodi.dialog_calls if call.method == "notification"
    ]


@pytest.fixture
def request_list(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Requester:
    """Give the test a function that invokes the plug-in for a URL, as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``request_list(path_and_query)`` below ``plugin://script.picturelib``, giving the
        notifications shown during that invocation and how many items it served (``None`` if
        the listing failed).
    """

    def request(url: str) -> tuple[list[str], int | None]:
        """Invoke ``default.py`` for one URL.

        Args:
            url: The path and query, such as ``/v1/albums?id=system.all-media``.

        Returns:
            The notifications and the item count.
        """
        kodi.dialog_calls.clear()
        kodi.plugin_calls.clear()
        path, _, query = ("plugin://script.picturelib" + url).partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        entry.run_default()
        items = sum(
            len(cast("list[object]", call.args["items"]))
            for call in kodi.plugin_calls
            if call.function == "addDirectoryItems"
        )
        ends = [
            call.args["succeeded"]
            for call in kodi.plugin_calls
            if call.function == "endOfDirectory"
        ]
        return _notifications(kodi), items if ends == [True] else None

    return request


def _in_media_window(kodi: fakekodi.State, media: bool = True) -> None:
    """Make the active window a media window (Pictures) or not (Home, where widgets load).

    Args:
        kodi: The fake Kodi state.
        media: The value of ``Window.IsMedia``.
    """
    kodi.conditions["Window.IsMedia"] = media


def _scanned(make_source: SourceBuilder, jpeg_bytes: JpegBuilder, *names: str) -> Source:
    """Register a local Source with pictures and scan it.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        *names: The pictures' relative paths.

    Returns:
        The Source.
    """
    source = make_source({name: jpeg_bytes() for name in names})
    scan([source.path])
    return source


def _members(conn: sqlite3.Connection) -> list[Member]:
    """Give every registered picture as a picture member, by relative path.

    Args:
        conn: A library connection.

    Returns:
        The members.
    """
    rows = conn.execute("SELECT id, identity_key FROM picture ORDER BY rel_path").fetchall()
    return [Picture(int(row[0]), str(row[1])) for row in rows]


def _album(conn: sqlite3.Connection, name: str, members: list[Member]) -> str:
    """Save a standard album.

    Args:
        conn: A library connection.
        name: The album name.
        members: Its members.

    Returns:
        The album's ``/v1/albums?id=`` path.
    """
    public_id = albums.save_standard(conn, None, name, None, members).public_id
    return f"/v1/albums?id={public_id}"


# --- the notice ---------------------------------------------------------------------------------


def test_album_emptied_by_an_unreachable_source_notifies_in_a_media_window(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A standard album of two pictures whose Source is disconnected: one notice, no items.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "가족/서울.jpg", "b.jpg")
    trip = _album(library_db, "가족 여행", _members(library_db))  # "family trip"
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    assert request_list(trip) == ([UNREACHABLE_NOTICE], 0)


def test_album_emptied_on_home_shows_no_notice(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A skin widget (or a JSON-RPC caller) loading the emptied album on Home sees nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg")
    trip = _album(library_db, "Trip", _members(library_db))
    kodi.disconnect(source.path)
    _in_media_window(kodi, media=False)

    assert (request_list(trip), kodi.condition_queries) == (([], 0), ["Window.IsMedia"])


def test_emptied_album_notifies_on_every_opening(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """No once-per-session limit: each opening of the empty album notifies again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg")
    trip = _album(library_db, "Trip", _members(library_db))
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    assert [request_list(trip), request_list(trip)] == [
        ([UNREACHABLE_NOTICE], 0),
        ([UNREACHABLE_NOTICE], 0),
    ]


@pytest.mark.parametrize("url", [RECENTLY_ADDED, ALL_MEDIA], ids=["recently-added", "all-media"])
def test_system_album_emptied_by_an_unreachable_source_notifies(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    url: str,
) -> None:
    """System albums resolve from the database too, so they empty and notify the same way.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        url: The system album's path.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg")
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    assert request_list(url) == ([UNREACHABLE_NOTICE], 0)


def test_album_of_a_folder_member_emptied_notifies(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A standard album whose only member is a folder, its Source disconnected: one notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "사진/a.jpg", "사진/b.jpg", "c.jpg")
    photos = _album(library_db, "사진", [Folder(f"{source.local_dir}/사진")])  # "photos"
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    assert request_list(photos) == ([UNREACHABLE_NOTICE], 0)


def test_album_whose_files_were_deleted_from_disk_notifies(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """The records stay after the files go (PRD §7.9): the album opens empty and notifies.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg")
    trip = _album(library_db, "Trip", _members(library_db))
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "b.jpg").unlink()
    _in_media_window(kodi)

    assert request_list(trip) == ([UNREACHABLE_NOTICE], 0)


def test_emptied_album_of_a_network_source_shows_both_notices_without_credentials(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A disconnected SMB Source with ``user:pw@`` in its path: the browse notice, then this one.

    Neither the notices nor any log line of the request carry the credentials.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    kodi.disconnect(source.path)
    _in_media_window(kodi)
    kodi.log.clear()

    notified = request_list(ALL_MEDIA)

    leaked = [message for message, _ in kodi.log if "user:pw" in message]
    assert (notified, leaked) == (([BROWSE_NOTICE, UNREACHABLE_NOTICE], 0), [])


def test_limit_does_not_hide_the_notice_of_an_emptied_album(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """``limit=1`` on the first page of an emptied album still notifies (the album is empty).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg")
    trip = _album(library_db, "Trip", _members(library_db))
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    assert request_list(trip + "&limit=1&offset=0") == ([UNREACHABLE_NOTICE], 0)


# --- no notice, no window query -----------------------------------------------------------------


@pytest.mark.parametrize("media", [True, False], ids=["media-window", "home"])
def test_album_with_pictures_shows_no_notice_and_does_not_query_the_window(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    media: bool,
) -> None:
    """One of two pictures gone: the album shows the other, silently, at no window cost.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        media: The value of ``Window.IsMedia``.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg")
    trip = _album(library_db, "Trip", _members(library_db))
    (source.local_dir / "a.jpg").unlink()
    _in_media_window(kodi, media)

    assert (request_list(trip), kodi.condition_queries) == (([], 1), [])


@pytest.mark.parametrize("media", [True, False], ids=["media-window", "home"])
def test_album_empty_in_the_database_shows_no_notice_and_does_not_query_the_window(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    media: bool,
) -> None:
    """An album without members counts 0: the album list window notifies for it, not the route.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        media: The value of ``Window.IsMedia``.
    """
    _scanned(make_source, jpeg_bytes, "a.jpg")
    empty = f"/v1/albums?id={empty_standard_album(library_db, 'Empty')}"
    _in_media_window(kodi, media)

    assert (request_list(empty), kodi.condition_queries) == (([], 0), [])


def test_system_album_of_an_empty_library_shows_no_notice(
    kodi: fakekodi.State, request_list: Requester
) -> None:
    """No pictures registered at all: All media counts 0 and opens silently.

    Args:
        kodi: The fake Kodi state.
        request_list: Invokes the plug-in.
    """
    _in_media_window(kodi)

    assert (request_list(ALL_MEDIA), kodi.condition_queries) == (([], 0), [])


def test_unknown_album_shows_no_notice(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A public ID no album has is a successful empty list (external-lookup §3), without notice.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned(make_source, jpeg_bytes, "a.jpg")
    _in_media_window(kodi)

    url = "/v1/albums?id=00000000-0000-4000-8000-000000000000"
    assert (request_list(url), kodi.condition_queries) == (([], 0), [])


@pytest.mark.parametrize(
    ("names", "query"),
    [
        (("a.jpg",), "&offset=1"),
        (("a.jpg", "b.jpg"), "&limit=2&offset=2"),
        (("a.jpg", "b.jpg"), "&offset=5"),
    ],
    ids=["second-of-one", "next-page", "far-beyond"],
)
def test_page_beyond_the_last_shows_no_notice_and_does_not_query_the_window(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    names: tuple[str, ...],
    query: str,
) -> None:
    """Reachable pictures only: a page after them is empty because of the paging, not the album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        names: The pictures of the album.
        query: The paging parameters.
    """
    _scanned(make_source, jpeg_bytes, *names)
    trip = _album(library_db, "Trip", _members(library_db))
    _in_media_window(kodi)

    assert (request_list(trip + query), kodi.condition_queries) == (([], 0), [])


def test_invalid_limit_on_an_emptied_album_shows_no_notice(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """``limit=0`` is an invalid page: an empty list with a warning, nothing about Sources.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg")
    trip = _album(library_db, "Trip", _members(library_db))
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    assert (request_list(trip + "&limit=0"), kodi.condition_queries) == (([], 0), [])


@pytest.mark.parametrize(
    "url",
    [
        "/v1/dates?year=2023",
        "/v1/lastfolders?name=Trip",
        "/v1/albums?id=system.all-albums",
        "/v1/albums?id=system.albums-by-years",
        "/v1/albums",
    ],
    ids=["year", "last-folder", "album-list", "years-node", "album-nodes"],
)
def test_other_routes_emptied_by_an_unreachable_source_show_no_notice(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    url: str,
) -> None:
    """Only an opened album notifies: other picture lists of the same Source stay silent.

    The picture is scanned at the fixed clock (2023-11-14 UTC): the year 2023 lists it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        url: The path below ``plugin://script.picturelib``.
    """
    source = _scanned(make_source, jpeg_bytes, "Trip/a.jpg")
    kodi.disconnect(source.path)
    _in_media_window(kodi)

    notified, _ = request_list(url)

    assert (notified, kodi.condition_queries) == ([], [])
