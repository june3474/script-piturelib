"""Service-level tests of smart albums (tasks T114, T119, AC 15, AC 20, FR-029-FR-031).

The storage layer's evaluation (operators, nested Sources, sort orders, the ``album`` condition's
SQL, SQL text) is tested in ``test_smart_storage.py`` and ``test_smart_album_query_v1.py``. Here:

- the ``smart`` resolver and result count of ``library.albums``: the definition's sort order, a
  database count capped by ``limit``; a damaged definition resolves to nothing with a warning;
- ``album`` conditions: the target's current database result (a smart target with its
  ``limit``), resolved by the service; a cycle a damaged database holds ends, with a warning;
- ``limit`` applies to the pictures that pass the validity check (smart-album-query §5);
- country and city conditions compare the stored values whatever the location settings (T233);
- a standard album with a smart member expands to the smart album's result;
- ``check_smart`` for the manager's Check window;
- the external lookup (AC 20) and the slideshow of a smart album.

Records under ``/m/P`` come from ``library_builder``; tests that need the validity check use
files of fake Sources. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import random
import sqlite3
import sys
from typing import Any, Callable, Dict, List, Mapping, MutableSequence, Sequence, Tuple, cast

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from picturelib import entry
from picturelib.domain.albums import Member, MemberAlbum, Picture
from picturelib.domain.smart import (
    Category,
    Condition,
    SmartQuery,
    Sort,
    ValidationError,
    ValidationLocation,
)
from picturelib.library import albums
from picturelib.library.scan import scan
from picturelib.slideshow import playlist
from picturelib.storage import db, migrations, smart

from integration.library_builder import EVERY_FILE, add, record, smart_album

ROOTS = ("/m/P",)
PATH_ASC = Sort("path", "asc")
TAKEN_ASC = Sort("taken_at", "asc")
CATEGORIES = ("media", "date", "place", "folder", "album", "path")
# The media type alone selects nothing (T227): "the images" also needs a condition every file meets.
IMAGES = {"media": [Condition("media_type", "is", "image")], "folder": [EVERY_FILE]}


def _query(
    conditions: Mapping[str, Sequence[Condition]] | None = None,
    sort: Sort = PATH_ASC,
    limit: int | None = None,
) -> SmartQuery:
    """Build a valid definition whose categories are joined by AND, without parentheses.

    Args:
        conditions: The conditions of each category that has any, by category name; ``None``
            gives every file (``EVERY_FILE``), ``{}`` no condition at all (an empty album).
        sort: The sort order.
        limit: The definition's limit.

    Returns:
        The definition.
    """
    given = {"folder": [EVERY_FILE]} if conditions is None else conditions
    return SmartQuery(
        tuple(Category(name, "and", 0, 0, tuple(given.get(name, ()))) for name in CATEGORIES),
        sort,
        limit,
    )


def _path_in_query(
    folder: str, media_type: str | None = None, sort: Sort = TAKEN_ASC
) -> SmartQuery:
    """Build a valid definition for the items directly in one folder.

    Args:
        folder: The folder identity key.
        media_type: Optional ``image`` or ``video`` filter.
        sort: The sort order.

    Returns:
        A path ``in`` definition with the optional independent media condition.
    """
    conditions: dict[str, list[Condition]] = {"path": [Condition("items", "in", folder)]}
    if media_type is not None:
        conditions["media"] = [Condition("media_type", "is", media_type)]
    return _query(conditions, sort=sort)


def _names(conn: sqlite3.Connection, ids: Sequence[int]) -> list[str]:
    """Turn picture IDs into file names, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The file names.
    """
    by_id = dict(conn.execute("SELECT id, file_name FROM picture").fetchall())
    return [by_id[picture_id] for picture_id in ids]


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning-level log lines.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


def _count(conn: sqlite3.Connection, public_id: str) -> int:
    """Give an album's database result count from the album list.

    Args:
        conn: A library connection.
        public_id: The album.

    Returns:
        Its ``picture_count``.
    """
    (view,) = [view for view in albums.album_list(conn, ROOTS) if view.public_id == public_id]
    return view.picture_count


def _mixed(conn: sqlite3.Connection) -> None:
    """Add three images and two clips with capture times, under ``/m/P``.

    Args:
        conn: A library connection.
    """
    add(
        conn,
        record("/m/P/a.jpg", taken_at="2024-03-01 00:00:00"),
        record("/m/P/b.mp4", taken_at="2024-05-01 00:00:00"),
        record("/m/P/c.jpg", taken_at="2024-01-01 00:00:00"),
        record("/m/P/d.jpg", taken_at="2024-04-01 00:00:00"),
        record("/m/P/e.mov"),
    )


# --- the resolver and the count ---------------------------------------------------------------


def test_smart_album_resolves_to_its_matches_in_the_definition_order(
    library_db: sqlite3.Connection,
) -> None:
    """Images by capture time, newest first: d, a, c; the clips are left out.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    newest = smart_album(library_db, "Newest", _query(IMAGES, Sort("taken_at", "desc")))

    found = albums.resolve_album(library_db, ROOTS, newest)

    assert _names(library_db, found) == ["d.jpg", "a.jpg", "c.jpg"]


def test_random_smart_album_uses_the_given_random_source(library_db: sqlite3.Connection) -> None:
    """Seed 7 shuffles the four images (by ID) as the 4th, 2nd, 1st, 3rd.

    Args:
        library_db: A library connection.
    """
    add(library_db, *(record(f"/m/P/{name}.jpg") for name in ("a", "b", "c", "d")))
    shuffled = smart_album(library_db, "Shuffled", _query(sort=Sort("random", None)))

    found = albums.resolve_album(library_db, ROOTS, shuffled, random.Random(7))

    assert _names(library_db, found) == ["d.jpg", "b.jpg", "a.jpg", "c.jpg"]


