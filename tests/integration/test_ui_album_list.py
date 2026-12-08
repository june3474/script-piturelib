"""Tests for the album list window ``ui/album_list.py`` (tasks T089, FR-037).

Behavior per album-manager-ui.md §2. The window runs in the fake ``WindowXMLDialog``: its
controls are those of the real ``script-picturelib-albums.xml`` (IDs and types read from the
file), and the user's keys and clicks are scripted window events. The library is the real SQLite
file of the fake ``addon_data``, read and changed through the real album service. The standard
album manager (tasks T096) is replaced by a recorder at its one entry point,
``standard_manager.edit_album``. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Optional, Sequence, cast

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source, WindowEvent
from picturelib.domain.albums import FolderCache, Member, MemberAlbum, Picture
from picturelib.library import albums
from picturelib.storage import albums as album_repo
from picturelib.storage import db, readmodels
from picturelib.ui import album_list, common, smart_manager, standard_manager

from integration.library_builder import (
    add,
    empty_standard_album,
    record,
    rename_standard_album,
    smart_query,
    user_album,
)

XML_NAME = "script-picturelib-albums.xml"
SKIN = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default"
XML = SKIN / "1080i" / XML_NAME
# The album icon every row shows: an absolute path, as Kodi needs for list item art.
ALBUM_ICON = f"{Path(__file__).resolve().parents[2]}/resources/skins/Default/media/album_white.png"
SYSTEM_NAMES = [
    "All pictures",
    "All video clips",
    "All pictures and video clips",
    "Recently added pictures",
    "Random pictures",
]
# The album nodes (PRD §7.6.1) after the system albums in the System group, places shown.
NODE_NAMES = [
    "All albums",
    "System albums",
    "User albums",
    "Recently added albums",
    "Random albums",
    "Albums by years",
    "Albums by places",
]
SYSTEM_ROWS = [*SYSTEM_NAMES, *NODE_NAMES]
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "label": xbmcgui.ControlLabel,
    "image": xbmcgui.ControlImage,
}
CLOSE = fakekodi.click(common.ALBUMS_CLOSE)
# Kodi window IDs (xbmc/guilib/WindowIDs.h).
HOME = 10000
PICTURES = 10002
ADDON_BROWSER = 10040
FULLSCREEN_VIDEO = 12005
SLIDESHOW = 12007
# Kodi's info label of the folder the active media window shows (GUIControlsGUIInfo.cpp:73).
FOLDER_PATH = "Container.FolderPath"
# The URL OK opens for the system album at row 3 of the unfolded list, and the Pictures window's
# Sources list (its root), where Back from it leads when Kodi loaded it into the same window.
ALL_MEDIA = "plugin://script.picturelib/v1/albums?id=system.all-media"
SOURCES = "sources://pictures/"
# More waits than any finished run needs: a script still waiting then is stuck.
MAX_WAITS = 1000
VERSION = "PictureLib.LibraryVersion"
SourceBuilder = Callable[..., Source]
Edit = Callable[[Optional[str]], bool]


@pytest.fixture(autouse=True)
def _albums_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and the default control of the real album list XML.

    Args:
        kodi: The fake Kodi state.
    """
    root = ET.parse(XML).getroot()
    kodi.window_layouts[XML_NAME] = {
        int(control.get("id", "")): FAKE_CONTROLS.get(control.get("type", ""), xbmcgui.Control)
        for control in root.iter("control")
        if control.get("id")
    }
    kodi.window_default_controls[XML_NAME] = int(root.findtext("defaultcontrol", default="0"))


