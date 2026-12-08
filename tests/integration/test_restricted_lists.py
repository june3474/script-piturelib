"""The external lookup lists treat restricted Sources as not there (T246, decision 2026-12-04).

A picture Source is restricted when its ``<allowsharing>`` is one of Kodi's false words, or it has
a ``<lockmode>`` and ``Files.GetSources`` leaves it out (locked now). Everything at or below a
restricted root is hidden from every ``/v1/`` list, the records of the same files owned by an open
outer Source included: picture lists, folder items with their counts and ``thumb``, last folders,
years, cities, album counts and posters, and Source root folders. No folder listing and no
``xbmcvfs.exists`` call is made for a hidden file. Nothing in the library changes.

Kodi itself refuses ``Files.GetDirectory`` for such a Source (``RemoteAccessAllowed``), so before
T246 the pictures of a local one were already left out by the validity check; their counts and
``thumb`` were not, and an SMB one leaked everywhere, since ``xbmcvfs.exists`` checks no lock.

An open Source nested in a restricted one decides for its own files (decision 2026-12-05); that
is tested in ``test_restricted_nested_open.py``.

Records are written with ``library_builder`` as a scan would store them; the files exist in the
fake Kodi. Each test names the break it catches; expected values are hand-written.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Callable, NamedTuple, cast

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import SourceEntry
from picturelib import entry
from picturelib.domain.albums import Picture
from picturelib.domain.smart import Condition
from picturelib.library import albums

from integration.library_builder import add_records, record, smart_album, smart_query

BASE = "plugin://script.picturelib"
HANDLE = 7
TAKEN_2020 = "2020-05-01 10:00:00"
TAKEN_2021 = "2021-05-01 10:00:00"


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
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every path Kodi is asked about: ``xbmcvfs.exists`` and ``Files.GetDirectory``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The paths, credentials stripped, in call order; filled as calls are made.
    """
    paths: list[str] = []
    exists, execute = xbmcvfs.exists, xbmc.executeJSONRPC

    def recording_exists(path: str) -> bool:
        """Record the path, then answer as the fake does.

        Args:
            path: The path asked.

        Returns:
            The fake's answer.
        """
        paths.append(fakekodi.strip_credentials(path))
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
            paths.append(fakekodi.strip_credentials(params["directory"]))
        return execute(jsonrpccommand)

    monkeypatch.setattr(xbmcvfs, "exists", recording_exists)
    monkeypatch.setattr(xbmc, "executeJSONRPC", recording_execute)
    return paths