def test_smart_album_count_is_its_database_result_count(library_db: sqlite3.Connection) -> None:
    """Three images match: the album list counts 3.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    images = smart_album(library_db, "Images", _query(IMAGES))

    assert _count(library_db, images) == 3


# --- a damaged definition ---------------------------------------------------------------------


def _damage(conn: sqlite3.Connection, public_id: str) -> None:
    """Delete one of a smart album's five category rows, as a damaged database may hold.

    Args:
        conn: A library connection.
        public_id: The smart album.
    """
    with conn:
        conn.execute(
            "DELETE FROM smart_category WHERE category = 'album'"
            " AND album_id = (SELECT id FROM album WHERE public_id = ?)",
            (public_id,),
        )


def test_damaged_smart_album_resolves_to_nothing_with_a_warning(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Four category rows instead of five: no pictures and a warning naming the album, no error.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _mixed(library_db)
    images = smart_album(library_db, "Images", _query(IMAGES))
    _damage(library_db, images)

    found = albums.resolve_album(library_db, ROOTS, images)

    assert (found, [line for line in _warnings(kodi) if images in line] != []) == ([], True)


def test_damaged_smart_album_counts_0_with_a_warning(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The album list counts the damaged album 0 and logs why.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _mixed(library_db)
    images = smart_album(library_db, "Images", _query(IMAGES))
    _damage(library_db, images)

    assert (_count(library_db, images), [w for w in _warnings(kodi) if images in w] != []) == (
        0,
        True,
    )


@pytest.mark.parametrize(
    "conditions",
    [
        pytest.param({}, id="no-conditions"),
        pytest.param({"media": IMAGES["media"]}, id="pictures-only"),
    ],
)
def test_stored_definition_without_conditions_opens_resolves_to_nothing_and_counts_0(
    library_db: sqlite3.Connection, kodi: fakekodi.State, conditions: dict[str, list[Condition]]
) -> None:
    """An old album without date, place, folder or album conditions is empty, not damaged (T227).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        conditions: Its stored conditions.
    """
    _mixed(library_db)
    empty = smart_album(library_db, "Empty", _query(conditions))

    loaded = smart.load_smart(library_db, _album_id(library_db, empty))
    found = albums.resolve_album(library_db, ROOTS, empty)

    assert (loaded, found, _count(library_db, empty)) == (_query(conditions), [], 0)
    assert [line for line in _warnings(kodi) if empty in line] == []


# --- album conditions -------------------------------------------------------------------------


def _standard(conn: sqlite3.Connection, name: str, members: Sequence[Member]) -> str:
    """Save a standard album through the service.

    Args:
        conn: A library connection.
        name: The album name.
        members: Its members in order.

    Returns:
        Its public ID.
    """
    return albums.save_standard(conn, None, name, None, members).public_id


def _pictures(ids: Mapping[str, int], *keys: str) -> list[Member]:
    """Give picture members by identity key.

    Args:
        ids: Record IDs by identity key, from ``library_builder.add``.
        *keys: The identity keys, in member order.

    Returns:
        The members.
    """
    return [Picture(ids[key], key) for key in keys]


def _in(public_id: str) -> Mapping[str, Sequence[Condition]]:
    """Give the conditions of a definition holding the pictures of one album.

    Args:
        public_id: The target album.

    Returns:
        One ``album in`` condition.
    """
    return {"album": [Condition("album", "in", public_id)]}


def _album_id(conn: sqlite3.Connection, public_id: str) -> int:
    """Look up an album's internal ID.

    Args:
        conn: A library connection.
        public_id: The album's public ID.

    Returns:
        The internal ID.
    """
    return int(conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()[0])


def test_album_condition_on_an_empty_smart_album_holds_nothing(
    library_db: sqlite3.Connection,
) -> None:
    """The media type alone is empty (T227): "in Images" lists nothing, "not in Images" all.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    empty = smart_album(library_db, "Images", _query({"media": IMAGES["media"]}))
    inside = smart_album(library_db, "Inside", _query(_in(empty)))
    outside = smart_album(
        library_db, "Outside", _query({"album": [Condition("album", "not_in", empty)]})
    )

    assert albums.resolve_album(library_db, ROOTS, inside) == []
    assert _names(library_db, albums.resolve_album(library_db, ROOTS, outside)) == [
        "a.jpg",
        "b.mp4",
        "c.jpg",
        "d.jpg",
        "e.mov",
    ]


def test_standard_album_with_an_empty_smart_member_holds_only_its_other_members(
    library_db: sqlite3.Connection,
) -> None:
    """Members c and the empty "Images" (media alone): c only, counted 1.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    empty = smart_album(library_db, "Images", _query({"media": IMAGES["media"]}))
    members = _pictures(ids, "/m/P/c.jpg") + [MemberAlbum(_album_id(library_db, empty))]
    holder = _standard(library_db, "Holder", members)

    found = albums.resolve_album(library_db, ROOTS, holder)

    assert (_names(library_db, found), _count(library_db, holder)) == (["c.jpg"], 1)


def test_album_condition_holds_the_pictures_of_a_standard_target(
    library_db: sqlite3.Connection,
) -> None:
    """The target holds c and a: the smart album lists them in its own path order.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    target = _standard(library_db, "Target", _pictures(ids, "/m/P/c.jpg", "/m/P/a.jpg"))
    chosen = smart_album(library_db, "Chosen", _query(_in(target)))

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, chosen)) == ["a.jpg", "c.jpg"]


