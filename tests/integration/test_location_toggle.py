"""The four location setting transitions across scan, lookup and smart albums (T115, AC 9).

PRD §7.14's table, with "next processing" being the next scan, which re-processes the records
whose ``location_state`` differs from the settings (data-model §6.1):

| transition     | now                                          | next processing                |
|----------------|----------------------------------------------|--------------------------------|
| location on    | nothing                                      | read coordinates; places if on |
| location off   | location hidden, place conditions as stored  | clear coordinates and places   |
| conversion on  | nothing                                      | places from stored coordinates |
| conversion off | places hidden, place conditions as stored    | clear places, keep coordinates |

Place conditions always compare the stored country and city (T233): they have no value once
the next scan clears them.

Each transition starts from a library a real scan built from generated JPEGs in folders named
in Korean and Japanese, then reads it through the real entry points: the plug-in's ``/v1/``
routes (picture item properties, the Places entry point, ``/v1/places``, the Albums by places
node, two smart albums ``city eq Seoul`` and ``city ne Seoul``). Expected values are literals.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import unicodedata
from pathlib import Path
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple, cast
from urllib.parse import quote

import fakekodi
import pytest
import xbmcgui
import xbmcvfs
from fakekodi import Source
from picturelib import entry
from picturelib.domain.smart import Condition, SmartQuery
from picturelib.library.scan import ScanResult, scan
from picturelib.storage import smart

from integration.library_builder import smart_album, smart_query

MTIME = 1_714_737_501  # 2024-05-03 11:58:21 UTC
SEOUL_GPS = (37.5665, 126.978)
TOKYO_GPS = (35.6895, 139.6917)
SEOUL_DIR = "서울"  # "Seoul" in Hangul
TOKYO_DIR = "東京"  # "Tokyo" in kanji
BASE = "plugin://script.picturelib"
HANDLE = 7
ALL = ["a.jpg", "b.jpg", "plain.jpg"]
EQ_SEOUL = smart_query({"place": [Condition("city", "eq", "Seoul")]})
NE_SEOUL = smart_query({"place": [Condition("city", "ne", "Seoul")]})
LOCATION_PROPERTIES = (
    "picturelib.latitude",
    "picturelib.longitude",
    "picturelib.country",
    "picturelib.city",
)

Settings = Tuple[bool, bool]
Columns = Tuple[Optional[float], Optional[float], Optional[str], Optional[str], Optional[str],
                Optional[str], int]  # fmt: skip
Stored = Dict[str, Columns]
View = Dict[str, object]
JpegBuilder = Callable[..., bytes]
Item = xbmcgui.ListItem
Get = Callable[[str], List[Item]]


# --- helpers ----------------------------------------------------------------------------------


class _Library(NamedTuple):
    """A scanned library and its two smart albums.

    Attributes:
        source: The fake Source holding the pictures.
        eq_seoul: The public ID of the ``city eq Seoul`` album.
        ne_seoul: The public ID of the ``city ne Seoul`` album.
    """

    source: Source
    eq_seoul: str
    ne_seoul: str


def _set_location(kodi: fakekodi.State, settings: Settings) -> None:
    """Set "Use Exif location" and "Convert coordinates to country/city".

    Args:
        kodi: The fake Kodi state.
        settings: ``(location_enabled, location_geocode)``.
    """
    kodi.settings["location_enabled"], kodi.settings["location_geocode"] = settings


def _library(
    kodi: fakekodi.State,
    conn: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    settings: Settings,
) -> _Library:
    """Scan three pictures with the given settings and save the two smart albums.

    ``서울/a.jpg`` was taken in Seoul, ``東京/b.jpg`` in Tokyo, ``plain.jpg`` has no position.

    Args:
        kodi: The fake Kodi state.
        conn: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        settings: The location settings of the first scan.

    Returns:
        The library.
    """
    files = {
        f"{SEOUL_DIR}/a.jpg": jpeg_bytes(gps=SEOUL_GPS),
        f"{TOKYO_DIR}/b.jpg": jpeg_bytes(gps=TOKYO_GPS),
        "plain.jpg": jpeg_bytes(),
    }
    source = make_source(files)
    for rel in files:
        os.utime(source.local_dir / rel, (MTIME, MTIME))
    _set_location(kodi, settings)
    assert scan([source.path]) == ScanResult(3, 0, 0, 0, [], [], False)
    eq_seoul = smart_album(conn, "서울에서", EQ_SEOUL)  # "in Seoul"
    ne_seoul = smart_album(conn, "서울 밖", NE_SEOUL)  # "outside Seoul"
    return _Library(source, eq_seoul, ne_seoul)


def _stored(conn: sqlite3.Connection) -> Stored:
    """Read the location columns of every record, coordinates rounded to 4 decimals.

    Args:
        conn: A library connection.

    Returns:
        ``(latitude, longitude, country, city, country_cmp, city_cmp, location_state)`` by file
        name.
    """
    rows = conn.execute(
        "SELECT file_name, latitude, longitude, country, city, country_cmp, city_cmp,"
        " location_state FROM picture"
    )
    return {
        name: (
            None if lat is None else round(lat, 4),
            None if lon is None else round(lon, 4),
            country,
            city,
            country_cmp,
            city_cmp,
            state,
        )
        for name, lat, lon, country, city, country_cmp, city_cmp, state in rows
    }


@pytest.fixture
def get(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Get:
    """Give the test a function that requests a ``/v1/`` URL as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``get(path)``: the listed items of ``plugin://script.picturelib<path>``, in order.
    """

    def request(path: str) -> list[Item]:
        """Invoke ``default.py`` for one URL and collect the items it added.

        Args:
            path: The URL after :data:`BASE`.

        Returns:
            The items.
        """
        url, _, query = (BASE + path).partition("?")
        monkeypatch.setattr(sys, "argv", [url, str(HANDLE), "?" + query if query else ""])
        kodi.plugin_calls.clear()
        entry.run_default()
        found: list[Item] = []
        for call in kodi.plugin_calls:
            if call.function == "addDirectoryItems":
                added = cast("list[tuple[str, Item, bool]]", call.args["items"])
                found += [item for _, item, _ in added]
            elif call.function == "addDirectoryItem":
                found.append(cast(Item, call.args["listitem"]))
        return found

    return request


def _labels(items: list[Item]) -> list[str]:
    """Give the labels of listed items.

    Args:
        items: The items.

    Returns:
        The labels, in order.
    """
    return [item.getLabel() for item in items]


def _view(get: Get, library: _Library) -> View:
    """Read everything the location settings may hide, through the plug-in's routes.

    Args:
        get: The request function.
        library: The library.

    Returns:
        ``props``: the location properties of ``a.jpg``'s item; ``entry_point``: whether ``/v1/``
        lists Places; ``places``: ``/v1/places``; ``node_shown``: whether ``/v1/albums`` lists
        Albums by places; ``node``: that node's folders; ``eq`` and ``ne``: the smart albums'
        pictures, sorted.
    """
    (seoul,) = get(f"/v1/lastfolders?name={quote(SEOUL_DIR)}")
    return {
        "props": {name: seoul.getProperty(name) for name in LOCATION_PROPERTIES
                  if seoul.getProperty(name)},
        "entry_point": "Places" in _labels(get("/v1/")),
        "places": _labels(get("/v1/places")),
        "node_shown": "Albums by places" in _labels(get("/v1/albums")),
        "node": _labels(get("/v1/albums?id=system.albums-by-places")),
        "eq": sorted(_labels(get(f"/v1/albums?id={library.eq_seoul}"))),
        "ne": sorted(_labels(get(f"/v1/albums?id={library.ne_seoul}"))),
    }  # fmt: skip


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Record the name of every JPEG opened through ``xbmcvfs.File``; the fake still opens it.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
        The opened file names, in order; the test clears it when it wants.
    """
    names: list[str] = []

    class Recording(xbmcvfs.File):
        """The fake file, which notes the JPEGs it opens."""

        def __init__(self, filepath: str, mode: str | None = None) -> None:
            """Note the file name of a JPEG, then open it.

            Args:
                filepath: The file path.
                mode: The open mode.
            """
            if filepath.endswith(".jpg"):
                names.append(Path(filepath).name)
            super().__init__(filepath, mode)

    monkeypatch.setattr(xbmcvfs, "File", Recording)
    yield names