@pytest.fixture
def methods(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the method of every JSON-RPC call; the fake still answers them.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The methods, in call order; filled as calls are made.
    """
    called: list[str] = []
    execute = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Record the method, then answer as the fake does.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        called.append(json.loads(jsonrpccommand)["method"])
        return execute(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return called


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


class Nested(NamedTuple):
    """Source ``Photos`` and the Source ``Photos/Trip`` inside it.

    Attributes:
        root: The outer root's identity key (its local folder).
        ids: The outer Source's record IDs by path below ``root``.
    """

    root: str
    ids: dict[str, int]


def _nested(conn: sqlite3.Connection, kodi: fakekodi.State, *, trip: SourceEntry) -> Nested:
    """Create the open Source ``Photos`` and Source ``Trip`` inside it, records as a scan makes.

    ``open/a.jpg`` (2020, Seoul) is outside ``Trip``; ``Trip/b.jpg`` (2021, Busan) and
    ``Trip/deep/c.jpg`` (2021) are inside, with a record of each Source.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        trip: The inner Source's entry; its path is replaced by ``Photos/Trip/``.

    Returns:
        The outer root and the outer records.
    """
    files = {"open/a.jpg": b"x", "Trip/b.jpg": b"x", "Trip/deep/c.jpg": b"x"}
    outer = kodi.add_source(files, name="Photos")
    root = str(outer.local_dir)
    kodi.write_sources(
        SourceEntry("Photos", (outer.path,)), trip._replace(paths=(f"{root}/Trip/",))
    )
    places = {"country": "대한민국", "city": "서울"}
    fields = {
        "open/a.jpg": {"taken_at": TAKEN_2020, **places},
        "Trip/b.jpg": {"taken_at": TAKEN_2021, "country": "대한민국", "city": "부산"},
        "Trip/deep/c.jpg": {"taken_at": TAKEN_2021},
    }
    outer_records = [record(f"{root}/{rel}", root, **f) for rel, f in fields.items()]
    inner = [
        record(f"{root}/{rel}", f"{root}/Trip", **f) for rel, f in fields.items() if "Trip" in rel
    ]
    ids = add_records(conn, *outer_records, *inner)
    return Nested(root, dict(zip(fields, ids)))


LOCKED_TRIP = SourceEntry("Trip", (), lockmode=True)


# --- Source root folders ---------------------------------------------------------------------


def _two_sources(conn: sqlite3.Connection, kodi: fakekodi.State, closed: SourceEntry) -> None:
    """Create the open Source ``Open`` and a second one, ``Closed``, each with one picture.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        closed: The second Source's entry; its path is replaced by its folder.
    """
    opened = kodi.add_source({"o.jpg": b"x"}, name="Open")
    shut = kodi.add_source({"c.jpg": b"x"}, name="Closed")
    kodi.write_sources(SourceEntry("Open", (opened.path,)), closed._replace(paths=(shut.path,)))
    add_records(
        conn,
        record(f"{opened.local_dir}/o.jpg", str(opened.local_dir)),
        record(f"{shut.local_dir}/c.jpg", str(shut.local_dir)),
    )


def test_locked_source_is_not_a_root_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a locked Source is listed as a root of ``/v1/folders``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), lockmode=True))

    assert _labels(get("/v1/folders")) == ["Open"]


def test_unlocked_source_is_a_root_folder_again(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``<lockmode>`` alone hides a Source the user unlocked.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), lockmode=True))
    kodi.unlocked_sources.add("Closed")

    assert _labels(get("/v1/folders")) == ["Closed", "Open"]


def test_unshared_source_is_not_a_root_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``<allowsharing>false</allowsharing>`` does not hide a Source.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), allowsharing="false"))

    assert _labels(get("/v1/folders")) == ["Open"]


def test_path_into_a_restricted_source_is_an_unknown_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``path=`` opens a restricted root, which would list its pictures' names.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), allowsharing="false"))
    closed = kodi.sources[1].local_dir

    assert get(f"/v1/folders?path={closed}") == []
    warnings = [m for m, level in kodi.log if level == xbmc.LOGWARNING]
    assert [m for m in warnings if m.endswith(f"no folder '{closed}'")] != []


def test_every_source_with_a_lock_is_hidden_when_kodi_cannot_say(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Fail closed: breaks if a failed ``Files.GetSources`` shows an unlocked lockmode Source.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), lockmode=True))
    kodi.unlocked_sources.add("Closed")
    kodi.jsonrpc_errors.add("Files.GetSources")

    assert _labels(get("/v1/folders")) == ["Open"]


def test_locked_multipath_source_hides_every_part(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if only one part of a multipath Source gets its lock.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    first = kodi.add_source({"1.jpg": b"x"}, name="Part1")
    second = kodi.add_source({"2.jpg": b"x"}, name="Part2")
    opened = kodi.add_source({"o.jpg": b"x"}, name="Open")
    kodi.write_sources(
        SourceEntry("Open", (opened.path,)),
        SourceEntry("Multi", (first.path, second.path), lockmode=True),
    )
    add_records(
        library_db,
        *(
            record(f"{s.local_dir}/{name}", str(s.local_dir))
            for s, name in ((first, "1.jpg"), (second, "2.jpg"), (opened, "o.jpg"))
        ),
    )

    assert _labels(get("/v1/folders")) == ["Open"]


def test_unlocked_multipath_source_shows_every_part(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the ``multipath://`` Kodi returns is not split into its parts.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    first = kodi.add_source({"1.jpg": b"x"}, name="Part1")
    second = kodi.add_source({"2.jpg": b"x"}, name="Part2")
    kodi.write_sources(SourceEntry("Multi", (first.path, second.path), lockmode=True))
    kodi.unlocked_sources.add("Multi")
    add_records(
        library_db,
        record(f"{first.local_dir}/1.jpg", str(first.local_dir)),
        record(f"{second.local_dir}/2.jpg", str(second.local_dir)),
    )

    assert _labels(get("/v1/folders")) == ["Part1", "Part2"]


def test_lists_do_not_ask_kodi_for_its_sources_without_a_lock(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, methods: list[str]
) -> None:
    """Breaks if every list costs a ``Files.GetSources`` call although no Source has a lock.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        methods: The JSON-RPC methods called.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), allowsharing="no"))

    get("/v1/folders")

    assert "Files.GetSources" not in methods


def test_lists_ask_kodi_for_its_sources_once_while_a_source_has_a_lock(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, methods: list[str]
) -> None:
    """Breaks if the lock state is read more than once per list (each call is a round trip).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        methods: The JSON-RPC methods called.
    """
    _two_sources(library_db, kodi, SourceEntry("Closed", (), lockmode=True))

    get("/v1/albums?id=system.all-pictures")

    assert methods.count("Files.GetSources") == 1


# --- a restricted Source nested in an open one -----------------------------------------------