def test_album_condition_counts_the_pictures_of_its_target(library_db: sqlite3.Connection) -> None:
    """The count evaluates the same targets: 2.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    target = _standard(library_db, "Target", _pictures(ids, "/m/P/c.jpg", "/m/P/a.jpg"))
    chosen = smart_album(library_db, "Chosen", _query(_in(target)))

    assert _count(library_db, chosen) == 2


def test_album_condition_on_a_smart_target_takes_its_limited_result(
    library_db: sqlite3.Connection,
) -> None:
    """The target is the first two images by path (a, c), not all three: newest path first, c, a.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    first_two = smart_album(library_db, "First two", _query(IMAGES, limit=2))
    chosen = smart_album(library_db, "Chosen", _query(_in(first_two), Sort("path", "desc")))

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, chosen)) == ["c.jpg", "a.jpg"]


# --- cycles in a damaged database -------------------------------------------------------------

# Taken after 2024-03-15: b.mp4 and d.jpg of :func:`_mixed`.
LATE = Condition("taken", "after", "2024-03-15")


def _late_or_in_itself(conn: sqlite3.Connection) -> str:
    """Create ``Loop``: taken after 2024-03-15, OR the pictures of ``Loop`` itself.

    A save refuses this. Media cannot be the OR operand: it is ANDed outside (2026-12-01).

    Args:
        conn: A library connection.

    Returns:
        Its public ID.
    """
    loop = smart_album(conn, "Loop", _query())
    looped = _query({"date": [LATE], "album": [Condition("album", "in", loop)]})
    categories = list(looped.categories)
    categories[4] = categories[4]._replace(join="or")
    with db.transaction(conn):
        smart.save_smart(conn, _album_id(conn, loop), looped._replace(categories=tuple(categories)))
    return loop


def test_smart_album_in_its_own_condition_counts_itself_empty_with_a_warning(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Resolving ends: the inner ``Loop`` is empty, so b and d, taken late, are the result.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _mixed(library_db)
    loop = _late_or_in_itself(library_db)

    found = albums.resolve_album(library_db, ROOTS, loop)

    assert _names(library_db, found) == ["b.mp4", "d.jpg"]
    assert [line for line in _warnings(kodi) if loop in line] != []


def test_smart_album_in_its_own_condition_counts_its_other_matches(
    library_db: sqlite3.Connection,
) -> None:
    """The count ends too: 2 pictures taken late.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    loop = _late_or_in_itself(library_db)

    assert _count(library_db, loop) == 2


# --- the location settings --------------------------------------------------------------------

SEOUL = "서울"  # "Seoul"
KOREA = "대한민국"  # "Republic of Korea"
LOCATION_OFF = [(False, True), (True, False), (False, False)]
LOCATION_OFF_IDS = ["location-off", "geocode-off", "both-off"]
EVERY_LOCATION_SETTING = [(True, True), *LOCATION_OFF]
EVERY_LOCATION_SETTING_IDS = ["both-on", *LOCATION_OFF_IDS]
by_location_setting = pytest.mark.parametrize(
    ("enabled", "geocode"), EVERY_LOCATION_SETTING, ids=EVERY_LOCATION_SETTING_IDS
)
by_location_off = pytest.mark.parametrize(
    ("enabled", "geocode"), LOCATION_OFF, ids=LOCATION_OFF_IDS
)
IN_SEOUL = _query({"place": [Condition("city", "eq", SEOUL)]})
NOT_IN_SEOUL = _query({"place": [Condition("city", "ne", SEOUL)]})


def _places(conn: sqlite3.Connection) -> None:
    """Add a picture taken in Seoul and one without a place.

    Args:
        conn: A library connection.
    """
    add(
        conn,
        record("/m/P/seoul.jpg", country=KOREA, city=SEOUL, latitude=37.5, longitude=127.0),
        record("/m/P/nowhere.jpg"),
    )


def _set_location(kodi: fakekodi.State, enabled: bool, geocode: bool) -> None:
    """Set the two location settings.

    Args:
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    kodi.settings["location_enabled"] = enabled
    kodi.settings["location_geocode"] = geocode


def _clear_places(conn: sqlite3.Connection) -> None:
    """Store the Seoul picture again without country and city, as the next scan with places off.

    Args:
        conn: A library connection.
    """
    add(conn, record("/m/P/seoul.jpg", latitude=37.5, longitude=127.0))


@by_location_setting
@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        pytest.param(Condition("city", "eq", SEOUL), ["seoul.jpg"], id="city-eq"),
        pytest.param(Condition("city", "ne", SEOUL), ["nowhere.jpg"], id="city-ne"),
        pytest.param(Condition("city", "contains", "울"), ["seoul.jpg"], id="city-contains"),
        pytest.param(
            Condition("city", "not_contains", "울"), ["nowhere.jpg"], id="city-not-contains"
        ),
        pytest.param(Condition("country", "eq", KOREA), ["seoul.jpg"], id="country-eq"),
        pytest.param(Condition("country", "ne", KOREA), ["nowhere.jpg"], id="country-ne"),
        pytest.param(Condition("country", "empty", None), ["nowhere.jpg"], id="country-empty"),
        pytest.param(
            Condition("country", "not_empty", None), ["seoul.jpg"], id="country-not-empty"
        ),
    ],
)
def test_place_condition_resolves_by_the_stored_values_whatever_the_location_settings(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    enabled: bool,
    geocode: bool,
    condition: Condition,
    expected: list[str],
) -> None:
    """Country and city stay as the last scan stored them until a scan clears them (T233).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
        condition: The place condition.
        expected: The matching file names.
    """
    _places(library_db)
    album = smart_album(library_db, "Place", _query({"place": [condition]}))
    _set_location(kodi, enabled, geocode)

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, album)) == expected