@pytest.fixture
def edits(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Replace the standard album manager by a recorder that saves nothing.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The public ID of each album opened for editing (``None`` for a new one), in order.
    """
    return _record_edits(monkeypatch, lambda public_id: False)


def _record_edits(monkeypatch: pytest.MonkeyPatch, edit: Edit) -> list[str | None]:
    """Replace the standard album manager by a recorder.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        edit: What the manager does: gets the public ID, returns whether it saved.

    Returns:
        The public ID of each album opened for editing, in order.
    """
    calls: list[str | None] = []

    def edit_album(public_id: str | None) -> bool:
        """Record the call and act as the manager.

        Args:
            public_id: The album to edit, or ``None`` for a new one.

        Returns:
            Whether something was saved.
        """
        calls.append(public_id)
        return edit(public_id)

    monkeypatch.setattr(standard_manager, "edit_album", edit_album)
    return calls


def _record_smart_edits(monkeypatch: pytest.MonkeyPatch, edit: Edit) -> list[str | None]:
    """Replace the smart album manager by a recorder.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        edit: What the manager does: gets the public ID, returns whether it saved.

    Returns:
        The public ID of each album opened for editing, in order.
    """
    calls: list[str | None] = []

    def edit_album(public_id: str | None) -> bool:
        """Record the call and act as the manager.

        Args:
            public_id: The album to edit, or ``None`` for a new one.

        Returns:
            Whether something was saved.
        """
        calls.append(public_id)
        return edit(public_id)

    monkeypatch.setattr(smart_manager, "edit_album", edit_album)
    return calls


def _open(kodi: fakekodi.State, *events: WindowEvent) -> xbmcgui.WindowXMLDialog:
    """Open the album list with scripted input; it must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        *events: The user's input, in order.

    Returns:
        The window, closed.
    """
    kodi.script_window(*events)
    album_list.run()
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return kodi.windows[-1]


def _list(window: xbmcgui.WindowXMLDialog) -> xbmcgui.ControlList:
    """Give the album list control.

    Args:
        window: The window.

    Returns:
        The list.
    """
    return cast(xbmcgui.ControlList, window.getControl(common.ALBUMS_LIST))


def _items(window: xbmcgui.WindowXMLDialog) -> list[xbmcgui.ListItem]:
    """List the items shown.

    Args:
        window: The window.

    Returns:
        The items, in list order.
    """
    control = _list(window)
    return [control.getListItem(i) for i in range(control.size())]


def _labels(window: xbmcgui.WindowXMLDialog) -> list[str]:
    """List the album names shown.

    Args:
        window: The window.

    Returns:
        The labels, in list order.
    """
    return [item.getLabel() for item in _items(window)]


def _selected(window: xbmcgui.WindowXMLDialog) -> list[str]:
    """List the names shown selected (``ListItem.IsSelected``).

    Args:
        window: The window.

    Returns:
        The labels, in list order.
    """
    return [item.getLabel() for item in _items(window) if item.isSelected()]


def _focus(position: int) -> WindowEvent:
    """Make a window event: the user moves to a list position.

    Args:
        position: The list position.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the list at the position.

        Args:
            window: The open window.
        """
        window.setFocusId(common.ALBUMS_LIST)
        _list(window).selectItem(position)

    return event


def _focus_control(control_id: int) -> WindowEvent:
    """Make a window event: the user moves to a control without clicking it.

    Args:
        control_id: The control.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the control.

        Args:
            window: The open window.
        """
        window.setFocusId(control_id)

    return event


def _select(*positions: int) -> list[WindowEvent]:
    """Make window events: the user selects list positions with Space, in order.

    Args:
        *positions: The positions.

    Returns:
        The events.
    """
    events: list[WindowEvent] = []
    for position in positions:
        events += [_focus(position), fakekodi.press(xbmcgui.ACTION_PAUSE)]
    return events


def _kodi_while_waiting(
    kodi: fakekodi.State,
    *window_ids: int,
    below: int = ADDON_BROWSER,
    abort_at: int = 0,
    folder_paths: Sequence[str] = (),
) -> list[float]:
    """Script the window Kodi shows while the script waits after opening an album.

    Args:
        kodi: The fake Kodi state.
        *window_ids: The active window after each wait, from the first; after the last, the
            active window stays.
        below: The window under the album list as it opens.
        abort_at: The wait (from 1) at which Kodi starts shutting down; 0 for never.
        folder_paths: Kodi's ``Container.FolderPath`` after each wait, from the first; after the
            last, it stays. Unset (empty) before the first.

    Returns:
        The timeout of every wait, in order.
    """
    kodi.window_id = below
    waits: list[float] = []

    def on_wait(timeout: float) -> None:
        """Record the wait and move Kodi to the next scripted window.

        Args:
            timeout: The wait's timeout.
        """
        waits.append(timeout)
        assert len(waits) <= MAX_WAITS, "the album list kept waiting"
        if len(waits) <= len(window_ids):
            kodi.window_id = window_ids[len(waits) - 1]
        if len(waits) <= len(folder_paths):
            kodi.info_labels[FOLDER_PATH] = folder_paths[len(waits) - 1]
        if len(waits) == abort_at:
            kodi.abort_requested = True

    kodi.on_wait = on_wait
    return waits


def _choose(position: int) -> list[WindowEvent]:
    """Make window events: the user presses OK on the album at a list position.

    Args:
        position: The list position.

    Returns:
        The events.
    """
    return [_focus(position), fakekodi.click(common.ALBUMS_LIST)]


# The user unfolds "System", folded as a run starts (T178): OK on its heading, the first row. The
# list then shows every row: 0 "System (12)", 1-5 the system albums, 6-12 the album nodes, 13
# "User (n)", 14... the user albums, the rows the tests below address; the cursor is left on row 0.
UNFOLD_SYSTEM = _choose(0)


def _calls(kodi: fakekodi.State, method: str) -> list[dict[str, object]]:
    """List the arguments of the dialog calls of one kind.

    Args:
        kodi: The fake Kodi state.
        method: The ``Dialog`` method.

    Returns:
        The arguments, in call order.
    """
    return [call.args for call in kodi.dialog_calls if call.method == method]


def _notices(kodi: fakekodi.State) -> list[object]:
    """List the notification texts.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The texts, in order.
    """
    return [args["message"] for args in _calls(kodi, "notification")]


def _user_names(conn: sqlite3.Connection) -> list[str]:
    """List the user album names in the library.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    return sorted(str(row.name) for row in readmodels.album_rows(conn) if row.type != "system")


def _library(conn: sqlite3.Connection, make_source: SourceBuilder) -> dict[str, int]:
    """Register a Source with two images and a video: ``a.jpg``, ``b.jpg``, ``c.mp4``.

    Args:
        conn: A library connection.
        make_source: The Source builder.

    Returns:
        The record IDs by file name.
    """
    source = make_source({"a.jpg": b"x", "b.jpg": b"y", "c.mp4": b"z"})
    root = str(source.local_dir)
    ids = add(conn, *(record(f"{root}/{name}", root) for name in ("a.jpg", "b.jpg", "c.mp4")))
    return {key.rsplit("/", 1)[1]: picture_id for key, picture_id in ids.items()}


def _standard(
    conn: sqlite3.Connection, name: str, ids: dict[str, int], *files: str, poster: str = ""
) -> str:
    """Save a standard album of pictures through the service.

    Args:
        conn: A library connection.
        name: The name.
        ids: The record IDs by file name.
        *files: Its picture members, by file name.
        poster: The designated poster's file name; empty for none.

    Returns:
        Its public ID.
    """
    rows = readmodels.picture_rows(conn, [ids[f] for f in files], readmodels.LocationMode.OFF)
    members = [Picture(row.id, row.identity_key) for row in rows]
    poster_id = ids[poster] if poster else None
    return albums.save_standard(conn, None, name, poster_id, members).public_id


def _holder(
    conn: sqlite3.Connection, name: str, ids: dict[str, int], held: list[str], *files: str
) -> str:
    """Save a standard album holding other albums, then pictures, through the service.

    Args:
        conn: A library connection.
        name: The name.
        ids: The record IDs by file name.
        held: The public IDs of its album members.
        *files: Its picture members, by file name.

    Returns:
        Its public ID.
    """
    held_rows = [readmodels.album_row(conn, public_id) for public_id in held]
    members: list[Member] = [MemberAlbum(row.id) for row in held_rows if row is not None]
    rows = readmodels.picture_rows(conn, [ids[f] for f in files], readmodels.LocationMode.OFF)
    members += [Picture(row.id, row.identity_key) for row in rows]
    return albums.save_standard(conn, None, name, None, members).public_id


def _smart_albums_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register an empty count and resolver for smart albums, as US5 will register real ones.

    Args:
        monkeypatch: pytest's monkeypatch fixture (removes them after the test).
    """
    monkeypatch.setitem(readmodels._RESULT_COUNTS, "smart", lambda conn, roots, album, n: 0)
    monkeypatch.setitem(albums._RESOLVERS, "smart", lambda conn, roots, album, rng: [])


# --- what the list shows ---------------------------------------------------------------------


def test_lists_system_albums_then_user_albums_by_name_with_result_counts(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Under "System" the system albums (PRD §7.6 order) and nodes, under "User" the user albums.

    label2 is the count. It carries its unit, "items" (#30239): the result can hold video clips.
    One string for every count, as "{count} files" (#30136): ``0 items``, ``1 items``. A heading
    row has no count (T176).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    _standard(library_db, "Trip 10", ids, "a.jpg", "b.jpg", "c.mp4")
    _standard(library_db, "가족", ids, "b.jpg")
    empty_standard_album(library_db, "Trip 9")

    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert [(item.getLabel(), item.getLabel2()) for item in _items(window)] == [
        ("System (12)", ""),
        ("All pictures", "2 items"),
        ("All video clips", "1 items"),
        ("All pictures and video clips", "3 items"),
        ("Recently added pictures", "2 items"),
        ("Random pictures", "2 items"),
        ("All albums", "12 items"),
        ("System albums", "9 items"),
        ("User albums", "3 items"),
        ("Recently added albums", "3 items"),
        ("Random albums", "3 items"),
        ("Albums by years", "1 items"),
        ("Albums by places", "0 items"),
        ("User (3)", ""),
        ("Trip 9", "0 items"),
        ("Trip 10", "3 items"),
        ("가족", "1 items"),
    ]


def test_list_expands_each_standard_album_once_for_its_count(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The manager shows counts only: one expansion per album, none for a poster (T203).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    ids = _library(library_db, make_source)
    trip = _standard(library_db, "Trip", ids, "a.jpg", "b.jpg")
    family = _standard(library_db, "가족", ids, "b.jpg")
    _holder(library_db, "Holder", ids, [trip, family], "c.mp4")
    expanded: list[int] = []
    real = album_repo.expand_standard

    def spy(
        conn: sqlite3.Connection,
        roots: Sequence[str],
        album_id: int,
        folder_cache: FolderCache | None = None,
    ) -> list[int]:
        """Record the album, then expand it.

        Args:
            conn: A library connection.
            roots: The identity keys of the current Source roots.
            album_id: The album.
            folder_cache: The caller's folder cache, if any, passed on.

        Returns:
            The real expansion.
        """
        expanded.append(album_id)
        return real(conn, roots, album_id, folder_cache=folder_cache)

    monkeypatch.setattr(album_repo, "expand_standard", spy)

    window = _open(kodi, CLOSE)

    assert len(expanded) == len(set(expanded)) == 3
    assert [(item.getLabel(), item.getLabel2()) for item in _items(window)][-3:] == [
        ("Holder", "3 items"),
        ("Trip", "2 items"),
        ("가족", "1 items"),
    ]


def test_user_heading_shows_even_without_user_albums(kodi: fakekodi.State) -> None:
    """With no user album the list still ends with the "User" heading.

    Args:
        kodi: The fake Kodi state.
    """
    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (0)"]


def test_headings_are_marked_and_carry_no_album_type_count_or_icon(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A heading has the ``header`` property for the skin, and nothing an album row shows.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "여행")

    shown = [
        (
            item.getLabel(),
            item.getProperty("header"),
            item.getProperty("album_type"),
            item.getLabel2(),
            item.getArt("icon"),
        )
        for item in _items(_open(kodi, *UNFOLD_SYSTEM, CLOSE))
    ]

    assert [row for row in shown if row[1]] == [
        ("System (12)", "true", "", "", ""),
        ("User (1)", "true", "", "", ""),
    ]
    assert [row[0] for row in shown if not row[1]] == [*SYSTEM_ROWS, "여행"]


@pytest.mark.parametrize(
    ("user_names", "headings"),
    [((), ["System (12)", "User (0)"]), (("A", "B", "여행"), ["System (12)", "User (3)"])],
    ids=["no-user-album", "three-user-albums"],
)
def test_headings_show_the_album_count_of_their_group(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    user_names: tuple[str, ...],
    headings: list[str],
) -> None:
    """A heading's label is its name and its group's album count, "System (12)" (T178, #30245).

    The System group counts its five system albums and seven album nodes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        user_names: The user albums in the library.
        headings: The heading labels expected, in list order.
    """
    for name in user_names:
        empty_standard_album(library_db, name)

    window = _open(kodi, CLOSE)

    assert [item.getLabel() for item in _items(window) if item.getProperty("header")] == headings


def test_result_count_has_thousands_separators(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A large count is shown as ``9,500 items``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = str(make_source({}).local_dir)
    add(library_db, *(record(f"{root}/{n:04}.jpg", root) for n in range(9500)))

    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert _items(window)[1].getLabel2() == "9,500 items"


def test_long_and_korean_names_are_shown_whole(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The longest allowed name (40 columns) and a CJK name are shown as stored.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    long_name = "A" * 40
    korean = "가족 여행 사진첩 二〇二四"
    empty_standard_album(library_db, long_name)
    empty_standard_album(library_db, korean)

    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert _labels(window)[14:] == [long_name, korean]


def test_every_album_shows_the_white_album_icon_with_its_type(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """System, standard and smart albums alike show the add-on's white album icon.

    The icon (``ListItem.Art(icon)``) is the absolute path of ``album_white.png`` in the add-on's
    media folder (user decision 2026-11-17: one album icon for every type, white so it shows on
    the dark panels); the type stays in the ``album_type`` property. A smart album is counted by
    US5 (0 here).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _smart_albums_counted(monkeypatch)
    empty_standard_album(library_db, "Trip")
    user_album(library_db, "Sea", "smart")

    shown = [
        (item.getLabel(), item.getArt("icon"), item.getProperty("album_type"))
        for item in _items(_open(kodi, *UNFOLD_SYSTEM, CLOSE))
    ]

    assert shown == [
        ("System (12)", "", ""),
        ("All pictures", ALBUM_ICON, "system"),
        ("All video clips", ALBUM_ICON, "system"),
        ("All pictures and video clips", ALBUM_ICON, "system"),
        ("Recently added pictures", ALBUM_ICON, "system"),
        ("Random pictures", ALBUM_ICON, "system"),
        *[(name, ALBUM_ICON, "system") for name in NODE_NAMES],
        ("User (2)", "", ""),
        ("Sea", ALBUM_ICON, "smart"),
        ("Trip", ALBUM_ICON, "standard"),
    ]


def test_album_icon_is_an_image_the_add_on_ships(kodi: fakekodi.State) -> None:
    """The icon a row shows is a file in the add-on's media folder, not a name Kodi must resolve.

    Args:
        kodi: The fake Kodi state.
    """
    icon = _items(_open(kodi, *UNFOLD_SYSTEM, CLOSE))[1].getArt("icon")

    assert (Path(icon).parent, Path(icon).is_file()) == (SKIN / "media", True)


def test_no_album_shows_a_poster(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The list has no poster column (user decision 2026-11-17): no item carries ``thumb`` art.

    Not even a user album with a designated poster and images, or a system album with pictures.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    _standard(library_db, "Trip", ids, "a.jpg", "b.jpg", poster="b.jpg")
    _standard(library_db, "Walk", ids, "a.jpg")

    shown = [
        (item.getLabel(), item.getArt("thumb"))
        for item in _items(_open(kodi, *UNFOLD_SYSTEM, CLOSE))
    ]

    assert shown == [
        (name, "") for name in ["System (12)", *SYSTEM_ROWS, "User (2)", "Trip", "Walk"]
    ]


# --- closing ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "event",
    [CLOSE, fakekodi.press(xbmcgui.ACTION_NAV_BACK), fakekodi.press(xbmcgui.ACTION_PREVIOUS_MENU)],
    ids=["close-button", "back", "previous-menu"],
)
def test_close_and_back_close_the_window_and_do_nothing_else(
    kodi: fakekodi.State, library_db: sqlite3.Connection, event: WindowEvent
) -> None:
    """``Close`` and back end the window: no dialog, no builtin, the library unchanged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        event: The closing input.
    """
    empty_standard_album(library_db, "Trip")

    _open(kodi, event)

    assert (kodi.dialog_calls, kodi.builtins, _user_names(library_db)) == ([], [], ["Trip"])


@pytest.mark.parametrize(
    "action_id",
    [xbmcgui.ACTION_NAV_BACK, xbmcgui.ACTION_PREVIOUS_MENU],
    ids=["back", "previous-menu"],
)
def test_back_asks_the_closed_window_nothing_more(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, action_id: int
) -> None:
    """Once back has closed the window, it reads neither its focus nor a control (T178).

    Kodi runs the window's ``onAction`` with the window already closing; nothing after the close
    may depend on its controls (the T176 cursor fix-up after each action did).

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        action_id: The closing action.
    """
    closed: list[bool] = []
    late: list[str] = []
    real_close = album_list.AlbumListWindow.close

    def close(self: album_list.AlbumListWindow) -> None:
        """Note the close, then close.

        Args:
            self: The window.
        """
        closed.append(True)
        real_close(self)

    def spy(name: str) -> Callable[..., object]:
        """Wrap a window method so a call after the close is noted.

        Args:
            name: The method.

        Returns:
            The wrapper.
        """
        real = getattr(xbmcgui.WindowXMLDialog, name)

        def call(self: album_list.AlbumListWindow, *args: object) -> object:
            """Note a late call, then run the method.

            Args:
                self: The window.
                *args: The method's arguments.

            Returns:
                What the method returns.
            """
            if closed:
                late.append(name)
            return real(self, *args)

        return call

    monkeypatch.setattr(album_list.AlbumListWindow, "close", close)
    for name in ("getFocusId", "getControl"):
        monkeypatch.setattr(album_list.AlbumListWindow, name, spy(name))

    _open(kodi, fakekodi.press(action_id))

    assert (closed, late) == ([True], [])


def test_window_opens_with_the_focus_on_the_list(kodi: fakekodi.State) -> None:
    """The album list has the focus as the window opens.

    Args:
        kodi: The fake Kodi state.
    """
    focus: list[int] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control.

        Args:
            window: The open window.
        """
        focus.append(window.getFocusId())

    _open(kodi, check, CLOSE)

    assert focus == [common.ALBUMS_LIST]


def test_click_on_a_control_without_a_command_does_nothing(kodi: fakekodi.State) -> None:
    """A click Kodi reports for another control (the button group) is ignored.

    Args:
        kodi: The fake Kodi state.
    """
    _open(kodi, fakekodi.click(9000), CLOSE)

    assert (kodi.dialog_calls, kodi.builtins) == ([], [])


# --- selection (research R14) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "action_id",
    [xbmcgui.ACTION_HIGHLIGHT_ITEM, xbmcgui.ACTION_PAUSE, xbmcgui.REMOTE_0],
    ids=["highlight", "space", "remote-0"],
)
def test_toggle_keys_select_and_deselect_the_focused_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, action_id: int
) -> None:
    """Each toggle key selects the focused album; pressed again on it, deselects it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        action_id: The toggle action.
    """
    empty_standard_album(library_db, "Trip")
    selected_mid_way: list[list[str]] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note what shows selected.

        Args:
            window: The open window.
        """
        selected_mid_way.append(_selected(window))

    toggle = fakekodi.press(action_id)
    window = _open(
        kodi,
        *UNFOLD_SYSTEM,
        _focus(14),
        toggle,
        _focus(2),
        toggle,
        check,
        _focus(14),
        toggle,
        CLOSE,
    )

    assert selected_mid_way == [["All video clips", "Trip"]]
    assert _selected(window) == ["All video clips"]


def test_toggle_key_on_a_button_selects_nothing(kodi: fakekodi.State) -> None:
    """Space with a button focused does not touch the list.

    Args:
        kodi: The fake Kodi state.
    """
    window = _open(
        kodi, _focus_control(common.ALBUMS_NEW), fakekodi.press(xbmcgui.ACTION_PAUSE), CLOSE
    )

    assert _selected(window) == []


@pytest.mark.parametrize(("answer", "selected"), [(0, ["Random pictures"]), (-1, [])])
def test_context_menu_select_deselect_toggles_the_focused_album(
    kodi: fakekodi.State, answer: int, selected: list[str]
) -> None:
    """The context menu offers "Select/Deselect"; picking it toggles, back does not.

    Args:
        kodi: The fake Kodi state.
        answer: The menu answer.
        selected: The names shown selected afterwards.
    """
    kodi.script_dialog("contextmenu", answer)

    window = _open(
        kodi, *UNFOLD_SYSTEM, _focus(5), fakekodi.press(xbmcgui.ACTION_CONTEXT_MENU), CLOSE
    )

    assert _calls(kodi, "contextmenu") == [{"list": ["Select/Deselect"]}]
    assert _selected(window) == selected


def test_context_menu_on_a_button_shows_no_menu(kodi: fakekodi.State) -> None:
    """The menu belongs to list items only.

    Args:
        kodi: The fake Kodi state.
    """
    _open(
        kodi,
        _focus_control(common.ALBUMS_DELETE),
        fakekodi.press(xbmcgui.ACTION_CONTEXT_MENU),
        CLOSE,
    )

    assert kodi.dialog_calls == []


# --- headings (T176) and folding groups (T178) -----------------------------------------------
# A scripted event puts the cursor on a heading; Kodi would have moved it there just before the
# action, which then reaches the window (WindowXML::OnAction calls Python after the list moved).
# OK on a heading (ACTION_SELECT_ITEM, or a click) reaches the window as a click on the list.
UNFOLDED = [("System (12)", "true", ""), ("User (1)", "true", "")]


def _headings(window: xbmcgui.WindowXMLDialog) -> list[tuple[str, str, str]]:
    """List the headings shown, with what the skin draws their chevron from.

    Args:
        window: The window.

    Returns:
        Each heading's label and its ``foldable`` and ``collapsed`` properties, in list order.
    """
    return [
        (item.getLabel(), item.getProperty("foldable"), item.getProperty("collapsed"))
        for item in _items(window)
        if item.getProperty("header")
    ]


def _cursor(seen: list[int]) -> WindowEvent:
    """Make a window event that notes the list's cursor position.

    Args:
        seen: Where to note it.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the cursor position.

        Args:
            window: The open window.
        """
        seen.append(_list(window).getSelectedPosition())

    return event


@pytest.mark.parametrize(
    "action_id",
    [xbmcgui.ACTION_HIGHLIGHT_ITEM, xbmcgui.ACTION_PAUSE, xbmcgui.REMOTE_0],
    ids=["highlight", "space", "remote-0"],
)
@pytest.mark.parametrize("heading", [0, 13], ids=["system", "user"])
def test_toggle_keys_on_a_heading_neither_select_nor_fold(
    kodi: fakekodi.State, library_db: sqlite3.Connection, action_id: int, heading: int
) -> None:
    """A toggle key on a heading selects nothing, not even the album next to it, and folds nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        action_id: The toggle action.
        heading: The heading's list position.
    """
    empty_standard_album(library_db, "여행")

    window = _open(kodi, *UNFOLD_SYSTEM, _focus(heading), fakekodi.press(action_id), CLOSE)

    assert (_selected(window), _headings(window), len(_items(window))) == ([], UNFOLDED, 15)


def test_context_menu_on_a_heading_offers_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """No menu opens for a heading, so "Select/Deselect" cannot select it; nothing folds.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "여행")

    window = _open(
        kodi, *UNFOLD_SYSTEM, _focus(13), fakekodi.press(xbmcgui.ACTION_CONTEXT_MENU), CLOSE
    )

    assert (kodi.dialog_calls, _selected(window), _headings(window)) == ([], [], UNFOLDED)


@pytest.mark.parametrize(
    "command", [common.ALBUMS_EDIT, common.ALBUMS_DELETE], ids=["edit", "delete"]
)
@pytest.mark.parametrize("folded", [False, True], ids=["unfolded", "folded"])
def test_edit_and_delete_on_a_heading_do_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    edits: list[str | None],
    command: int,
    folded: bool,
) -> None:
    """``Edit`` and ``Delete`` with nothing selected and the cursor on a heading do nothing.

    Folded or not: the albums under a folded heading are not acted on either.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
        command: The control clicked.
        folded: Whether the "User" heading was folded first.
    """
    empty_standard_album(library_db, "여행")
    fold = _choose(13) if folded else []

    _open(kodi, *UNFOLD_SYSTEM, *fold, _focus(13), fakekodi.click(command), CLOSE)

    assert (kodi.dialog_calls, kodi.builtins, edits, _user_names(library_db)) == (
        [],
        [],
        [],
        ["여행"],
    )


@pytest.mark.parametrize(
    ("landed", "action_id"),
    [
        (13, xbmcgui.ACTION_MOVE_DOWN),
        (13, xbmcgui.ACTION_MOVE_UP),
        (13, xbmcgui.ACTION_PAGE_DOWN),
        (13, xbmcgui.ACTION_PAGE_UP),
        (0, xbmcgui.ACTION_MOVE_UP),
        (0, xbmcgui.ACTION_MOVE_DOWN),
        (13, xbmcgui.ACTION_PAUSE),
    ],
    ids=[
        "down-onto-user",
        "up-onto-user",
        "page-down-onto-user",
        "page-up-onto-user",
        "up-onto-system-at-the-top",
        "down-wrapping-from-the-last-album",
        "other-action",
    ],
)
def test_cursor_rests_on_a_heading_it_lands_on(
    kodi: fakekodi.State, library_db: sqlite3.Connection, landed: int, action_id: int
) -> None:
    """A heading takes the cursor like an album: the window leaves it where Kodi moved it (T178).

    Rows, System unfolded: 0 "System (12)", 1-5 the system albums, 6-12 the album nodes,
    13 "User (2)", 14 "A", 15 "여행".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        landed: The heading Kodi moved the cursor to.
        action_id: The action that moved it.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "여행")
    seen: list[int] = []

    _open(kodi, *UNFOLD_SYSTEM, _focus(landed), fakekodi.press(action_id), _cursor(seen), CLOSE)

    assert seen == [landed]


def test_deleting_the_only_user_album_leaves_the_cursor_on_the_user_heading(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The refilled list is one row shorter: the cursor goes to the last row, the "User" heading.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    kodi.script_dialog("yesno", True)
    seen: list[int] = []

    _open(
        kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_DELETE), _cursor(seen), CLOSE
    )

    assert seen == [13]


@pytest.mark.parametrize(
    ("user_names", "headings"),
    [
        ((), [("System (12)", "true", "true"), ("User (0)", "", "")]),
        (("여행",), [("System (12)", "true", "true"), ("User (1)", "true", "")]),
    ],
    ids=["no-user-album", "a-user-album"],
)
def test_a_heading_is_foldable_only_when_its_group_has_albums(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    user_names: tuple[str, ...],
    headings: list[tuple[str, str, str]],
) -> None:
    """``foldable`` (the skin's chevron) is set on a heading with albums under it.

    As a run starts, System is folded (``collapsed``) and User is not.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        user_names: The user albums in the library.
        headings: Each heading's label, ``foldable`` and ``collapsed`` expected.
    """
    for name in user_names:
        empty_standard_album(library_db, name)

    assert _headings(_open(kodi, CLOSE)) == headings


@pytest.mark.parametrize(
    ("heading", "labels", "headings"),
    [
        (
            0,
            ["System (12)", "User (2)", "A", "여행"],
            [("System (12)", "true", "true"), ("User (2)", "true", "")],
        ),
        (
            13,
            ["System (12)", *SYSTEM_ROWS, "User (2)"],
            [("System (12)", "true", ""), ("User (2)", "true", "true")],
        ),
    ],
    ids=["system", "user"],
)
def test_ok_on_a_heading_folds_its_group_and_keeps_the_cursor_on_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    heading: int,
    labels: list[str],
    headings: list[tuple[str, str, str]],
) -> None:
    """The group's albums leave the list; the heading shows ``collapsed`` and its total count.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        heading: The heading's list position.
        labels: The labels shown after the fold.
        headings: Each heading's label, ``foldable`` and ``collapsed`` after the fold.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "여행")
    seen: list[int] = []

    window = _open(kodi, *UNFOLD_SYSTEM, *_choose(heading), _cursor(seen), CLOSE)

    assert (_labels(window), _headings(window)) == (labels, headings)
    assert (seen, kodi.builtins, kodi.dialog_calls) == ([heading], [], [])


@pytest.mark.parametrize("heading", [0, 13], ids=["system", "user"])
def test_ok_on_a_folded_heading_unfolds_its_group_and_keeps_the_cursor_on_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, heading: int
) -> None:
    """A second OK brings the group's albums back, in their places.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        heading: The heading's list position, folded or not.
    """
    empty_standard_album(library_db, "여행")
    seen: list[int] = []

    window = _open(kodi, *UNFOLD_SYSTEM, *_choose(heading), *_choose(heading), _cursor(seen), CLOSE)

    assert (_labels(window), _headings(window)) == (
        ["System (12)", *SYSTEM_ROWS, "User (1)", "여행"],
        UNFOLDED,
    )
    assert seen == [heading]


def test_both_groups_fold_and_unfold_on_their_own(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """System folded, the "User" heading moves up to row 1 and folds too; then System unfolds.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "여행")
    seen: list[int] = []
    shown: list[list[str]] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the labels shown.

        Args:
            window: The open window.
        """
        shown.append(_labels(window))

    window = _open(
        kodi, *UNFOLD_SYSTEM, *_choose(0), *_choose(1), check, *_choose(0), _cursor(seen), CLOSE
    )

    assert shown == [["System (12)", "User (1)"]]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (1)"]
    assert _headings(window) == [("System (12)", "true", ""), ("User (1)", "true", "true")]
    assert seen == [0]


def test_ok_on_a_heading_without_albums_does_nothing(kodi: fakekodi.State) -> None:
    """With no user album, OK on "User (0)" folds nothing and shows nothing.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[int] = []

    window = _open(kodi, *UNFOLD_SYSTEM, *_choose(13), _cursor(seen), CLOSE)

    assert _headings(window) == [("System (12)", "true", ""), ("User (0)", "", "")]
    assert (len(_items(window)), seen, kodi.dialog_calls, kodi.builtins) == (14, [13], [], [])