# --- expected values --------------------------------------------------------------------------

SEOUL_PLACE = ("South Korea", "Seoul", "south korea", "seoul")
TOKYO_PLACE = ("Japan", "Tokyo", "japan", "tokyo")
NO_PLACE = (None, None, None, None)
PLACES: Stored = {
    "a.jpg": (37.5665, 126.978, *SEOUL_PLACE, 2),
    "b.jpg": (35.6895, 139.6917, *TOKYO_PLACE, 2),
    "plain.jpg": (None, None, *NO_PLACE, 2),
}
COORDINATES: Stored = {
    "a.jpg": (37.5665, 126.978, *NO_PLACE, 1),
    "b.jpg": (35.6895, 139.6917, *NO_PLACE, 1),
    "plain.jpg": (None, None, *NO_PLACE, 1),
}
CLEARED: Stored = {name: (None, None, *NO_PLACE, 0) for name in ALL}

LAT_LON = {"picturelib.latitude": "37.566500", "picturelib.longitude": "126.978000"}
NOTHING_SHOWN: View = {
    "props": {}, "entry_point": False, "places": [], "node_shown": False, "node": [],
    "eq": [], "ne": ALL,
}  # fmt: skip
COORDINATES_SHOWN: View = {**NOTHING_SHOWN, "props": LAT_LON}
PLACES_SHOWN: View = {
    "props": {**LAT_LON, "picturelib.country": "South Korea", "picturelib.city": "Seoul"},
    "entry_point": True, "places": ["Seoul", "Tokyo"], "node_shown": True,
    "node": ["Seoul", "Tokyo"], "eq": ["a.jpg"], "ne": ["b.jpg", "plain.jpg"],
}  # fmt: skip
# Places on, but no record has one yet: the entry points are there and empty.
PLACES_ON_NONE_STORED: View = {**NOTHING_SHOWN, "entry_point": True, "node_shown": True}
# Places hidden while the stored ones remain: the smart albums still compare them (T233).
STORED_PLACES_COMPARED: View = {"eq": ["a.jpg"], "ne": ["b.jpg", "plain.jpg"]}