@by_location_off
def test_seoul_albums_count_the_stored_city_while_location_is_off(
    library_db: sqlite3.Connection, kodi: fakekodi.State, enabled: bool, geocode: bool
) -> None:
    """Places off, values still stored: "Seoul" counts its picture, "Not Seoul" the other.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    _places(library_db)
    seoul = smart_album(library_db, "Seoul", IN_SEOUL)
    not_seoul = smart_album(library_db, "Not Seoul", NOT_IN_SEOUL)
    _set_location(kodi, enabled, geocode)

    assert (_count(library_db, seoul), _count(library_db, not_seoul)) == (1, 1)


@by_location_off
def test_cleared_places_leave_seoul_empty_and_not_seoul_everything(
    library_db: sqlite3.Connection, kodi: fakekodi.State, enabled: bool, geocode: bool
) -> None:
    """Once the next scan clears country and city, no value makes "ne" true for every picture.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    _places(library_db)
    seoul = smart_album(library_db, "Seoul", IN_SEOUL)
    not_seoul = smart_album(library_db, "Not Seoul", NOT_IN_SEOUL)
    _set_location(kodi, enabled, geocode)
    _clear_places(library_db)

    found = (
        _names(library_db, albums.resolve_album(library_db, ROOTS, seoul)),
        _names(library_db, albums.resolve_album(library_db, ROOTS, not_seoul)),
        _count(library_db, seoul),
        _count(library_db, not_seoul),
    )

    assert found == ([], ["nowhere.jpg", "seoul.jpg"], 0, 2)


def test_within_days_counts_back_from_the_local_date(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """At 2023-11-14 22:13 UTC it is already 2023-11-15 07:13 in Seoul: "taken today" holds it.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("KST-9")
    kodi.set_time(1_700_000_000)
    add(
        library_db,
        record("/m/P/today.jpg", taken_at="2023-11-15 06:00:00"),
        record("/m/P/yesterday.jpg", taken_at="2023-11-14 23:00:00"),
    )
    today = smart_album(
        library_db, "Today", _query({"date": [Condition("taken", "within_days", 1)]})
    )

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, today)) == ["today.jpg"]


def test_saved_rep_date_album_holds_the_capture_or_else_the_added_date(
    library_db: sqlite3.Connection,
) -> None:
    """A saved "representative date after 2024-03-01" album resolves and counts (T236).

    촬영.jpg holds by its capture time (its added day is before), added.jpg by its added time;
    old.jpg was taken before, though added after. A capture time counts only before
    ``added_at`` + 1 day (PRD §7.2, T269), so 촬영.jpg was added the day before it was taken.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/촬영.jpg", taken_at="2024-03-01 12:00:00", added_at="2024-02-29 13:00:00"),
        record("/m/P/added.jpg", taken_at=None, added_at="2024-05-01 00:00:00"),
        record("/m/P/old.jpg", taken_at="2023-12-31 00:00:00", added_at="2024-06-01 00:00:00"),
    )
    recent = smart_album(
        library_db,
        "대표 날짜",
        _query({"date": [Condition("rep_date", "after", "2024-03-01")]}),
    )

    found = albums.resolve_album(library_db, ROOTS, recent)

    assert (_names(library_db, found), _count(library_db, recent)) == (
        ["added.jpg", "촬영.jpg"],
        2,
    )


# --- the limit after the validity check: the external lookup (AC 20) ---------------------------

HANDLE = 5
JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]
# Requests a plug-in URL below ``plugin://script.picturelib``; gives each item's label and
# ``picturelib.*`` properties.
Get = Callable[[str], List[Tuple[str, Dict[str, str]]]]


@pytest.fixture
def get(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Get:
    """Give the test a function that invokes the plug-in for a URL, as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        The request function.
    """

    def request(url: str) -> list[tuple[str, dict[str, str]]]:
        """Invoke ``default.py`` for one URL.

        Args:
            url: The path and query, such as ``/v1/albums?id=...``.

        Returns:
            The items' labels and properties, in order.
        """
        kodi.plugin_calls.clear()
        path, _, query = ("plugin://script.picturelib" + url).partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        entry.run_default()
        ends = [c.args["succeeded"] for c in kodi.plugin_calls if c.function == "endOfDirectory"]
        assert ends == [True]
        added = [
            item
            for call in kodi.plugin_calls
            if call.function == "addDirectoryItems"
            for _, item, _ in cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"])
        ]
        return [(item.getLabel(), _properties(item)) for item in added]

    return request


def _properties(item: xbmcgui.ListItem) -> dict[str, str]:
    """Read the album properties of an item.

    Args:
        item: The list item.

    Returns:
        ``album_type`` and ``count`` where set, by name without the ``picturelib.`` prefix.
    """
    found = {name: item.getProperty(f"picturelib.{name}") for name in ("album_type", "count")}
    return {name: value for name, value in found.items() if value}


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


def _box(
    conn: sqlite3.Connection, make_source: SourceBuilder, taken: Mapping[str, str | None]
) -> Source:
    """Register a Source whose files are on the disk, each with its capture time.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        taken: The capture time of each picture by relative path, ``None`` for none.

    Returns:
        The Source.
    """
    source = make_source({name: b"x" for name in taken})
    root = str(source.local_dir)
    add(conn, *(record(f"{root}/{name}", root, taken_at=at) for name, at in taken.items()))
    return source


FIVE = ("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg")


def test_lookup_lists_a_smart_album_cut_at_its_limit_in_its_order(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    get: Get,
) -> None:
    """Path descending, limit 3: e, d, c.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
    """
    _scanned(make_source, jpeg_bytes, *FIVE)
    last = smart_album(library_db, "Last three", _query(sort=Sort("path", "desc"), limit=3))

    assert [label for label, _ in get(f"/v1/albums?id={last}")] == ["e.jpg", "d.jpg", "c.jpg"]


def test_lookup_limit_counts_only_accessible_pictures(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    get: Get,
) -> None:
    """Files a and c are gone from the disk: limit 2 still shows two pictures, b and d.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
    """
    source = _scanned(make_source, jpeg_bytes, *FIVE)
    first = smart_album(library_db, "First two", _query(limit=2))
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "c.jpg").unlink()

    assert [label for label, _ in get(f"/v1/albums?id={first}")] == ["b.jpg", "d.jpg"]


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("limit=2&offset=0", ["a.jpg", "b.jpg"]),
        ("limit=2&offset=2", ["c.jpg"]),
        ("limit=2&offset=3", []),
        ("limit=1&offset=4", []),
    ],
    ids=["first-page", "cut-at-the-limit", "at-the-limit", "beyond-the-limit"],
)
def test_lookup_pages_end_at_the_smart_album_limit(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    get: Get,
    page: str,
    expected: list[str],
) -> None:
    """Limit 3 over five pictures: the pages hold a, b, then c only, then nothing.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        page: The paging parameters.
        expected: The labels of that page.
    """
    _scanned(make_source, jpeg_bytes, *FIVE)
    first = smart_album(library_db, "First three", _query(limit=3))

    assert [label for label, _ in get(f"/v1/albums?id={first}&{page}")] == expected