@pytest.mark.parametrize(
    "toggles",
    [_choose(0), [*_choose(0), *_choose(0)]],
    ids=["system-folded", "system-folded-and-unfolded"],
)
def test_folding_deselects_the_hidden_albums_and_keeps_the_others_selected_in_order(
    kodi: fakekodi.State, library_db: sqlite3.Connection, toggles: list[WindowEvent]
) -> None:
    """Of "All video clips", "B" and "A", selected in that order, System's album is deselected.

    System folds (and unfolds again).

    "All video clips" is deselected for good; "B" and "A" stay selected, in their new rows, and
    ``Delete`` still names them in selection order (T178).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        toggles: The OKs on the "System" heading.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "B")
    kodi.script_dialog("yesno", False)

    window = _open(
        kodi,
        *UNFOLD_SYSTEM,
        *_select(2, 15, 14),
        *toggles,
        fakekodi.click(common.ALBUMS_DELETE),
        CLOSE,
    )

    assert _selected(window) == ["A", "B"]
    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        "Delete the selected albums? Pictures and files are not changed.[CR]"
        "Albums to be deleted: B, A"
    ]


def test_a_folded_group_keeps_no_selection_for_delete(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """With "A" and a system album selected and User folded, ``Delete`` sees the system one only.

    So it deletes nothing: the hidden user album "A" is never deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")

    window = _open(
        kodi,
        *UNFOLD_SYSTEM,
        *_select(14, 3),
        *_choose(13),
        fakekodi.click(common.ALBUMS_DELETE),
        CLOSE,
    )

    assert _selected(window) == ["All pictures and video clips"]
    assert (_calls(kodi, "yesno"), _notices(kodi)) == ([], ["System albums cannot be deleted."])
    assert _user_names(library_db) == ["A"]