class Transition(NamedTuple):
    """One row of the PRD §7.14 table, with what each read path shows.

    Attributes:
        before: The settings the library was scanned with.
        after: The settings after the user's change.
        stored_before: The location columns the first scan stored (and keeps until the next).
        now: What the read paths show right after the change, before any scan.
        stored_after: The location columns after the next scan.
        after_scan: What the read paths show after the next scan.
    """

    before: Settings
    after: Settings
    stored_before: Stored
    now: View
    stored_after: Stored
    after_scan: View


TRANSITIONS = {
    "location-on": Transition(
        (False, True), (True, True), CLEARED, PLACES_ON_NONE_STORED, PLACES, PLACES_SHOWN
    ),
    "location-on-without-conversion": Transition(
        (False, False), (True, False), CLEARED, NOTHING_SHOWN, COORDINATES, COORDINATES_SHOWN
    ),
    "location-off": Transition(
        (True, True),
        (False, True),
        PLACES,
        {**NOTHING_SHOWN, **STORED_PLACES_COMPARED},
        CLEARED,
        NOTHING_SHOWN,
    ),
    "location-off-without-conversion": Transition(
        (True, False), (False, False), COORDINATES, NOTHING_SHOWN, CLEARED, NOTHING_SHOWN
    ),
    "conversion-on": Transition(
        (True, False),
        (True, True),
        COORDINATES,
        {**PLACES_ON_NONE_STORED, "props": LAT_LON},
        PLACES,
        PLACES_SHOWN,
    ),
    "conversion-off": Transition(
        (True, True),
        (True, False),
        PLACES,
        {**COORDINATES_SHOWN, **STORED_PLACES_COMPARED},
        COORDINATES,
        COORDINATES_SHOWN,
    ),
}
by_transition = pytest.mark.parametrize(
    "transition", list(TRANSITIONS.values()), ids=list(TRANSITIONS)
)