def test_album_list_shows_a_smart_album_with_its_database_count(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    get: Get,
) -> None:
    """Limit 4 over five pictures, two of them gone from the disk: ``count`` is 4, type smart.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
    """
    source = _scanned(make_source, jpeg_bytes, *FIVE)
    smart_album(library_db, "First four", _query(limit=4))
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "b.jpg").unlink()

    assert get("/v1/albums?id=system.user-albums") == [
        ("First four", {"album_type": "smart", "count": "4"})
    ]


def test_lookup_of_path_in_album_lists_folders_then_direct_pictures(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    get: Get,
) -> None:
    """Returning the resolver's flat picture set would omit the immediate folder item.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
    """
    source = _scanned(make_source, jpeg_bytes, "Box/direct.jpg", "Box/Child/deep.jpg")
    folder = f"{source.local_dir}/Box"
    album = smart_album(library_db, "Box", _path_in_query(folder))

    assert get(f"/v1/albums?id={album}") == [
        ("Child", {"count": "1"}),
        ("direct.jpg", {}),
    ]


def test_lookup_of_path_in_album_sorts_its_pictures_after_its_folders_by_name(
    library_db: sqlite3.Connection, make_source: SourceBuilder, get: Get
) -> None:
    """Newest first: b, a, then c without a capture time; the folders stay first, 2 before 10.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        get: The request function.
    """
    source = _box(
        library_db,
        make_source,
        {
            "Box/a.jpg": "2022-01-01 00:00:00",
            "Box/b.jpg": "2024-01-01 00:00:00",
            "Box/c.jpg": None,
            "Box/여행 10/new.jpg": "2025-01-01 00:00:00",
            "Box/여행 2/old.jpg": "2020-01-01 00:00:00",
        },
    )
    query = _path_in_query(f"{source.local_dir}/Box", sort=Sort("taken_at", "desc"))
    album = smart_album(library_db, "Box", query)

    assert [label for label, _ in get(f"/v1/albums?id={album}")] == [
        "여행 2",
        "여행 10",
        "b.jpg",
        "a.jpg",
        "c.jpg",
    ]


# --- the limit after the validity check: the slideshow ----------------------------------------


def _root(source: Source) -> list[str]:
    """Give the current Source roots of a one-Source library.

    Args:
        source: The Source.

    Returns:
        Its root's identity key.
    """
    return [str(source.local_dir)]