def test_a_folded_group_stays_folded_after_a_save(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """System folded (as a run starts), "Zebra" (row 3) renamed "0 First": still folded after.

    The list is read again after the save; the fold stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "Zebra")

    def rename(public_id: str | None) -> bool:
        """Rename the album, as the manager does on Save.

        Args:
            public_id: The edited album.

        Returns:
            True: saved.
        """
        assert public_id is not None
        rename_standard_album(library_db, public_id, "0 First")
        return True

    _record_edits(monkeypatch, rename)

    window = _open(kodi, _focus(3), fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert _labels(window) == ["System (12)", "User (2)", "0 First", "A"]
    assert _headings(window)[0] == ("System (12)", "true", "true")


def test_delete_after_a_fold_deletes_the_selected_album_in_its_new_row_and_stays_folded(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """With "B" selected in row 15, System folded ("B" now row 3), the cursor on "A", "B" goes.

    The list read again keeps System folded, and "User" counts one album less.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "B")
    kodi.script_dialog("yesno", True)

    window = _open(
        kodi,
        *UNFOLD_SYSTEM,
        *_select(15),
        *_choose(0),
        _focus(2),
        fakekodi.click(common.ALBUMS_DELETE),
        CLOSE,
    )

    assert _user_names(library_db) == ["A"]
    assert _labels(window) == ["System (12)", "User (1)", "A"]
    assert _headings(window)[0] == ("System (12)", "true", "true")


def test_a_first_opening_folds_system_and_shows_the_user_albums(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A run starts with System folded and User unfolded (user decision 2026-11-21, T178).

    The cursor is on the first album shown, "A"; the list has the focus.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "여행")
    seen: list[int] = []
    focus: list[int] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control as the window opened.

        Args:
            window: The open window.
        """
        focus.append(window.getFocusId())

    window = _open(kodi, check, _cursor(seen), CLOSE)

    assert _labels(window) == ["System (12)", "User (2)", "A", "여행"]
    assert _headings(window) == [("System (12)", "true", "true"), ("User (2)", "true", "")]
    assert (seen, focus) == ([2], [common.ALBUMS_LIST])


def test_without_user_albums_the_list_opens_on_the_folded_system_heading(
    kodi: fakekodi.State,
) -> None:
    """Only the two headings show: the cursor is on "System (12)", the list has the focus.

    "User (0)" shows no chevron.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[int] = []
    focus: list[int] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control as the window opened.

        Args:
            window: The open window.
        """
        focus.append(window.getFocusId())

    window = _open(kodi, check, _cursor(seen), CLOSE)

    assert _headings(window) == [("System (12)", "true", "true"), ("User (0)", "", "")]
    assert (len(_items(window)), seen, focus) == (2, [0], [common.ALBUMS_LIST])


def test_the_users_folds_stay_when_the_list_opens_again_after_an_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """System unfolded and User folded, "All pictures" opened and backed out of: still so.

    The default (System folded) is applied once per run, not at each window; the reopened list's
    cursor is on the first album shown, "All pictures" (T178).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    _standard(library_db, "여행", ids, "a.jpg")
    _kodi_while_waiting(kodi, PICTURES, ADDON_BROWSER)
    seen: list[int] = []

    reopened = _open(kodi, *_choose(0), *_choose(13), *_choose(1), _cursor(seen), CLOSE)

    assert (len(kodi.windows), _labels(reopened)) == (2, ["System (12)", *SYSTEM_ROWS, "User (1)"])
    assert _headings(reopened) == [("System (12)", "true", ""), ("User (1)", "true", "true")]
    assert seen == [1]


def test_the_next_run_of_the_album_list_starts_from_the_default_again(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The folds are forgotten when the script ends: the next run folds System, not User, again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "여행")
    _open(kodi, *_choose(0), *_choose(13), CLOSE)

    window = _open(kodi, CLOSE)

    assert _headings(window) == [("System (12)", "true", "true"), ("User (1)", "true", "")]


