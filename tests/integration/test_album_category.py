"""Tests for the category an opened album gives its directory (Tier 2, 2026-11-18).

Kodi labels a plugin directory with the add-on's name (``CPluginDirectory::GetDirectory``), so
Estuary's top bar showed "Pictures / PictureLib" for every album. ``/v1/albums?id=`` sets the
directory's category (``xbmcplugin.setPluginCategory``) to the album's display name, as the album
list shows it; Estuary prints it after the add-on's name (``Container.PluginCategory``). Kodi copies
the category with the directory, so it must be set before ``endOfDirectory``. Other routes, and an
album that does not exist, set none.

Every test invokes the plug-in the way Kodi does (``default.py`` with ``sys.argv``) and reads the
calls the fake ``xbmcplugin`` recorded. The library is the real SQLite file of the fake
``addon_data``. Every expected name is a hand-written literal from ``en_gb/strings.po``.
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Callable, List, cast
from urllib.parse import quote

import fakekodi
import pytest
from fakekodi import PluginCall, Source
from picturelib import entry
from picturelib.domain.albums import Picture
from picturelib.library import albums
from picturelib.library.scan import scan
from picturelib.storage import db

HANDLE = 7
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]
Requester = Callable[[str], List[PluginCall]]


@pytest.fixture
def request_list(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Requester:
    """Give the test a function that invokes the plug-in for a URL, as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``request_list(path_and_query)`` below ``plugin://script.picturelib``, giving every
        ``xbmcplugin`` call of that invocation, in order.
    """

    def request(url: str) -> list[PluginCall]:
        """Invoke ``default.py`` for one URL.

        Args:
            url: The path and query, such as ``/v1/albums?id=system.all-media``.

        Returns:
            The plug-in calls.
        """
        kodi.plugin_calls.clear()
        path, _, query = ("plugin://script.picturelib" + url).partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        entry.run_default()
        return list(kodi.plugin_calls)

    return request


def _categories(calls: list[PluginCall]) -> list[object]:
    """List the categories set.

    Args:
        calls: The plug-in calls of one invocation.

    Returns:
        The ``category`` of each ``setPluginCategory`` call, in order.
    """
    return [call.args["category"] for call in calls if call.function == "setPluginCategory"]


def _succeeded(calls: list[PluginCall]) -> list[object]:
    """List the results the directory was ended with.

    Args:
        calls: The plug-in calls of one invocation.

    Returns:
        The ``succeeded`` of each ``endOfDirectory`` call.
    """
    return [call.args["succeeded"] for call in calls if call.function == "endOfDirectory"]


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


@pytest.mark.parametrize(
    ("public_id", "name"),
    [
        ("system.all-pictures", "All pictures"),
        ("system.all-videos", "All video clips"),
        ("system.all-media", "All pictures and video clips"),
        ("system.recently-added", "Recently added pictures"),
        ("system.random", "Random pictures"),
    ],
)
def test_system_album_category_is_its_localized_name(
    request_list: Requester, public_id: str, name: str
) -> None:
    """Each system album's directory is named as the album list names it.

    Args:
        request_list: Invokes the plug-in.
        public_id: The system album.
        name: Its English name (#30200-#30204).
    """
    calls = request_list(f"/v1/albums?id={public_id}")

    assert (_categories(calls), _succeeded(calls)) == ([name], [True])


def test_user_album_category_is_its_own_name(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A standard album's directory carries the name the user gave it, Korean included.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned(make_source, jpeg_bytes, "a.jpg")
    (picture,) = library_db.execute("SELECT id, identity_key FROM picture").fetchall()
    member = Picture(int(picture[0]), str(picture[1]))
    trip = albums.save_standard(library_db, None, "가족 여행", None, [member]).public_id

    calls = request_list(f"/v1/albums?id={trip}")

    assert (_categories(calls), _succeeded(calls)) == (["가족 여행"], [True])


def test_category_is_set_before_the_directory_ends(request_list: Requester) -> None:
    """Kodi takes the category with the directory: it is set once, before ``endOfDirectory``.

    Args:
        request_list: Invokes the plug-in.
    """
    functions = [call.function for call in request_list("/v1/albums?id=system.random")]

    assert functions.count("setPluginCategory") == 1
    assert functions.index("setPluginCategory") < functions.index("endOfDirectory")


@pytest.mark.parametrize("paging", ["&offset=1", "&limit=1&offset=100"], ids=["next", "beyond"])
def test_later_page_of_an_album_still_has_its_category(
    make_source: SourceBuilder, jpeg_bytes: JpegBuilder, request_list: Requester, paging: str
) -> None:
    """A page after the first (skins and callers page with ``offset``) is named the same.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        paging: The paging parameters.
    """
    _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg")

    calls = request_list(f"/v1/albums?id=system.all-pictures{paging}")

    assert _categories(calls) == ["All pictures"]


def test_unknown_album_sets_no_category(request_list: Requester) -> None:
    """An ID no album has is a successful empty list without a category (external-lookup §3).

    Args:
        request_list: Invokes the plug-in.
    """
    calls = request_list(f"/v1/albums?id={UNKNOWN_ID}")

    assert (_categories(calls), _succeeded(calls)) == ([], [True])


def test_album_with_a_malformed_public_id_sets_no_category(
    library_db: sqlite3.Connection, request_list: Requester
) -> None:
    """A user album whose public ID is not a lower-case UUID is skipped like an unknown one.

    The album list does not show it (data-model §5), so its directory is not named after it.

    Args:
        library_db: A library connection.
        request_list: Invokes the plug-in.
    """
    with db.transaction(library_db):
        library_db.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES ('trip', 'standard', 'Bad', 'bad', '2024-01-01 00:00:00',"
            " '2024-01-01 00:00:00')"
        )

    calls = request_list("/v1/albums?id=trip")

    assert (_categories(calls), _succeeded(calls)) == ([], [True])


def test_album_with_an_invalid_limit_sets_no_category(request_list: Requester) -> None:
    """An invalid page is checked before any query (external-lookup §3): no album is read.

    Args:
        request_list: Invokes the plug-in.
    """
    calls = request_list("/v1/albums?id=system.random&limit=0")

    assert (_categories(calls), _succeeded(calls)) == ([], [True])


@pytest.mark.parametrize(
    "url",
    [
        "/v1/",
        "/v1/albums",
        "/v1/albums?id=system.all-albums",
        "/v1/albums?id=system.system-albums",
        "/v1/albums?id=system.user-albums",
        "/v1/albums?id=system.recently-added-albums",
        "/v1/albums?id=system.random-albums",
        "/v1/albums?id=system.albums-by-years",
        "/v1/albums?id=system.albums-by-places",
        "/v1/folders",
        "/v1/dates",
        "/v1/lastfolders",
        "/v1/dates?year=2024",
        "/v1/places",
    ],
    ids=[
        "entry-points",
        "album-nodes",
        "all-albums-node",
        "system-albums-node",
        "user-albums-node",
        "recently-added-albums-node",
        "random-albums-node",
        "years-node",
        "places-node",
        "folders",
        "dates",
        "last-folders",
        "year",
        "places",
    ],
)
def test_other_routes_set_no_category(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    url: str,
) -> None:
    """Only an opened album names its directory; the album list itself and the rest do not.

    The picture is scanned on 2024-06-01, so the year 2024 lists it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        url: The path below ``plugin://script.picturelib``.
    """
    kodi.set_time(1717243200.0)  # 2024-06-01 12:00:00 UTC: the same day in every time zone
    _scanned(make_source, jpeg_bytes, "Trip/a.jpg")

    calls = request_list(url)

    assert (_categories(calls), _succeeded(calls)) == ([], [True])


def test_folder_route_sets_no_category(
    make_source: SourceBuilder, jpeg_bytes: JpegBuilder, request_list: Requester
) -> None:
    """A folder opened by ``path`` sets no category either, though it lists its pictures.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    source = _scanned(make_source, jpeg_bytes, "Trip/a.jpg")

    calls = request_list(f"/v1/folders?path={quote(f'{source.local_dir}/Trip', safe='')}")

    added = [call for call in calls if call.function == "addDirectoryItems"]
    assert [len(cast("list[object]", call.args["items"])) for call in added] == [1]
    assert (_categories(calls), _succeeded(calls)) == ([], [True])