def test_slideshow_plays_a_smart_album_up_to_its_limit_of_accessible_pictures(
    library_db: sqlite3.Connection, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """File a is gone from the disk: limit 2 plays b and c.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg", "c.jpg", "d.jpg")
    first = smart_album(library_db, "First two", _query(limit=2))
    (source.local_dir / "a.jpg").unlink()

    played = playlist.build_album(library_db, _root(source), first, exclude_videos=False)

    assert (_names(library_db, played.ids), played.videos_left_out) == (["b.jpg", "c.jpg"], 0)


def test_slideshow_counts_left_out_videos_toward_the_limit(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Callable[..., bytes],
) -> None:
    """Limit 2 takes a and the clip b; excluding videos then plays a alone, one clip left out.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
    """
    files = {"a.jpg": jpeg_bytes(), "b.mp4": mp4_bytes(3_800_000_000), "c.jpg": jpeg_bytes()}
    source = make_source(files)
    scan([source.path])
    first = smart_album(library_db, "First two", _query(limit=2))

    played = playlist.build_album(library_db, _root(source), first, exclude_videos=True)

    assert (_names(library_db, played.ids), played.videos_left_out) == (["a.jpg"], 1)


@pytest.mark.parametrize(
    ("media_type", "exclude_videos", "expected", "left_out"),
    [
        pytest.param("image", False, ["deep.jpg", "direct.jpg"], 0, id="pictures"),
        pytest.param("video", False, ["deep.mp4", "direct.mp4"], 0, id="videos"),
        pytest.param("video", True, [], 2, id="videos-excluded-after-media"),
    ],
)
def test_path_in_album_slideshow_recurses_then_applies_media_and_video_setting(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Callable[..., bytes],
    media_type: str,
    exclude_videos: bool,
    expected: list[str],
    left_out: int,
) -> None:
    """Resolving only direct files or applying the wrong filter order changes the playlist.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        media_type: Album media filter.
        exclude_videos: The slideshow setting.
        expected: File names by capture time, equal or missing ones in path order.
        left_out: Accessible clips removed by the slideshow setting.
    """
    source = make_source(
        {
            "Box/direct.jpg": jpeg_bytes(),
            "Box/direct.mp4": mp4_bytes(3_800_000_000),
            "Box/Child/deep.jpg": jpeg_bytes(),
            "Box/Child/deep.mp4": mp4_bytes(3_800_000_000),
        }
    )
    scan([source.path])
    folder = f"{source.local_dir}/Box"
    album = smart_album(library_db, "Recursive", _path_in_query(folder, media_type))

    played = playlist.build_album(library_db, _root(source), album, exclude_videos)

    assert (_names(library_db, played.ids), played.videos_left_out) == (expected, left_out)


# Pictures of a folder at three depths; the last one is beside the folder, not below it.
DEEP: dict[str, str | None] = {
    "Box/b.jpg": "2022-01-01 00:00:00",
    "Box/여행/a.jpg": "2023-01-01 00:00:00",
    "Box/여행/깊은 곳/d.jpg": None,
    "Box/zoo/c.jpg": "2024-01-01 00:00:00",
    "Box2/outside.jpg": "2021-01-01 00:00:00",
}


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        pytest.param(
            Sort("taken_at", "desc"), ["c.jpg", "a.jpg", "b.jpg", "d.jpg"], id="newest-first"
        ),
        pytest.param(TAKEN_ASC, ["b.jpg", "a.jpg", "c.jpg", "d.jpg"], id="oldest-first"),
        pytest.param(
            Sort("file_name", "desc"), ["d.jpg", "c.jpg", "b.jpg", "a.jpg"], id="name-descending"
        ),
    ],
)
def test_path_in_album_slideshow_sorts_the_pictures_of_every_depth_together(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    sort: Sort,
    expected: list[str],
) -> None:
    """One list in the album's sort, not folder by folder; no capture time goes last.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        sort: The album's sort.
        expected: The file names in play order.
    """
    source = _box(library_db, make_source, DEEP)
    query = _path_in_query(f"{source.local_dir}/Box", sort=sort)
    album = smart_album(library_db, "Recursive", query)

    played = playlist.build_album(library_db, _root(source), album, exclude_videos=False)

    assert _names(library_db, played.ids) == expected


class _Reversing(random.Random):
    """A random source whose shuffle reverses, so a shuffled order is known."""

    def shuffle(self, x: MutableSequence[Any], *args: object) -> None:
        """Reverse the sequence in place.

        Args:
            x: The sequence.
            *args: The ``random`` argument of Python 3.8 to 3.10, unused.
        """
        x.reverse()


def test_path_in_album_slideshow_shuffles_the_pictures_of_every_depth(
    library_db: sqlite3.Connection, make_source: SourceBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Random hands all pictures below the folder to the shuffle, in the order registered.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _box(library_db, make_source, DEEP)
    query = _path_in_query(f"{source.local_dir}/Box", sort=Sort("random", None))
    album = smart_album(library_db, "Shuffled", query)
    monkeypatch.setattr(albums, "_RNG", _Reversing())

    played = playlist.build_album(library_db, _root(source), album, exclude_videos=False)

    assert _names(library_db, played.ids) == ["c.jpg", "d.jpg", "a.jpg", "b.jpg"]


# --- standard albums with smart members -------------------------------------------------------


def test_standard_album_expands_a_smart_member_in_its_order_each_file_once(
    library_db: sqlite3.Connection,
) -> None:
    """Members c, then the images newest path first (d, c, a): c, d, a.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    newest = smart_album(library_db, "Newest", _query(IMAGES, Sort("path", "desc")))
    members = _pictures(ids, "/m/P/c.jpg") + [MemberAlbum(_album_id(library_db, newest))]
    holder = _standard(library_db, "Holder", members)

    found = albums.resolve_album(library_db, ROOTS, holder)

    assert _names(library_db, found) == ["c.jpg", "d.jpg", "a.jpg"]


def test_standard_album_counts_its_smart_member_pictures(library_db: sqlite3.Connection) -> None:
    """The album list counts the same expansion: 3.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    newest = smart_album(library_db, "Newest", _query(IMAGES, Sort("path", "desc")))
    members = _pictures(ids, "/m/P/c.jpg") + [MemberAlbum(_album_id(library_db, newest))]
    holder = _standard(library_db, "Holder", members)

    assert _count(library_db, holder) == 3


def test_smart_member_gives_its_limited_result(library_db: sqlite3.Connection) -> None:
    """The member holds its first two images by path, a and c; then the clip e.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    first_two = smart_album(library_db, "First two", _query(IMAGES, limit=2))
    members = [MemberAlbum(_album_id(library_db, first_two))] + _pictures(ids, "/m/P/e.mov")
    holder = _standard(library_db, "Holder", members)

    found = albums.resolve_album(library_db, ROOTS, holder)

    assert _names(library_db, found) == ["a.jpg", "c.jpg", "e.mov"]


def test_damaged_smart_member_adds_nothing(library_db: sqlite3.Connection) -> None:
    """A member with four category rows: only the picture member e.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    images = smart_album(library_db, "Images", _query(IMAGES))
    members = _pictures(ids, "/m/P/e.mov") + [MemberAlbum(_album_id(library_db, images))]
    holder = _standard(library_db, "Holder", members)
    _damage(library_db, images)

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, holder)) == ["e.mov"]


def test_album_condition_on_a_standard_target_with_a_smart_member(
    library_db: sqlite3.Connection,
) -> None:
    """The target holds the clips (its smart member) and a: path order a, b, e.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    ids = add(library_db)
    clips = smart_album(
        library_db,
        "Clips",
        _query({"media": [Condition("media_type", "is", "video")], "folder": [EVERY_FILE]}),
    )
    members = [MemberAlbum(_album_id(library_db, clips))] + _pictures(ids, "/m/P/a.jpg")
    target = _standard(library_db, "Target", members)
    chosen = smart_album(library_db, "Chosen", _query(_in(target)))

    found = albums.resolve_album(library_db, ROOTS, chosen)

    assert _names(library_db, found) == ["a.jpg", "b.mp4", "e.mov"]


def _smart_standard_smart(conn: sqlite3.Connection) -> tuple[str, str]:
    """Build the cycle ``Loop`` (taken late OR in ``Holder``) <- member of ``Holder`` (c, Loop).

    A save refuses the member that closes it; raw SQL writes it, as a damaged database holds it.

    Args:
        conn: A library connection with :func:`_mixed` content.

    Returns:
        The public IDs of ``Loop`` and ``Holder``.
    """
    ids = add(conn)
    holder = _standard(conn, "Holder", _pictures(ids, "/m/P/c.jpg"))
    looped = _query({"date": [LATE], "album": [Condition("album", "in", holder)]})
    categories = list(looped.categories)
    categories[4] = categories[4]._replace(join="or")
    loop = smart_album(conn, "Loop", looped._replace(categories=tuple(categories)))
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album_member (album_id, position, member_album_id) VALUES (?, 99, ?)",
            (_album_id(conn, holder), _album_id(conn, loop)),
        )
    return loop, holder