def test_outer_folder_counts_and_thumb_leave_out_a_locked_nested_source(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the outer Source's own records of the locked files are counted or shown.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    nested = _nested(library_db, kodi, trip=LOCKED_TRIP)

    roots = [(e.label, e.picture_count, e.thumb) for e in get("/v1/folders")]

    assert roots == [("Photos", "1", f"{nested.root}/open/a.jpg")]


def test_outer_folder_lists_no_subfolder_built_only_from_hidden_files(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Trip`` is listed as a subfolder of ``Photos``: its name would leak.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    nested = _nested(library_db, kodi, trip=LOCKED_TRIP)

    assert _labels(get(f"/v1/folders?path={nested.root}")) == ["open"]


def test_unlocked_nested_source_shows_in_the_outer_folder_again(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the nested Source stays hidden once unlocked.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    nested = _nested(library_db, kodi, trip=LOCKED_TRIP)
    kodi.unlocked_sources.add("Trip")

    assert _labels(get(f"/v1/folders?path={nested.root}")) == ["open", "Trip"]


def test_path_below_the_outer_root_into_the_locked_source_is_unknown(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a folder inside the locked Source opens through the outer Source's root.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    nested = _nested(library_db, kodi, trip=LOCKED_TRIP)

    assert get(f"/v1/folders?path={nested.root}/Trip/deep") == []


def test_last_folders_leave_out_folders_of_hidden_files(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Trip`` or ``deep`` is listed as a last folder.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)

    assert _labels(get("/v1/lastfolders")) == ["open"]


def test_years_leave_out_a_year_of_only_hidden_pictures(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if 2021, which only the locked Source's files have, is listed.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)

    assert [(y.label, y.picture_count) for y in get("/v1/dates")] == [("2020", "1")]


def test_cities_leave_out_a_city_of_only_hidden_pictures(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if 부산 (Busan), which only a hidden file has, is listed.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)
    kodi.settings["location_enabled"] = True
    kodi.settings["location_geocode"] = True

    assert _labels(get("/v1/places")) == ["서울"]


def test_years_node_counts_only_years_with_shown_pictures(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the Albums by years node counts the hidden year 2021.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)

    assert _by_label(get("/v1/albums"), "Albums by years").picture_count == "1"


def test_system_album_counts_and_lists_only_shown_pictures(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if All pictures counts or lists a hidden file.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)

    count = _by_label(get("/v1/albums?id=system.system-albums"), "All pictures").picture_count
    pictures = _labels(get("/v1/albums?id=system.all-pictures"))

    assert (count, pictures) == ("1", ["a.jpg"])


def test_smart_album_counts_and_lists_only_shown_pictures(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a smart album's count or list holds a hidden file.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)
    public_id = smart_album(library_db, "Every file", smart_query())

    count = _by_label(get("/v1/albums?id=system.user-albums"), "Every file").picture_count
    pictures = _labels(get(f"/v1/albums?id={public_id}"))

    assert (count, pictures) == ("1", ["a.jpg"])


def test_path_in_album_hides_a_restricted_subfolder_from_its_items_and_count(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """A restricted immediate folder must not leak as an item after its pictures are hidden.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    nested = _nested(library_db, kodi, trip=LOCKED_TRIP)
    query = smart_query({"path": [Condition("items", "in", nested.root)]})
    public_id = smart_album(library_db, "Immediate", query)

    count = _by_label(get("/v1/albums?id=system.user-albums"), "Immediate").picture_count
    listing = get(f"/v1/albums?id={public_id}")

    assert (count, _labels(listing)) == ("1", ["open"])


def test_path_in_check_listing_hides_a_restricted_immediate_subfolder(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The Check API's DB-derived folder items must apply the same restriction boundary.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    nested = _nested(library_db, kodi, trip=LOCKED_TRIP)
    query = smart_query({"path": [Condition("items", "in", nested.root)]})

    listing = albums.check_smart_album_listing(
        library_db, [nested.root, f"{nested.root}/Trip"], None, "Immediate", query
    )

    assert [folder.name for folder in listing.folders] == ["open"]
    assert listing.picture_ids == []
    assert listing.count == 1


# --- SMB: the per-file check would have found the locked files -----------------------------


def _smb_and_local(conn: sqlite3.Connection, kodi: fakekodi.State) -> tuple[Path, int, int]:
    """Create a locked SMB Source (inline credentials) and an open local one, a picture each.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.

    Returns:
        The local Source's folder, the SMB picture's ID and the local picture's ID.
    """
    smb = kodi.add_source({"s/s.jpg": b"x"}, kind="smb", name="Net", lockmode=True)
    local = kodi.add_source({"l.jpg": b"x"}, name="Local")
    smb_root = f"smb://{fakekodi.SMB_HOST}/{smb.name}"
    smb_id, local_id = add_records(
        conn,
        record(f"{smb_root}/s/s.jpg", smb_root, taken_at=TAKEN_2021),
        record(f"{local.local_dir}/l.jpg", str(local.local_dir), taken_at=TAKEN_2020),
    )
    return local.local_dir, smb_id, local_id


def test_locked_smb_pictures_are_not_listed(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the SMB check by ``xbmcvfs.exists``, which ignores locks, lets them through.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _smb_and_local(library_db, kodi)

    assert _labels(get("/v1/albums?id=system.all-pictures")) == ["l.jpg"]


def test_locked_smb_files_are_never_asked_about(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, asked: list[str]
) -> None:
    """Breaks if a hidden file is checked (``exists``) or its folder listed while listing.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        asked: The paths Kodi is asked about.
    """
    _smb_and_local(library_db, kodi)

    get("/v1/albums?id=system.all-pictures")

    assert [path for path in asked if path.startswith("smb://")] == []


def test_unlocked_smb_source_with_credentials_is_listed(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the stripped path Kodi returns is compared with the one holding credentials.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _smb_and_local(library_db, kodi)
    kodi.unlocked_sources.add("Net")

    assert _labels(get("/v1/albums?id=system.all-pictures")) == ["s.jpg", "l.jpg"]


def test_designated_poster_of_a_locked_source_falls_back_to_a_shown_image(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, asked: list[str]
) -> None:
    """Breaks if the poster read by ID shows a locked picture, or is checked at all.

    The album holds the locked SMB picture, its designated poster, and the local one.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        asked: The paths Kodi is asked about.
    """
    local_dir, smb_id, local_id = _smb_and_local(library_db, kodi)
    kodi.unlocked_sources.add("Net")  # the album is saved while the Source is open
    smb_key = f"smb://{fakekodi.SMB_HOST}/Net/s/s.jpg"
    members = [Picture(smb_id, smb_key), Picture(local_id, f"{local_dir}/l.jpg")]
    albums.save_standard(library_db, None, "Trip", smb_id, members)
    kodi.unlocked_sources.discard("Net")

    trip = _by_label(get("/v1/albums?id=system.user-albums"), "Trip")

    assert (trip.picture_count, trip.thumb) == ("1", f"{local_dir}/l.jpg")
    assert [path for path in asked if path.startswith("smb://")] == []


def test_network_notice_is_not_shown_for_a_hidden_network_source(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a locked SMB Source, treated as not there, still brings the slowness notice.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _smb_and_local(library_db, kodi)
    kodi.conditions["Window.IsMedia"] = True

    get("/v1/folders")

    assert [c for c in kodi.dialog_calls if c.method == "notification"] == []


def test_restricted_sources_change_nothing_in_the_library(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if hiding a Source deletes or changes a record or an album.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _nested(library_db, kodi, trip=LOCKED_TRIP)
    before = library_db.execute("SELECT * FROM picture ORDER BY id").fetchall()

    for path in ("/v1/folders", "/v1/dates", "/v1/lastfolders", "/v1/albums?id=system.all-media"):
        get(path)

    assert library_db.execute("SELECT * FROM picture ORDER BY id").fetchall() == before


def test_network_notice_is_shown_for_an_open_network_source_inside_a_hidden_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if an open Source nested in a restricted one is still taken for not there.

    Until the decision of 2026-12-05 everything below a restricted root was hidden, so this
    notice was not shown; now the deepest root decides, and ``In`` is open.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    outer = kodi.add_source({"in/s.jpg": b"x"}, kind="smb", name="Net")
    inner_root = f"smb://{fakekodi.SMB_HOST}/Net/in"
    kodi.write_sources(
        SourceEntry("Net", (outer.path,), lockmode=True), SourceEntry("In", (f"{outer.path}in/",))
    )
    add_records(library_db, record(f"{inner_root}/s.jpg", inner_root))
    kodi.conditions["Window.IsMedia"] = True

    get("/v1/folders")

    assert [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"] == [
        "Lists with pictures from a network source can take a long time to open."
    ]


def test_a_sibling_whose_name_starts_with_the_locked_folder_name_stays(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the hidden range is a text prefix, not whole segments: ``Trip 2`` is not ``Trip``.

    A space sorts before ``/``, so ``Trip 2/`` lies between ``Trip`` and ``Trip/``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    outer = kodi.add_source({"Trip/b.jpg": b"x", "Trip 2/e.jpg": b"x"}, name="Photos")
    root = str(outer.local_dir)
    kodi.write_sources(
        SourceEntry("Photos", (outer.path,)), LOCKED_TRIP._replace(paths=(f"{root}/Trip/",))
    )
    add_records(
        library_db, record(f"{root}/Trip/b.jpg", root), record(f"{root}/Trip 2/e.jpg", root)
    )

    assert _labels(get(f"/v1/folders?path={root}")) == ["Trip 2"]
