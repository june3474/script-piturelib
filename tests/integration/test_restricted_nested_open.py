"""An open Source nested in a restricted one is shown (T246 addendum, user decision 2026-12-05).

The rule is Kodi's ``CUtil::GetMatchingSource``: the deepest current picture Source root that
contains a file or folder decides. A file or folder is not there iff that root is restricted (not
shared, or ``<lockmode>`` and locked now). Records owned by a restricted root are never used by the
lookup lists or the slideshow, not even for a file that is shown: its access root (SMB credentials
included) must never reach an item or a check. A standard album member, a designated poster or a
slideshow token that names such a record resolves to the file's shown record, or is left out.

The library used by most tests, ``P`` being the folder of the open Source ``Photos``:

- ``P/open/a.jpg``                      Photos                    shown
- ``P/Trip/b.jpg``                      Photos, Trip              hidden: Trip decides
- ``P/Trip/mid/m.jpg``                  Photos, Trip              hidden: Trip decides
- ``P/Trip/mid/Public 2/p.jpg``         Photos, Trip              hidden: ``Public 2`` is no Public
- ``P/Trip/mid/Public/c.jpg``           Trip, Photos, Public      shown: Public decides
- ``P/Trip/mid/Public/sub/e.jpg``       Trip, Photos, Public      shown

``Trip`` (``P/Trip``) is restricted, ``Public`` (``P/Trip/mid/Public``) is open. The records of
``Trip`` are written first, so for ``c.jpg`` and ``e.jpg`` the restricted owner has the smallest
record ID: the representative must be chosen among open owners only.

Records are written with ``library_builder`` as a scan would store them; the files exist in the
fake Kodi. Each test names the break it catches; expected values are hand-written.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from typing import Callable, NamedTuple, cast

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import SourceEntry
from picturelib import entry
from picturelib.domain.albums import Folder, Picture
from picturelib.domain.smart import Condition
from picturelib.library import albums
from picturelib.lookup import router
from picturelib.slideshow import playlist
from picturelib.storage import db

from integration.library_builder import add_records, record, smart_album, smart_query

BASE = "plugin://script.picturelib"
HANDLE = 7
TAKEN_2020 = "2020-05-01 10:00:00"
TAKEN_2021 = "2021-05-01 10:00:00"
TAKEN_2022 = "2022-05-01 10:00:00"

FILES = {
    "open/a.jpg": {"taken_at": TAKEN_2020, "country": "대한민국", "city": "서울"},
    "Trip/b.jpg": {"taken_at": TAKEN_2021, "country": "대한민국", "city": "부산"},
    "Trip/mid/m.jpg": {"taken_at": TAKEN_2021},
    "Trip/mid/Public 2/p.jpg": {"taken_at": TAKEN_2021},
    "Trip/mid/Public/c.jpg": {"taken_at": TAKEN_2022, "country": "대한민국", "city": "대구"},
    "Trip/mid/Public/sub/e.jpg": {"taken_at": TAKEN_2022},
}
PUBLIC = "Trip/mid/Public"


class Shown(NamedTuple):
    """One entry of a listing.

    Attributes:
        label: The label.
        url: The URL passed with the item.
        picture_count: ``picturelib.count``; ``""`` for a picture.
        thumb: The ``thumb`` art; ``""`` if none.
    """

    label: str
    url: str
    picture_count: str
    thumb: str


Get = Callable[[str], "list[Shown]"]


def _shown(kodi: fakekodi.State) -> list[Shown]:
    """Read the entries of the one directory a plug-in invocation sent.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The entries, in order.
    """
    ends = [call.args for call in kodi.plugin_calls if call.function == "endOfDirectory"]
    assert len(ends) == 1
    found: list[Shown] = []
    for call in kodi.plugin_calls:
        if call.function != "addDirectoryItems":
            continue
        for url, item, _ in cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"]):
            count = item.getProperty("picturelib.count")
            found.append(Shown(item.getLabel(), url, count, item.getArt("thumb")))
    return found


@pytest.fixture
def get(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Get:
    """Give the test a function that requests a ``/v1/`` URL as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``get(path)``: the path below :data:`BASE`, query included; gives the entries.
    """

    def request(path: str) -> list[Shown]:
        """Invoke ``default.py`` for one URL.

        Args:
            path: The URL's part after :data:`BASE`.

        Returns:
            The entries listed.
        """
        route, _, query = (BASE + path).partition("?")
        monkeypatch.setattr(sys, "argv", [route, str(HANDLE), "?" + query if query else ""])
        kodi.plugin_calls.clear()
        entry.run_default()
        return _shown(kodi)

    return request


@pytest.fixture
def raw_asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every path Kodi is asked about, credentials kept: ``exists`` and ``GetDirectory``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The paths as the add-on passed them, in call order; filled as calls are made.
    """
    asked: list[str] = []
    exists, execute = xbmcvfs.exists, xbmc.executeJSONRPC

    def recording_exists(path: str) -> bool:
        """Record the path, then answer as the fake does.

        Args:
            path: The path asked.

        Returns:
            The fake's answer.
        """
        asked.append(path)
        return exists(path)

    def recording_execute(jsonrpccommand: str) -> str:
        """Record the folder of a ``Files.GetDirectory``, then answer as the fake does.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        params = json.loads(jsonrpccommand).get("params", {})
        if "directory" in params:
            asked.append(str(params["directory"]))
        return execute(jsonrpccommand)

    monkeypatch.setattr(xbmcvfs, "exists", recording_exists)
    monkeypatch.setattr(xbmc, "executeJSONRPC", recording_execute)
    return asked


def _labels(shown: list[Shown]) -> list[str]:
    """Give the labels of a listing.

    Args:
        shown: The entries.

    Returns:
        The labels, in order.
    """
    return [found.label for found in shown]


def _by_label(shown: list[Shown], label: str) -> Shown:
    """Find the one entry with a label.

    Args:
        shown: The entries.
        label: The label.

    Returns:
        The entry.
    """
    (found,) = [e for e in shown if e.label == label]
    return found


LOCKED = SourceEntry("Trip", (), lockmode=True)
UNSHARED = SourceEntry("Trip", (), allowsharing="false")
RESTRICTED = [pytest.param(LOCKED, id="locked"), pytest.param(UNSHARED, id="unshared")]


class Library(NamedTuple):
    """The three nested Sources of the module docstring and their records.

    Attributes:
        root: The folder of ``Photos`` (its identity key).
        ids: Record IDs by ``(owner, path below root)``; owner is ``Photos``, ``Trip`` or
            ``Public``.
    """

    root: str
    ids: dict[tuple[str, str], int]


def _library(conn: sqlite3.Connection, kodi: fakekodi.State, trip: SourceEntry) -> Library:
    """Create ``Photos`` (open), ``Trip`` (restricted) and ``Public`` (open) with their records.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        trip: The restricted Source's entry; its path is set here.

    Returns:
        The library.
    """
    photos = kodi.add_source(dict.fromkeys(FILES, b"x"), name="Photos")
    root = str(photos.local_dir)
    kodi.write_sources(
        SourceEntry("Photos", (photos.path,)),
        trip._replace(paths=(f"{root}/Trip/",)),
        SourceEntry("Public", (f"{root}/{PUBLIC}/",)),
    )
    owners = {"Trip": f"{root}/Trip", "Photos": root, "Public": f"{root}/{PUBLIC}"}
    made = [
        (owner, rel)
        for owner, owner_root in owners.items()
        for rel in FILES
        if f"{root}/{rel}".startswith(owner_root + "/")
    ]
    ids = add_records(
        conn, *(record(f"{root}/{rel}", owners[owner], **FILES[rel]) for owner, rel in made)
    )
    return Library(root, dict(zip(made, ids)))


# --- folders ---------------------------------------------------------------------------------


@pytest.mark.parametrize("trip", RESTRICTED)
def test_open_source_inside_a_restricted_one_is_a_root_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, trip: SourceEntry
) -> None:
    """Breaks if ``Public`` stays hidden with ``Trip``, or ``Trip`` is listed because of it.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        trip: The restricted Source.
    """
    _library(library_db, kodi, trip)

    assert _labels(get("/v1/folders")) == ["Photos", "Public"]


def test_restricted_folder_is_not_a_subfolder_of_the_open_outer_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Trip`` is listed under ``Photos`` because ``Public`` inside it is shown.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _library(library_db, kodi, LOCKED)

    assert _labels(get(f"/v1/folders?path={library.root}")) == ["open"]


@pytest.mark.parametrize(
    "rel", ["Trip", "Trip/mid", "Trip/mid/Public 2"], ids=["restricted-root", "between", "sibling"]
)
def test_path_into_the_restricted_part_is_an_unknown_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, rel: str
) -> None:
    """Breaks if a folder ``Trip`` decides opens, which would name ``Public`` or ``m.jpg``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        rel: The folder below ``Photos``.
    """
    library = _library(library_db, kodi, LOCKED)

    assert get(f"/v1/folders?path={library.root}/{rel}") == []


def test_open_nested_root_opens_with_its_subfolders_and_pictures(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Public`` does not open, or lists a file through the restricted owner only.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _library(library_db, kodi, LOCKED)
    public = f"{library.root}/{PUBLIC}"

    listed = [(e.label, e.picture_count) for e in get(f"/v1/folders?path={public}")]
    below = _labels(get(f"/v1/folders?path={public}/sub"))

    assert (listed, below) == ([("sub", "1"), ("c.jpg", "")], ["e.jpg"])


# --- counts, thumbs, years, places, last folders, albums -------------------------------------


def test_folder_counts_and_thumbs_count_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a file ``Trip`` decides is counted, or a shown one of ``Public`` is not.

    ``Photos`` counts the files below it that are shown: ``a.jpg`` and those of ``Public``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _library(library_db, kodi, LOCKED)
    public = f"{library.root}/{PUBLIC}"

    roots = [(e.label, e.picture_count, e.thumb) for e in get("/v1/folders")]

    assert roots == [
        ("Photos", "3", f"{library.root}/open/a.jpg"),
        ("Public", "2", f"{public}/c.jpg"),
    ]


def test_years_hold_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if 2021, which only files ``Trip`` decides have, is listed, or 2022 is not.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _library(library_db, kodi, LOCKED)

    years = [(e.label, e.picture_count) for e in get("/v1/dates")]
    pictures = _labels(get("/v1/dates?year=2022"))

    assert (years, pictures) == ([("2022", "2"), ("2020", "1")], ["c.jpg", "e.jpg"])


def test_cities_hold_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if 부산 (Busan) of a hidden file is listed, or 대구 (Daegu) of a shown one is not.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _library(library_db, kodi, LOCKED)
    kodi.settings["location_enabled"] = True
    kodi.settings["location_geocode"] = True

    assert _labels(get("/v1/places")) == ["대구", "서울"]


def test_last_folders_hold_the_folders_of_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Trip``, ``mid`` or ``Public 2`` is named, or ``Public`` and ``sub`` are not.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _library(library_db, kodi, LOCKED)

    assert _labels(get("/v1/lastfolders")) == ["open", "Public", "sub"]


def test_system_album_counts_and_lists_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if All pictures counts or lists a file ``Trip`` decides, or leaves out ``c.jpg``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _library(library_db, kodi, UNSHARED)

    count = _by_label(get("/v1/albums?id=system.system-albums"), "All pictures").picture_count
    pictures = _labels(get("/v1/albums?id=system.all-pictures"))

    assert (count, pictures) == ("3", ["c.jpg", "e.jpg", "a.jpg"])


def test_years_node_counts_the_years_of_shown_files(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the Albums by years node counts 2021 or leaves out 2022.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _library(library_db, kodi, LOCKED)

    assert _by_label(get("/v1/albums"), "Albums by years").picture_count == "2"


@pytest.mark.parametrize(
    ("folder1", "expected"),
    [
        pytest.param("Trip", [], id="restricted-owner-only"),
        pytest.param("Public", ["c.jpg", "e.jpg"], id="open-owner"),
    ],
)
def test_smart_album_matches_through_open_owners_only(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    get: Get,
    folder1: str,
    expected: list[str],
) -> None:
    """Breaks if a condition matches through a record ``Trip`` owns (its first level is ``Trip``).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        folder1: The first folder level the album asks for.
        expected: The pictures it lists.
    """
    _library(library_db, kodi, LOCKED)
    query = smart_query({"folder": [Condition("folder1", "eq", folder1)]})
    public_id = smart_album(library_db, "By level", query)

    assert _labels(get(f"/v1/albums?id={public_id}")) == expected


# --- SMB: the restricted owner's access root reaches nothing ---------------------------------

SPY = "spyUser"
LEAK = "Leak9Pw"


def _smb_library(conn: sqlite3.Connection, kodi: fakekodi.State) -> Library:
    """Create the three Sources on one SMB share, ``Trip`` with credentials of its own.

    ``Photos`` and ``Public`` log in as ``user:pw``; ``Trip`` (``<lockmode>``, locked) logs in
    as :data:`SPY` with :data:`LEAK` and spells the server ``NAS``. Its identity key is the same
    (the authority is lower-cased), but any path built from its access root shows ``NAS`` even
    with the credentials removed.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.

    Returns:
        The library; ``root`` is the identity key of ``Photos``.
    """
    share = kodi.add_source(dict.fromkeys(FILES, b"x"), kind="smb", name="Photos")
    root = f"smb://{fakekodi.SMB_HOST}/Photos"
    kodi.write_sources(
        SourceEntry("Photos", (share.path,)),
        SourceEntry("Trip", (f"smb://{SPY}:{LEAK}@NAS/Photos/Trip/",), lockmode=True),
        SourceEntry("Public", (f"{share.path}{PUBLIC}/",)),
    )
    owners = {"Trip": f"{root}/Trip", "Photos": root, "Public": f"{root}/{PUBLIC}"}
    made = [
        (owner, rel)
        for owner, owner_root in owners.items()
        for rel in FILES
        if f"{root}/{rel}".startswith(owner_root + "/")
    ]
    ids = add_records(
        conn, *(record(f"{root}/{rel}", owners[owner], **FILES[rel]) for owner, rel in made)
    )
    return Library(root, dict(zip(made, ids)))


def _texts(kodi: fakekodi.State, asked: list[str], shown: list[Shown]) -> list[str]:
    """Gather everything an access root could reach: items, art, paths asked, the log.

    Args:
        kodi: The fake Kodi state.
        asked: The paths Kodi was asked about, credentials kept.
        shown: The entries listed.

    Returns:
        The texts.
    """
    log = [message for message, _ in kodi.log]
    return [*(e.url for e in shown), *(e.thumb for e in shown), *asked, *log, *kodi.builtins]


def _restricted_root_used(texts: list[str]) -> list[str]:
    """Find the texts that carry the restricted Source's credentials or its spelling of the host.

    Args:
        texts: The texts.

    Returns:
        Those holding :data:`SPY`, :data:`LEAK` or ``NAS``.
    """
    return [text for text in texts if SPY in text or LEAK in text or "NAS" in text]


def test_smb_lists_never_use_the_restricted_owners_access_root(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, raw_asked: list[str]
) -> None:
    """Breaks if a record ``Trip`` owns represents ``c.jpg``: it has the smallest ID.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        raw_asked: The paths Kodi is asked about, credentials kept.
    """
    library = _smb_library(library_db, kodi)
    public = f"{library.root}/{PUBLIC}"
    shown: list[Shown] = []
    for path in (
        "/v1/folders",
        f"/v1/folders?path={public}",
        "/v1/albums?id=system.all-pictures",
        "/v1/dates",
        "/v1/dates?year=2022",
        "/v1/lastfolders",
    ):
        shown += get(path)

    assert _restricted_root_used(_texts(kodi, raw_asked, shown)) == []
    assert f"{public}/c.jpg" in [e.url for e in shown]


def test_standard_album_member_of_the_restricted_owner_resolves_to_the_shown_record(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, raw_asked: list[str]
) -> None:
    """Breaks if a member naming ``Trip``'s record of a shown file is dropped or used as is.

    The member naming ``Trip``'s record of ``b.jpg``, which ``Trip`` decides, is left out.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        raw_asked: The paths Kodi is asked about, credentials kept.
    """
    library = _smb_library(library_db, kodi)
    members = [
        Picture(library.ids[("Trip", f"{PUBLIC}/c.jpg")], f"{library.root}/{PUBLIC}/c.jpg"),
        Picture(library.ids[("Trip", "Trip/b.jpg")], f"{library.root}/Trip/b.jpg"),
    ]
    kodi.unlocked_sources.add("Trip")  # saved while the Source is open
    public_id = albums.save_standard(library_db, None, "Mixed", None, members).public_id
    kodi.unlocked_sources.discard("Trip")

    entries = get(f"/v1/albums?id={public_id}")
    count = _by_label(get("/v1/albums?id=system.user-albums"), "Mixed").picture_count

    assert (_labels(entries), count) == (["c.jpg"], "1")
    assert _restricted_root_used(_texts(kodi, raw_asked, entries)) == []


def test_designated_poster_of_the_restricted_owner_resolves_to_the_shown_record(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, raw_asked: list[str]
) -> None:
    """Breaks if the poster read by ID falls back to the first picture, or uses ``Trip``'s root.

    The album holds ``a.jpg`` first, then ``c.jpg``; the poster is ``Trip``'s record of
    ``c.jpg``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        raw_asked: The paths Kodi is asked about, credentials kept.
    """
    library = _smb_library(library_db, kodi)
    poster = library.ids[("Trip", f"{PUBLIC}/c.jpg")]
    members = [
        Picture(library.ids[("Photos", "open/a.jpg")], f"{library.root}/open/a.jpg"),
        Picture(poster, f"{library.root}/{PUBLIC}/c.jpg"),
    ]
    kodi.unlocked_sources.add("Trip")
    albums.save_standard(library_db, None, "Poster", poster, members)
    kodi.unlocked_sources.discard("Trip")

    entries = get("/v1/albums?id=system.user-albums")

    assert _by_label(entries, "Poster").thumb == f"{library.root}/{PUBLIC}/c.jpg"
    assert _restricted_root_used(_texts(kodi, raw_asked, entries)) == []


def test_designated_poster_of_a_hidden_file_falls_back_to_a_shown_image(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, raw_asked: list[str]
) -> None:
    """Breaks if the poster, ``Photos``' record of ``b.jpg`` that ``Trip`` decides, is shown.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        raw_asked: The paths Kodi is asked about, credentials kept.
    """
    library = _smb_library(library_db, kodi)
    poster = library.ids[("Photos", "Trip/b.jpg")]
    members = [
        Picture(library.ids[("Photos", "open/a.jpg")], f"{library.root}/open/a.jpg"),
        Picture(poster, f"{library.root}/Trip/b.jpg"),
    ]
    kodi.unlocked_sources.add("Trip")
    albums.save_standard(library_db, None, "Poster", poster, members)
    kodi.unlocked_sources.discard("Trip")

    entries = get("/v1/albums?id=system.user-albums")

    assert _by_label(entries, "Poster").thumb == f"{library.root}/open/a.jpg"
    assert [p for p in raw_asked if "Trip/b.jpg" in p] == []


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        pytest.param("Trip", [], id="restricted-folder"),
        pytest.param("Trip/mid", [], id="between"),
        pytest.param(PUBLIC, ["c.jpg", "e.jpg"], id="open-nested-root"),
        pytest.param("", ["a.jpg", "c.jpg", "e.jpg"], id="open-outer-root"),
    ],
)
def test_folder_member_lists_the_shown_files_of_a_folder_that_is_there(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    get: Get,
    raw_asked: list[str],
    rel: str,
    expected: list[str],
) -> None:
    """Breaks if a folder member of a folder ``Trip`` decides lists ``Public``'s files.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        raw_asked: The paths Kodi is asked about, credentials kept.
        rel: The folder below ``Photos``.
        expected: The pictures the album lists.
    """
    library = _smb_library(library_db, kodi)
    folder = f"{library.root}/{rel}".rstrip("/")
    kodi.unlocked_sources.add("Trip")
    public_id = albums.save_standard(library_db, None, "Folder", None, [Folder(folder)]).public_id
    kodi.unlocked_sources.discard("Trip")

    entries = get(f"/v1/albums?id={public_id}")

    assert _labels(entries) == expected
    assert _restricted_root_used(_texts(kodi, raw_asked, entries)) == []


# --- the slideshow ---------------------------------------------------------------------------

BUILTIN = re.compile(r"SlideShow\(plugin://script\.picturelib/internal/slideshow\?token=(\w+)\)")
NOTHING_TO_PLAY = "There is nothing to play in the slideshow."


def _internal(kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, token: str) -> list[str]:
    """Invoke ``/internal/slideshow`` as Kodi's slideshow does and read the item paths.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        token: The token.

    Returns:
        The item paths (credentials kept, as Kodi gets them), in order.
    """
    url = f"{BASE}/internal/slideshow?token={token}"
    monkeypatch.setattr(sys, "argv", [f"{BASE}/internal/slideshow", str(HANDLE), f"?token={token}"])
    kodi.plugin_calls.clear()
    router.route(url)
    found: list[str] = []
    for call in kodi.plugin_calls:
        if call.function == "addDirectoryItems":
            items = cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"])
            found += [path for path, _, _ in items]
    return found


def test_internal_route_plays_an_open_owners_record_of_a_file_public_decides(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if the route still drops every file below ``Trip``, ``Public``'s ones included.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _smb_library(library_db, kodi)
    token = playlist.write_token([library.ids[("Photos", f"{PUBLIC}/c.jpg")]])

    paths = _internal(kodi, monkeypatch, token)

    assert paths == [f"smb://{fakekodi.SMB_CREDENTIALS}@nas/Photos/{PUBLIC}/c.jpg"]


def test_internal_route_never_plays_a_record_of_the_restricted_owner(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if ``Trip``'s record of a shown file goes out with ``Trip``'s credentials.

    A token written while ``Trip`` was open may name it; the route leaves it out. The record of
    ``b.jpg`` owned by ``Photos`` is left out too: ``Trip`` decides that file.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _smb_library(library_db, kodi)
    token = playlist.write_token(
        [
            library.ids[("Trip", f"{PUBLIC}/c.jpg")],
            library.ids[("Photos", "Trip/b.jpg")],
            library.ids[("Photos", "open/a.jpg")],
        ]
    )

    paths = _internal(kodi, monkeypatch, token)

    assert paths == [f"smb://{fakekodi.SMB_CREDENTIALS}@nas/Photos/open/a.jpg"]


def _start_on(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, path: str) -> list[int]:
    """Open the slideshow menu on a folder item and read the IDs of the slideshow it starts.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        path: The item's path.

    Returns:
        The picture IDs in play order; none if no slideshow started.
    """
    monkeypatch.setattr(sys, "listitem", xbmcgui.ListItem(path=path), raising=False)
    kodi.dialog_calls.clear()
    kodi.builtins.clear()
    entry.run_context_slideshow()
    if not kodi.builtins:
        return []
    (builtin,) = kodi.builtins
    match = BUILTIN.fullmatch(builtin)
    assert match is not None, builtin
    return playlist.read_token(match.group(1)) or []


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of the notifications shown.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def test_folder_slideshow_inside_the_open_nested_root_plays_through_open_owners(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if ``Public`` plays nothing, or plays ``Trip``'s records (smallest IDs).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _library(library_db, kodi, LOCKED)

    played = _start_on(monkeypatch, kodi, f"{library.root}/{PUBLIC}/")

    assert played == [
        library.ids[("Photos", f"{PUBLIC}/c.jpg")],
        library.ids[("Photos", f"{PUBLIC}/sub/e.jpg")],
    ]


@pytest.mark.parametrize("rel", ["Trip", "Trip/mid"], ids=["restricted-root", "between"])
def test_folder_slideshow_in_the_restricted_part_has_nothing_to_play(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    rel: str,
) -> None:
    """Breaks if a folder ``Trip`` decides plays ``Public``'s files below it.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        rel: The folder below ``Photos``.
    """
    library = _library(library_db, kodi, LOCKED)

    played = _start_on(monkeypatch, kodi, f"{library.root}/{rel}/")

    assert (played, _notifications(kodi)) == ([], [NOTHING_TO_PLAY])


def test_folder_slideshow_of_the_outer_root_plays_the_shown_files(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if ``Photos`` plays a file ``Trip`` decides, or leaves out ``Public``'s.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _library(library_db, kodi, LOCKED)

    played = _start_on(monkeypatch, kodi, f"{library.root}/")

    assert played == [
        library.ids[("Photos", "open/a.jpg")],
        library.ids[("Photos", f"{PUBLIC}/c.jpg")],
        library.ids[("Photos", f"{PUBLIC}/sub/e.jpg")],
    ]


def test_smb_album_slideshow_never_uses_the_restricted_owners_access_root(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    raw_asked: list[str],
) -> None:
    """Breaks if the slideshow's check or its ``/internal/`` list uses ``Trip``'s root.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        raw_asked: The paths Kodi is asked about, credentials kept.
    """
    library = _smb_library(library_db, kodi)
    item = xbmcgui.ListItem(path=f"{BASE}/v1/albums?id=system.all-pictures")
    item.setProperty("picturelib.kind", "album")
    item.setProperty("picturelib.public_id", "system.all-pictures")
    monkeypatch.setattr(sys, "listitem", item, raising=False)
    entry.run_context_slideshow()
    (builtin,) = kodi.builtins
    match = BUILTIN.fullmatch(builtin)
    assert match is not None, builtin

    played = playlist.read_token(match.group(1)) or []
    paths = _internal(kodi, monkeypatch, match.group(1))

    assert library.ids[("Photos", f"{PUBLIC}/c.jpg")] in played
    assert len(paths) == 3
    assert _restricted_root_used([*paths, *raw_asked, *(m for m, _ in kodi.log)]) == []


# --- deeper nesting --------------------------------------------------------------------------


def test_restricted_and_open_sources_nested_four_deep_each_decide_their_own_part(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a range cut out of a restricted root is not given back to one nested deeper.

    ``P`` restricted, ``P/O`` open, ``P/O/R`` restricted, ``P/O/R/O2`` open; ``P/O 2`` is a
    sibling of ``O`` that only ``P`` contains (a space sorts before ``/``).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    files = ["x.jpg", "O/y.jpg", "O 2/v.jpg", "O/R/z.jpg", "O/R/O2/w.jpg", "O/R/O2.jpg"]
    outer = kodi.add_source(dict.fromkeys(files, b"x"), name="P")
    root = str(outer.local_dir)
    kodi.write_sources(
        SourceEntry("P", (outer.path,), allowsharing="false"),
        SourceEntry("O", (f"{root}/O/",)),
        SourceEntry("R", (f"{root}/O/R/",), lockmode=True),
        SourceEntry("O2", (f"{root}/O/R/O2/",)),
    )
    owners = [root, f"{root}/O", f"{root}/O/R", f"{root}/O/R/O2"]
    add_records(
        library_db,
        *(
            record(f"{root}/{rel}", owner)
            for owner in owners
            for rel in files
            if f"{root}/{rel}".startswith(owner + "/")
        ),
    )

    assert _labels(get("/v1/albums?id=system.all-pictures")) == ["w.jpg", "y.jpg"]


def test_root_defined_open_and_restricted_stays_restricted_around_an_open_nested_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the open definition of ``Trip`` wins over the unshared one.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _library(library_db, kodi, UNSHARED)
    sources_xml = kodi.special["profile"] / "sources.xml"
    text = sources_xml.read_text(encoding="utf-8")
    trip_path = f"{library.root}/Trip/"
    again = f"<source><name>Trip again</name><path>{trip_path}</path></source></pictures>"
    sources_xml.write_text(text.replace("</pictures>", again), encoding="utf-8")

    assert _labels(get("/v1/albums?id=system.all-pictures")) == ["c.jpg", "e.jpg", "a.jpg"]


def test_unscanned_open_source_inside_a_restricted_one_is_a_root_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Public``, added after the scan, cannot be reached though its files are shown.

    ``Public`` owns no record yet; ``Photos`` owns those of its files, which ``Public`` decides.
    Through ``Photos`` they cannot be reached (``Trip`` is not there), so ``Public`` is a root.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _library(library_db, kodi, LOCKED)
    public = f"{library.root}/{PUBLIC}"
    library_db.execute("DELETE FROM picture WHERE source_root = ?", (public,))

    roots = [(e.label, e.picture_count) for e in get("/v1/folders")]
    listed = _labels(get(f"/v1/folders?path={public}"))

    assert (roots, listed) == ([("Photos", "3"), ("Public", "2")], ["sub", "c.jpg"])


def test_open_source_inside_a_restricted_one_owning_only_hidden_records_is_no_root(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Public`` is listed when only ``Trip`` owns records of its files.

    ``Public`` and ``Photos`` were added after ``Trip`` was scanned: no open owner has a record
    of ``c.jpg`` or ``e.jpg``, so they are not shown, and ``Public`` is no folder.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _library(library_db, kodi, LOCKED)
    library_db.execute("DELETE FROM picture WHERE source_root <> ?", (f"{library.root}/Trip",))

    assert (get("/v1/folders"), get("/v1/albums?id=system.all-pictures")) == ([], [])


def test_cjk_named_sources_nest_by_whole_segments_through_utf8(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if CJK names lose their bytes or their segment edges on the way to the ranges.

    ``사진`` (open) holds ``여행`` (locked), which holds ``中間/公開`` (open); ``中間/公開 2`` is
    a sibling only ``여행`` contains. Names go through ``sources.xml`` (UTF-8), the library and
    the plug-in URL.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    files = ["여행/비밀.jpg", "여행/中間/公開/写真.jpg", "여행/中間/公開 2/秘密.jpg"]
    outer = kodi.add_source(dict.fromkeys(files, b"x"), name="사진")
    root = str(outer.local_dir)
    kodi.write_sources(
        SourceEntry("사진", (outer.path,)),
        SourceEntry("여행", (f"{root}/여행/",), lockmode=True),
        SourceEntry("公開", (f"{root}/여행/中間/公開/",)),
    )
    owners = [root, f"{root}/여행", f"{root}/여행/中間/公開"]
    add_records(
        library_db,
        *(
            record(f"{root}/{rel}", owner)
            for owner in owners
            for rel in files
            if f"{root}/{rel}".startswith(owner + "/")
        ),
    )

    roots = _labels(get("/v1/folders"))
    inside = _labels(get(f"/v1/folders?path={root}/여행/中間/公開"))
    hidden = get(f"/v1/folders?path={root}/여행")

    assert (roots, inside, hidden) == (["公開", "사진"], ["写真.jpg"], [])


# --- the cost without restrictions -----------------------------------------------------------


def test_lists_without_a_restricted_source_never_read_the_hiding_tables(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    get: Get,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Breaks if a library with nothing restricted pays for the hiding probes (T246 requirement).

    The queries must then be those of before T246: none reads ``hidden_root`` or
    ``hidden_owner``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _library(library_db, kodi, SourceEntry("Trip", ()))
    smart_id = smart_album(library_db, "Every file", smart_query())
    folder = Folder(f"{library.root}/{PUBLIC}")
    poster = library.ids[("Trip", f"{PUBLIC}/c.jpg")]
    standard_id = albums.save_standard(library_db, None, "Std", poster, [folder]).public_id
    statements: list[str] = []
    open_library = db.open_library

    def traced() -> sqlite3.Connection:
        """Open the library as the add-on does, recording every statement it runs.

        Returns:
            The connection.
        """
        conn = open_library()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(db, "open_library", traced)
    for path in (
        "/v1/folders",
        f"/v1/folders?path={library.root}",
        "/v1/albums?id=system.user-albums",
        f"/v1/albums?id={smart_id}",
        f"/v1/albums?id={standard_id}",
        "/v1/dates",
    ):
        get(path)

    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) > 20
    assert [s for s in selects if "hidden_" in s] == []
