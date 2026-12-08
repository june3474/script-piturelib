"""The lists and the slideshow match restricted Sources as Kodi does: ASCII case ignored (T251).

Kodi 21.3 picks the Source deciding a file or folder with ``StringUtils::StartsWithNoCase``, which
folds only ASCII letters, and refuses it when the longest match is locked or not shared. So with
an open ``Photos`` and a restricted ``photos/private``, the real folder ``Photos/Private`` is not
there. A file or folder is hidden when ``paths.kodi_refuses`` says so for its key as the library
holds it: of equally long matches any restricted one counts; a non-ASCII case difference protects
nothing; a longer open Source matching only without case decides for what is below it.

The library used by most tests, ``P`` being the folder of the open Source ``Photos`` and the
restricted Source being ``smb://nas/photos/private`` (it owns no record). ``Photos`` is the SMB
share ``smb://nas/Photos``: ``xbmcvfs.exists`` checks no lock, so only the hiding keeps a file out:

- ``P/open/a.jpg``             2020, 서울 (Seoul)     shown
- ``P/Private/b.jpg``          2021, 부산 (Busan)     hidden
- ``P/Private/Deep/c.jpg``     2021                   hidden
- ``P/PRIVATE/e.jpg``          2021                   hidden
- ``P/private/f.jpg``          2021                   hidden
- ``P/Private2/d.jpg``         2022, 대구 (Daegu)     shown: ``Private2`` is no ``private``

Records are written with ``library_builder`` as a scan would store them; the files exist in the
fake Kodi. Each test names the break it catches; expected values are hand-written.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path
from typing import Callable, Literal, NamedTuple, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import SourceEntry
from picturelib import entry
from picturelib.domain.albums import Folder, Member, Picture
from picturelib.library import albums
from picturelib.lookup import router
from picturelib.slideshow import playlist
from picturelib.storage import db, representative

from integration.library_builder import add_records, record, smart_album, smart_query

BASE = "plugin://script.picturelib"
HANDLE = 7
BUILTIN = re.compile(r"SlideShow\(plugin://script\.picturelib/internal/slideshow\?token=(\w+)\)")
NOTHING_TO_PLAY = "There is nothing to play in the slideshow."
SMB_SERVER = f"smb://{fakekodi.SMB_CREDENTIALS}@{fakekodi.SMB_HOST}"
NETWORK_NOTICE = "Lists with pictures from a network source can take a long time to open."

FILES = {
    "open/a.jpg": {"taken_at": "2020-05-01 10:00:00", "country": "대한민국", "city": "서울"},
    "Private/b.jpg": {"taken_at": "2021-05-01 10:00:00", "country": "대한민국", "city": "부산"},
    "Private/Deep/c.jpg": {"taken_at": "2021-05-01 10:00:00"},
    "PRIVATE/e.jpg": {"taken_at": "2021-05-01 10:00:00"},
    "private/f.jpg": {"taken_at": "2021-05-01 10:00:00"},
    "Private2/d.jpg": {"taken_at": "2022-05-01 10:00:00", "country": "대한민국", "city": "대구"},
}
HIDDEN_TEXTS = ("b.jpg", "c.jpg", "e.jpg", "f.jpg", "/Private/", "/PRIVATE/", "/private/")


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


def _start_on(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, item: xbmcgui.ListItem
) -> list[int]:
    """Open the slideshow menu on an item and read the IDs of the slideshow it starts.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        item: The focused item.

    Returns:
        The picture IDs in play order; none if no slideshow started.
    """
    monkeypatch.setattr(sys, "listitem", item, raising=False)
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


class Library(NamedTuple):
    """A library of one open Source and its records.

    Attributes:
        root: The folder of the open Source (its identity key).
        ids: Record IDs by path below ``root``.
    """

    root: str
    ids: dict[str, int]


def _open_source(
    conn: sqlite3.Connection,
    kodi: fakekodi.State,
    name: str,
    files: dict[str, dict[str, str]],
    *restricted: SourceEntry,
    smb: bool = False,
) -> Library:
    """Create an open Source owning a record of each file, then add Sources after it.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        name: The open Source's name, also its folder (or share) name.
        files: The files below it, with their record fields.
        *restricted: The Sources written after it, in order; a path is relative to the parent
            folder of the open Source (for SMB, the server, with credentials).
        smb: Make it the share ``smb://nas/<name>``, where ``xbmcvfs.exists`` checks no lock,
            so only the hiding keeps a file out (not the validity check).

    Returns:
        The library.
    """
    kind: Literal["local", "smb"] = "smb" if smb else "local"
    source = kodi.add_source(dict.fromkeys(files, b"x"), kind=kind, name=name)
    root = f"smb://{fakekodi.SMB_HOST}/{name}" if smb else str(source.local_dir)
    parent = SMB_SERVER if smb else str(Path(root).parent)
    others = [s._replace(paths=tuple(f"{parent}/{p}" for p in s.paths)) for s in restricted]
    kodi.write_sources(SourceEntry(name, (source.path,)), *others)
    ids = add_records(conn, *(record(f"{root}/{rel}", root, **files[rel]) for rel in files))
    return Library(root, dict(zip(files, ids)))


LOCKED = SourceEntry("private", ("photos/private/",), lockmode=True)
UNSHARED = SourceEntry("private", ("photos/private/",), allowsharing="false")
RESTRICTED = [pytest.param(LOCKED, id="locked"), pytest.param(UNSHARED, id="unshared")]


def _photos(conn: sqlite3.Connection, kodi: fakekodi.State, private: SourceEntry) -> Library:
    """Create the library of the module docstring.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        private: The restricted ``photos/private``.

    Returns:
        The library.
    """
    return _open_source(conn, kodi, "Photos", FILES, private, smb=True)


def _hidden_texts(shown: list[Shown]) -> list[str]:
    """Find the labels, URLs and thumbs that name a hidden file or folder.

    Args:
        shown: The entries.

    Returns:
        Those texts.
    """
    texts = [text for e in shown for text in (e.label, e.url, e.thumb)]
    hidden_labels = {"b.jpg", "c.jpg", "e.jpg", "f.jpg", "Private", "PRIVATE", "private", "Deep"}
    return [t for t in texts if t in hidden_labels or any(h in t for h in HIDDEN_TEXTS)]


# --- the lists -------------------------------------------------------------------------------


@pytest.mark.parametrize("private", RESTRICTED)
def test_no_list_names_a_file_of_a_folder_a_case_differing_source_restricts(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, private: SourceEntry
) -> None:
    """Breaks if an item, ``thumb`` or URL comes from ``Private``, ``PRIVATE`` or ``private``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        private: The restricted Source.
    """
    library = _photos(library_db, kodi, private)
    kodi.settings["location_enabled"] = True
    kodi.settings["location_geocode"] = True
    shown: list[Shown] = []
    for path in (
        "/v1/folders",
        f"/v1/folders?path={library.root}",
        "/v1/albums",
        "/v1/albums?id=system.system-albums",
        "/v1/albums?id=system.all-pictures",
        "/v1/albums?id=system.all-media",
        "/v1/dates",
        "/v1/dates?year=2021",
        "/v1/lastfolders",
        "/v1/lastfolders?name=Private",
        "/v1/places",
        "/v1/places?country=대한민국&city=부산",
    ):
        shown += get(path)

    assert _hidden_texts(shown) == []
    assert {"a.jpg", "d.jpg"} <= set(_labels(shown))


@pytest.mark.parametrize("private", RESTRICTED)
def test_counts_and_thumbs_count_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, private: SourceEntry
) -> None:
    """Breaks if a count includes a file of a hidden spelling of ``photos/private``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        private: The restricted Source.
    """
    library = _photos(library_db, kodi, private)

    roots = [(e.label, e.picture_count, e.thumb) for e in get("/v1/folders")]
    all_count = _by_label(get("/v1/albums?id=system.system-albums"), "All pictures").picture_count
    years = [(e.label, e.picture_count) for e in get("/v1/dates")]
    years_node = _by_label(get("/v1/albums"), "Albums by years").picture_count

    assert roots == [("Photos", "2", f"{library.root}/open/a.jpg")]
    assert (all_count, years, years_node) == ("2", [("2022", "1"), ("2020", "1")], "2")


def test_every_spelling_of_the_restricted_folder_is_hidden_but_not_a_longer_name(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if only one spelling is hidden, or ``Private2`` is taken for ``private``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _photos(library_db, kodi, LOCKED)

    children = _labels(get(f"/v1/folders?path={library.root}"))
    pictures = _labels(get("/v1/albums?id=system.all-pictures"))

    assert (children, pictures) == (["open", "Private2"], ["d.jpg", "a.jpg"])


@pytest.mark.parametrize("rel", ["Private", "PRIVATE", "private", "Private/Deep"])
def test_path_into_a_hidden_spelling_is_an_unknown_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get, rel: str
) -> None:
    """Breaks if ``path=`` opens a folder Kodi refuses because of ``photos/private``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        rel: The folder below ``Photos``.
    """
    library = _photos(library_db, kodi, LOCKED)

    assert get(f"/v1/folders?path={library.root}/{rel}") == []


def test_unlocking_the_case_differing_source_shows_its_folders_again(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a case-differing Source with a ``<lockmode>`` hides anything once unlocked.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _photos(library_db, kodi, LOCKED)
    kodi.unlocked_sources.add("private")

    children = _labels(get(f"/v1/folders?path={library.root}"))

    # Equal names without case sort by their binary spelling: "PRIVATE" < "Private" < "private".
    assert children == ["open", "PRIVATE", "Private", "private", "Private2"]


def test_smart_album_lists_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a smart album's candidates or count include a file of a hidden spelling.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    _photos(library_db, kodi, LOCKED)
    smart_album(library_db, "Every file", smart_query())

    count = _by_label(get("/v1/albums?id=system.user-albums"), "Every file").picture_count
    public_id = str(
        library_db.execute("SELECT public_id FROM album WHERE name = 'Every file'").fetchone()[0]
    )
    listed = sorted(_labels(get(f"/v1/albums?id={public_id}")))

    assert (count, listed) == ("2", ["a.jpg", "d.jpg"])


def test_standard_album_leaves_out_members_of_a_hidden_spelling(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a picture member or a folder member in ``Private`` is listed or counted.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _photos(library_db, kodi, LOCKED)
    members: list[Member] = [
        Picture(library.ids["open/a.jpg"], f"{library.root}/open/a.jpg"),
        Picture(library.ids["Private/b.jpg"], f"{library.root}/Private/b.jpg"),
        Folder(f"{library.root}/PRIVATE"),
    ]
    kodi.unlocked_sources.add("private")  # saved while the Source is open
    public_id = albums.save_standard(library_db, None, "Mixed", None, members).public_id
    kodi.unlocked_sources.discard("private")

    listed = _labels(get(f"/v1/albums?id={public_id}"))
    count = _by_label(get("/v1/albums?id=system.user-albums"), "Mixed").picture_count

    assert (listed, count) == (["a.jpg"], "1")


def test_designated_poster_in_a_hidden_spelling_falls_back_to_a_shown_image(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if the poster, read by ID, shows ``Private/b.jpg``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    library = _photos(library_db, kodi, LOCKED)
    poster = library.ids["Private/b.jpg"]
    members = [
        Picture(poster, f"{library.root}/Private/b.jpg"),
        Picture(library.ids["open/a.jpg"], f"{library.root}/open/a.jpg"),
    ]
    kodi.unlocked_sources.add("private")
    albums.save_standard(library_db, None, "Poster", poster, members)
    kodi.unlocked_sources.discard("private")

    entries = get("/v1/albums?id=system.user-albums")

    assert _by_label(entries, "Poster").thumb == f"{library.root}/open/a.jpg"


# --- the slideshow ---------------------------------------------------------------------------


@pytest.mark.parametrize("private", RESTRICTED)
def test_folder_slideshow_plays_the_shown_files_only(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    private: SourceEntry,
) -> None:
    """Breaks if the slideshow of ``Photos`` plays a file of a hidden spelling.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        private: The restricted Source.
    """
    library = _photos(library_db, kodi, private)

    played = _start_on(monkeypatch, kodi, xbmcgui.ListItem(path=f"{library.root}/"))

    assert played == [library.ids["open/a.jpg"], library.ids["Private2/d.jpg"]]


@pytest.mark.parametrize("rel", ["Private", "private", "Private/Deep"])
def test_folder_slideshow_of_a_hidden_spelling_has_nothing_to_play(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, rel: str
) -> None:
    """Breaks if a folder Kodi refuses because of ``photos/private`` plays its files.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        rel: The folder below ``Photos``.
    """
    library = _photos(library_db, kodi, LOCKED)

    played = _start_on(monkeypatch, kodi, xbmcgui.ListItem(path=f"{library.root}/{rel}/"))

    assert (played, _notifications(kodi)) == ([], [NOTHING_TO_PLAY])


def test_album_slideshow_and_its_token_list_play_the_shown_files_only(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if All pictures' slideshow, or the ``/internal/`` list it plays, has a hidden file.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _photos(library_db, kodi, LOCKED)
    item = xbmcgui.ListItem(path=f"{BASE}/v1/albums?id=system.all-pictures")
    item.setProperty("picturelib.kind", "album")
    item.setProperty("picturelib.public_id", "system.all-pictures")

    played = _start_on(monkeypatch, kodi, item)
    token = playlist.write_token(played)

    assert sorted(played) == sorted([library.ids["open/a.jpg"], library.ids["Private2/d.jpg"]])
    assert sorted(_internal(kodi, monkeypatch, token)) == [
        f"{SMB_SERVER}/Photos/Private2/d.jpg",
        f"{SMB_SERVER}/Photos/open/a.jpg",
    ]


def test_token_list_skips_a_file_locked_after_the_list_was_built(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if ``/internal/slideshow`` plays ``Private/b.jpg`` named by a token from before.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _photos(library_db, kodi, LOCKED)
    token = playlist.write_token([library.ids["Private/b.jpg"], library.ids["open/a.jpg"]])

    assert _internal(kodi, monkeypatch, token) == [f"{SMB_SERVER}/Photos/open/a.jpg"]


# --- which Source decides --------------------------------------------------------------------


@pytest.mark.parametrize(
    "restricted_first",
    [pytest.param(False, id="open-first"), pytest.param(True, id="restricted-first")],
)
def test_sources_differing_only_in_case_hide_both_spellings_if_one_is_restricted(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    get: Get,
    monkeypatch: pytest.MonkeyPatch,
    restricted_first: bool,
) -> None:
    """Breaks if, of an open ``pics/Photos`` and a locked ``pics/photos``, only the order counts.

    Kodi takes the first of the two; the add-on hides what is below them in either order.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
        monkeypatch: pytest's monkeypatch fixture.
        restricted_first: Whether the locked ``photos`` comes first in ``sources.xml``.
    """
    files: dict[str, dict[str, str]] = {"Photos/x.jpg": {}, "y.jpg": {}}
    opened = SourceEntry("Photos", ("pics/Photos/",))
    locked = SourceEntry("photos", ("pics/photos/",), lockmode=True)
    tied = (locked, opened) if restricted_first else (opened, locked)
    library = _open_source(library_db, kodi, "pics", files, *tied)
    inner = f"{library.root}/Photos"
    (inner_x,) = add_records(library_db, record(f"{inner}/x.jpg", inner))

    roots = _labels(get("/v1/folders"))
    pictures = _labels(get("/v1/albums?id=system.all-pictures"))
    played = _internal(kodi, monkeypatch, playlist.write_token([inner_x]))

    assert (roots, pictures, played) == (["pics"], ["y.jpg"], [])


def test_a_non_ascii_case_difference_hides_nothing(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Ä`` and ``ä`` are folded: Kodi lists ``Äpfel/privat``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    locked = SourceEntry("privat", ("äpfel/privat/",), lockmode=True)
    _open_source(library_db, kodi, "Äpfel", {"privat/a.jpg": {}}, locked)

    assert _labels(get("/v1/albums?id=system.all-pictures")) == ["a.jpg"]


def test_a_longer_open_source_matching_without_case_shows_what_is_below_it(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a locked ``pics/Photos`` hides ``Photos/Public``, which ``photos/public`` opens.

    ``Photos/Public`` cannot be reached through ``pics`` (``Photos`` is not there), so it is a
    root folder. The records ``Photos`` owns are never used.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    files: dict[str, dict[str, str]] = {"Photos/x.jpg": {}, "Photos/Public/c.jpg": {}}
    locked = SourceEntry("Photos", ("pics/Photos/",), lockmode=True)
    public = SourceEntry("public", ("pics/photos/public/",))
    library = _open_source(library_db, kodi, "pics", files, locked, public)
    inner = f"{library.root}/Photos"
    add_records(library_db, record(f"{inner}/x.jpg", inner), record(f"{inner}/Public/c.jpg", inner))

    pictures = _labels(get("/v1/albums?id=system.all-pictures"))
    roots = _labels(get("/v1/folders"))
    inside = get(f"/v1/folders?path={library.root}/Photos/Public")

    assert (pictures, roots) == (["c.jpg"], ["pics", "Public"])
    assert [(e.label, e.url) for e in inside] == [("c.jpg", f"{library.root}/Photos/Public/c.jpg")]


def test_open_source_below_a_folder_hidden_only_by_case_is_a_root_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``Private/Trip`` cannot be reached: ``Private`` above it is hidden by ``private``.

    ``Trip`` owns no record (added after the scan); ``Photos`` owns those of its files.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    files: dict[str, dict[str, str]] = {"o.jpg": {}, "Private/h.jpg": {}, "Private/Trip/t.jpg": {}}
    locked = SourceEntry("private", ("Photos/private/",), lockmode=True)
    trip = SourceEntry("Trip", ("Photos/Private/Trip/",))
    library = _open_source(library_db, kodi, "Photos", files, locked, trip)

    roots = [(e.label, e.picture_count) for e in get("/v1/folders")]
    inside = _labels(get(f"/v1/folders?path={library.root}/Private/Trip"))

    # Photos counts the shown files below it, Trip's ``t.jpg`` included.
    assert (roots, inside) == ([("Photos", "2"), ("Trip", "1")], ["t.jpg"])


def test_open_source_offers_nothing_new_while_nothing_above_it_is_hidden(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if an open nested Source is a root folder although its folders can be browsed.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    files: dict[str, dict[str, str]] = {"o.jpg": {}, "Other/h.jpg": {}, "Open/Trip/t.jpg": {}}
    locked = SourceEntry("other", ("Photos/other/",), lockmode=True)
    trip = SourceEntry("Trip", ("Photos/Open/Trip/",))
    _open_source(library_db, kodi, "Photos", files, locked, trip)

    assert _labels(get("/v1/folders")) == ["Photos"]


def test_korean_segments_mixed_with_ascii_match_without_ascii_case(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if Hangul bytes break the match: ``사진/Trip여행`` is ``사진/trip여행`` for Kodi.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    files: dict[str, dict[str, str]] = {"Trip여행/비밀.jpg": {}, "Trip여행 2/공개.jpg": {}}
    locked = SourceEntry("여행", ("사진/trip여행/",), lockmode=True)
    library = _open_source(library_db, kodi, "사진", files, locked)

    children = _labels(get(f"/v1/folders?path={library.root}"))
    pictures = _labels(get("/v1/albums?id=system.all-pictures"))

    assert (children, pictures) == (["Trip여행 2"], ["공개.jpg"])


def test_smb_source_whose_path_case_differs_hides_the_folder(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if a typed ``smb://NAS/photos/private`` does not hide ``smb://nas/Photos/Private``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    share = kodi.add_source({"Private/b.jpg": b"x", "open/a.jpg": b"x"}, kind="smb", name="Photos")
    root = f"smb://{fakekodi.SMB_HOST}/Photos"
    kodi.write_sources(
        SourceEntry("Photos", (share.path,)),
        SourceEntry(
            "private", (f"smb://{fakekodi.SMB_CREDENTIALS}@NAS/photos/private/",), lockmode=True
        ),
    )
    add_records(
        library_db, record(f"{root}/Private/b.jpg", root), record(f"{root}/open/a.jpg", root)
    )

    pictures = _labels(get("/v1/albums?id=system.all-pictures"))
    children = _labels(get(f"/v1/folders?path={root}"))

    assert (pictures, children) == (["a.jpg"], ["open"])


def test_network_notice_is_not_shown_for_an_smb_source_tied_with_a_restricted_spelling(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if ``smb://nas/Photos``, refused by Kodi because of a locked ``photos``, counts.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    share = kodi.add_source({"a.jpg": b"x"}, kind="smb", name="Photos")
    root = f"smb://{fakekodi.SMB_HOST}/Photos"
    kodi.write_sources(
        SourceEntry("Photos", (share.path,)),
        SourceEntry("photos", (f"smb://{fakekodi.SMB_CREDENTIALS}@nas/photos/",), lockmode=True),
    )
    add_records(library_db, record(f"{root}/a.jpg", root))
    kodi.conditions["Window.IsMedia"] = True

    get("/v1/folders")

    assert _notifications(kodi) == []


def test_network_notice_is_shown_for_an_open_smb_source_nested_in_a_case_differing_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State, get: Get
) -> None:
    """Breaks if an open nested network Source is taken for not there because of a spelling.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        get: The request function.
    """
    share = kodi.add_source({"in/s.jpg": b"x"}, kind="smb", name="Net")
    inner = f"smb://{fakekodi.SMB_HOST}/Net/in"
    kodi.write_sources(
        SourceEntry("net", (f"smb://{fakekodi.SMB_CREDENTIALS}@nas/net/",), lockmode=True),
        SourceEntry("In", (f"{share.path}in/",)),
    )
    add_records(library_db, record(f"{inner}/s.jpg", inner))
    kodi.conditions["Window.IsMedia"] = True

    get("/v1/folders")

    assert _notifications(kodi) == [NETWORK_NOTICE]


# --- the cost of finding the spellings -------------------------------------------------------


def _hide_below_cost(restricted: frozenset[str], roots: list[str]) -> tuple[list[str], int]:
    """Run ``hide_below`` on a fresh connection, as a list does, and measure what it ran.

    Args:
        restricted: The restricted roots.
        roots: The current roots.

    Returns:
        The ``SELECT`` statements run, and the SQLite virtual machine steps taken (counted per
        10 instructions).
    """
    conn = db.open_library()
    statements: list[str] = []
    steps = [0]

    def step() -> int:
        """Count 10 instructions.

        Returns:
            0: go on.
        """
        steps[0] += 1
        return 0

    conn.set_trace_callback(statements.append)
    conn.set_progress_handler(step, 10)
    try:
        representative.hide_below(conn, restricted, roots)
    finally:
        conn.close()
    return [s for s in statements if s.lstrip().upper().startswith("SELECT")], steps[0]


def test_hide_below_queries_nothing_while_nothing_is_restricted(
    library_db: sqlite3.Connection,
) -> None:
    """Breaks if a library without a restricted Source pays for the spelling probes.

    Args:
        library_db: A library connection.
    """
    add_records(library_db, record("/m/P/Photos/a.jpg", "/m/P"))

    selects, _ = _hide_below_cost(frozenset(), ["/m/P", "/m/P/Photos"])

    assert selects == []


def test_hide_below_work_does_not_grow_with_the_library(library_db: sqlite3.Connection) -> None:
    """Breaks if the spellings of a restricted root are found by reading the library through.

    The second measurement adds 3,000 records around the restricted folder's name (``photo``,
    ``photos2``, ``PHOTOS-x`` ...); index probes take as many steps as before.

    Args:
        library_db: A library connection.
    """
    roots = ["/m/P", "/m/P/photos/private"]
    restricted = frozenset({"/m/P/photos/private"})
    add_records(
        library_db,
        record("/m/P/Photos/Private/a.jpg", "/m/P"),
        record("/m/P/PHOTOS/private/b.jpg", "/m/P"),
    )
    _, small = _hide_below_cost(restricted, roots)
    names = ["photo", "Photos2", "PHOTOS-x", "photos.old", "Photos/Privat", "Photos/Private2"]
    add_records(
        library_db,
        *(record(f"/m/P/{name}/{n:04d}.jpg", "/m/P") for name in names for n in range(500)),
    )

    _, large = _hide_below_cost(restricted, roots)

    assert large <= small * 1.5 + 20


SPELLING_KEYS = [
    "/m/P/2020/z.jpg",  # shown: sorts before every spelling ("2" < "P")
    "/m/P/PHOTOS/a.jpg",  # hidden: every letter upper case
    "/m/P/PHOTOS 2/b.jpg",  # shown: a space sorts before "/"
    "/m/P/PhotoS/c.jpg",  # hidden
    "/m/P/Photos!/d.jpg",  # shown: "!" sorts before "/"
    "/m/P/Photos/e.jpg",  # hidden
    "/m/P/Photos/Deep/f.jpg",  # hidden
    "/m/P/Photos0/g.jpg",  # shown: "0" sorts after "/"
    "/m/P/phot/h.jpg",  # shown: shorter
    "/m/P/photos/i.jpg",  # hidden
    "/m/P/photoz/j.jpg",  # shown: another name
    "/m/P/photös/k.jpg",  # shown: ö is no o
    "/m/P/pHOTOS0/m.jpg",  # shown: no "pHOTOS/" folder before it
    "/m/P/pHOTOs/사진/l.jpg",  # hidden
]


def test_hide_below_finds_every_spelling_of_a_restricted_root_in_the_library(
    library_db: sqlite3.Connection,
) -> None:
    """Breaks if a spelling is missed, or a name sharing the letters is taken for the folder.

    Args:
        library_db: A library connection.
    """
    add_records(library_db, *(record(key, "/m/P") for key in SPELLING_KEYS))
    conn = db.open_library()
    roots = ["/m/P", "/m/P/photos"]
    representative.hide_below(conn, frozenset({"/m/P/photos"}), roots)
    representative.use_roots(conn, roots)

    shown = [
        str(key)
        for (key,) in conn.execute(
            f"SELECT identity_key FROM picture WHERE {representative.visible(conn)} ORDER BY 1"
        )
    ]
    conn.close()

    assert shown == [
        "/m/P/2020/z.jpg",
        "/m/P/PHOTOS 2/b.jpg",
        "/m/P/Photos!/d.jpg",
        "/m/P/Photos0/g.jpg",
        "/m/P/pHOTOS0/m.jpg",
        "/m/P/phot/h.jpg",
        "/m/P/photoz/j.jpg",
        "/m/P/photös/k.jpg",
    ]