def test_ok_on_the_empty_user_heading_does_not_hide_the_next_album_saved(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OK on "User (0)" (row 1, System folded) folds nothing: a new album then shows under it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def save(public_id: str | None) -> bool:
        """Save a new album, as the manager does on Save.

        Args:
            public_id: ``None``: a new album.

        Returns:
            True: saved.
        """
        empty_standard_album(library_db, "새 앨범")
        return True

    _record_edits(monkeypatch, save)
    kodi.script_dialog("select", 0)

    window = _open(kodi, *_choose(1), fakekodi.click(common.ALBUMS_NEW), CLOSE)

    assert _labels(window) == ["System (12)", "User (1)", "새 앨범"]
    assert _headings(window)[1] == ("User (1)", "true", "")


def test_ok_on_an_album_opens_it_while_the_other_group_is_folded(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """System folded (as a run starts), "여행" is row 2: OK there opens it, as on any album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    trip = _standard(library_db, "여행", ids, "a.jpg")
    _kodi_while_waiting(kodi, PICTURES, HOME)

    _open(kodi, *_choose(2))

    assert kodi.builtins == [
        f"ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id={trip},return)"
    ]


# --- OK on a heading from a keyboard or remote (T179) ----------------------------------------
# Kodi gives a key's OK to the focused control: the list's click, then onAction. With no control
# focused it only focuses the default control (the list) and drops the OK. The list, once empty
# while it had the focus, kept none (Control 50 "has been asked to focus, but it can't"), so the
# first OK after a fold or unfold did nothing. The events below move the cursor as the cursor
# keys do, with the list focused, and never focus it themselves, unlike _focus and _choose.
OK = fakekodi.press_ok()


def _move(position: int) -> WindowEvent:
    """Make a window event: the user moves the list's cursor with the cursor keys.

    Args:
        position: The list position it lands on.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Move the cursor; the focus stays where it is.

        Args:
            window: The open window.
        """
        _list(window).selectItem(position)

    return event


def _focused(seen: list[int | None]) -> WindowEvent:
    """Make a window event that notes the focused control.

    Args:
        seen: Where to note it; ``None`` when no control has the focus.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control.

        Args:
            window: The open window.
        """
        try:
            seen.append(window.getFocusId())
        except RuntimeError:
            seen.append(None)

    return event


def test_keyboard_ok_on_the_system_heading_unfolds_it_and_the_list_keeps_the_focus(
    kodi: fakekodi.State,
) -> None:
    """The window opens on "System (12)", the list focused: one OK unfolds System.

    The cursor stays on the heading and the list still has the focus, for the next key.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[int] = []
    focus: list[int | None] = []

    window = _open(kodi, OK, _cursor(seen), _focused(focus), CLOSE)

    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (0)"]
    assert (seen, focus) == ([0], [common.ALBUMS_LIST])


def test_two_keyboard_oks_on_the_system_heading_unfold_then_fold_it(kodi: fakekodi.State) -> None:
    """The second OK folds System again (it used to be dropped: two presses per toggle).

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[int] = []
    shown: list[list[str]] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the labels shown.

        Args:
            window: The open window.
        """
        shown.append(_labels(window))

    window = _open(kodi, OK, check, OK, _cursor(seen), CLOSE)

    assert shown == [["System (12)", *SYSTEM_ROWS, "User (0)"]]
    assert (_labels(window), seen) == (["System (12)", "User (0)"], [0])
    assert _headings(window) == [("System (12)", "true", "true"), ("User (0)", "", "")]


def test_keyboard_ok_on_the_user_heading_reached_with_the_cursor_folds_it_keeping_the_focus(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Opened on "A" (row 2), the cursor moved up to "User (2)" (row 1): one OK folds User.

    Rows as it opens: 0 "System (12)" (folded), 1 "User (2)", 2 "A", 3 "여행".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "여행")
    seen: list[int] = []
    focus: list[int | None] = []

    window = _open(kodi, _move(1), OK, _cursor(seen), _focused(focus), CLOSE)

    assert _labels(window) == ["System (12)", "User (2)"]
    assert (seen, focus) == ([1], [common.ALBUMS_LIST])


# --- OK: open the album ----------------------------------------------------------------------


def test_ok_on_an_album_opens_its_pictures_and_closes_the_list(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """OK opens ``/v1/albums?id=`` in the Pictures window; the list closes so it shows.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    trip = _standard(library_db, "여행", ids, "a.jpg")
    _kodi_while_waiting(kodi, PICTURES, HOME)

    _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_LIST))

    assert kodi.builtins == [
        f"ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id={trip},return)"
    ]


def test_ok_on_a_system_album_opens_it_by_its_system_id(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """System albums open by their ``system.*`` public ID.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    _kodi_while_waiting(kodi, PICTURES, HOME)

    _open(kodi, *UNFOLD_SYSTEM, _focus(3), fakekodi.click(common.ALBUMS_LIST))

    assert kodi.builtins == [
        "ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id=system.all-media,return)"
    ]


def test_ok_on_an_album_without_results_says_so_and_stays_open(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """An album whose result count is 0 is not opened; a notice says why it may be empty.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Empty")

    _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_LIST), CLOSE)

    assert kodi.builtins == []
    assert _notices(kodi) == [
        "No pictures to show. The album may be empty, or its source may be unreachable."
    ]


# --- coming back from the album's pictures ---------------------------------------------------


def test_back_from_the_album_pictures_opens_the_album_list_again(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Back in Pictures returns Kodi to the window under the list, and the list opens again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    _standard(library_db, "여행", ids, "a.jpg")
    _kodi_while_waiting(kodi, PICTURES, PICTURES, ADDON_BROWSER)

    reopened = _open(kodi, *UNFOLD_SYSTEM, *_choose(14), CLOSE)

    assert (len(kodi.windows), len(kodi.builtins)) == (2, 1)
    assert _labels(reopened)[14:] == ["여행"]


def test_going_home_from_the_album_pictures_ends_without_reopening(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """When Pictures closes onto a window other than the one under the list, the script ends.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    _standard(library_db, "여행", ids, "a.jpg")
    _kodi_while_waiting(kodi, PICTURES, HOME, below=ADDON_BROWSER)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(14))

    assert len(kodi.windows) == 1


@pytest.mark.parametrize("full_screen", [SLIDESHOW, FULLSCREEN_VIDEO], ids=["slideshow", "video"])
def test_viewing_the_album_full_screen_still_counts_as_in_its_pictures(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    full_screen: int,
) -> None:
    """A picture or video shown full screen from Pictures does not end the wait; back still does.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        full_screen: The full-screen window opened from Pictures.
    """
    _library(library_db, make_source)
    _kodi_while_waiting(kodi, PICTURES, full_screen, full_screen, PICTURES, ADDON_BROWSER)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert len(kodi.windows) == 2


def test_list_opens_again_after_8_seconds_when_pictures_never_opens(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """If the Pictures window never becomes active, the list reopens after 32 waits of 0.25 s.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), waits) == (2, [0.25] * 32)


def test_pictures_opening_at_the_last_wait_before_the_timeout_is_followed(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Pictures becoming active at the 32nd wait (8 s) is still followed to its end.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi, *([ADDON_BROWSER] * 31), PICTURES, PICTURES, HOME)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3))

    assert (len(kodi.windows), len(waits)) == (1, 34)


def test_staying_long_in_the_album_pictures_keeps_the_wait_for_back(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The user may browse the album for minutes: the open timeout does not end that wait.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi, *([PICTURES] * 600), ADDON_BROWSER)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), len(waits)) == (2, 601)


@pytest.mark.parametrize(
    ("window_ids", "abort_at"),
    [((), 1), ((PICTURES, PICTURES), 2)],
    ids=["before-pictures-opens", "while-in-pictures"],
)
def test_kodi_shutting_down_while_waiting_ends_the_script(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    window_ids: tuple[int, ...],
    abort_at: int,
) -> None:
    """Kodi's shutdown ends the wait at once, and the list does not open again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        window_ids: The active window after each wait.
        abort_at: The wait at which Kodi starts shutting down.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi, *window_ids, abort_at=abort_at)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3))

    assert (len(kodi.windows), len(waits)) == (1, abort_at)


def test_a_second_album_opens_after_coming_back_from_the_first(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """After coming back, OK on another album opens it the same way, and back returns again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    trip = _standard(library_db, "Trip", ids, "a.jpg")
    family = _standard(library_db, "가족", ids, "b.jpg")
    _kodi_while_waiting(kodi, PICTURES, ADDON_BROWSER, PICTURES, ADDON_BROWSER)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(14), *_choose(15), CLOSE)

    assert len(kodi.windows) == 3
    assert kodi.builtins == [
        f"ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id={trip},return)",
        f"ActivateWindow(Pictures,plugin://script.picturelib/v1/albums?id={family},return)",
    ]


# --- the list opened over Pictures (Tier 2, 2026-11-24) --------------------------------------
# Kodi does not open a second Pictures window over Pictures: it loads the album into the same one,
# whose start folder stays its root (GUIMediaWindow.cpp:553-566), so Back shows the Sources list
# there and Pictures stays active. The album is open while Pictures shows its URL.


def _debug_lines(kodi: fakekodi.State) -> list[str]:
    """List the debug-level log lines.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGDEBUG]


def test_back_from_the_album_to_the_sources_list_over_pictures_opens_the_list_again(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Back from the album shows the Sources list in the same Pictures window: the list reopens.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    _kodi_while_waiting(kodi, PICTURES, PICTURES, below=PICTURES, folder_paths=(ALL_MEDIA, SOURCES))

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), len(kodi.builtins)) == (2, 1)


@pytest.mark.parametrize("home_path", ["", ALL_MEDIA], ids=["empty", "still-the-album"])
def test_going_home_from_the_album_over_pictures_ends_without_reopening(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    home_path: str,
) -> None:
    """Leaving Pictures for Home is going elsewhere, also when the list opened over Pictures.

    The folder path alone does not keep the album open: Pictures must be the active window.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        home_path: ``Container.FolderPath`` once Home shows.
    """
    _library(library_db, make_source)
    _kodi_while_waiting(kodi, PICTURES, HOME, below=PICTURES, folder_paths=(ALL_MEDIA, home_path))

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3))

    assert len(kodi.windows) == 1


