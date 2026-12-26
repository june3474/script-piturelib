"""Contract tests of the external lookup v1 (tasks T066, contracts/external-lookup.md).

Every test invokes the plug-in the way Kodi does (``default.py`` with ``sys.argv = [URL, handle,
"?query"]``) and reads what it sent to the fake ``xbmcplugin``: the items, the content type and
the one ``endOfDirectory``. The library is the real SQLite file in the fake ``addon_data``; the
pictures are records over files of fake Sources, so the validity check (PRD §7.9) lists real
folders. Expected labels, paths and properties are hand-written literals.

Sections follow the contract: §1 base rules and validity scope, §2 paths and sort orders, §1/§2
paging, §3 errors, §4 folder and picture items, §5 the ``PictureLib.LibraryVersion`` signal, §7
the credential rule.
"""

from __future__ import annotations

import re
import sqlite3
import sys
import time
import unicodedata
from typing import (
    Callable,
    Collection,
    Dict,
    Iterator,
    Mapping,
    NamedTuple,
    Sequence,
    Tuple,
    cast,
)
from urllib.parse import parse_qsl, quote, quote_plus, urlsplit

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from integration.library_builder import (
    add,
    add_records,
    empty_standard_album,
    record,
    smart_album,
    smart_query,
    user_album,
)
from picturelib import entry
from picturelib.domain.albums import Folder, FolderCache, Member, MemberAlbum, Picture
from picturelib.domain.smart import Condition
from picturelib.kodi import session
from picturelib.library import albums
from picturelib.library.scan import scan
from picturelib.storage import albums as album_repo
from picturelib.storage import db, readmodels

BASE = "plugin://script.picturelib"
HANDLE = 9
PROPERTIES = (
    "picturelib.kind",
    "picturelib.count",
    "picturelib.public_id",
    "picturelib.album_type",
    "picturelib.folder_path",
    "picturelib.node",
    "picturelib.media_type",
    "picturelib.added_at",
    "picturelib.date",
    "picturelib.year",
    "picturelib.taken_at",
    "picturelib.last_folder",
    # The folder levels of a picture item (§4, 1.3.0): listed so that _props reads them and every
    # full property comparison below covers them.
    "picturelib.folder1",
    "picturelib.folder2",
    "picturelib.folder3",
    "picturelib.folder4",
    "picturelib.folder5",
    "picturelib.country",
    "picturelib.city",
    "picturelib.latitude",
    "picturelib.longitude",
)
CREDENTIALS = re.compile(r"//[^/]*@")
SEOUL = "서울"  # "Seoul", precomposed Hangul (NFC)
SEOUL_NFD = unicodedata.normalize("NFD", SEOUL)
SAJIN = "사진"  # "photo"
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN)
KOREA = "대한민국"  # "Republic of Korea"
BUSAN = "부산"  # "Busan"; U+BD80 sorts before 서 U+C11C
LOCATION_MODES = [(False, True), (False, False), (True, False)]
LOCATION_MODE_IDS = ["off", "off-geocode-off", "coordinates-only"]

SourceBuilder = Callable[..., Source]
Fields = Mapping[str, object]


class Entry(NamedTuple):
    """One directory item the plug-in sent.

    Attributes:
        label: The item's label.
        url: The URL passed with the item.
        is_folder: Whether it was added as a folder.
        item: The list item itself.
    """

    label: str
    url: str
    is_folder: bool
    item: xbmcgui.ListItem


class Listing(NamedTuple):
    """What one plug-in invocation sent to Kodi.

    Attributes:
        succeeded: The ``succeeded`` of the one ``endOfDirectory``.
        content: The content types set, in order.
        entries: The items, in order.
    """

    succeeded: bool
    content: list[str]
    entries: list[Entry]


Get = Callable[[str], Listing]


def _listing(kodi: fakekodi.State) -> Listing:
    """Read the directory of one invocation from the recorded plug-in calls.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The listing.
    """
    ends = [call.args for call in kodi.plugin_calls if call.function == "endOfDirectory"]
    assert len(ends) == 1, f"endOfDirectory called {len(ends)} times"
    assert ends[0]["handle"] == HANDLE
    content = [str(c.args["content"]) for c in kodi.plugin_calls if c.function == "setContent"]
    entries: list[Entry] = []
    for call in kodi.plugin_calls:
        if call.function == "addDirectoryItems":
            added = cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"])
        elif call.function == "addDirectoryItem":
            added = [
                (
                    str(call.args["url"]),
                    cast(xbmcgui.ListItem, call.args["listitem"]),
                    bool(call.args["isFolder"]),
                )
            ]
        else:
            continue
        entries += [Entry(item.getLabel(), url, folder, item) for url, item, folder in added]
    return Listing(bool(ends[0]["succeeded"]), content, entries)