def test_smart_standard_smart_cycle_resolves_the_smart_album_with_a_warning(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Inside the cycle ``Loop`` is empty, so ``Holder`` is c: ``Loop`` is b, c, d by path.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _mixed(library_db)
    loop, _ = _smart_standard_smart(library_db)

    found = albums.resolve_album(library_db, ROOTS, loop)

    assert _names(library_db, found) == ["b.mp4", "c.jpg", "d.jpg"]
    assert [line for line in _warnings(kodi) if loop in line] != []


def test_smart_standard_smart_cycle_resolves_the_standard_album(
    library_db: sqlite3.Connection,
) -> None:
    """``Holder`` is c, then its member ``Loop`` (b, c, d): c, b, d; its count ends too.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)
    _, holder = _smart_standard_smart(library_db)

    found = albums.resolve_album(library_db, ROOTS, holder)

    assert (_names(library_db, found), _count(library_db, holder)) == (
        ["c.jpg", "b.mp4", "d.jpg"],
        3,
    )


# --- check_smart: the Check window ------------------------------------------------------------


def test_check_refuses_an_invalid_definition_with_its_errors(
    library_db: sqlite3.Connection,
) -> None:
    """Limit 0 is out of range: the error names the limit control.

    Args:
        library_db: A library connection.
    """
    _mixed(library_db)

    with pytest.raises(albums.SmartQueryInvalid) as refused:
        albums.check_smart(library_db, ROOTS, _query(limit=0))

    assert refused.value.errors == [
        ValidationError(ValidationLocation(None, None, "limit"), "bad_limit")
    ]


def test_check_gives_the_accessible_pictures_up_to_the_limit(
    library_db: sqlite3.Connection, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """File a is gone from the disk: limit 2 gives b and c.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg", "c.jpg", "d.jpg")
    (source.local_dir / "a.jpg").unlink()

    found = albums.check_smart(library_db, _root(source), _query(limit=2))

    assert _names(library_db, found) == ["b.jpg", "c.jpg"]


def test_check_resolves_album_conditions(
    library_db: sqlite3.Connection, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A definition not saved yet, "in Target" (c, a): a, c.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg", "c.jpg")
    root = source.local_dir
    target = _standard(
        library_db, "Target", _pictures(add(library_db), f"{root}/c.jpg", f"{root}/a.jpg")
    )

    found = albums.check_smart(library_db, _root(source), _query(_in(target)))

    assert _names(library_db, found) == ["a.jpg", "c.jpg"]


def test_check_smart_album_listing_includes_folders_and_accessible_direct_pictures(
    library_db: sqlite3.Connection, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An ``in`` Check that returns only picture IDs hides a required folder item and count.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _scanned(
        make_source,
        jpeg_bytes,
        "Box/direct.jpg",
        "Box/gone.jpg",
        "Box/Child/deep.jpg",
        "Box/\ud55c\uae00/deep.jpg",
    )
    (source.local_dir / "Box/gone.jpg").unlink()
    folder = f"{source.local_dir}/Box"

    listing = albums.check_smart_album_listing(
        library_db, _root(source), None, "Checked", _path_in_query(folder)
    )

    assert [view.name for view in listing.folders] == ["Child", "\ud55c\uae00"]
    assert _names(library_db, listing.picture_ids) == ["direct.jpg"]
    assert listing.count == 3


def test_check_smart_album_listing_without_path_in_has_pictures_only(
    library_db: sqlite3.Connection, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An ordinary definition must keep the old Check result and never invent folder items.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _scanned(make_source, jpeg_bytes, "a.jpg", "b.jpg")

    listing = albums.check_smart_album_listing(library_db, _root(source), None, "Checked", _query())

    assert listing.folders == []
    assert _names(library_db, listing.picture_ids) == ["a.jpg", "b.jpg"]
    assert listing.count == 2


# --- path conditions before their evaluation (T260; T261 evaluates them) ------------------------


def test_path_in_album_resolves_direct_filtered_pictures_but_counts_folder_items(
    library_db: sqlite3.Connection,
) -> None:
    """Counting only pictures or resolving recursively breaks the two distinct ``in`` views.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/Box/direct.jpg"),
        record("/m/P/Box/direct.mp4"),
        record("/m/P/Box/Images/deep.jpg"),
        record("/m/P/Box/Videos/deep.mp4"),
    )
    album = smart_album(library_db, "In images", _path_in_query("/m/P/Box", "image"))

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, album)) == ["direct.jpg"]
    assert _count(library_db, album) == 3


def _path_in_count_steps(size: int) -> int:
    """Measure VM work for counting an ``in`` album with many immediate subfolders.

    Args:
        size: Number of subfolders, each holding one picture.

    Returns:
        Progress callbacks at 100 VM-step intervals.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    for step in migrations.STEPS:
        step(conn)
    conn.commit()
    add(conn, *(record(f"/m/P/Box/Child{index:04d}/a.jpg") for index in range(size)))
    album = smart_album(conn, "Counted", _path_in_query("/m/P/Box"))
    callbacks = [0]

    def progress() -> int:
        """Count a progress callback and let SQLite continue.

        Returns:
            Zero.
        """
        callbacks[0] += 1
        return 0

    conn.set_progress_handler(progress, 100)
    assert _count(conn, album) == size
    conn.set_progress_handler(None, 0)
    conn.close()
    return callbacks[0]


def test_path_in_item_count_vm_steps_scale_linearly() -> None:
    """Doubling immediate folders must stay below 2.6 times the SQLite VM work."""
    small = _path_in_count_steps(100)
    large = _path_in_count_steps(200)

    assert large / small < 2.6


def test_path_in_album_is_direct_only_as_a_member_and_album_condition_target(
    library_db: sqlite3.Connection,
) -> None:
    """A deep picture must not leak through a member expansion or an album membership target.

    Args:
        library_db: A library connection.
    """
    ids = add(
        library_db,
        record("/m/P/Box/direct.jpg"),
        record("/m/P/Box/Child/deep.jpg"),
        record("/m/P/outside.jpg"),
    )
    target = smart_album(library_db, "Direct", _path_in_query("/m/P/Box"))
    holder = _standard(library_db, "Holder", [MemberAlbum(_album_id(library_db, target))])
    inside = smart_album(library_db, "Inside", _query(_in(target)))
    outside = smart_album(
        library_db,
        "Outside",
        _query({"album": [Condition("album", "not_in", target)]}),
    )

    assert _names(library_db, albums.resolve_album(library_db, ROOTS, holder)) == ["direct.jpg"]
    assert _names(library_db, albums.resolve_album(library_db, ROOTS, inside)) == ["direct.jpg"]
    assert _names(library_db, albums.resolve_album(library_db, ROOTS, outside)) == [
        "deep.jpg",
        "outside.jpg",
    ]
    assert ids["/m/P/Box/direct.jpg"] in albums.resolve_album(library_db, ROOTS, holder)


def test_path_in_smart_member_offers_only_direct_pictures_as_poster_candidates(
    library_db: sqlite3.Connection,
) -> None:
    """Expanding the member recursively would offer its subfolder picture as a poster.

    Args:
        library_db: A library connection.
    """
    add(
        library_db,
        record("/m/P/Box/direct.jpg"),
        record("/m/P/Box/Child/deep.jpg"),
    )
    target = smart_album(library_db, "Direct", _path_in_query("/m/P/Box"))

    found = albums.poster_candidates(
        library_db, ROOTS, None, [MemberAlbum(_album_id(library_db, target))]
    )

    assert _names(library_db, found) == ["direct.jpg"]


@pytest.mark.parametrize(
    "conditions",
    [
        pytest.param({"path": [Condition("items", "under", "/m/P/비어 있음")]}, id="under"),
        pytest.param({"path": [Condition("items", "in", "/m/P/비어 있음")]}, id="in"),
        pytest.param(
            {
                "media": [Condition("media_type", "is", "video")],
                "path": [Condition("items", "in", "/m/P/비어 있음")],
            },
            id="in-with-media",
        ),
        pytest.param(
            {"folder": [EVERY_FILE], "path": [Condition("items", "under", "/m/P/비어 있음")]},
            id="under-and-every-file",
        ),
    ],
)
def test_stored_path_definition_lists_opens_and_counts_without_error(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    get: Get,
    kodi: fakekodi.State,
    conditions: dict[str, list[Condition]],
) -> None:
    """A smart album with a path condition loads, resolves, counts 0, opens empty; not empty.

    The folder holds no picture, so these expectations stay true once T261 evaluates paths.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        get: The request function.
        kodi: The fake Kodi state.
        conditions: Its stored conditions.
    """
    _scanned(make_source, jpeg_bytes, *FIVE)
    album = smart_album(library_db, "경로", _query(conditions, sort=Sort("taken_at", "asc")))
    album_id = _album_id(library_db, album)

    assert smart.load_smart(library_db, album_id) == _query(
        conditions, sort=Sort("taken_at", "asc")
    )
    assert albums.resolve_album(library_db, ROOTS, album) == []
    assert _count(library_db, album) == 0
    assert get(f"/v1/albums?id={album}") == []
    assert albums.is_empty_album(library_db, album_id) is False
    assert [line for line in _warnings(kodi) if album in line] == []