@pytest.mark.parametrize("full_screen", [SLIDESHOW, FULLSCREEN_VIDEO], ids=["slideshow", "video"])
def test_viewing_the_album_full_screen_over_pictures_still_counts_as_in_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    full_screen: int,
) -> None:
    """Full screen, then back to the album, is still in it; only Back to the Sources list ends it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        full_screen: The full-screen window opened from the album.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(
        kodi,
        *(PICTURES, full_screen, full_screen, PICTURES, PICTURES),
        below=PICTURES,
        folder_paths=(ALL_MEDIA, "", "", ALL_MEDIA, SOURCES),
    )

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), len(waits)) == (2, 5)


def test_list_over_pictures_reopens_after_8_seconds_when_the_album_never_shows(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Pictures staying on the Sources list is "never opened": the list reopens after 32 waits.

    The debug log names the URL expected and the folder Kodi reported, for a real-Kodi retest.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi, below=PICTURES, folder_paths=(SOURCES,))

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), waits) == (2, [0.25] * 32)
    logged = [line for line in _debug_lines(kodi) if ALL_MEDIA in line and SOURCES in line]
    assert len(logged) == 1


def test_kodi_shutting_down_while_the_album_over_pictures_is_open_ends_the_script(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Kodi's shutdown ends the wait in the album at once, and the list does not open again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi, below=PICTURES, abort_at=3, folder_paths=(ALL_MEDIA,))

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3))

    assert (len(kodi.windows), len(waits)) == (1, 3)


def test_kodi_shutting_down_before_the_album_over_pictures_shows_ends_the_script(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Kodi's shutdown while Pictures still shows the Sources list ends the script, no reopen.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(kodi, below=PICTURES, abort_at=3, folder_paths=(SOURCES,))

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3))

    assert (len(kodi.windows), len(waits)) == (1, 3)


def test_a_trailing_slash_on_kodis_folder_path_still_matches_the_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Kodi reporting the album URL with a trailing ``/`` is the album: Back reopens at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(
        kodi, PICTURES, PICTURES, below=PICTURES, folder_paths=(ALL_MEDIA + "/", SOURCES)
    )

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), len(waits)) == (2, 2)


@pytest.mark.parametrize("below", [HOME, ADDON_BROWSER], ids=["home", "addon-browser"])
def test_over_another_window_the_folder_path_is_never_read(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, below: int
) -> None:
    """Over any window but Pictures, Kodi opens a new Pictures window: window activity decides.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        below: The window under the list.
    """
    _library(library_db, make_source)
    _kodi_while_waiting(kodi, PICTURES, PICTURES, below, below=below)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), kodi.info_label_queries) == (2, [])


# --- album nodes (PRD §7.6.1, T212) ----------------------------------------------------------
# The System group, unfolded: 0 "System (12)", 1-5 the system albums, 6-12 the album nodes, 13
# "User (n)", 14... the user albums. Without Albums by places, 12 is the "User (n)" heading.

PLUGIN = "plugin://script.picturelib/v1/"
DATES = PLUGIN + "dates"
DATES_2024 = PLUGIN + "dates?year=2024"


def _node_library(conn: sqlite3.Connection, make_source: SourceBuilder) -> None:
    """Register three pictures in two years and two cities, and three user albums.

    ``a.jpg`` (2024, Seoul), ``b.jpg`` (2023, Tokyo), ``c.mp4`` (added in 2024, no place).

    Args:
        conn: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x", "b.jpg": b"y", "c.mp4": b"z"})
    root = str(source.local_dir)
    add(
        conn,
        record(f"{root}/a.jpg", root, taken_at="2024-05-01 00:00:00", country="Korea", city="서울"),
        record(
            f"{root}/b.jpg", root, taken_at="2023-05-01 00:00:00", country="Japan", city="Tokyo"
        ),
        record(f"{root}/c.mp4", root),
    )
    for name in ("Trip 9", "Trip 10", "가족"):
        empty_standard_album(conn, name)