# --- (a) now: before the next scan ------------------------------------------------------------


@by_transition
def test_changing_a_setting_rewrites_no_record_even_after_every_read_path_ran(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    transition: Transition,
) -> None:
    """Until the next scan the stored columns stay as the first scan wrote them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        transition: The table row.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, transition.before)
    assert _stored(library_db) == transition.stored_before
    _set_location(kodi, transition.after)

    _view(get, library)

    assert _stored(library_db) == transition.stored_before


@by_transition
def test_read_paths_hide_at_once_what_the_table_hides(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    transition: Transition,
) -> None:
    """Items, places, the places node and place conditions follow the new settings at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        transition: The table row.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, transition.before)
    _set_location(kodi, transition.after)

    assert _view(get, library) == transition.now


@pytest.mark.parametrize("hidden", [(False, True), (True, False)], ids=["location", "conversion"])
def test_hidden_places_come_back_unscanned_once_the_setting_is_on_again(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    hidden: Settings,
) -> None:
    """Off then on again without a scan between: everything shows as before.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        hidden: The settings that hide places for a while.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, True))
    _set_location(kodi, hidden)
    _view(get, library)
    _set_location(kodi, (True, True))

    assert _view(get, library) == PLACES_SHOWN


@pytest.mark.parametrize("hidden", [(False, True), (True, False)], ids=["location", "conversion"])
def test_hiding_places_keeps_the_stored_smart_definitions(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    hidden: Settings,
) -> None:
    """Hiding places does not remove a place condition from its album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        hidden: The settings that hide places.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, True))
    _set_location(kodi, hidden)

    _view(get, library)

    assert _definitions(library_db, library) == (EQ_SEOUL, NE_SEOUL)


def _definitions(
    conn: sqlite3.Connection, library: _Library
) -> tuple[SmartQuery | None, SmartQuery | None]:
    """Load the stored definitions of the two smart albums.

    Args:
        conn: A library connection.
        library: The library.

    Returns:
        The ``eq`` and the ``ne`` album's definition.
    """
    found = []
    for public_id in (library.eq_seoul, library.ne_seoul):
        (album_id,) = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,))
        found.append(smart.load_smart(conn, int(album_id[0])))
    return found[0], found[1]


# --- (b) and (c): after the next scan ---------------------------------------------------------


@by_transition
def test_next_scan_reprocesses_every_record_of_the_old_state(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    transition: Transition,
) -> None:
    """All three records were processed with the old settings: the scan updates all three.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        transition: The table row.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, transition.before)
    _set_location(kodi, transition.after)

    assert scan([library.source.path]) == ScanResult(0, 3, 0, 0, [], [], False)


@by_transition
def test_next_scan_clears_or_fills_the_columns_as_the_table_says(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    transition: Transition,
) -> None:
    """Coordinates, places, their ``_cmp`` keys and ``location_state`` after the next scan.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        transition: The table row.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, transition.before)
    _set_location(kodi, transition.after)

    scan([library.source.path])

    assert _stored(library_db) == transition.stored_after