@pytest.fixture
def get(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Get:
    """Give the test a function that requests a plug-in URL as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``get(url)``: ``url`` is a full ``plugin://`` URL or a path below :data:`BASE`.
    """

    def request(url: str) -> Listing:
        """Invoke ``default.py`` for one URL and read what it listed.

        Args:
            url: The URL, or its part after :data:`BASE`.

        Returns:
            The listing.
        """
        full = url if url.startswith("plugin://") else BASE + url
        path, _, query = full.partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        kodi.plugin_calls.clear()
        entry.run_default()
        return _listing(kodi)

    return request


STANDARD_IDS: list[int] = []
"""The pictures every ``standard`` album resolves to, in album order; set by the test."""


@pytest.fixture(autouse=True)
def _no_standard_ids() -> Iterator[None]:
    """Start and end every test with an empty :data:`STANDARD_IDS`.

    Yields:
        Nothing.
    """
    STANDARD_IDS.clear()
    yield
    STANDARD_IDS.clear()


@pytest.fixture
def user_albums(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register ``standard`` albums for the test only (the album repository arrives with US3).

    Every standard album resolves to :data:`STANDARD_IDS` and counts 7 results.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(albums, "_RESOLVERS", dict(albums._RESOLVERS))
    monkeypatch.setattr(readmodels, "_RESULT_COUNTS", dict(readmodels._RESULT_COUNTS))
    albums.register_resolver("standard", lambda conn, roots, album, rng: list(STANDARD_IDS))
    readmodels.register_result_count("standard", lambda conn, roots, album, count: 7)


def _root(source: Source) -> str:
    """Give the identity key of a fixture Source's root.

    Args:
        source: The Source.

    Returns:
        ``smb://nas/<name>`` for an SMB Source, else its local folder; in NFC, as identity keys
        are (research R6).
    """
    if source.path.startswith("smb://"):
        return unicodedata.normalize("NFC", f"smb://{fakekodi.SMB_HOST}/{source.name}")
    return unicodedata.normalize("NFC", str(source.local_dir))


def _library(
    conn: sqlite3.Connection,
    make_source: SourceBuilder,
    files: Mapping[str, Fields],
    **source: object,
) -> tuple[Source, str, dict[str, int]]:
    """Create a Source with files and register a record for each.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        files: Relative path in disk notation (NFD allowed) to the record fields to set.
        **source: ``kind``, ``credentials`` and ``name`` for the Source builder.

    Returns:
        The Source, its root's identity key, and the record IDs by relative path.
    """
    made = make_source({rel: b"x" for rel in files}, **source)
    root = _root(made)
    records = [
        record(unicodedata.normalize("NFC", f"{root}/{rel}"), root, rel_path=rel, **fields)
        for rel, fields in files.items()
    ]
    by_key = add(conn, *records)
    ids = {rel: by_key[unicodedata.normalize("NFC", f"{root}/{rel}")] for rel in files}
    return made, root, ids


def _props(item: xbmcgui.ListItem) -> dict[str, str]:
    """Read the contract properties an item has.

    Args:
        item: The list item.

    Returns:
        Every property of :data:`PROPERTIES` that is set, by name.
    """
    return {name: item.getProperty(name) for name in PROPERTIES if item.getProperty(name)}


def _decoded(url: str) -> tuple[str, dict[str, str]]:
    """Split a plug-in URL into its path and its decoded query.

    Args:
        url: The URL.

    Returns:
        The URL without the query, and the query parameters (blank values kept).
    """
    parts = urlsplit(url)
    path = f"{parts.scheme}://{parts.netloc}{parts.path}"
    return path, dict(parse_qsl(parts.query, keep_blank_values=True))


def _folder(found: Entry) -> tuple[str, tuple[str, dict[str, str]], dict[str, str], str]:
    """Describe a folder entry.

    Args:
        found: The entry.

    Returns:
        Label, decoded URL, contract properties and ``thumb`` art.
    """
    assert found.is_folder
    return found.label, _decoded(found.url), _props(found.item), found.item.getArt("thumb")


def _labels(listing: Listing) -> list[str]:
    """List the labels of a successful listing.

    Args:
        listing: The listing.

    Returns:
        The labels, in order.
    """
    assert listing.succeeded
    return [found.label for found in listing.entries]


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning-level log lines.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


def _picture_count(conn: sqlite3.Connection) -> int:
    """Count the picture records.

    Args:
        conn: A library connection.

    Returns:
        The count.
    """
    return int(conn.execute("SELECT count(*) FROM picture").fetchone()[0])


def _by_label(listing: Listing, label: str) -> Entry:
    """Find the entry with a label.

    Args:
        listing: The listing.
        label: The label.

    Returns:
        The one entry with that label.
    """
    (found,) = [e for e in listing.entries if e.label == label]
    return found


def _set_location(kodi: fakekodi.State, enabled: bool, geocode: bool) -> None:
    """Set the two location settings.

    Args:
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    kodi.settings["location_enabled"] = enabled
    kodi.settings["location_geocode"] = geocode


def _define_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with one picture Source per path.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths, as Kodi writes them; none leaves no Source.
    """
    sources = "".join(
        f"<source><name>s{index}</name><path>{path}</path></source>"
        for index, path in enumerate(paths)
    )
    text = f"<sources><pictures>{sources}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


INNER_ADDED = "2025-06-01 00:00:00"  # when the inner Source of :func:`_nested` was added


def _nested(
    conn: sqlite3.Connection,
    make_source: SourceBuilder,
    kodi: fakekodi.State,
    files: Mapping[str, Fields],
) -> tuple[Source, str]:
    """Create Source ``Photos`` and Source ``Photos/Trip`` inside it, with records as a scan makes.

    Every file gets a record of ``Photos``; a file below ``Trip/`` also gets one of ``Trip``. The
    inner Source was added later: its records come after all outer ones (larger IDs) and were added
    at :data:`INNER_ADDED`.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        kodi: The fake Kodi state.
        files: Path below ``Photos`` to the record fields to set.

    Returns:
        The outer Source and its root's identity key.
    """
    outer = make_source({rel: b"x" for rel in files}, name="Photos")
    root = _root(outer)
    _define_sources(kodi, outer.path, f"{outer.local_dir}/Trip/")
    records = [
        record(f"{root}/{rel}", root, rel_path=rel, **fields) for rel, fields in files.items()
    ]
    records += [
        record(f"{root}/{rel}", f"{root}/Trip", **{**fields, "added_at": INNER_ADDED})
        for rel, fields in files.items()
        if rel.startswith("Trip/")
    ]
    add_records(conn, *records)
    return outer, root


# --- §2 /v1/: entry points -------------------------------------------------------------------


def test_root_lists_the_five_entry_points_in_fixed_order(get: Get) -> None:
    """``/v1/`` lists Albums, Folders, Last folders, Dates and Places, each a folder.

    Args:
        get: The request function.
    """
    listing = get("/v1/")

    assert listing.succeeded
    assert listing.content == ["images"]
    assert [(e.label, e.url, e.is_folder) for e in listing.entries] == [
        ("Albums", f"{BASE}/v1/albums", True),
        ("Folders", f"{BASE}/v1/folders", True),
        ("Last folders", f"{BASE}/v1/lastfolders", True),
        ("Dates", f"{BASE}/v1/dates", True),
        ("Places", f"{BASE}/v1/places", True),
    ]


@pytest.mark.parametrize(("enabled", "geocode"), LOCATION_MODES, ids=LOCATION_MODE_IDS)
def test_root_leaves_out_places_unless_places_are_shown(
    get: Get, kodi: fakekodi.State, enabled: bool, geocode: bool
) -> None:
    """With locations off, or without the country/city conversion, Places is not an entry point.

    Args:
        get: The request function.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    _set_location(kodi, enabled, geocode)

    assert _labels(get("/v1/")) == ["Albums", "Folders", "Last folders", "Dates"]


@pytest.mark.parametrize(
    "query", ["", f"?country={KOREA}", f"?country={KOREA}&city={SEOUL}", f"?country={KOREA}&city="]
)
@pytest.mark.parametrize(("enabled", "geocode"), LOCATION_MODES, ids=LOCATION_MODE_IDS)
def test_places_is_an_empty_successful_list_unless_places_are_shown(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    enabled: bool,
    geocode: bool,
    query: str,
) -> None:
    """Hidden places (PRD §7.14) list nothing, yet successfully, even if records have them.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
        query: The ``/v1/places`` query.
    """
    _library(library_db, make_source, {"a.jpg": {"country": KOREA, "city": SEOUL}, "b.jpg": {}})
    _set_location(kodi, enabled, geocode)

    listing = get("/v1/places" + query)

    assert (listing.succeeded, listing.entries) == (True, [])


# --- §2 /v1/albums ---------------------------------------------------------------------------


# --- §2 /v1/albums: album nodes and their lists (PRD §7.6.1) ----------------------------------
# Three pictures: a.jpg (2024, Seoul), b.jpg (2023, Tokyo), c.mp4 (added 2024-01-01, no place):
# two years, two cities. Three user albums created in January, March and February.

NODE_FILES: dict[str, Fields] = {
    "a.jpg": {"taken_at": "2024-05-01 00:00:00", "country": KOREA, "city": SEOUL},
    "b.jpg": {"taken_at": "2023-05-01 00:00:00", "country": "Japan", "city": "Tokyo"},
    "c.mp4": {},
}
Shown = Tuple[str, Tuple[str, Dict[str, str]], Dict[str, str], bool]


def _node_library(conn: sqlite3.Connection, make_source: SourceBuilder) -> dict[str, str]:
    """Register :data:`NODE_FILES` and three user albums created at different times.

    Args:
        conn: A library connection.
        make_source: The Source builder.

    Returns:
        The public IDs by album name.
    """
    _library(conn, make_source, NODE_FILES)
    return {
        "Album 10": user_album(conn, "Album 10", created_at="2024-01-01 00:00:00"),
        "가족 여행": user_album(
            conn, "가족 여행", created_at="2024-03-01 00:00:00"
        ),  # "family trip"
        "Album 2": user_album(conn, "Album 2", created_at="2024-02-01 00:00:00"),
    }


def _node(label: str, public_id: str, count: str) -> Shown:
    """Describe the node entry expected: opened by ``albums?id=``, with no ``picturelib.node``.

    Args:
        label: Its English name.
        public_id: Its public ID.
        count: Its ``picturelib.count``.

    Returns:
        Label, decoded URL, contract properties and whether it is a folder.
    """
    properties = {
        "picturelib.kind": "node",
        "picturelib.public_id": public_id,
        "picturelib.count": count,
    }
    return label, (f"{BASE}/v1/albums", {"id": public_id}), properties, True


def _album(label: str, public_id: str, album_type: str, count: str) -> Shown:
    """Describe the album entry expected.

    Args:
        label: Its name.
        public_id: Its public ID.
        album_type: ``system`` or ``standard``.
        count: Its ``picturelib.count``.

    Returns:
        Label, decoded URL, contract properties and whether it is a folder.
    """
    properties = {
        "picturelib.kind": "album",
        "picturelib.count": count,
        "picturelib.public_id": public_id,
        "picturelib.album_type": album_type,
    }
    return label, (f"{BASE}/v1/albums", {"id": public_id}), properties, True


def _shown(listing: Listing) -> list[Shown]:
    """Describe the entries of a successful listing.

    Args:
        listing: The listing.

    Returns:
        Label, decoded URL, contract properties and folder flag of each entry, in order.
    """
    assert (listing.succeeded, listing.content) == (True, ["images"])
    return [(e.label, _decoded(e.url), _props(e.item), e.is_folder) for e in listing.entries]


SYSTEM_ALBUMS = [
    _album("All pictures", "system.all-pictures", "system", "2"),
    _album("All video clips", "system.all-videos", "system", "1"),
    _album("All pictures and video clips", "system.all-media", "system", "3"),
    _album("Recently added pictures", "system.recently-added", "system", "2"),
    _album("Random pictures", "system.random", "system", "2"),
]
SYSTEM_NODES = [
    _node("Recently added albums", "system.recently-added-albums", "3"),
    _node("Random albums", "system.random-albums", "3"),
    _node("Albums by years", "system.albums-by-years", "2"),
    _node("Albums by places", "system.albums-by-places", "2"),
]


@pytest.mark.usefixtures("user_albums")
def test_albums_root_lists_the_seven_album_nodes_then_the_user_albums_by_name(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """The nodes in fixed order, then every user album naturally by name; no system album.

    Each node counts what its list shows: albums, years or cities, never pictures. All: nine
    system items and three user albums; System: five albums and four nodes.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    ids = _node_library(library_db, make_source)

    listing = get("/v1/albums")

    assert _shown(listing) == [
        _node("All albums", "system.all-albums", "12"),
        _node("System albums", "system.system-albums", "9"),
        _node("User albums", "system.user-albums", "3"),
        _node("Recently added albums", "system.recently-added-albums", "3"),
        _node("Random albums", "system.random-albums", "3"),
        _node("Albums by years", "system.albums-by-years", "2"),
        _node("Albums by places", "system.albums-by-places", "2"),
        # The user albums come after the nodes, so one request of the root shows them all.
        _album("Album 2", ids["Album 2"], "standard", "7"),
        _album("Album 10", ids["Album 10"], "standard", "7"),
        _album("가족 여행", ids["가족 여행"], "standard", "7"),
    ]
    # Nodes have no art; the user albums' art is checked in the next test.
    assert [e.item.getArt("thumb") for e in listing.entries[:7]] == [""] * 7


def test_albums_root_shows_standard_smart_and_empty_albums_as_the_user_albums_node_does(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Saved albums of both types, by name, each with its URL, properties, count and poster.

    Breaks if the root leaves out a type or an empty album, or orders or draws them its own way.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, ids = _library(library_db, make_source, {"a.jpg": {}, "b.jpg": {}})
    smart = smart_album(library_db, "Album 10", smart_query())
    family = empty_standard_album(library_db, "가족 여행")
    members = [_picture(root, ids, "b.jpg")]
    two = albums.save_standard(library_db, None, "Album 2", None, members).public_id

    listing = get("/v1/albums")

    user = listing.entries[7:]
    assert _shown(listing)[7:] == [
        _album("Album 2", two, "standard", "1"),
        _album("Album 10", smart, "smart", "2"),
        _album("가족 여행", family, "standard", "0"),
    ]
    first, second = f"{source.local_dir}/a.jpg", f"{source.local_dir}/b.jpg"
    art = [tuple(e.item.getArt(name) for name in ("thumb", "poster", "fanart")) for e in user]
    assert art == [(second,) * 3, (first,) * 3, ("",) * 3]
    assert _shown(listing)[7:] == _shown(get("/v1/albums?id=system.user-albums"))


def test_albums_root_without_user_albums_lists_the_nodes_only(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """No user album: the seven nodes and nothing after them, no system album either.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _library(library_db, make_source, NODE_FILES)

    assert _shown(get("/v1/albums")) == [
        _node("All albums", "system.all-albums", "9"),
        _node("System albums", "system.system-albums", "9"),
        _node("User albums", "system.user-albums", "0"),
        _node("Recently added albums", "system.recently-added-albums", "0"),
        _node("Random albums", "system.random-albums", "0"),
        _node("Albums by years", "system.albums-by-years", "2"),
        _node("Albums by places", "system.albums-by-places", "2"),
    ]


@pytest.mark.parametrize("query", ["limit=1", "offset=5", "limit=abc"])
@pytest.mark.usefixtures("user_albums")
def test_albums_root_ignores_limit_and_offset(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    query: str,
) -> None:
    """The root is a list of folders alone: it has no pages, and no value of theirs is invalid.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        query: The paging parameter.
    """
    _node_library(library_db, make_source)

    labels = _labels(get(f"/v1/albums?{query}"))

    assert (len(labels), labels[7:]) == (10, ["Album 2", "Album 10", "가족 여행"])
    assert _warnings(kodi) == []


@pytest.mark.parametrize(("enabled", "geocode"), LOCATION_MODES, ids=LOCATION_MODE_IDS)
@pytest.mark.usefixtures("user_albums")
def test_albums_root_and_system_items_leave_out_places_unless_places_are_shown(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    enabled: bool,
    geocode: bool,
) -> None:
    """Places hidden (PRD §7.14): six nodes, then the user albums; System and All: one node less.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    ids = _node_library(library_db, make_source)
    _set_location(kodi, enabled, geocode)

    root = _shown(get("/v1/albums"))
    system = _shown(get("/v1/albums?id=system.system-albums"))

    assert root == [
        _node("All albums", "system.all-albums", "11"),
        _node("System albums", "system.system-albums", "8"),
        _node("User albums", "system.user-albums", "3"),
        _node("Recently added albums", "system.recently-added-albums", "3"),
        _node("Random albums", "system.random-albums", "3"),
        _node("Albums by years", "system.albums-by-years", "2"),
        # The user albums follow the last shown node: hiding places hides no album.
        _album("Album 2", ids["Album 2"], "standard", "7"),
        _album("Album 10", ids["Album 10"], "standard", "7"),
        _album("가족 여행", ids["가족 여행"], "standard", "7"),
    ]
    assert system == SYSTEM_ALBUMS + SYSTEM_NODES[:3]


@pytest.mark.usefixtures("user_albums")
def test_system_albums_node_holds_the_system_albums_then_four_nodes_never_all_system_or_user(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Five system albums (PRD §7.6 order), then Recent, Random, Years, Places; no user album.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _node_library(library_db, make_source)

    assert _shown(get("/v1/albums?id=system.system-albums")) == SYSTEM_ALBUMS + SYSTEM_NODES


@pytest.mark.usefixtures("user_albums")
def test_all_albums_node_holds_the_system_items_then_the_user_albums_by_name(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """The system items, then the user albums naturally by name, with §4 properties.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    ids = _node_library(library_db, make_source)

    assert _shown(get("/v1/albums?id=system.all-albums")) == SYSTEM_ALBUMS + SYSTEM_NODES + [
        _album("Album 2", ids["Album 2"], "standard", "7"),
        _album("Album 10", ids["Album 10"], "standard", "7"),
        _album("가족 여행", ids["가족 여행"], "standard", "7"),
    ]


@pytest.mark.usefixtures("user_albums")
def test_user_albums_node_holds_the_user_albums_by_name(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Standard and smart albums alike, naturally by name; no system album and no node.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    ids = _node_library(library_db, make_source)

    assert _shown(get("/v1/albums?id=system.user-albums")) == [
        _album("Album 2", ids["Album 2"], "standard", "7"),
        _album("Album 10", ids["Album 10"], "standard", "7"),
        _album("가족 여행", ids["가족 여행"], "standard", "7"),
    ]


@pytest.mark.parametrize(
    ("count", "expected"),
    [(2, ["가족 여행", "Album 2"]), (100, ["가족 여행", "Album 2", "Album 10"])],
    ids=["two-newest", "fewer-albums-than-the-count"],
)
@pytest.mark.usefixtures("user_albums")
def test_recently_added_albums_node_holds_the_newest_user_albums_up_to_the_count(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    count: int,
    expected: list[str],
) -> None:
    """By creation time, newest first, at most the ``recent_album_count`` setting.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        count: The setting.
        expected: The labels.
    """
    _node_library(library_db, make_source)
    kodi.settings["recent_album_count"] = count

    assert _labels(get("/v1/albums?id=system.recently-added-albums")) == expected


@pytest.mark.parametrize(("count", "expected"), [(2, 2), (100, 3)], ids=["capped", "all"])
@pytest.mark.usefixtures("user_albums")
def test_random_albums_node_holds_user_albums_up_to_the_count(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    count: int,
    expected: int,
) -> None:
    """Some user albums, each once, at most ``random_album_count``; the node counts the same.

    The order is drawn anew on every call (seeded in ``test_album_nodes.py``).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        count: The setting.
        expected: How many albums show.
    """
    _node_library(library_db, make_source)
    kodi.settings["random_album_count"] = count

    labels = _labels(get("/v1/albums?id=system.random-albums"))
    node = _by_label(get("/v1/albums"), "Random albums")

    assert len(labels) == len(set(labels)) == expected
    assert set(labels) <= {"Album 2", "Album 10", "가족 여행"}
    assert node.item.getProperty("picturelib.count") == str(expected)


def test_recently_added_albums_node_expands_only_the_albums_it_shows(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    expansions: list[int],
) -> None:
    """With the count at 1, only the newest standard album is expanded for its count and poster.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        expansions: The expansions recorded.
    """
    _, root, ids = _library(library_db, make_source, {"1.jpg": {}})
    old = _save(library_db, "Old", [_picture(root, ids, "1.jpg")])
    new = _save(library_db, "New", [_picture(root, ids, "1.jpg")])
    library_db.execute(
        "UPDATE album SET created_at = CASE id WHEN ? THEN '2020-01-01 00:00:00'"
        " ELSE '2025-01-01 00:00:00' END WHERE id IN (?, ?)",
        (old, old, new),
    )
    library_db.commit()
    kodi.settings["recent_album_count"] = 1
    expansions.clear()

    listing = get("/v1/albums?id=system.recently-added-albums")

    assert (_labels(listing), expansions) == (["New"], [new])


@pytest.mark.usefixtures("user_albums")
def test_list_beside_an_album_id_is_ignored(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """``id`` and the old ``list`` together: the album's pictures, as ``id`` alone gives them.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _node_library(library_db, make_source)

    listing = get("/v1/albums?list=user&id=system.all-pictures")

    assert _labels(listing) == ["a.jpg", "b.jpg"]
    assert not any(found.is_folder for found in listing.entries)


@pytest.mark.usefixtures("user_albums")
def test_albums_root_items_open_albums_by_their_public_ids(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Every node (by years and by places too) and user album is ``/v1/albums?id=<public id>``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    ids = _node_library(library_db, make_source)

    listing = get("/v1/albums")

    assert [e.url for e in listing.entries] == [
        "plugin://script.picturelib/v1/albums?id=system.all-albums",
        "plugin://script.picturelib/v1/albums?id=system.system-albums",
        "plugin://script.picturelib/v1/albums?id=system.user-albums",
        "plugin://script.picturelib/v1/albums?id=system.recently-added-albums",
        "plugin://script.picturelib/v1/albums?id=system.random-albums",
        "plugin://script.picturelib/v1/albums?id=system.albums-by-years",
        "plugin://script.picturelib/v1/albums?id=system.albums-by-places",
        # The user albums after the nodes open by their UUIDs in the same way.
        f"plugin://script.picturelib/v1/albums?id={ids['Album 2']}",
        f"plugin://script.picturelib/v1/albums?id={ids['Album 10']}",
        f"plugin://script.picturelib/v1/albums?id={ids['가족 여행']}",
    ]
    assert [e.item.getProperty("picturelib.node") for e in listing.entries] == [""] * 10


@pytest.mark.usefixtures("user_albums")
def test_years_node_lists_the_year_folders_as_dates_does(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Albums by years: the years newest first, each opening ``/v1/dates?year=``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _node_library(library_db, make_source)

    found = _shown(get("/v1/albums?id=system.albums-by-years"))

    assert [(label, url) for label, url, _, _ in found] == [
        ("2024", (f"{BASE}/v1/dates", {"year": "2024"})),
        ("2023", (f"{BASE}/v1/dates", {"year": "2023"})),
    ]
    assert found == _shown(get("/v1/dates"))


@pytest.mark.usefixtures("user_albums")
def test_places_node_lists_the_city_folders_as_places_does(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Albums by places: the cities by name, each opening ``/v1/places?country=&city=``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _node_library(library_db, make_source)

    found = _shown(get("/v1/albums?id=system.albums-by-places"))

    assert [(label, url) for label, url, _, _ in found] == [
        ("Tokyo", (f"{BASE}/v1/places", {"country": "Japan", "city": "Tokyo"})),
        (SEOUL, (f"{BASE}/v1/places", {"country": KOREA, "city": SEOUL})),
    ]
    assert found == _shown(get("/v1/places"))


@pytest.mark.parametrize(("enabled", "geocode"), LOCATION_MODES, ids=LOCATION_MODE_IDS)
@pytest.mark.usefixtures("user_albums")
def test_places_node_is_empty_without_a_warning_while_places_are_hidden(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    enabled: bool,
    geocode: bool,
) -> None:
    """Hidden places (PRD §7.14): an empty successful list, as ``/v1/places`` gives, not an error.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    _node_library(library_db, make_source)
    _set_location(kodi, enabled, geocode)

    listing = get("/v1/albums?id=system.albums-by-places")

    assert (listing.succeeded, listing.entries, listing.content) == (True, [], ["images"])
    assert _warnings(kodi) == []


@pytest.mark.parametrize(
    "extra",
    [
        "limit=1",
        "offset=5",
        "limit=abc",
        "year=2024",
        f"country={quote(KOREA)}&city={quote(SEOUL)}",
        "list=user",
    ],
    ids=["limit", "offset", "invalid-limit", "year", "city", "list"],
)
@pytest.mark.parametrize(
    ("public_id", "count"),
    [
        ("system.all-albums", 12),
        ("system.system-albums", 9),
        ("system.user-albums", 3),
        ("system.recently-added-albums", 3),
        ("system.albums-by-years", 2),
        ("system.albums-by-places", 2),
    ],
)
@pytest.mark.usefixtures("user_albums")
def test_node_ids_ignore_every_other_parameter(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    public_id: str,
    count: int,
    extra: str,
) -> None:
    """Folder lists have no pages: a node lists all its folders, whatever else the URL says.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        public_id: The node's public ID.
        count: How many folders the node lists.
        extra: The other parameter.
    """
    _node_library(library_db, make_source)
    plain = _shown(get(f"/v1/albums?id={public_id}"))

    found = _shown(get(f"/v1/albums?id={public_id}&{extra}"))

    assert (len(found), found) == (count, plain)
    assert _warnings(kodi) == []


@pytest.mark.parametrize(
    "value",
    ["all", "system", "bogus", "", "ALL", "'; DROP TABLE picture;--"],
    ids=["all", "system", "unknown", "blank", "upper-case", "sql"],
)
@pytest.mark.usefixtures("user_albums")
def test_list_parameter_is_gone_and_lists_the_albums_root(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    value: str,
) -> None:
    """``list`` is no parameter any more: ignored like any unknown one, so no warning either.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        value: The ``list`` value.
    """
    _node_library(library_db, make_source)

    found = _shown(get(f"/v1/albums?list={quote(value, safe='')}"))

    assert [label for label, _, _, _ in found] == [
        "All albums",
        "System albums",
        "User albums",
        "Recently added albums",
        "Random albums",
        "Albums by years",
        "Albums by places",
        # The root's user albums, whatever ``list`` says.
        "Album 2",
        "Album 10",
        "가족 여행",
    ]
    assert found == _shown(get("/v1/albums"))
    assert _warnings(kodi) == []
    assert _picture_count(library_db) == 3


@pytest.mark.parametrize(
    ("query", "expected"),
    [("&limit=1", ["b.jpg"]), ("&offset=1", ["a.jpg"]), ("&limit=1&offset=2", [])],
    ids=["limit", "offset", "past-the-end"],
)
@pytest.mark.parametrize("album", ["system.recently-added", "user"])
@pytest.mark.usefixtures("user_albums")
def test_album_ids_still_page_their_pictures(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    album: str,
    query: str,
    expected: list[str],
) -> None:
    """Beside the node IDs, an album ID keeps ``limit`` and ``offset``: newest ``b`` first.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        album: A system album's ID, or ``user`` for a user album's UUID.
        query: The paging parameters.
        expected: The labels of the page.
    """
    files: dict[str, Fields] = {
        "a.jpg": {"added_at": "2024-01-01 00:00:00"},
        "b.jpg": {"added_at": "2024-02-01 00:00:00"},
    }
    _, _, ids = _library(library_db, make_source, files)
    STANDARD_IDS.extend([ids["b.jpg"], ids["a.jpg"]])
    public_id = user_album(library_db, "Trip") if album == "user" else album

    assert _labels(get(f"/v1/albums?id={public_id}{query}")) == expected


def test_album_lists_its_pictures_in_album_order_ties_by_natural_path(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """All pictures: newest representative date first; equal dates by natural path order.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _library(
        library_db,
        make_source,
        {
            "b/IMG_10.jpg": {"taken_at": "2024-05-03 11:58:21"},
            "b/IMG_9.jpg": {"taken_at": "2024-05-03 11:58:21"},
            "a/new.jpg": {"taken_at": "2025-01-01 00:00:00"},
            "old.jpg": {},
            "clip.mp4": {"taken_at": "2026-01-01 00:00:00"},
        },
    )

    listing = get("/v1/albums?id=system.all-pictures")

    assert listing.content == ["images"]
    assert _labels(listing) == ["new.jpg", "IMG_9.jpg", "IMG_10.jpg", "old.jpg"]
    assert not any(found.is_folder for found in listing.entries)


@pytest.mark.usefixtures("user_albums")
def test_user_album_keeps_its_own_order(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A user album lists its pictures in the order its resolver gives, not path order.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, _, ids = _library(library_db, make_source, {"a.jpg": {}, "b.jpg": {}, "c.jpg": {}})
    STANDARD_IDS.extend([ids["c.jpg"], ids["a.jpg"], ids["b.jpg"]])
    trip = user_album(library_db, "Trip")

    assert _labels(get(f"/v1/albums?id={trip}")) == ["c.jpg", "a.jpg", "b.jpg"]


def _picture(root: str, ids: Mapping[str, int], rel: str) -> Picture:
    """Give a registered file as a picture member.

    Args:
        root: The Source root's identity key.
        ids: The record IDs by relative path.
        rel: The file's relative path.

    Returns:
        The member.
    """
    return Picture(ids[rel], f"{root}/{rel}")


def test_standard_albums_follow_the_system_albums_by_name_with_database_counts(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Saved standard albums: ``album_type=standard``, natural name order, counts before validity.

    ``b.jpg`` is gone from disk but still counted (§1: ``picturelib.count`` is the database count).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {"a.jpg": {}, "b.jpg": {}, "sub/c.jpg": {}}
    source, root, ids = _library(library_db, make_source, files)
    ten = albums.save_standard(library_db, None, "Album 10", None, [Folder(root)]).public_id
    family = empty_standard_album(library_db, "가족 여행")
    two_members = [_picture(root, ids, "a.jpg"), _picture(root, ids, "a.jpg")]
    two = albums.save_standard(library_db, None, "Album 2", None, two_members).public_id
    (source.local_dir / "b.jpg").unlink()

    listing = get("/v1/albums?id=system.all-albums")

    found = [(e.label, _props(e.item)) for e in listing.entries[9:]]
    assert found == [
        (label, {"picturelib.kind": "album", "picturelib.count": count, **user})
        for label, count, user in [
            ("Album 2", "1", {"picturelib.public_id": two, "picturelib.album_type": "standard"}),
            ("Album 10", "3", {"picturelib.public_id": ten, "picturelib.album_type": "standard"}),
            (
                "가족 여행",
                "0",
                {"picturelib.public_id": family, "picturelib.album_type": "standard"},
            ),
        ]
    ]


def test_standard_album_id_lists_its_final_list_in_album_order(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """``c``, folder ``f`` naturally (``IMG_9``, ``IMG_10``), ``a``; the missing ``x`` is left out.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {
        "a.jpg": {},
        "c.jpg": {},
        "x.jpg": {},
        "f/IMG_10.jpg": {},
        "f/IMG_9.jpg": {},
    }
    source, root, ids = _library(library_db, make_source, files)
    members: list[Member] = [
        _picture(root, ids, "c.jpg"),
        _picture(root, ids, "x.jpg"),
        Folder(f"{root}/f"),
        _picture(root, ids, "a.jpg"),
    ]
    trip = albums.save_standard(library_db, None, "Trip", None, members).public_id
    (source.local_dir / "x.jpg").unlink()

    listing = get(f"/v1/albums?id={trip}")

    assert _labels(listing) == ["c.jpg", "IMG_9.jpg", "IMG_10.jpg", "a.jpg"]


def test_standard_album_id_lists_a_member_added_again_where_the_edit_put_it(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Saved ``[a, 사진]``, then ``a`` removed and added again: the list is ``사진``, ``a``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, root, ids = _library(library_db, make_source, {"a.jpg": {}, "사진.jpg": {}})
    a, photo = _picture(root, ids, "a.jpg"), _picture(root, ids, "사진.jpg")
    trip = albums.save_standard(library_db, None, "Trip", None, [a, photo]).public_id
    albums.save_standard(library_db, trip, "Trip", None, [photo, a])

    listing = get(f"/v1/albums?id={trip}")

    assert _labels(listing) == ["사진.jpg", "a.jpg"]


def test_standard_album_with_an_unreachable_poster_shows_its_first_image(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """FR-025: the designated poster gone from disk, the first image shows; the library keeps it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, ids = _library(library_db, make_source, {"1.jpg": {}, "2.jpg": {}})
    members = [_picture(root, ids, "1.jpg"), _picture(root, ids, "2.jpg")]
    trip = albums.save_standard(library_db, None, "Trip", ids["2.jpg"], members).public_id
    (source.local_dir / "2.jpg").unlink()

    expected = f"{source.local_dir}/1.jpg"
    assert _poster(get("/v1/albums?id=system.all-albums"), "Trip") == (expected, expected)
    row = readmodels.album_row(library_db, trip)
    assert row is not None and row.poster_id == ids["2.jpg"]


# --- §2 /v1/albums?name=: a user album by its name (T265) --------------------------------------

NAMED_FILES: dict[str, Fields] = {"a.jpg": {}, "c.jpg": {}, "f/IMG_10.jpg": {}, "f/IMG_9.jpg": {}}
FAMILY = "Family 가족"  # a standard album's name: Latin letters that have a case, and Hangul
FAMILY_LIST = ["c.jpg", "IMG_9.jpg", "IMG_10.jpg", "a.jpg"]  # members c, folder f (naturally), a
OTHER = "다른 앨범"  # "another album"


def _family_members(root: str, ids: Mapping[str, int]) -> list[Member]:
    """Give the members of the album :data:`FAMILY`: ``c.jpg``, folder ``f``, ``a.jpg``.

    Args:
        root: The Source root's identity key.
        ids: The record IDs by relative path.

    Returns:
        The members, in album order.
    """
    return [_picture(root, ids, "c.jpg"), Folder(f"{root}/f"), _picture(root, ids, "a.jpg")]


def _family(
    conn: sqlite3.Connection, make_source: SourceBuilder
) -> tuple[str, str, dict[str, int]]:
    """Create :data:`NAMED_FILES` and the standard album :data:`FAMILY` over them.

    Args:
        conn: A library connection.
        make_source: The Source builder.

    Returns:
        The album's public ID, the Source root's identity key and the record IDs.
    """
    _, root, ids = _library(conn, make_source, NAMED_FILES)
    public_id = albums.save_standard(conn, None, FAMILY, None, _family_members(root, ids)).public_id
    return public_id, root, ids


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("", FAMILY_LIST),
        ("&limit=2", ["c.jpg", "IMG_9.jpg"]),
        ("&offset=1&limit=2", ["IMG_9.jpg", "IMG_10.jpg"]),
        ("&offset=3&reload=1", ["a.jpg"]),
        ("&offset=4", []),
    ],
    ids=["whole", "limit", "middle", "last-with-reload", "past-the-end"],
)
def test_standard_album_name_lists_exactly_what_its_id_lists(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    page: str,
    expected: list[str],
) -> None:
    """``name=가족 album`` is ``id=<its public ID>``: same items, URLs, properties and pages.

    Breaks if ``name`` is ignored (the node root is listed) or loses ``limit``/``offset``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        page: The paging parameters.
        expected: The labels of the page.
    """
    family, _, _ = _family(library_db, make_source)

    by_name = get(f"/v1/albums?name={quote(FAMILY)}{page}")
    by_id = get(f"/v1/albums?id={family}{page}")

    assert _labels(by_name) == expected
    assert _shown(by_name) == _shown(by_id)


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("", ["a.jpg", "c.jpg", "IMG_9.jpg"]),
        ("&offset=2&limit=5", ["IMG_9.jpg"]),
        ("&offset=3", []),
    ],
    ids=["whole", "page-crossing-the-album-limit", "past-the-album-limit"],
)
def test_smart_album_name_lists_exactly_what_its_id_lists_within_its_limit(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    page: str,
    expected: list[str],
) -> None:
    """A smart album (every file by path, ``limit`` 3) opened by name pages as by ID.

    Breaks if only standard albums are looked up by name, or the smart album's cap is lost.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        page: The paging parameters.
        expected: The labels of the page.
    """
    _library(library_db, make_source, NAMED_FILES)
    smart_id = smart_album(library_db, "스마트 앨범", smart_query(limit=3))

    by_name = get(f"/v1/albums?name={quote('스마트 앨범')}{page}")
    by_id = get(f"/v1/albums?id={smart_id}{page}")

    assert _labels(by_name) == expected
    assert _shown(by_name) == _shown(by_id)


@pytest.mark.parametrize(
    "name",
    [
        "FAMILY 가족",
        "family 가족",
        unicodedata.normalize("NFD", FAMILY),
        "  Family 가족 \t",
        f" {unicodedata.normalize('NFD', 'fAMILY 가족')}\n",
    ],
    ids=["upper-case", "lower-case", "nfd-hangul", "surrounding-whitespace", "all-at-once"],
)
def test_album_name_matches_as_album_names_compare(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get, name: str
) -> None:
    """Stripped, in NFC and case-folded, as album names are kept unique (PRD §7.5).

    Breaks on a case-sensitive compare, a missing NFC step or a missing strip.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        name: The requested spelling of ``Family 가족``.
    """
    _family(library_db, make_source)

    assert _labels(get(f"/v1/albums?name={quote(name)}")) == FAMILY_LIST


@pytest.mark.parametrize("encode", [quote, quote_plus], ids=["percent-encoded", "plus-encoded"])
def test_album_name_with_reserved_characters_finds_only_that_album(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    encode: Callable[[str], str],
) -> None:
    """``Trip & Co + 100%`` survives URL encoding and is compared whole, never as a pattern.

    ``Trip & Co + 1000`` is created first: a ``LIKE`` match (``%`` a wildcard) would find it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        encode: How the name is put in the query.
    """
    _, root, ids = _library(library_db, make_source, NAMED_FILES)
    decoy = [_picture(root, ids, "a.jpg")]
    albums.save_standard(library_db, None, "Trip & Co + 1000", None, decoy)
    albums.save_standard(library_db, None, "Trip & Co + 100%", None, [_picture(root, ids, "c.jpg")])

    assert _labels(get(f"/v1/albums?name={encode('Trip & Co + 100%')}")) == ["c.jpg"]


@pytest.mark.parametrize(
    "name",
    [
        "없는 앨범",
        "Family",
        "All pictures",
        "all pictures",
        "User albums",
        "All albums",
        "system.all-pictures",
    ],
    ids=[
        "unknown",
        "prefix",
        "system-album-name",
        "system-album-name-folded",
        "node-name",
        "all-node-name",
        "system-id-as-name",
    ],
)
def test_name_of_no_user_album_is_an_empty_list_with_a_warning_that_omits_the_name(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    name: str,
) -> None:
    """System albums and nodes open by ID only; an unmatched name is not written to the log.

    Breaks if a name falls back to system albums, nodes or IDs, or is logged (user content).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        name: The requested name.
    """
    _family(library_db, make_source)
    before = len(kodi.log)

    listing = get(f"/v1/albums?name={quote(name)}")

    assert (listing.succeeded, listing.entries, listing.content) == (True, [], ["images"])
    logged = kodi.log[before:]
    assert [level for _, level in logged].count(xbmc.LOGWARNING) == 1
    assert [line for line, _ in logged if name in line or quote(name) in line] == []


@pytest.mark.parametrize("value", ["", "%20%09%20"], ids=["empty", "whitespace"])
def test_blank_name_is_an_empty_list_with_a_warning(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    value: str,
) -> None:
    """``name=`` or a name of only whitespace opens no album and is no node root.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        value: The raw query value.
    """
    _family(library_db, make_source)

    listing = get(f"/v1/albums?name={value}")

    assert (listing.succeeded, listing.entries, listing.content) == (True, [], ["images"])
    assert len(_warnings(kodi)) == 1


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("id={family}&name={other}", FAMILY_LIST),
        ("name={other}&id={family}", FAMILY_LIST),
        ("id=00000000-0000-0000-0000-000000000000&name={family_name}", []),
        ("id=&name={family_name}", []),
        (
            "id=system.all-pictures&name={family_name}",
            ["a.jpg", "c.jpg", "IMG_9.jpg", "IMG_10.jpg"],
        ),
        ("id=system.user-albums&name={family_name}", [FAMILY, OTHER]),
    ],
    ids=["valid-id", "valid-id-after-name", "unknown-id", "blank-id", "system-album", "node"],
)
def test_id_wins_over_name(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    query: str,
    expected: list[str],
) -> None:
    """With ``id`` present, ``name`` is ignored, even when the ``id`` finds nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        query: The query, with ``{family}``, ``{other}`` and ``{family_name}`` filled in.
        expected: The labels.
    """
    family, root, ids = _family(library_db, make_source)
    albums.save_standard(library_db, None, OTHER, None, [_picture(root, ids, "a.jpg")])

    filled = query.format(family=family, other=quote(OTHER), family_name=quote(FAMILY))

    assert _labels(get(f"/v1/albums?{filled}")) == expected


def test_renamed_album_is_found_by_its_new_name_only_and_still_by_its_id(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A rename breaks the old ``name`` path; the public ID stays (FR-023).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    family, root, ids = _family(library_db, make_source)
    albums.save_standard(library_db, family, "새 이름", None, _family_members(root, ids))

    assert _labels(get(f"/v1/albums?name={quote('새 이름')}")) == FAMILY_LIST
    assert _labels(get(f"/v1/albums?name={quote(FAMILY)}")) == []
    assert _labels(get(f"/v1/albums?id={family}")) == FAMILY_LIST


def test_path_in_album_by_name_lists_its_folder_with_media_carrying_folder_urls(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A smart "are in" Pictures album by name: its folder's list with ``media=image`` (T261).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, root, _ = _library(
        library_db,
        make_source,
        {
            "Box/direct.jpg": {},
            "Box/direct.mp4": {},
            "Box/Mixed/a.jpg": {},
            "Box/Mixed/b.mp4": {},
            "Box/VideoOnly/a.mp4": {},
        },
    )
    conditions = {
        "path": [Condition("items", "in", f"{root}/Box")],
        "media": [Condition("media_type", "is", "image")],
    }
    smart_album(library_db, "상자 사진", smart_query(conditions))

    listing = get(f"/v1/albums?name={quote('상자 사진')}")

    folders = [(e.label, _decoded(e.url)) for e in listing.entries if e.is_folder]
    assert folders == [
        ("Mixed", (f"{BASE}/v1/folders", {"path": f"{root}/Box/Mixed", "media": "image"})),
        ("VideoOnly", (f"{BASE}/v1/folders", {"path": f"{root}/Box/VideoOnly", "media": "image"})),
    ]
    pictures = [(e.label, e.url) for e in listing.entries if not e.is_folder]
    assert pictures == [("direct.jpg", f"{root}/Box/direct.jpg")]
    assert _shown(listing) == _shown(get(f"/v1/folders?path={quote(f'{root}/Box')}&media=image"))


def test_last_folders_name_still_names_a_folder_not_an_album(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """``/v1/lastfolders?name=Trip`` lists the folder ``Trip`` beside an album named ``Trip``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, root, ids = _library(library_db, make_source, {"Trip/b.jpg": {}, "a.jpg": {}})
    albums.save_standard(library_db, None, "Trip", None, [_picture(root, ids, "a.jpg")])

    assert _labels(get("/v1/lastfolders?name=Trip")) == ["b.jpg"]


# --- §1/§4 album posters -----------------------------------------------------------------------


def _poster(listing: Listing, label: str) -> tuple[str, str]:
    """Read the poster art of an album entry.

    Args:
        listing: The album list.
        label: The album's label.

    Returns:
        Its ``thumb`` and ``poster`` art.
    """
    item = _by_label(listing, label).item
    return item.getArt("thumb"), item.getArt("poster")


@pytest.mark.usefixtures("user_albums")
def test_album_shows_its_designated_poster(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """An accessible designated poster is the album's ``thumb`` and ``poster``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, ids = _library(library_db, make_source, {"1.jpg": {}, "2.jpg": {}, "3.jpg": {}})
    STANDARD_IDS.extend([ids["1.jpg"], ids["2.jpg"], ids["3.jpg"]])
    user_album(library_db, "Trip", poster=ids["3.jpg"])

    expected = f"{source.local_dir}/3.jpg"
    assert _poster(get("/v1/albums?id=system.all-albums"), "Trip") == (expected, expected)


@pytest.mark.usefixtures("user_albums")
def test_unreachable_poster_falls_back_to_the_first_accessible_image(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """PRD §7.5: the designated poster gone, the first accessible image of the final list shows.

    The video at the head of the list and the missing first image are skipped. The library keeps
    the designation.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {"v.mp4": {}, "1.jpg": {}, "2.jpg": {}, "3.jpg": {}}
    source, _, ids = _library(library_db, make_source, files)
    STANDARD_IDS.extend([ids["v.mp4"], ids["1.jpg"], ids["2.jpg"], ids["3.jpg"]])
    user_album(library_db, "Trip", poster=ids["3.jpg"])
    (source.local_dir / "3.jpg").unlink()
    (source.local_dir / "1.jpg").unlink()

    expected = f"{source.local_dir}/2.jpg"
    assert _poster(get("/v1/albums?id=system.all-albums"), "Trip") == (expected, expected)
    stored = library_db.execute("SELECT poster_picture_id FROM album WHERE name = 'Trip'")
    assert stored.fetchone()[0] == ids["3.jpg"]


def test_system_album_poster_is_its_first_accessible_image(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A system album has no designated poster: its first accessible picture is shown.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {
        "1.jpg": {"taken_at": "2025-01-01 00:00:00"},
        "2.jpg": {"taken_at": "2024-01-01 00:00:00"},
    }
    source, _, _ = _library(library_db, make_source, files)
    (source.local_dir / "1.jpg").unlink()

    expected = f"{source.local_dir}/2.jpg"
    assert _poster(get("/v1/albums?id=system.all-albums"), "All pictures") == (expected, expected)


def test_album_without_an_accessible_image_has_no_poster(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Videos only, or nothing reachable: the album entry has no ``thumb`` and no ``poster``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, {"v.mp4": {}, "1.jpg": {}})
    (source.local_dir / "1.jpg").unlink()

    listing = get("/v1/albums?id=system.all-albums")

    assert _poster(listing, "All video clips") == ("", "")
    assert _poster(listing, "All pictures") == ("", "")


def test_path_in_album_automatic_poster_uses_a_direct_picture_not_a_subfolder_picture(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Recursively resolving ``in`` for the fallback poster would choose the deep picture.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, _ = _library(
        library_db,
        make_source,
        {"Box/direct.jpg": {}, "Box/Child/deep.jpg": {}},
    )
    folder = f"{root}/Box"
    query = smart_query({"path": [Condition("items", "in", folder)]})
    smart_album(library_db, "Immediate", query)

    expected = f"{source.local_dir}/Box/direct.jpg"
    assert _poster(get("/v1/albums?id=system.user-albums"), "Immediate") == (
        expected,
        expected,
    )


# --- §1/§4 the album list's work: one expansion per standard album (T203) --------------------


@pytest.fixture
def expansions(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record every standard album expansion, by album ID, keeping the real one.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The internal IDs of the albums expanded, in call order; the test clears it before the
        request it counts (saving an album expands it too).
    """
    calls: list[int] = []
    real = album_repo.expand_standard

    def spy(
        conn: sqlite3.Connection,
        roots: Collection[str],
        album_id: int,
        edited: Sequence[Member] | None = None,
        folder_cache: FolderCache | None = None,
    ) -> list[int]:
        """Record the album, then expand it.

        Args:
            conn: A library connection.
            roots: The identity keys of the current Source roots.
            album_id: The album.
            edited: The members as edited, if any.
            folder_cache: The caller's folder cache, if any, passed on.

        Returns:
            The real expansion.
        """
        calls.append(album_id)
        return real(conn, roots, album_id, edited, folder_cache)

    monkeypatch.setattr(album_repo, "expand_standard", spy)
    return calls


def _save(
    conn: sqlite3.Connection, name: str, members: Sequence[Member], poster: int | None = None
) -> int:
    """Save a standard album through the service.

    Args:
        conn: A library connection.
        name: The name.
        members: The members in the order added.
        poster: The designated poster picture, if any.

    Returns:
        The album's internal ID.
    """
    public_id = albums.save_standard(conn, None, name, poster, members).public_id
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return row.id


def _counts(listing: Listing) -> list[tuple[str, str]]:
    """Read the user albums' labels and counts.

    Args:
        listing: The album list (``id=system.all-albums``).

    Returns:
        ``(label, picturelib.count)`` of every entry after the nine system items (five system
        albums and four album nodes).
    """
    return [(e.label, e.item.getProperty("picturelib.count")) for e in listing.entries[9:]]


def test_album_list_expands_each_standard_album_once(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get, expansions: list[int]
) -> None:
    """Count and poster come from one expansion; Top expands its member albums inside its own.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        expansions: The expansions recorded.
    """
    files: dict[str, Fields] = {"1.jpg": {}, "2.jpg": {}, "f/3.jpg": {}}
    _, root, ids = _library(library_db, make_source, files)
    one = _save(library_db, "One", [_picture(root, ids, "1.jpg")])
    folder = _save(library_db, "Folder", [Folder(f"{root}/f")])
    top = _save(
        library_db, "Top", [MemberAlbum(one), MemberAlbum(folder), _picture(root, ids, "2.jpg")]
    )
    expansions.clear()

    listing = get("/v1/albums?id=system.all-albums")

    assert sorted(expansions) == sorted([one, folder, top])
    assert _counts(listing) == [("Folder", "1"), ("One", "1"), ("Top", "3")]


def test_album_list_poster_is_the_first_accessible_image_in_album_order(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """The video, the missing ``x`` and the missing ``f/1`` are passed; ``f/2`` precedes ``f/10``.

    ``f/10.jpg`` is registered first, so record order or byte order of the paths would pick it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {
        "v.mp4": {},
        "x.jpg": {},
        "f/10.jpg": {},
        "f/1.jpg": {},
        "f/2.jpg": {},
    }
    source, root, ids = _library(library_db, make_source, files)
    members: list[Member] = [
        _picture(root, ids, "v.mp4"),
        _picture(root, ids, "x.jpg"),
        Folder(f"{root}/f"),
    ]
    _save(library_db, "Trip", members)
    (source.local_dir / "x.jpg").unlink()
    (source.local_dir / "f" / "1.jpg").unlink()

    expected = f"{source.local_dir}/f/2.jpg"
    assert _poster(get("/v1/albums?id=system.all-albums"), "Trip") == (expected, expected)


def test_album_list_shows_an_accessible_designated_poster_over_the_first_image(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A saved album whose designated poster ``2.jpg`` is reachable shows it, not ``1.jpg``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, ids = _library(library_db, make_source, {"1.jpg": {}, "2.jpg": {}})
    members = [_picture(root, ids, "1.jpg"), _picture(root, ids, "2.jpg")]
    _save(library_db, "Trip", members, poster=ids["2.jpg"])

    expected = f"{source.local_dir}/2.jpg"
    assert _poster(get("/v1/albums?id=system.all-albums"), "Trip") == (expected, expected)


def test_album_list_standard_album_without_an_accessible_image_has_no_poster(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A video and a missing image: no ``thumb``, no ``poster``; the database count stays 2.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, ids = _library(library_db, make_source, {"v.mp4": {}, "1.jpg": {}})
    _save(library_db, "Trip", [_picture(root, ids, "v.mp4"), _picture(root, ids, "1.jpg")])
    (source.local_dir / "1.jpg").unlink()

    listing = get("/v1/albums?id=system.all-albums")

    assert _poster(listing, "Trip") == ("", "")
    assert _counts(listing) == [("Trip", "2")]


def test_album_list_keeps_the_recently_added_and_random_counts_and_posters(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Both count the two images before the validity check and show the one reachable, ``2``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {"1.jpg": {}, "2.jpg": {}, "v.mp4": {}}
    source, root, ids = _library(library_db, make_source, files)
    _save(library_db, "Trip", [_picture(root, ids, "1.jpg")])
    (source.local_dir / "1.jpg").unlink()

    listing = get("/v1/albums?id=system.all-albums")

    expected = f"{source.local_dir}/2.jpg"
    for label in ("Recently added pictures", "Random pictures"):
        assert _poster(listing, label) == (expected, expected)
        assert _by_label(listing, label).item.getProperty("picturelib.count") == "2"


def test_album_list_counts_and_posters_of_nested_albums_with_a_diamond_and_a_folder(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Leaf ``[a]``, Mid1 ``[Leaf, b]``, Mid2 ``[Leaf, f]``, Top ``[Mid1, Mid2, a]``; ``a`` is gone.

    Expanded: Leaf ``a``; Mid1 ``a b``; Mid2 ``a f/1 f/2 f/sub/3``; Top ``a b f/1 f/2 f/sub/3``
    (Leaf once, ``a`` at its first position). Each poster is the first reachable image.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: dict[str, Fields] = {"a.jpg": {}, "b.jpg": {}, "f/1.jpg": {}, "f/2.jpg": {}}
    files["f/sub/3.jpg"] = {}
    source, root, ids = _library(library_db, make_source, files)
    leaf = _save(library_db, "Leaf", [_picture(root, ids, "a.jpg")])
    mid1 = _save(library_db, "Mid1", [MemberAlbum(leaf), _picture(root, ids, "b.jpg")])
    mid2 = _save(library_db, "Mid2", [MemberAlbum(leaf), Folder(f"{root}/f")])
    top: list[Member] = [MemberAlbum(mid1), MemberAlbum(mid2), _picture(root, ids, "a.jpg")]
    _save(library_db, "Top", top)
    (source.local_dir / "a.jpg").unlink()

    listing = get("/v1/albums?id=system.all-albums")

    assert _counts(listing) == [("Leaf", "1"), ("Mid1", "2"), ("Mid2", "4"), ("Top", "5")]
    b, f1 = f"{source.local_dir}/b.jpg", f"{source.local_dir}/f/1.jpg"
    posters = [_poster(listing, name)[0] for name in ("Leaf", "Mid1", "Mid2", "Top")]
    assert posters == ["", b, f1, b]


# --- §2 /v1/folders --------------------------------------------------------------------------


def test_folders_lists_source_roots_by_name_naturally(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Roots by name (``pics2`` before ``pics10``), counting and representing at any depth.

    The representative is the first image in natural path order below the root; videos are
    skipped.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    ten, ten_root, _ = _library(library_db, make_source, {"z.jpg": {}}, name="pics10")
    files: dict[str, Fields] = {"0.mp4": {}, "b.jpg": {}, "a/y.jpg": {}}
    two, two_root, _ = _library(library_db, make_source, files, name="pics2")

    listing = get("/v1/folders")

    assert listing.content == ["images"]
    assert [_folder(e) for e in listing.entries] == [
        (
            "pics2",
            (f"{BASE}/v1/folders", {"path": two_root}),
            {
                "picturelib.kind": "folder",
                "picturelib.count": "3",
                "picturelib.folder_path": two_root,
            },
            f"{two.local_dir}/a/y.jpg",
        ),
        (
            "pics10",
            (f"{BASE}/v1/folders", {"path": ten_root}),
            {
                "picturelib.kind": "folder",
                "picturelib.count": "1",
                "picturelib.folder_path": ten_root,
            },
            f"{ten.local_dir}/z.jpg",
        ),
    ]
    assert listing.entries[0].item.getArt("poster") == f"{two.local_dir}/a/y.jpg"


FOLDER_TREE: dict[str, Fields] = {
    "IMG_10.jpg": {},
    "IMG_9.jpg": {},
    "c.mp4": {},
    "b/x.jpg": {},
    "a10/y.jpg": {},
    "a2/z.mp4": {},
    "a2/deep/w.jpg": {},
}


def test_folder_lists_subfolders_then_its_own_pictures_each_naturally(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Subfolders first by name (``a2``, ``a10``, ``b``), then the pictures directly in it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, _ = _library(library_db, make_source, FOLDER_TREE)

    listing = get(f"/v1/folders?path={quote(root)}")

    assert _labels(listing) == ["a2", "a10", "b", "c.mp4", "IMG_9.jpg", "IMG_10.jpg"]
    assert [e.is_folder for e in listing.entries] == [True, True, True, False, False, False]
    assert _folder(listing.entries[0]) == (
        "a2",
        (f"{BASE}/v1/folders", {"path": f"{root}/a2"}),
        {
            "picturelib.kind": "folder",
            "picturelib.count": "2",
            "picturelib.folder_path": f"{root}/a2",
        },
        f"{source.local_dir}/a2/deep/w.jpg",
    )


@pytest.mark.parametrize(
    ("media", "pictures", "counts"),
    [
        pytest.param("image", ["direct.jpg"], {"Mixed": "1", "VideoOnly": "0"}, id="image"),
        pytest.param("video", ["direct.mp4"], {"Mixed": "1", "VideoOnly": "1"}, id="video"),
    ],
)
def test_folder_media_filters_pictures_and_counts_but_propagates_to_every_subfolder(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    media: str,
    pictures: list[str],
    counts: dict[str, str],
) -> None:
    """Dropping video-only folders or losing ``media`` from a URL breaks filtered recursion.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        media: The recognized media value.
        pictures: Direct picture labels that remain.
        counts: Expected filtered counts by child label.
    """
    files: dict[str, Fields] = {
        "direct.jpg": {},
        "direct.mp4": {},
        "Mixed/a.jpg": {},
        "Mixed/b.mp4": {},
        "VideoOnly/a.mp4": {},
    }
    _, root, _ = _library(library_db, make_source, files)

    listing = get(f"/v1/folders?path={quote(root)}&media={media}")
    folders = [entry for entry in listing.entries if entry.is_folder]

    assert [entry.label for entry in folders] == ["Mixed", "VideoOnly"]
    assert [entry.label for entry in listing.entries if not entry.is_folder] == pictures
    assert {entry.label: _props(entry.item)["picturelib.count"] for entry in folders} == counts
    assert [_decoded(entry.url)[1]["media"] for entry in folders] == [media, media]


def test_unknown_folder_media_is_all_and_source_roots_ignore_media(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Unknown media must neither filter nor propagate, and root URLs never carry the option.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, root, _ = _library(
        library_db,
        make_source,
        {"direct.jpg": {}, "direct.mp4": {}, "Child/a.jpg": {}},
    )

    roots = get("/v1/folders?media=image")
    listing = get(f"/v1/folders?path={quote(root)}&media=audio")

    assert [_decoded(entry.url)[1] for entry in roots.entries] == [{"path": root}]
    assert _labels(listing) == ["Child", "direct.jpg", "direct.mp4"]
    assert _decoded(listing.entries[0].url)[1] == {"path": f"{root}/Child"}


@pytest.mark.parametrize("media_type", [None, "image", "video"], ids=["all", "image", "video"])
@pytest.mark.parametrize(
    "page", ["", "&limit=1&offset=0", "&limit=1&offset=1"], ids=["whole", "first", "later"]
)
def test_path_in_album_listing_exactly_matches_its_filtered_folder_listing(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    media_type: str | None,
    page: str,
) -> None:
    """Album lookup must preserve folder order, counts, URLs, properties and picture items.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        media_type: Optional album media condition.
        page: Optional picture page; folder items occur only at offset zero.
    """
    _, root, _ = _library(
        library_db,
        make_source,
        {
            "Box/direct.jpg": {},
            "Box/direct.mp4": {},
            "Box/Mixed/a.jpg": {},
            "Box/Mixed/b.mp4": {},
            "Box/VideoOnly/a.mp4": {},
        },
    )
    folder = f"{root}/Box"
    conditions = {"path": [Condition("items", "in", folder)]}
    if media_type is not None:
        conditions["media"] = [Condition("media_type", "is", media_type)]
    public_id = smart_album(library_db, "Immediate", smart_query(conditions))
    media_query = "" if media_type is None else f"&media={media_type}"

    album_listing = get(f"/v1/albums?id={public_id}{page}")
    folder_listing = get(f"/v1/folders?path={quote(folder)}{media_query}{page}")

    assert _shown(album_listing) == _shown(folder_listing)


def test_folder_entry_url_opens_that_folder(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """The URL of a folder entry, passed back unchanged, lists that folder.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, root, _ = _library(library_db, make_source, FOLDER_TREE)
    a2 = _by_label(get(f"/v1/folders?path={quote(root)}"), "a2")

    assert _labels(get(a2.url)) == ["deep", "z.mp4"]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("&offset=0&limit=2", ["a2", "a10", "b", "c.mp4", "IMG_9.jpg"]),
        ("&offset=2&limit=2", ["IMG_10.jpg"]),
        ("&offset=1&limit=1", ["IMG_9.jpg"]),
        ("&offset=3", []),
    ],
    ids=["first-page", "second-page", "middle", "past-the-end"],
)
def test_folder_pages_apply_to_pictures_and_folders_come_on_the_first_page_only(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    query: str,
    expected: list[str],
) -> None:
    """In the mixed list, ``limit``/``offset`` count pictures; all folders are on ``offset=0``.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        query: The paging parameters.
        expected: The labels of the page.
    """
    _, root, _ = _library(library_db, make_source, FOLDER_TREE)

    assert _labels(get(f"/v1/folders?path={quote(root)}{query}")) == expected


def test_korean_folder_and_file_names_round_trip_through_percent_encoding(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """NFD names on disk: NFC labels and folder paths, the disk spelling in the picture path.

    The folder entry's URL carries the NFC folder path percent-encoded as UTF-8; requesting it, or
    the same path in NFD, lists the picture.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    disk = f"{SEOUL_NFD}/{SAJIN_NFD}.jpg"
    source, root, _ = _library(library_db, make_source, {disk: {}})

    (folder,) = get(f"/v1/folders?path={quote(root)}").entries
    by_url = get(folder.url)
    by_nfd = get(f"/v1/folders?path={quote(f'{root}/{SEOUL_NFD}')}")

    assert folder.label == SEOUL
    assert _props(folder.item)["picturelib.folder_path"] == f"{root}/{SEOUL}"
    assert quote(SEOUL) in folder.url
    for listing in (by_url, by_nfd):
        (picture,) = listing.entries
        assert (picture.label, picture.url) == (f"{SAJIN}.jpg", f"{source.local_dir}/{disk}")


def test_source_root_spelled_in_nfd_keeps_its_spelling_in_picture_paths(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A Source root named in NFD: NFC label and folder path, the root's own spelling in paths.

    The folder path may come back in NFD (a consumer normalising differently) and still opens.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, root, _ = _library(library_db, make_source, {"a.jpg": {}}, name=SAJIN_NFD)

    (folder,) = get("/v1/folders").entries
    (picture,) = get(f"/v1/folders?path={quote(unicodedata.normalize('NFD', root))}").entries

    assert (folder.label, _props(folder.item)["picturelib.folder_path"]) == (SAJIN, root)
    assert root.endswith(f"/{SAJIN}")
    assert picture.url == f"{source.local_dir}/a.jpg"
    assert folder.item.getArt("thumb") == f"{source.local_dir}/a.jpg"


# --- §2 /v1/lastfolders ----------------------------------------------------------------------

LAST_FOLDERS: dict[str, Fields] = {
    "2023/Trip/a.jpg": {},
    "2024/trip/b.jpg": {},
    "x/Trip/c.mp4": {},
    "Zoo/d.jpg": {},
    f"{SEOUL_NFD}/e.jpg": {},
    "f.jpg": {},
}


def test_last_folders_group_names_that_compare_equal(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """``Trip`` and ``trip`` are one entry, named by the first spelling in natural path order.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, LAST_FOLDERS, name="Photos")

    listing = get("/v1/lastfolders")

    assert listing.content == ["images"]
    assert [_folder(e) for e in listing.entries] == [
        (
            label,
            (f"{BASE}/v1/lastfolders", {"name": label}),
            {"picturelib.kind": "lastfolder", "picturelib.count": count},
            f"{source.local_dir}/{thumb}",
        )
        for label, count, thumb in [
            ("Photos", "1", "f.jpg"),
            ("Trip", "3", "2023/Trip/a.jpg"),
            ("Zoo", "1", "Zoo/d.jpg"),
            (SEOUL, "1", f"{SEOUL_NFD}/e.jpg"),
        ]
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [("TRIP", ["a.jpg", "b.jpg", "c.mp4"]), (SEOUL_NFD, ["e.jpg"]), ("nowhere", [])],
    ids=["case-folded", "nfd", "unknown"],
)
def test_last_folder_lists_its_pictures_in_natural_path_order(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    name: str,
    expected: list[str],
) -> None:
    """The pictures directly in the folders of that name, compared case-folded and in NFC.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        name: The requested name.
        expected: The labels.
    """
    _library(library_db, make_source, LAST_FOLDERS, name="Photos")

    assert _labels(get(f"/v1/lastfolders?name={quote(name)}")) == expected


# --- §2 /v1/dates ----------------------------------------------------------------------------
# The representative date is the valid capture time, else the earlier of the valid file time and
# the time the picture was added (PRD §7.2, T269). These records have no file time: d.mp4 was
# added on 2024-01-01 (the builder's default), e.jpg on 2022-03-03. A capture time counts only
# before added_at + 1 day, so the pictures taken in 2024 after January 1 were added on 2024-06-01.

DATED: dict[str, Fields] = {
    "IMG_10.jpg": {"taken_at": "2024-05-03 11:58:21", "added_at": "2024-06-01 00:00:00"},
    "IMG_9.jpg": {"taken_at": "2024-05-03 11:58:21", "added_at": "2024-06-01 00:00:00"},
    "c.jpg": {"taken_at": "2024-01-02 00:00:00", "added_at": "2024-06-01 00:00:00"},
    "a.jpg": {"taken_at": "2023-07-01 10:00:00"},
    "d.mp4": {},
    "e.jpg": {"added_at": "2022-03-03 00:00:00"},
}


def test_dates_lists_the_years_of_the_representative_dates_newest_first(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Years descending with counts and representatives; no "No date" folder (PRD §7.6.1).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, DATED)

    listing = get("/v1/dates")

    assert listing.content == ["images"]
    assert [_folder(e) for e in listing.entries] == [
        (
            label,
            (f"{BASE}/v1/dates", {"year": label}),
            {"picturelib.kind": "year", "picturelib.count": count},
            f"{source.local_dir}/{thumb}",
        )
        for label, count, thumb in [
            ("2024", "4", "c.jpg"),
            ("2023", "1", "a.jpg"),
            ("2022", "1", "e.jpg"),
        ]
    ]


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        ("2024", ["IMG_9.jpg", "IMG_10.jpg", "c.jpg", "d.mp4"]),
        ("2022", ["e.jpg"]),
        ("1999", []),
    ],
    ids=["newest-first-ties-by-path", "by-added-time", "empty-year"],
)
def test_year_lists_its_pictures_newest_first(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    year: str,
    expected: list[str],
) -> None:
    """A year's images and video clips by representative date descending; ties by natural path.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        year: The ``year`` value.
        expected: The labels.
    """
    _library(library_db, make_source, DATED)

    assert _labels(get(f"/v1/dates?year={year}")) == expected


# --- §2 /v1/places ---------------------------------------------------------------------------

# IMG_10 and IMG_9 were added after they were taken: a capture time counts for the representative
# date only before added_at + 1 day (PRD §7.2, T269).
PLACES: dict[str, Fields] = {
    "a.jpg": {"country": KOREA, "city": SEOUL, "taken_at": "2024-01-01 00:00:00"},
    "IMG_10.jpg": {
        "country": KOREA,
        "city": SEOUL,
        "taken_at": "2024-06-01 00:00:00",
        "added_at": "2024-07-01 00:00:00",
    },
    "IMG_9.jpg": {
        "country": KOREA,
        "city": SEOUL,
        "taken_at": "2024-06-01 00:00:00",
        "added_at": "2024-07-01 00:00:00",
    },
    "c.jpg": {"country": KOREA, "city": BUSAN},
    "d.jpg": {"country": KOREA},
    "e.jpg": {"country": "Japan", "city": "Tokyo"},
    "f.jpg": {},
    "g.jpg": {"country": "France", "city": "Paris"},
    "h.jpg": {"country": "United States", "city": "Paris"},
}


def test_places_lists_city_folders_by_name(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """City folders only, by label naturally; the two Paris are named with their countries.

    ``d.jpg`` (a country, no city) and ``f.jpg`` (no location) are in no folder; there is no
    country level and no "No city" folder.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, PLACES)

    listing = get("/v1/places")

    assert listing.content == ["images"]
    assert [_folder(e) for e in listing.entries] == [
        (
            label,
            (f"{BASE}/v1/places", {"country": country, "city": city}),
            {"picturelib.kind": "city", "picturelib.count": count},
            f"{source.local_dir}/{thumb}",
        )
        for label, country, city, count, thumb in [
            ("Paris, France", "France", "Paris", "1", "g.jpg"),
            ("Paris, United States", "United States", "Paris", "1", "h.jpg"),
            ("Tokyo", "Japan", "Tokyo", "1", "e.jpg"),
            (BUSAN, KOREA, BUSAN, "1", "c.jpg"),
            (SEOUL, KOREA, SEOUL, "3", "a.jpg"),
        ]
    ]


def test_city_folder_url_opens_that_city(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """The URL of "Paris, United States" lists its picture, not the one in France.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _library(library_db, make_source, PLACES)

    folder = _by_label(get("/v1/places"), "Paris, United States")

    assert _labels(get(folder.url)) == ["h.jpg"]


@pytest.mark.parametrize(
    ("country", "city", "expected"),
    [
        (KOREA, SEOUL, ["IMG_9.jpg", "IMG_10.jpg", "a.jpg"]),
        ("France", "PARIS", ["g.jpg"]),
        (KOREA, "", []),
        (KOREA, "Atlantis", []),
    ],
    ids=["newest-first-ties-by-path", "same-name-other-country", "no-city-bucket", "unknown"],
)
def test_city_lists_its_pictures_newest_first(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    country: str,
    city: str,
    expected: list[str],
) -> None:
    """A city's pictures by representative date descending; ties by natural path order.

    A blank ``city`` is no "No city" bucket any more: it finds nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        country: The ``country`` value.
        city: The ``city`` value.
        expected: The labels.
    """
    _library(library_db, make_source, PLACES)

    assert _labels(get(f"/v1/places?country={quote(country)}&city={quote(city)}")) == expected


@pytest.mark.parametrize(
    "query", [f"?country={quote(KOREA)}", f"?city={quote(SEOUL)}"], ids=["country", "city"]
)
def test_places_with_a_country_or_a_city_alone_is_an_empty_list_with_a_warning(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    query: str,
) -> None:
    """The country level is gone: ``country`` without ``city`` (or the reverse) lists nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        query: The ``/v1/places`` query.
    """
    _library(library_db, make_source, PLACES)

    listing = get("/v1/places" + query)

    assert (listing.succeeded, listing.entries, len(_warnings(kodi))) == (True, [], 1)


# --- §1 paging ---------------------------------------------------------------------------------

FIVE: dict[str, Fields] = {f"p/{n}.jpg": {} for n in range(1, 6)}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("&limit=2", ["1.jpg", "2.jpg"]),
        ("&limit=2&offset=2", ["3.jpg", "4.jpg"]),
        ("&limit=2&offset=4", ["5.jpg"]),
        ("&limit=2&offset=5", []),
        ("&limit=1", ["1.jpg"]),
        ("&limit=10000", ["1.jpg", "2.jpg", "3.jpg", "4.jpg", "5.jpg"]),
        ("&offset=3", ["4.jpg", "5.jpg"]),
    ],
    ids=["page-1", "page-2", "page-3", "past-the-end", "limit-min", "limit-max", "offset-only"],
)
def test_pages_do_not_overlap(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    query: str,
    expected: list[str],
) -> None:
    """Consecutive ``offset`` steps of ``limit`` give disjoint pages that cover the list.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        query: The paging parameters.
        expected: The labels of the page.
    """
    _library(library_db, make_source, FIVE)

    assert _labels(get(f"/v1/lastfolders?name=p{query}")) == expected


def test_limit_counts_accessible_pictures_only(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A missing file is skipped before the page is cut (PRD §7.9).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, FIVE)
    (source.local_dir / "p" / "1.jpg").unlink()

    assert _labels(get("/v1/lastfolders?name=p&limit=2")) == ["2.jpg", "3.jpg"]
    assert _labels(get("/v1/lastfolders?name=p&limit=2&offset=2")) == ["4.jpg", "5.jpg"]


@pytest.mark.parametrize(
    "query",
    ["limit=0", "limit=10001", "limit=-1", "limit=abc", "limit=", "offset=-1", "offset=x"],
)
def test_invalid_limit_or_offset_is_a_successful_empty_list_with_a_warning(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    query: str,
) -> None:
    """``limit`` outside 1-10000 or an ``offset`` that is not 0 or more: empty, with a warning.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        query: The bad parameter.
    """
    _library(library_db, make_source, FIVE)

    listing = get(f"/v1/lastfolders?name=p&{query}")

    assert (listing.succeeded, listing.entries) == (True, [])
    assert len(_warnings(kodi)) == 1


@pytest.mark.parametrize(
    "route",
    [
        "albums?id=system.all-pictures",
        "folders?path={root}",
        "lastfolders?name=p",
        "dates?year=2024",
        f"places?country={quote(KOREA)}&city={quote(SEOUL)}",
    ],
    ids=["album", "folder", "last-folder", "year", "city"],
)
def test_every_picture_list_rejects_an_invalid_limit(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    route: str,
) -> None:
    """``limit=0`` empties each kind of picture list, with a warning, though pictures match.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        route: The picture list; ``{root}`` is the Source root.
    """
    files: dict[str, Fields] = {
        "p/a.jpg": {"taken_at": "2024-01-01 00:00:00", "country": KOREA, "city": SEOUL},
        "p/b.jpg": {},
    }
    _, root, _ = _library(library_db, make_source, files)
    url = "/v1/" + route.format(root=quote(root))
    assert _labels(get(url)) != []

    listing = get(url + "&limit=0")

    assert (listing.succeeded, listing.entries) == (True, [])
    assert len(_warnings(kodi)) == 1


def test_default_limit_is_ten_thousand(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Without ``limit`` a list stops at 10,000 pictures; ``offset=10000`` gives the rest.

    Also the performance sanity check of a full page (not a gate): it is timed and printed.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    many: dict[str, Fields] = {f"many/{n:05d}.jpg": {} for n in range(1, 10002)}
    _library(library_db, make_source, many)

    started = time.perf_counter()
    first = get("/v1/lastfolders?name=many")
    elapsed = time.perf_counter() - started
    rest = get("/v1/lastfolders?name=many&offset=10000")

    assert len(first.entries) == 10000
    assert (first.entries[0].label, first.entries[-1].label) == ("00001.jpg", "10000.jpg")
    assert _labels(rest) == ["10001.jpg"]
    print(f"10,000-picture page: {elapsed:.2f} s")


def test_unknown_parameters_and_reload_are_ignored(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """``reload`` (§5) and parameters the contract does not define change nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _library(library_db, make_source, FIVE)

    listing = get("/v1/lastfolders?name=p&limit=2&reload=8f3c&sort=desc&ID=x")

    assert _labels(listing) == ["1.jpg", "2.jpg"]
    assert _labels(get("/v1/?reload=8f3c&x=1")) == [
        "Albums",
        "Folders",
        "Last folders",
        "Dates",
        "Places",
    ]


# --- §2 nested Sources: a file once in every list ---------------------------------------------

# b is taken on the day every outer record is added (2024-01-01): a capture time counts for the
# representative date only before added_at + 1 day (PRD §7.2, T269).
NESTED: dict[str, Fields] = {
    "a.jpg": {"taken_at": "2024-01-01 00:00:00", "country": KOREA, "city": SEOUL},
    "Trip/b.jpg": {"taken_at": "2024-01-01 12:00:00", "country": KOREA, "city": SEOUL},
    "Trip/c.mp4": {},
    "Trip/d.jpg": {},
}


def test_nested_sources_are_both_roots_and_the_inner_one_is_a_folder_of_the_outer(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get, kodi: fakekodi.State
) -> None:
    """``Photos`` and ``Trip`` are roots; ``Trip`` is also below ``Photos``; counts are file counts.

    ``Photos`` holds four files (seven records), ``Trip`` three (six records).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    outer, root = _nested(library_db, make_source, kodi, NESTED)
    folder_props = {"picturelib.kind": "folder", "picturelib.folder_path": f"{root}/Trip"}
    trip = (
        "Trip",
        (f"{BASE}/v1/folders", {"path": f"{root}/Trip"}),
        {**folder_props, "picturelib.count": "3"},
        f"{outer.local_dir}/Trip/b.jpg",
    )

    roots = get("/v1/folders").entries
    below = get(f"/v1/folders?path={quote(root)}").entries

    assert [_folder(e) for e in roots] == [
        (
            "Photos",
            (f"{BASE}/v1/folders", {"path": root}),
            {"picturelib.kind": "folder", "picturelib.count": "4", "picturelib.folder_path": root},
            f"{outer.local_dir}/a.jpg",
        ),
        trip,
    ]
    assert _folder(below[0]) == trip
    assert [(e.label, e.is_folder) for e in below] == [("Trip", True), ("a.jpg", False)]


def test_inner_source_lists_the_same_files_from_the_roots_and_from_the_outer_folder(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get, kodi: fakekodi.State
) -> None:
    """Opening ``Trip`` either way lists its three files once each, at the same paths.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    outer, root = _nested(library_db, make_source, kodi, NESTED)
    from_roots = _by_label(get("/v1/folders"), "Trip")
    from_outer = _by_label(get(f"/v1/folders?path={quote(root)}"), "Trip")

    listings = [get(found.url).entries for found in (from_roots, from_outer)]

    expected = [(name, f"{outer.local_dir}/Trip/{name}") for name in ("b.jpg", "c.mp4", "d.jpg")]
    assert [[(e.label, e.url) for e in listing] for listing in listings] == [expected, expected]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # b (taken 01-01 12:00), then a (taken 01-01 00:00) and d (added 2024-01-01 00:00 by its
        # outer record; its inner record's 2025 is not used), a before Trip/d in natural path order.
        ("/v1/albums?id=system.all-pictures", ["b.jpg", "a.jpg", "d.jpg"]),
        ("/v1/albums?id=system.all-videos", ["c.mp4"]),
        ("/v1/albums?id=system.all-media", ["b.jpg", "a.jpg", "c.mp4", "d.jpg"]),
        # All outer records were added at the same time: natural path order.
        ("/v1/albums?id=system.recently-added", ["a.jpg", "b.jpg", "d.jpg"]),
        ("/v1/lastfolders?name=Trip", ["b.jpg", "c.mp4", "d.jpg"]),
        # b (taken 01-01 12:00), then a (taken 01-01 00:00), c and d (added 2024-01-01 00:00 by
        # their outer records) in natural path order; the inner records' 2025 is not used.
        ("/v1/dates?year=2024", ["b.jpg", "a.jpg", "c.mp4", "d.jpg"]),
        ("/v1/dates?year=2025", []),
        (f"/v1/places?country={quote(KOREA)}&city={quote(SEOUL)}", ["b.jpg", "a.jpg"]),
    ],
    ids=[
        "all-pictures",
        "all-videos",
        "all-media",
        "recently-added",
        "last-folder",
        "year",
        "inner-year-unused",
        "city",
    ],
)
def test_file_of_both_sources_is_listed_once_by_its_outer_record(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
    expected: list[str],
) -> None:
    """Every picture list shows each file once, ordered by its representative (outer) record.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The picture list.
        expected: Its labels.
    """
    _nested(library_db, make_source, kodi, NESTED)

    assert _labels(get(url)) == expected


def test_random_album_draws_each_file_of_both_sources_once(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get, kodi: fakekodi.State
) -> None:
    """The random album holds the three images once each, in some order.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    _nested(library_db, make_source, kodi, NESTED)

    assert sorted(_labels(get("/v1/albums?id=system.random"))) == ["a.jpg", "b.jpg", "d.jpg"]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "/v1/albums?id=system.system-albums",
            [
                ("All pictures", "3"),
                ("All video clips", "1"),
                ("All pictures and video clips", "4"),
                ("Recently added pictures", "3"),
                ("Random pictures", "3"),
                ("Recently added albums", "0"),
                ("Random albums", "0"),
                ("Albums by years", "1"),
                ("Albums by places", "1"),
            ],
        ),
        ("/v1/lastfolders", [("Photos", "1"), ("Trip", "3")]),
        ("/v1/dates", [("2024", "4")]),
        ("/v1/places", [(SEOUL, "2")]),
    ],
    ids=["albums", "last-folders", "dates", "cities"],
)
def test_counts_of_nested_sources_are_file_counts(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
    expected: list[tuple[str, str]],
) -> None:
    """``picturelib.count`` counts files: seven records of four files.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The folder list.
        expected: Label and count of each entry.
    """
    _nested(library_db, make_source, kodi, NESTED)

    found = [(e.label, _props(e.item)["picturelib.count"]) for e in get(url).entries]

    assert found == expected


PAGED: dict[str, Fields] = {
    f"Trip/{n}.jpg": {"added_at": f"2024-01-0{n} 00:00:00"} for n in range(1, 6)
}


@pytest.mark.parametrize(
    ("route", "pages"),
    [
        # Natural path order: every file's two records sit next to each other.
        ("/v1/lastfolders?name=Trip", [["1.jpg", "2.jpg"], ["3.jpg", "4.jpg"], ["5.jpg"]]),
        # Newest outer record first; by the inner records (all 2025) path order would lead.
        (
            "/v1/albums?id=system.recently-added",
            [["5.jpg", "4.jpg"], ["3.jpg", "2.jpg"], ["1.jpg"]],
        ),
    ],
    ids=["path-order", "added-order"],
)
def test_pages_of_files_with_two_records_neither_overlap_nor_skip(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    route: str,
    pages: list[list[str]],
) -> None:
    """Five files with two records each, ``limit=2``: three pages hold every file exactly once.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        route: The picture list.
        pages: The labels of the pages at offsets 0, 2 and 4.
    """
    _nested(library_db, make_source, kodi, PAGED)

    found = [_labels(get(f"{route}&limit=2&offset={offset}")) for offset in (0, 2, 4)]

    assert found == pages


def test_removing_the_inner_source_keeps_its_files_through_the_outer_records(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get, kodi: fakekodi.State
) -> None:
    """With ``Trip`` gone from ``sources.xml``, it is only a folder of ``Photos``, still of 3 files.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    outer, root = _nested(library_db, make_source, kodi, NESTED)
    _define_sources(kodi, outer.path)

    roots = get("/v1/folders").entries
    trip = _by_label(get(f"/v1/folders?path={quote(root)}"), "Trip")

    assert [(e.label, _props(e.item)["picturelib.count"]) for e in roots] == [("Photos", "4")]
    assert _props(trip.item)["picturelib.count"] == "3"
    assert [e.url for e in get(trip.url).entries] == [
        f"{outer.local_dir}/Trip/b.jpg",
        f"{outer.local_dir}/Trip/c.mp4",
        f"{outer.local_dir}/Trip/d.jpg",
    ]


def test_removing_the_outer_source_shows_the_inner_records_only(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
) -> None:
    """With only ``Trip`` defined, its records stand in for the files; ``Photos`` is unknown.

    The outer records have the smaller IDs but are not of a current Source, so they are no
    representatives: ``a.jpg`` (outer only) disappears and the inner dates order the album.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    outer, root = _nested(library_db, make_source, kodi, NESTED)
    _define_sources(kodi, f"{outer.local_dir}/Trip/")

    roots = get("/v1/folders").entries
    photos = get(f"/v1/folders?path={quote(root)}")

    assert [(e.label, _props(e.item)["picturelib.count"]) for e in roots] == [("Trip", "3")]
    assert (photos.succeeded, photos.entries) == (True, [])
    assert _labels(get("/v1/albums?id=system.all-media")) == ["c.mp4", "d.jpg", "b.jpg"]


# --- §3 errors and empty results ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "/v1/nothing",
        "/v1/albums/extra",
        "/v1/folders/x?path=a",
        "/v3/albums?id=system.random",
        "/v3/",
        "/",
    ],
    ids=["unknown", "too-deep", "too-deep-with-query", "v3", "v3-root", "no-version"],
)
def test_unknown_route_or_version_fails(get: Get, url: str) -> None:
    """An unknown path below ``/v1/`` or another version ends with ``succeeded=False``.

    Args:
        get: The request function.
        url: The path.
    """
    listing = get(url)

    assert (listing.succeeded, listing.entries) == (False, [])


@pytest.mark.parametrize(
    "url",
    [
        "/v1/albums?id=system.no-such-album",
        "/v1/albums?id=00000000-0000-0000-0000-000000000000",
        "/v1/albums?id=",
        "/v1/folders?path=%2Fno%2Fsuch%2Ffolder",
        "/v1/folders?path=",
        "/v1/albums?id=all",
        "/v1/albums?id=system.all-albums-x",
        "/v1/albums?id=SYSTEM.ALL-ALBUMS",
        "/v1/albums?id=years",
        "/v1/dates?year=24",
        "/v1/dates?year=20",
        "/v1/dates?year=20245",
        "/v1/dates?year=abcd",
        "/v1/dates?year=abc",
        "/v1/dates?year=unknown",
    ],
    ids=[
        "system-id",
        "uuid",
        "blank-id",
        "folder",
        "blank-folder",
        "node-as-id",
        "near-node-id",
        "upper-case-node-id",
        "node-name-as-id",
        "short",
        "two-digits",
        "long",
        "letters",
        "three-letters",
        "unknown-year",
    ],
)
def test_unknown_id_folder_or_bad_year_is_a_successful_empty_list_with_a_warning(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
) -> None:
    """Unknown ID or folder, a ``year`` not of four digits: empty, logged, succeeded.

    A node's internal name is no ID (``id=all``, ``id=years``), nor is a near miss of a node's
    public ID. ``year=unknown`` (the old "No date") is gone.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The request.
    """
    _library(library_db, make_source, {"a.jpg": {"taken_at": "2024-01-01 00:00:00"}})

    listing = get(url)

    assert (listing.succeeded, listing.entries, listing.content) == (True, [], ["images"])
    assert len(_warnings(kodi)) == 1


@pytest.mark.parametrize(
    "value",
    ["'; DROP TABLE picture;--", "%' OR '1'='1", "../..", "a\x00b", "x" * 50_000],
    ids=["sql", "sql-like", "dotdot", "nul", "over-long"],
)
@pytest.mark.parametrize(
    "param",
    [
        "albums?id",
        "albums?name",
        "dates?year",
        "folders?path",
        "lastfolders?name",
        "places?country&city=x",
    ],
)
def test_hostile_values_are_data_and_leave_the_library_intact(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    value: str,
    param: str,
) -> None:
    """Spec FR-035: SQL, traversal, NUL and huge values find nothing and change nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        value: The hostile value.
        param: The route and parameter carrying it.
    """
    _library(library_db, make_source, {"a.jpg": {"country": KOREA}, "b/c.jpg": {}})

    path, _, rest = param.partition("&")
    listing = get(f"/v1/{path}={quote(value, safe='')}" + (f"&{rest}" if rest else ""))

    assert (listing.succeeded, listing.entries) == (True, [])
    assert _picture_count(library_db) == 2


def test_unopenable_library_fails_the_listing_with_one_notice(
    get: Get, kodi: fakekodi.State
) -> None:
    """A library from a newer PictureLib: ``succeeded=False`` and one notification.

    Args:
        get: The request function.
        kodi: The fake Kodi state.
    """
    db.open_library().close()
    conn = sqlite3.connect(fakekodi.translate_path(db.LIBRARY_PATH))
    conn.execute("PRAGMA user_version = 99")
    conn.close()

    listing = get("/v1/albums")

    assert (listing.succeeded, listing.entries) == (False, [])
    notices = [call for call in kodi.dialog_calls if call.method == "notification"]
    assert len(notices) == 1


# --- §4 picture items ------------------------------------------------------------------------

# Added after it was taken: a capture time counts for the representative date only before
# added_at + 1 day (PRD §7.2, T269).
FULL: Fields = {
    "added_at": "2024-06-03 04:05:06",
    "taken_at": "2024-05-03 11:58:21",
    "width": 4000,
    "height": 3000,
    "latitude": 37.5665,
    "longitude": 126.978,
    "country": KOREA,
    "city": SEOUL,
}


def test_picture_item_has_every_contract_field(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Label, path, thumb, ``InfoTagPicture`` and all §4 properties of a fully known image.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, {"trip/IMG_1.jpg": FULL})

    (picture,) = get("/v1/lastfolders?name=trip").entries

    path = f"{source.local_dir}/trip/IMG_1.jpg"
    assert (picture.label, picture.url, picture.is_folder) == ("IMG_1.jpg", path, False)
    assert picture.item.getPath() == path
    assert [picture.item.getArt(kind) for kind in ("thumb", "poster", "fanart")] == [path] * 3
    tag = picture.item.getPictureInfoTag()
    assert (tag.fake_resolution, tag.fake_datetime_taken) == ((4000, 3000), "2024-05-03T11:58:21")
    assert _props(picture.item) == {
        "picturelib.media_type": "image",
        "picturelib.added_at": "2024-06-03 04:05:06",
        "picturelib.date": "2024-05-03",
        "picturelib.year": "2024",
        "picturelib.taken_at": "2024-05-03 11:58:21",
        "picturelib.last_folder": "trip",
        # Levels from the Source root: its folder (the last segment of the Source's directory),
        # then trip. Levels 3-5 do not exist: they are "", which _props cannot tell from absent
        # (tests/unit/test_lookup_items.py checks that they are set).
        "picturelib.folder1": source.local_dir.name,
        "picturelib.folder2": "trip",
        "picturelib.latitude": "37.566500",
        "picturelib.longitude": "126.978000",
        "picturelib.country": KOREA,
        "picturelib.city": SEOUL,
    }


def test_picture_without_metadata_omits_what_is_unknown(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """No capture time, size or location: no ``taken_at``, no picture info, no location.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, {"trip/plain.jpg": {}})

    (picture,) = get("/v1/lastfolders?name=trip").entries

    tag = picture.item.getPictureInfoTag()
    assert (tag.fake_resolution, tag.fake_datetime_taken) == (None, None)
    assert _props(picture.item) == {
        "picturelib.media_type": "image",
        "picturelib.added_at": "2024-01-01 00:00:00",
        "picturelib.date": "2024-01-01",
        "picturelib.year": "2024",
        "picturelib.last_folder": "trip",
        # The folder levels come from the path, not the metadata: present without any of it
        # (levels 3-5 are "", which _props drops).
        "picturelib.folder1": source.local_dir.name,
        "picturelib.folder2": "trip",
    }


# The folder properties of a picture item, so the depth test compares only those.
FOLDER_LEVELS = [f"picturelib.folder{level}" for level in range(1, 6)] + ["picturelib.last_folder"]


def test_picture_folder_levels_are_the_first_five_from_the_source_root(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """``folder1``-``folder5`` count from the Source root folder; deeper levels are not exposed.

    ``deep.jpg`` sits seven folders down (``Photos`` and six below it): levels 6 and 7 (``e``,
    ``f``) have no property, while ``last_folder`` is still ``f``. ``shallow.jpg`` sits three
    down: ``folder4`` and ``folder5`` do not exist and are empty, so :func:`_props` drops them
    (that they are set is tested in ``tests/unit/test_lookup_items.py``). The Korean level checks
    the names pass through as stored (NFC here).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: Mapping[str, Fields] = {
        f"2024/{SEOUL}/c/d/e/f/deep.jpg": {},
        f"2024/{SEOUL}/shallow.jpg": {},
    }
    _library(library_db, make_source, files, name="Photos")

    (deep,) = get("/v1/lastfolders?name=f").entries
    (shallow,) = get(f"/v1/lastfolders?name={quote(SEOUL)}").entries

    levels = [
        {name: value for name, value in _props(found.item).items() if name in FOLDER_LEVELS}
        for found in (deep, shallow)
    ]
    assert levels == [
        {
            "picturelib.folder1": "Photos",
            "picturelib.folder2": "2024",
            "picturelib.folder3": SEOUL,
            "picturelib.folder4": "c",
            "picturelib.folder5": "d",
            "picturelib.last_folder": "f",
        },
        {
            "picturelib.folder1": "Photos",
            "picturelib.folder2": "2024",
            "picturelib.folder3": SEOUL,
            "picturelib.last_folder": SEOUL,
        },
    ]


def test_video_item_has_no_thumb(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A video clip is listed as ``media_type`` ``video`` without art.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, {"trip/clip.mp4": {}})

    (video,) = get("/v1/lastfolders?name=trip").entries

    assert (video.label, video.url) == ("clip.mp4", f"{source.local_dir}/trip/clip.mp4")
    assert [video.item.getArt(kind) for kind in ("thumb", "poster", "fanart")] == [""] * 3
    assert _props(video.item)["picturelib.media_type"] == "video"


def test_video_item_has_no_picture_info_tag(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A video clip gets no picture info tag, so Kodi plays it; ``taken_at`` stays a property.

    Kodi takes an item with a picture info tag for a picture, not a video
    (``CFileItem::IsVideo``): it would show the picture icon and open the clip as a slide.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    # Both the size and the time taken: either one alone would create the tag.
    fields: Fields = {"taken_at": "2024-05-03 11:58:21", "width": 1920, "height": 1080}
    _library(library_db, make_source, {"trip/clip.mp4": fields})

    (video,) = get("/v1/lastfolders?name=trip").entries

    assert not video.item.fake_has_picture_info
    assert _props(video.item)["picturelib.taken_at"] == "2024-05-03 11:58:21"


def test_picture_and_video_items_carry_the_stored_file_size(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Kodi's picture info window shows the item size: images and videos get the stored one (T252).

    A record without a size leaves the item at Kodi's 0.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: Mapping[str, Fields] = {
        "trip/IMG_1.jpg": {"file_size": 4_294_967_296},
        "trip/clip.mp4": {"file_size": 12_345},
        "trip/plain.jpg": {},
    }
    _library(library_db, make_source, files)

    listing = get("/v1/lastfolders?name=trip")

    assert sorted((e.label, e.item.fake_size) for e in listing.entries) == [
        ("IMG_1.jpg", 4_294_967_296),
        ("clip.mp4", 12_345),
        ("plain.jpg", 0),
    ]


def test_picture_and_video_items_carry_the_representative_date_as_their_date(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Kodi's sort by date reads the item's date-time: the representative date with its time.

    ``taken.jpg`` and the clip have a valid capture time. ``early.jpg`` was "taken" in 1980, an
    unset camera clock: its date is the time it was added, while ``InfoTagPicture`` keeps 1980.

    Catches: the capture time used as the date, the time of day lost, clips left without a date.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    files: Mapping[str, Fields] = {
        "trip/taken.jpg": {"taken_at": "2023-05-03 11:58:21"},
        "trip/clip.mp4": {"taken_at": "2023-06-04 01:02:03"},
        "trip/early.jpg": {"taken_at": "1980-01-01 00:00:00", "added_at": "2024-02-03 04:05:06"},
    }
    _library(library_db, make_source, files)

    listing = get("/v1/lastfolders?name=trip")

    assert {e.label: e.item.fake_date_time for e in listing.entries} == {
        "taken.jpg": "2023-05-03 11:58:21",
        "clip.mp4": "2023-06-04 01:02:03",
        "early.jpg": "2024-02-03 04:05:06",
    }


def test_folder_items_carry_no_date(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A folder beside pictures has no date of its own.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _, root, _ = _library(library_db, make_source, {"trip/a.jpg": {}, "trip/sub/b.jpg": {}})

    listing = get(f"/v1/folders?path={quote(f'{root}/trip')}")

    assert [(e.label, e.item.fake_date_time) for e in listing.entries] == [
        ("sub", None),
        ("a.jpg", "2024-01-01 00:00:00"),
    ]


# --- §4 the sort methods Kodi offers -----------------------------------------------------------

# (sortMethod, labelMask, label2Mask) in the order offered: unsorted, label, full path, size and
# date, by the values of Kodi's enum SORT_METHOD (SortFileItem.h, 20.5 and 21.3).
SORT_METHODS = [(method, "%L", "") for method in (40, 1, 35, 4, 3)]


def _sort_methods(kodi: fakekodi.State) -> list[tuple[object, object, object]]:
    """List the sort methods the last request offered, checking they precede the directory's end.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(sortMethod, labelMask, label2Mask)`` per ``addSortMethod`` call, in order.
    """
    assert kodi.plugin_calls[-1].function == "endOfDirectory"
    calls = [call.args for call in kodi.plugin_calls if call.function == "addSortMethod"]
    assert all(args["handle"] == HANDLE for args in calls)
    return [(args["sortMethod"], args["labelMask"], args["label2Mask"]) for args in calls]


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("/v1/albums?id=system.all-pictures", id="system-album"),
        pytest.param("/v1/albums?id=system.all-videos", id="videos-only"),
        pytest.param(f"/v1/albums?name={quote('상자')}", id="path-in-album-with-a-folder"),
        pytest.param("/v1/folders?path={box}", id="folder-with-a-subfolder"),
        pytest.param("/v1/lastfolders?name=Box", id="last-folder"),
        pytest.param("/v1/dates?year=2024", id="year"),
        pytest.param(f"/v1/places?country={quote(KOREA)}&city={quote(SEOUL)}", id="city"),
    ],
)
def test_picture_list_offers_kodis_sort_methods_unsorted_first(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
) -> None:
    """Kodi selects the first method unless the user chose one, so the add-on's order stays.

    The mask ``%L`` is the item's label, as Kodi shows it for a plugin that offers no sort method;
    without one the mask would be the title (``%T``), which these items do not have.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The list; ``{box}`` stands for the quoted folder.
    """
    place: Fields = {"country": KOREA, "city": SEOUL}
    files = {"Box/a.jpg": place, "Box/clip.mp4": {}, "Box/여행/b.jpg": {}}
    _, root, _ = _library(library_db, make_source, files)
    inside = Condition("items", "in", f"{root}/Box")
    smart_album(library_db, "상자", smart_query({"path": [inside]}))

    listing = get(url.replace("{box}", quote(f"{root}/Box")))

    assert not all(e.is_folder for e in listing.entries)
    assert _sort_methods(kodi) == SORT_METHODS


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("/v1/", id="entry-points"),
        pytest.param("/v1/albums", id="album-nodes"),
        pytest.param("/v1/albums?id=system.all-albums", id="album-list"),
        pytest.param("/v1/folders", id="source-roots"),
        pytest.param("/v1/folders?path={root}", id="folder-of-folders"),
        pytest.param("/v1/lastfolders", id="last-folders"),
        pytest.param("/v1/dates", id="years"),
        pytest.param("/v1/places", id="cities"),
    ],
)
def test_folder_only_list_offers_no_sort_methods(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
) -> None:
    """Folders have no size or date to sort by, and their order means something: it stays.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The list; ``{root}`` stands for the quoted Source root.
    """
    fields: Fields = {"country": KOREA, "city": SEOUL}
    _, root, _ = _library(library_db, make_source, {"Box/a.jpg": fields})

    listing = get(url.replace("{root}", quote(root)))

    assert listing.entries and all(e.is_folder for e in listing.entries)
    assert _sort_methods(kodi) == []


@pytest.mark.parametrize(
    ("url", "succeeded"),
    [("/v1/dates?year=1999", True), ("/v1/nothing", False)],
    ids=["empty", "failed"],
)
def test_list_without_items_offers_no_sort_methods(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
    succeeded: bool,
) -> None:
    """An empty or failed list has nothing to sort.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The list.
        succeeded: Whether it succeeds.
    """
    _library(library_db, make_source, {"Box/a.jpg": {}})

    listing = get(url)

    assert (listing.succeeded, listing.entries, _sort_methods(kodi)) == (succeeded, [], [])


def test_folder_items_carry_no_size(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A folder item is no file: it keeps Kodi's 0 though the picture in it has a size.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    _library(library_db, make_source, {"trip/IMG_1.jpg": {"file_size": 2048}})

    listing = get("/v1/lastfolders")

    assert [(e.label, e.is_folder, e.item.fake_size) for e in listing.entries] == [
        ("trip", True, 0)
    ]


@pytest.mark.parametrize(
    ("enabled", "geocode", "shown"),
    [
        (False, True, []),
        (True, False, ["picturelib.latitude", "picturelib.longitude"]),
        (
            True,
            True,
            [
                "picturelib.country",
                "picturelib.city",
                "picturelib.latitude",
                "picturelib.longitude",
            ],
        ),
    ],
    ids=["off", "coordinates", "places"],
)
def test_location_properties_follow_the_location_settings(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    enabled: bool,
    geocode: bool,
    shown: list[str],
) -> None:
    """Off hides all four; without conversion only coordinates show; with it all four.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
        shown: The location properties expected.
    """
    _library(library_db, make_source, {"trip/IMG_1.jpg": FULL})
    _set_location(kodi, enabled, geocode)

    (picture,) = get("/v1/lastfolders?name=trip").entries

    location = {"picturelib.latitude", "picturelib.longitude", "picturelib.country"}
    location.add("picturelib.city")
    assert sorted(set(_props(picture.item)) & location) == sorted(shown)


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [
        (-33.86881234, 151.2093, ("-33.868812", "151.209300")),
        (0.0, 0.0, ("0.000000", "0.000000")),
        (1.0000006, -0.1234564, ("1.000001", "-0.123456")),
    ],
    ids=["sydney", "zero", "rounding"],
)
def test_coordinates_have_six_decimals(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    latitude: float,
    longitude: float,
    expected: tuple[str, str],
) -> None:
    """Latitude and longitude are shown with six decimals; zero is a value, not "missing".

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        latitude: The stored latitude.
        longitude: The stored longitude.
        expected: The two property values.
    """
    fields: Fields = {"latitude": latitude, "longitude": longitude}
    _library(library_db, make_source, {"trip/a.jpg": fields})

    (picture,) = get("/v1/lastfolders?name=trip").entries

    props = _props(picture.item)
    assert (props["picturelib.latitude"], props["picturelib.longitude"]) == expected


# --- §1 validity scope -------------------------------------------------------------------------

SPREAD: dict[str, Fields] = {
    "2024/a.jpg": {"taken_at": "2024-03-01 00:00:00", "country": KOREA, "city": SEOUL},
    "b.jpg": {},
}


def test_disconnected_source_keeps_its_folder_items_with_database_counts(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
) -> None:
    """Folder, year and city items of an unreachable Source stay, counted from the database.

    ``b.jpg`` has no capture time: it is in 2024, the year it was added.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    source, root, _ = _library(library_db, make_source, SPREAD)
    kodi.disconnect(source.path)

    roots = get("/v1/folders").entries
    years = get("/v1/dates").entries
    cities = get("/v1/places").entries

    assert [(e.label, _props(e.item)["picturelib.count"]) for e in roots] == [(source.name, "2")]
    assert roots[0].item.getArt("thumb") == f"{source.local_dir}/2024/a.jpg"
    assert [(e.label, _props(e.item)["picturelib.count"]) for e in years] == [("2024", "2")]
    assert [(e.label, _props(e.item)["picturelib.count"]) for e in cities] == [(SEOUL, "1")]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("/v1/folders?path={root}", ["2024"]),
        ("/v1/dates?year=2024", []),
        (f"/v1/places?country={KOREA}&city={SEOUL}", []),
        ("/v1/albums?id=system.all-media", []),
    ],
    ids=["folder", "year", "city", "album"],
)
def test_disconnected_source_lists_no_pictures(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    url: str,
    expected: list[str],
) -> None:
    """Opening an item of an unreachable Source lists its subfolders but none of its pictures.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        url: The request; ``{root}`` is the Source root.
        expected: The labels.
    """
    source, root, _ = _library(library_db, make_source, SPREAD)
    kodi.disconnect(source.path)

    assert _labels(get(url.format(root=quote(root)))) == expected
    assert _picture_count(library_db) == 2


def test_folder_thumb_is_not_checked_for_access(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """The representative of a folder is its first image even when that file is gone.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, {"a/1.jpg": {}, "a/2.jpg": {}})
    (source.local_dir / "a" / "1.jpg").unlink()

    (folder,) = get("/v1/lastfolders").entries

    assert folder.item.getArt("thumb") == f"{source.local_dir}/a/1.jpg"
    assert _labels(get("/v1/lastfolders?name=a")) == ["2.jpg"]


def test_folder_art_is_its_representative_in_every_slot(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """A folder item's ``thumb``, ``poster`` and ``fanart`` are all its representative picture.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source, _, _ = _library(library_db, make_source, {"a/1.jpg": {}})

    (folder,) = get("/v1/lastfolders").entries

    path = f"{source.local_dir}/a/1.jpg"
    assert [folder.item.getArt(kind) for kind in ("thumb", "poster", "fanart")] == [path] * 3


def test_source_gone_from_sources_xml_is_neither_listed_nor_counted(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
) -> None:
    """Records outlive their Source definition until Clean, but no list or count shows them.

    The records stay in the library (PRD §7.4.1); the folder path is unknown (§3).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
    """
    _library(library_db, make_source, {"a.jpg": {}, "b.mp4": {}}, kind="smb", name="share")
    _define_sources(kodi)

    roots = get("/v1/folders")
    folder = get(f"/v1/folders?path={quote('smb://nas/share')}")
    system_items = get("/v1/albums?id=system.system-albums").entries
    album_counts = [_props(e.item)["picturelib.count"] for e in system_items]

    assert (roots.succeeded, roots.entries, folder.succeeded, folder.entries) == (
        True,
        [],
        True,
        [],
    )
    assert [line for line in _warnings(kodi) if "smb://nas/share" in line] != []
    assert album_counts == ["0", "0", "0", "0", "0", "0", "0", "0", "0"]
    assert _labels(get("/v1/lastfolders")) == []
    assert _picture_count(library_db) == 2


# --- §7 credentials ----------------------------------------------------------------------------


def _crawl(get: Get) -> list[Entry]:
    """Open ``/v1/`` and every folder item below it, breadth first.

    Args:
        get: The request function.

    Returns:
        Every entry of every listing; every listing must succeed.
    """
    queue = [f"{BASE}/v1/"]
    seen: set[str] = set()
    found: list[Entry] = []
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        listing = get(url)
        assert listing.succeeded, url
        found += listing.entries
        queue += [e.url for e in listing.entries if e.is_folder]
    return found


@pytest.mark.parametrize("credentials", ["inline", "store"])
def test_no_item_path_or_property_carries_credentials(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    get: Get,
    kodi: fakekodi.State,
    credentials: str,
) -> None:
    """Every item of every path of an SMB Source is free of ``//user:pw@``; so is the log.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
        kodi: The fake Kodi state.
        credentials: How the Source carries its credentials.
    """
    files: dict[str, Fields] = {f"{SEOUL_NFD}/a.jpg": FULL, "b.mp4": {}, "c/d.jpg": {}}
    _library(library_db, make_source, files, kind="smb", credentials=credentials, name="share")

    entries = _crawl(get)

    pictures = [e for e in entries if not e.is_folder]
    assert {e.url for e in pictures} == {
        f"smb://nas/share/{SEOUL_NFD}/a.jpg",
        "smb://nas/share/b.mp4",
        "smb://nas/share/c/d.jpg",
    }
    for found in entries:
        tag = found.item.getPictureInfoTag()
        shown = repr((found.label, found.url, vars(found.item), vars(tag)))
        assert not CREDENTIALS.search(shown), shown
    assert "user:pw" not in "\n".join(message for message, _ in kodi.log)


# --- §5 the library version signal -------------------------------------------------------------


def test_successful_write_changes_the_library_version_and_reload_lists_the_change(
    make_source: SourceBuilder, get: Get, jpeg_bytes: Callable[..., bytes]
) -> None:
    """A scan that adds a picture changes ``PictureLib.LibraryVersion``; the new URL shows it.

    Args:
        make_source: The Source builder.
        get: The request function.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    before = session.get_home_property("PictureLib.LibraryVersion")
    widget = "/v1/albums?id=system.recently-added&limit=20&reload={}"
    assert _labels(get(widget.format(before))) == ["a.jpg"]

    (source.local_dir / "b.jpg").write_bytes(jpeg_bytes())
    scan([source.path])
    after = session.get_home_property("PictureLib.LibraryVersion")

    assert after not in ("", before)
    assert sorted(_labels(get(widget.format(after)))) == ["a.jpg", "b.jpg"]