def test_system_group_shows_the_album_nodes_after_the_system_albums_with_their_counts(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Seven node rows follow the five system albums; each counts its entries; "System (12)".

    All: 9 system items and 3 user albums; System: 5 albums and 4 nodes; 3 user albums (Recently
    added and Random capped at 100); 2 years; 2 cities.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _node_library(library_db, make_source)

    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert [(item.getLabel(), item.getLabel2()) for item in _items(window)] == [
        ("System (12)", ""),
        ("All pictures", "2 items"),
        ("All video clips", "1 items"),
        ("All pictures and video clips", "3 items"),
        ("Recently added pictures", "2 items"),
        ("Random pictures", "2 items"),
        ("All albums", "12 items"),
        ("System albums", "9 items"),
        ("User albums", "3 items"),
        ("Recently added albums", "3 items"),
        ("Random albums", "3 items"),
        ("Albums by years", "2 items"),
        ("Albums by places", "2 items"),
        ("User (3)", ""),
        ("Trip 9", "0 items"),
        ("Trip 10", "0 items"),
        ("가족", "0 items"),
    ]


def test_recently_added_and_random_album_rows_follow_their_count_settings(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """With the counts at 2 and 1, the two rows count 2 and 1 of the 3 user albums.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _node_library(library_db, make_source)
    kodi.settings["recent_album_count"] = 2
    kodi.settings["random_album_count"] = 1

    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert [item.getLabel2() for item in _items(window)[9:11]] == ["2 items", "1 items"]


@pytest.mark.parametrize(
    ("enabled", "geocode"), [(False, True), (True, False)], ids=["off", "coordinates-only"]
)
def test_places_row_is_left_out_unless_places_are_shown(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    enabled: bool,
    geocode: bool,
) -> None:
    """Without countries and cities (PRD §7.14) six node rows; All and System count one less.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        enabled: ``location_enabled``.
        geocode: ``location_geocode``.
    """
    _node_library(library_db, make_source)
    kodi.settings["location_enabled"] = enabled
    kodi.settings["location_geocode"] = geocode

    window = _open(kodi, *UNFOLD_SYSTEM, CLOSE)

    assert [(item.getLabel(), item.getLabel2()) for item in _items(window)[:13]] == [
        ("System (11)", ""),
        ("All pictures", "2 items"),
        ("All video clips", "1 items"),
        ("All pictures and video clips", "3 items"),
        ("Recently added pictures", "2 items"),
        ("Random pictures", "2 items"),
        ("All albums", "11 items"),
        ("System albums", "8 items"),
        ("User albums", "3 items"),
        ("Recently added albums", "3 items"),
        ("Random albums", "3 items"),
        ("Albums by years", "2 items"),
        ("User (3)", ""),
    ]


def test_node_rows_look_like_system_album_rows(kodi: fakekodi.State) -> None:
    """The white album icon and ``album_type`` ``system`` (the skin greys the name); no poster.

    Args:
        kodi: The fake Kodi state.
    """
    shown = [
        (item.getLabel(), item.getArt("icon"), item.getProperty("album_type"), item.getArt("thumb"))
        for item in _items(_open(kodi, *UNFOLD_SYSTEM, CLOSE))[5:8]
    ]

    assert shown == [
        ("Random pictures", ALBUM_ICON, "system", ""),
        ("All albums", ALBUM_ICON, "system", ""),
        ("System albums", ALBUM_ICON, "system", ""),
    ]


@pytest.mark.parametrize(
    ("position", "url"),
    [
        (6, "plugin://script.picturelib/v1/albums?id=system.all-albums"),
        (7, "plugin://script.picturelib/v1/albums?id=system.system-albums"),
        (8, "plugin://script.picturelib/v1/albums?id=system.user-albums"),
        (9, "plugin://script.picturelib/v1/albums?id=system.recently-added-albums"),
        (10, "plugin://script.picturelib/v1/albums?id=system.random-albums"),
        (11, "plugin://script.picturelib/v1/albums?id=system.albums-by-years"),
        (12, "plugin://script.picturelib/v1/albums?id=system.albums-by-places"),
    ],
    ids=["all", "system", "user", "recent", "random", "years", "places"],
)
def test_ok_on_a_node_row_opens_its_list_in_pictures(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    position: int,
    url: str,
) -> None:
    """OK opens the node's lookup URL in the Pictures window and closes the list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        position: The node's row.
        url: The URL it opens.
    """
    _node_library(library_db, make_source)
    _kodi_while_waiting(kodi, PICTURES, HOME)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(position))

    assert (kodi.builtins, _notices(kodi)) == ([f"ActivateWindow(Pictures,{url},return)"], [])


def test_ok_on_a_node_row_without_entries_opens_it_without_a_notice(
    kodi: fakekodi.State,
) -> None:
    """OK on "User albums" (0 items) opens it: the empty-album notice speaks of pictures.

    Args:
        kodi: The fake Kodi state.
    """
    _kodi_while_waiting(kodi, PICTURES, HOME)

    _open(kodi, *UNFOLD_SYSTEM, *_choose(8))

    assert (kodi.builtins, _notices(kodi)) == (
        [f"ActivateWindow(Pictures,{PLUGIN}albums?id=system.user-albums,return)"],
        [],
    )


@pytest.mark.parametrize("position", [6, 7, 11], ids=["all", "system", "years"])
def test_edit_on_a_node_row_says_it_cannot_be_edited(
    kodi: fakekodi.State, library_db: sqlite3.Connection, edits: list[str | None], position: int
) -> None:
    """A node row is refused like a system album, even with a user album selected.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
        position: The node's row.
    """
    empty_standard_album(library_db, "A")

    _open(
        kodi,
        *UNFOLD_SYSTEM,
        *_select(14),
        _focus(position),
        fakekodi.click(common.ALBUMS_EDIT),
        CLOSE,
    )

    assert (edits, _notices(kodi)) == ([], ["System albums cannot be edited."])


def test_delete_of_node_rows_only_says_they_cannot_be_deleted(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Two node rows selected: no question, the system album notice, nothing deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")

    _open(kodi, *UNFOLD_SYSTEM, *_select(6, 12), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert (_calls(kodi, "yesno"), _notices(kodi)) == ([], ["System albums cannot be deleted."])
    assert _user_names(library_db) == ["A"]


def test_delete_of_a_node_row_and_a_user_album_asks_to_delete_only_the_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The node is kept; the question names the user album only, which is then deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    for name in ("A", "B"):
        empty_standard_album(library_db, name)
    kodi.script_dialog("yesno", True)

    _open(kodi, *UNFOLD_SYSTEM, *_select(8, 15), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        "System albums cannot be deleted. Delete only the others?[CR]Albums to be deleted: B"
    ]
    assert _user_names(library_db) == ["A"]


def test_node_rows_stay_selected_in_their_rows_after_a_fold_of_user(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Selected node rows are kept by node across a rebuild of the list, like albums.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")

    window = _open(kodi, *UNFOLD_SYSTEM, *_select(12, 7), *_choose(13), CLOSE)

    assert _selected(window) == ["System albums", "Albums by places"]


# The trap (research R21): a node goes one level deeper than an album, so the list opened over
# Pictures must not take a deeper plugin folder for "the node was closed".


def test_going_deeper_into_a_node_over_pictures_does_not_reopen_the_list(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Albums by years, then the year 2024 in the same Pictures window, then Home: no reopening.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _node_library(library_db, make_source)
    waits = _kodi_while_waiting(
        kodi, PICTURES, PICTURES, HOME, below=PICTURES, folder_paths=(DATES, DATES_2024)
    )

    _open(kodi, *UNFOLD_SYSTEM, *_choose(11))

    assert (len(kodi.windows), len(waits)) == (1, 3)


def test_back_from_a_node_to_the_sources_list_over_pictures_opens_the_list_again(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Years, a year, a picture full screen, the year again, then the Sources list: reopens there.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _node_library(library_db, make_source)
    waits = _kodi_while_waiting(
        kodi,
        *(PICTURES, PICTURES, SLIDESHOW, PICTURES, PICTURES),
        below=PICTURES,
        folder_paths=(DATES, DATES_2024, "", DATES_2024, SOURCES),
    )

    _open(kodi, *UNFOLD_SYSTEM, *_choose(11), CLOSE)

    assert (len(kodi.windows), len(waits)) == (2, 5)


def test_a_node_over_pictures_that_never_shows_reopens_the_list_after_8_seconds(
    kodi: fakekodi.State,
) -> None:
    """Pictures staying on the Sources list is "never opened" for a node too.

    Args:
        kodi: The fake Kodi state.
    """
    waits = _kodi_while_waiting(kodi, below=PICTURES, folder_paths=(SOURCES,))

    _open(kodi, *UNFOLD_SYSTEM, *_choose(6), CLOSE)

    assert (len(kodi.windows), waits) == (2, [0.25] * 32)


def test_an_album_over_pictures_still_ends_when_another_plugin_folder_shows(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """An album row keeps its exact rule: another lookup folder in Pictures is out of the album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _library(library_db, make_source)
    waits = _kodi_while_waiting(
        kodi, PICTURES, PICTURES, below=PICTURES, folder_paths=(ALL_MEDIA, DATES_2024)
    )

    _open(kodi, *UNFOLD_SYSTEM, *_choose(3), CLOSE)

    assert (len(kodi.windows), len(waits)) == (2, 2)


# --- New -------------------------------------------------------------------------------------


def test_new_asks_for_the_album_type(kodi: fakekodi.State, edits: list[str | None]) -> None:
    """``New`` offers the standard and the smart type; cancel does nothing.

    Args:
        kodi: The fake Kodi state.
        edits: The standard manager's recorded calls.
    """
    kodi.script_dialog("select", -1)

    _open(kodi, fakekodi.click(common.ALBUMS_NEW), CLOSE)

    assert [(c["heading"], c["list"]) for c in _calls(kodi, "select")] == [
        ("Album type", ["Standard album", "Smart album"])
    ]
    assert (edits, _notices(kodi)) == ([], [])


def test_new_standard_album_opens_the_standard_manager_and_shows_what_it_saved(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The standard type opens the manager for a new album; after a save the list shows it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def save(public_id: str | None) -> bool:
        """Save a new album, as the manager does on Save.

        Args:
            public_id: ``None``: a new album.

        Returns:
            True: saved.
        """
        empty_standard_album(library_db, "New Album")
        return True

    edits = _record_edits(monkeypatch, save)
    kodi.script_dialog("select", 0)

    window = _open(kodi, *UNFOLD_SYSTEM, fakekodi.click(common.ALBUMS_NEW), CLOSE)

    assert edits == [None]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (1)", "New Album"]


def test_new_smart_album_opens_the_smart_manager_and_shows_what_it_saved(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    edits: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The smart type opens the smart manager for a new album; after a save the list shows it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def save(public_id: str | None) -> bool:
        """Save a new smart album, as the smart manager does on Save.

        Args:
            public_id: ``None``: a new album.

        Returns:
            True: saved.
        """
        albums.save_smart(library_db, None, "Sea", None, smart_query())
        return True

    smart_edits = _record_smart_edits(monkeypatch, save)
    kodi.script_dialog("select", 1)

    window = _open(kodi, fakekodi.click(common.ALBUMS_NEW), CLOSE)

    assert (smart_edits, edits, _notices(kodi)) == ([None], [], [])
    assert _labels(window)[-2:] == ["User (1)", "Sea"]


def test_new_smart_album_not_saved_leaves_the_list_as_it_was(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leaving the smart manager without saving reads nothing again.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    smart_edits = _record_smart_edits(monkeypatch, lambda public_id: False)
    kodi.script_dialog("select", 1)

    window = _open(kodi, fakekodi.click(common.ALBUMS_NEW), CLOSE)

    assert (smart_edits, _labels(window)[-1]) == ([None], "User (0)")


# --- Edit ------------------------------------------------------------------------------------


def test_edit_opens_the_focused_user_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, edits: list[str | None]
) -> None:
    """With nothing selected, ``Edit`` opens the focused album in the standard manager.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
    """
    empty_standard_album(library_db, "A")
    b = empty_standard_album(library_db, "B")

    _open(kodi, *UNFOLD_SYSTEM, _focus(15), fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert edits == [b]


@pytest.mark.parametrize(
    "selected",
    [5, 7],
    ids=["system-album-selected", "other-user-album-selected"],
)
def test_edit_opens_the_cursor_album_whatever_is_selected(
    kodi: fakekodi.State, library_db: sqlite3.Connection, edits: list[str | None], selected: int
) -> None:
    """``Edit`` acts on the cursor album only; the selection is ignored, silently (T176).

    The user selects "Random pictures" (or the user album "A") with Space, moves the cursor to
    "Trip" and goes to ``Edit``: the cursor stays on "Trip" while the button has the focus, and
    "Trip" is edited, with no notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
        selected: The list position selected first.
    """
    empty_standard_album(library_db, "A")
    trip = empty_standard_album(library_db, "Trip")

    _open(
        kodi,
        *UNFOLD_SYSTEM,
        *_select(selected),
        _focus(15),
        fakekodi.click(common.ALBUMS_EDIT),
        CLOSE,
    )

    assert (edits, _notices(kodi)) == ([trip], [])


@pytest.mark.parametrize(
    "events",
    [[_focus(3)], [*_select(14), _focus(1)]],
    ids=["nothing-selected", "user-album-selected"],
)
def test_edit_on_a_system_album_under_the_cursor_says_it_cannot_be_edited(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    edits: list[str | None],
    events: list[WindowEvent],
) -> None:
    """A system album under the cursor is not edited (FR-037), even with a user album selected.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
        events: How the cursor reaches the system album.
    """
    empty_standard_album(library_db, "A")

    _open(kodi, *UNFOLD_SYSTEM, *events, fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert (edits, _notices(kodi)) == ([], ["System albums cannot be edited."])


def test_edit_refreshes_the_list_after_a_save(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A saved edit shows at once: the renamed album in its new place, nothing selected.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    empty_standard_album(library_db, "A")
    zebra = empty_standard_album(library_db, "Zebra")

    def rename(public_id: str | None) -> bool:
        """Rename the album, as the manager does on Save.

        Args:
            public_id: The edited album.

        Returns:
            True: saved.
        """
        assert public_id is not None
        rename_standard_album(library_db, public_id, "0 First")
        return True

    edits = _record_edits(monkeypatch, rename)

    window = _open(kodi, *UNFOLD_SYSTEM, *_select(15), fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert edits == [zebra]
    assert _labels(window)[14:] == ["0 First", "A"]
    assert _selected(window) == []


def test_edit_without_a_save_keeps_the_selection(
    kodi: fakekodi.State, library_db: sqlite3.Connection, edits: list[str | None]
) -> None:
    """Leaving the manager without saving changes nothing in the list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
    """
    empty_standard_album(library_db, "A")

    window = _open(kodi, *UNFOLD_SYSTEM, *_select(14), fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert len(edits) == 1
    assert _selected(window) == ["A"]


def test_edit_on_a_smart_album_opens_it_in_the_smart_manager(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    edits: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A smart album under the cursor is edited by the smart manager, not the standard one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
        monkeypatch: pytest's monkeypatch fixture.
    """
    sea = albums.save_smart(library_db, None, "Sea", None, smart_query()).public_id
    smart_edits = _record_smart_edits(monkeypatch, lambda public_id: False)

    _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert (smart_edits, edits, _notices(kodi)) == ([sea], [], [])


def test_edit_refreshes_the_list_after_a_smart_save(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A smart album renamed in the smart manager shows its new name at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    sea = albums.save_smart(library_db, None, "Sea", None, smart_query()).public_id

    def rename(public_id: str | None) -> bool:
        """Rename the album, as the smart manager does on Save.

        Args:
            public_id: The edited album.

        Returns:
            True: saved.
        """
        albums.save_smart(library_db, public_id, "Ocean", None, smart_query())
        return True

    smart_edits = _record_smart_edits(monkeypatch, rename)

    window = _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_EDIT), CLOSE)

    assert (smart_edits, _labels(window)[13:]) == ([sea], ["User (1)", "Ocean"])


# --- Delete ----------------------------------------------------------------------------------


def test_delete_asks_with_the_albums_to_delete_then_deletes_and_refreshes(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The focused album is deleted after a yes; the list no longer shows it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "B")
    kodi.script_dialog("yesno", True)

    window = _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        "Delete the selected albums? Pictures and files are not changed.[CR]Albums to be deleted: A"
    ]
    assert _user_names(library_db) == ["B"]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (1)", "B"]


def test_delete_confirmation_names_the_albums_that_lose_members(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Albums holding a deleted album as a member are listed in the confirmation (PRD §8).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    child = empty_standard_album(library_db, "Child")
    child_id = readmodels.album_row(library_db, child)
    assert child_id is not None
    for parent in ("Parent 2", "Parent 1"):
        albums.save_standard(library_db, None, parent, None, [MemberAlbum(child_id.id)])
    kodi.script_dialog("yesno", False)

    _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        "Delete the selected albums? Pictures and files are not changed.[CR]"
        "Albums to be deleted: Child[CR]Albums losing members: Parent 1, Parent 2"
    ]


def test_delete_of_a_selection_mixed_with_system_albums_asks_to_delete_only_the_others(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """System albums in the selection are kept; the question names the user albums only.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    for name in ("A", "B", "C"):
        empty_standard_album(library_db, name)
    kodi.script_dialog("yesno", True)

    window = _open(
        kodi, *UNFOLD_SYSTEM, *_select(16, 1, 14), fakekodi.click(common.ALBUMS_DELETE), CLOSE
    )

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        "System albums cannot be deleted. Delete only the others?[CR]Albums to be deleted: C, A"
    ]
    assert _user_names(library_db) == ["B"]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (1)", "B"]
    assert _selected(window) == []


def test_after_a_delete_the_next_command_acts_on_the_focused_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The selection of deleted albums is gone: the next ``Delete`` targets the focused one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    for name in ("A", "B", "C"):
        empty_standard_album(library_db, name)
    kodi.script_dialog("yesno", True)
    kodi.script_dialog("yesno", False)
    delete = fakekodi.click(common.ALBUMS_DELETE)

    _open(kodi, *UNFOLD_SYSTEM, *_select(16, 14), delete, _focus(14), delete, CLOSE)

    assert [c["message"] for c in _calls(kodi, "yesno")][1] == (
        "Delete the selected albums? Pictures and files are not changed.[CR]Albums to be deleted: B"
    )


@pytest.mark.parametrize(
    "events",
    [[_focus(1)], _select(2, 4)],
    ids=["focused", "selected"],
)
def test_delete_of_system_albums_only_says_they_cannot_be_deleted(
    kodi: fakekodi.State, library_db: sqlite3.Connection, events: list[WindowEvent]
) -> None:
    """No question is asked when only system albums are targeted (FR-037).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        events: How the system albums are targeted.
    """
    empty_standard_album(library_db, "A")

    _open(kodi, *UNFOLD_SYSTEM, *events, fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert _calls(kodi, "yesno") == []
    assert _notices(kodi) == ["System albums cannot be deleted."]
    assert _user_names(library_db) == ["A"]


def test_delete_acts_on_the_selection_not_on_a_different_cursor_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Selected albums win over the cursor album: "Random pictures" selected, cursor on "Trip".

    ``Delete`` then targets the system album only, so it says so and deletes nothing (T176).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "Trip")

    _open(
        kodi, *UNFOLD_SYSTEM, *_select(5), _focus(15), fakekodi.click(common.ALBUMS_DELETE), CLOSE
    )

    assert (_calls(kodi, "yesno"), _notices(kodi)) == ([], ["System albums cannot be deleted."])
    assert _user_names(library_db) == ["A", "Trip"]


def test_declined_delete_changes_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """No keeps every album, the list, its selection and the library version.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "B")
    before = xbmcgui.Window(10000).getProperty(VERSION)
    kodi.script_dialog("yesno", False)

    window = _open(
        kodi, *UNFOLD_SYSTEM, *_select(15, 14), fakekodi.click(common.ALBUMS_DELETE), CLOSE
    )

    assert _user_names(library_db) == ["A", "B"]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (2)", "A", "B"]
    assert _selected(window) == ["A", "B"]
    assert xbmcgui.Window(10000).getProperty(VERSION) == before


def test_delete_runs_as_a_write_job_and_signals_the_change_to_widgets(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The deletion is an ``album_delete`` job labelled "Delete"; skins see a new version.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "A")
    before = xbmcgui.Window(10000).getProperty(VERSION)
    kodi.script_dialog("yesno", True)

    _open(kodi, *UNFOLD_SYSTEM, _focus(14), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    jobs = library_db.execute("SELECT kind, label, status FROM write_job").fetchall()
    assert [tuple(job) for job in jobs] == [("album_delete", "Delete", "succeeded")]
    assert xbmcgui.Window(10000).getProperty(VERSION) not in ("", before)


def test_focus_stays_in_place_after_a_delete(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Deleting the last album moves the focus to the new last one, not to the top.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    for name in ("A", "B"):
        empty_standard_album(library_db, name)
    kodi.script_dialog("yesno", True)
    focused: list[int] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused position.

        Args:
            window: The open window.
        """
        focused.append(_list(window).getSelectedPosition())

    _open(kodi, *UNFOLD_SYSTEM, _focus(15), fakekodi.click(common.ALBUMS_DELETE), check, CLOSE)

    assert focused == [14]


# --- Delete with "delete empty albums" (T189) --------------------------------------------------

QUESTION = "Delete the selected albums? Pictures and files are not changed.[CR]"


def _trip_and_holders(conn: sqlite3.Connection, make_source: SourceBuilder) -> None:
    """Build 여행 (``a.jpg``), Parent (여행 only) and Mixed (여행, ``b.jpg``) over a Source.

    The user rows are then 7 Mixed, 8 Parent, 9 여행.

    Args:
        conn: A library connection.
        make_source: The Source builder.
    """
    ids = _library(conn, make_source)
    trip = _standard(conn, "여행", ids, "a.jpg")
    _holder(conn, "Parent", ids, [trip])
    _holder(conn, "Mixed", ids, [trip], "b.jpg")


def test_setting_on_delete_names_the_albums_it_empties_after_the_selected_ones(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Parent, left empty, is named after 여행 to be deleted, not among the albums losing members.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _trip_and_holders(library_db, make_source)
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", False)

    _open(kodi, *UNFOLD_SYSTEM, _focus(16), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        QUESTION + "Albums to be deleted: 여행, Parent[CR]Albums losing members: Mixed"
    ]


def test_setting_on_confirmed_delete_deletes_the_albums_it_empties_too(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Yes deletes 여행 and Parent; Mixed stays, and the refreshed list shows only it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _trip_and_holders(library_db, make_source)
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", True)

    window = _open(kodi, *UNFOLD_SYSTEM, _focus(16), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert _user_names(library_db) == ["Mixed"]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (1)", "Mixed"]


def test_setting_on_declined_delete_deletes_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """No keeps 여행 and Parent, whose deletion the question named.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _trip_and_holders(library_db, make_source)
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", False)

    _open(kodi, *UNFOLD_SYSTEM, _focus(16), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert _user_names(library_db) == ["Mixed", "Parent", "여행"]


def test_setting_off_delete_lists_the_emptied_album_as_losing_members_and_keeps_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Today's dialog: Parent loses its member and stays after yes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _trip_and_holders(library_db, make_source)
    kodi.settings["delete_empty_albums"] = False
    kodi.script_dialog("yesno", True)

    _open(kodi, *UNFOLD_SYSTEM, _focus(16), fakekodi.click(common.ALBUMS_DELETE), CLOSE)

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        QUESTION + "Albums to be deleted: 여행[CR]Albums losing members: Mixed, Parent"
    ]
    assert _user_names(library_db) == ["Mixed", "Parent"]


def test_setting_on_delete_of_a_selection_names_and_deletes_the_albums_it_empties(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Trip then Other selected: Both (the two) and Parent (Trip) go too, after the selection.

    Rows: 7 Both, 8 Mixed (Trip, ``b.jpg``), 9 Other, 10 Parent, 11 Trip.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    ids = _library(library_db, make_source)
    trip = _standard(library_db, "Trip", ids, "a.jpg")
    other = _standard(library_db, "Other", ids, "b.jpg")
    _holder(library_db, "Both", ids, [trip, other])
    _holder(library_db, "Parent", ids, [trip])
    _holder(library_db, "Mixed", ids, [trip], "b.jpg")
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", True)

    window = _open(
        kodi, *UNFOLD_SYSTEM, *_select(18, 16), fakekodi.click(common.ALBUMS_DELETE), CLOSE
    )

    assert [c["message"] for c in _calls(kodi, "yesno")] == [
        QUESTION + "Albums to be deleted: Trip, Other, Both, Parent[CR]Albums losing members: Mixed"
    ]
    assert _user_names(library_db) == ["Mixed"]
    assert _labels(window) == ["System (12)", *SYSTEM_ROWS, "User (1)", "Mixed"]


# --- an empty list ---------------------------------------------------------------------------


def test_without_any_album_the_nodes_still_fill_the_system_group(
    kodi: fakekodi.State, library_db: sqlite3.Connection, edits: list[str | None]
) -> None:
    """With no album at all (a damaged library) System holds the seven nodes; nothing else acts.

    The list has rows, so it takes the focus with the cursor on the folded "System (7)"; no
    command acts on a heading (T176), and OK there unfolds the nodes (T178).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        edits: The standard manager's recorded calls.
    """
    with db.transaction(library_db):
        library_db.execute("DELETE FROM album")
    focus: list[int] = []
    seen: list[int] = []

    def check(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control as the window opened.

        Args:
            window: The open window.
        """
        focus.append(window.getFocusId())

    window = _open(
        kodi,
        check,
        _cursor(seen),
        fakekodi.press(xbmcgui.ACTION_PAUSE),
        fakekodi.click(common.ALBUMS_EDIT),
        fakekodi.click(common.ALBUMS_DELETE),
        fakekodi.click(common.ALBUMS_LIST),
        CLOSE,
    )

    assert (focus, seen) == ([common.ALBUMS_LIST], [0])
    assert _labels(window) == ["System (7)", *NODE_NAMES, "User (0)"]
    assert (kodi.dialog_calls, kodi.builtins, edits) == ([], [], [])