@by_transition
def test_read_paths_after_the_next_scan_show_what_the_table_says(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    transition: Transition,
) -> None:
    """Items, places and both smart albums after the next scan.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        transition: The table row.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, transition.before)
    _set_location(kodi, transition.after)

    scan([library.source.path])

    assert _view(get, library) == transition.after_scan


@by_transition
def test_next_scan_leaves_a_record_already_at_the_new_state_unread(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    opened: list[str],
    transition: Transition,
) -> None:
    """After the Seoul folder alone was scanned, the whole scan does not open ``a.jpg``.

    A scan after that opens nothing: every record is at the new state.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        opened: The JPEGs opened so far.
        transition: The table row.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, transition.before)
    _set_location(kodi, transition.after)
    seoul = scan([f"{library.source.local_dir}/{SEOUL_DIR}"])
    opened.clear()

    whole = scan([library.source.path])
    in_whole = list(opened)
    opened.clear()
    again = scan([library.source.path])

    assert (seoul, whole, again) == (
        ScanResult(0, 1, 0, 0, [], [], False),
        ScanResult(0, 2, 0, 0, [], [], False),
        ScanResult(0, 0, 0, 0, [], [], False),
    )
    assert ("a.jpg" in in_whole, opened) == (False, [])


def test_conversion_on_fills_places_from_the_stored_coordinates_without_opening_a_file(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    opened: list[str],
) -> None:
    """``a.jpg`` now holds Tokyo, under its old modification time: it stays Seoul, unopened.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        opened: The JPEGs opened so far.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, False))
    seoul = library.source.local_dir / SEOUL_DIR / "a.jpg"
    seoul.write_bytes(jpeg_bytes(gps=TOKYO_GPS))
    os.utime(seoul, (MTIME, MTIME))
    _set_location(kodi, (True, True))
    opened.clear()

    scan([library.source.path])

    assert (_stored(library_db)["a.jpg"], opened) == ((37.5665, 126.978, *SEOUL_PLACE, 2), [])


def test_conversion_on_reads_a_file_modified_since_its_last_scan(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``a.jpg`` now holds Tokyo under a new modification time: its stored position is stale.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, False))
    seoul = library.source.local_dir / SEOUL_DIR / "a.jpg"
    seoul.write_bytes(jpeg_bytes(gps=TOKYO_GPS))
    os.utime(seoul, (MTIME + 3600, MTIME + 3600))
    _set_location(kodi, (True, True))

    scan([library.source.path])

    assert _stored(library_db)["a.jpg"] == (35.6895, 139.6917, *TOKYO_PLACE, 2)


def test_conversion_on_stores_the_new_disk_path_of_a_folder_renamed_to_nfd(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The Seoul folder is now in NFD on disk: the record gets its place and the new path at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, False))
    seoul_nfd = unicodedata.normalize("NFD", SEOUL_DIR)
    (library.source.local_dir / SEOUL_DIR).rename(library.source.local_dir / seoul_nfd)
    _set_location(kodi, (True, True))

    scan([library.source.path])

    row = library_db.execute(
        "SELECT rel_path, city, location_state FROM picture WHERE file_name = 'a.jpg'"
    ).fetchone()
    assert row == (f"{seoul_nfd}/a.jpg", "Seoul", 2)


def test_conversion_on_after_conversion_off_restores_places_without_reading_files(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    opened: list[str],
) -> None:
    """Off, scan, on, scan: places and both smart albums are back; the second scan opens nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        opened: The JPEGs opened so far.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, True))
    _set_location(kodi, (True, False))
    scan([library.source.path])
    _set_location(kodi, (True, True))
    opened.clear()

    scan([library.source.path])

    assert (_stored(library_db), opened) == (PLACES, [])
    assert _view(get, library) == PLACES_SHOWN


def test_location_off_then_on_reads_the_files_again_and_restores_everything(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    get: Get,
    opened: list[str],
) -> None:
    """Off, scan, on, scan: the cleared coordinates are read from the files, places follow.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        opened: The JPEGs opened so far.
    """
    library = _library(kodi, library_db, make_source, jpeg_bytes, (True, True))
    _set_location(kodi, (False, True))
    scan([library.source.path])
    _set_location(kodi, (True, True))
    opened.clear()

    scan([library.source.path])

    assert (_stored(library_db), sorted(opened)) == (PLACES, ALL)
    assert _view(get, library) == PLACES_SHOWN
