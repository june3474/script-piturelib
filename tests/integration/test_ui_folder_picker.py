"""Tests for the smart album manager's folder selection window ``ui/folder_picker.py`` (T263b).

Behaviour per spec FR-065, PRD §7.11.3 (the path category) and album-manager-ui.md §4 ("폴더 선택
창"), with the user's decisions of 2026-12-07: the window starts at the Picture Source roots (the
current ``sources.xml`` roots that own registered pictures, restricted ones included), lists
folders only (the folder icon, the name, the item count), OK on a folder enters it (``..`` first,
then its subfolders), OK on ``..`` goes up one level; ``Select`` (disabled at the Source list)
returns the open folder's identity key, ``Cancel`` and back return ``None``. The location under the
title is "Picture Sources" or the open folder's path without credentials, front-truncated.

The window runs in the fake ``WindowXMLDialog`` with the controls of the real
``script-picturelib-folder.xml`` (IDs and types read from the file, with its default control); the
user's keys and clicks are scripted window events, and the folders come from records written to
the library as a scan would store them. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, NamedTuple, Sequence, Tuple, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source, WindowEvent
from picturelib.library import sources
from picturelib.ui import common, folder_picker

from integration.library_builder import add, record

XML_NAME = "script-picturelib-folder.xml"
XML = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i" / XML_NAME
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "label": xbmcgui.ControlLabel,
}
SELECT = fakekodi.click(common.FOLDER_SELECT)
CANCEL = fakekodi.click(common.FOLDER_CANCEL)
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
PREVIOUS = fakekodi.press(xbmcgui.ACTION_PREVIOUS_MENU)
# OK from a keyboard or remote: the focused control gets it; with none focused it is dropped.
OK_KEY = fakekodi.press_ok()
FOLDER = "DefaultFolder.png"
BACK_ICON = "DefaultFolderBack.png"
UP = ("..", "", BACK_ICON)
SOURCES = "Picture Sources"
SourceBuilder = Callable[..., Source]
Row = Tuple[str, str, str]


class View(NamedTuple):
    """What the open window shows at one moment.

    Attributes:
        location: The location label under the title.
        rows: ``(label, label2, icon art)`` per list row, in list order.
        select_enabled: Whether ``Select`` is enabled.
        focus: The focused control; ``None`` if none has the focus.
    """

    location: str
    rows: list[Row]
    select_enabled: bool
    focus: int | None


@pytest.fixture(autouse=True)
def _folder_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and the default control of the real folder window XML.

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


# --- helpers ---------------------------------------------------------------------------------


def _source(
    conn: sqlite3.Connection, make_source: SourceBuilder, *files: str, **options: object
) -> str:
    """Create a Source in ``sources.xml`` and register files below it.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        *files: The registered files, relative to the Source root.
        **options: Options of the Source builder, such as ``kind="smb"``.

    Returns:
        The Source root's identity key.
    """
    root = fakekodi.strip_credentials(make_source({}, **options).path).rstrip("/")
    add(conn, *(record(f"{root}/{file}", root) for file in files))
    return root


def _choose(
    kodi: fakekodi.State, *events: WindowEvent, current: str | None = None
) -> tuple[str | None, xbmcgui.WindowXMLDialog]:
    """Open the folder window with scripted input; it must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        *events: The user's input, in order.
        current: The path row's current value.

    Returns:
        What ``choose_folder`` returned, and the window.
    """
    opened = len(kodi.windows)
    kodi.script_window(*events)
    chosen = folder_picker.choose_folder(current)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    assert len(kodi.windows) == opened + 1, "the folder window did not open"
    return chosen, kodi.windows[opened]


def _list(window: xbmcgui.WindowXMLDialog) -> xbmcgui.ControlList:
    """Give the folder list.

    Args:
        window: The window.

    Returns:
        The list.
    """
    return cast(xbmcgui.ControlList, window.getControl(common.FOLDER_LIST))


def _focus(window: xbmcgui.WindowXMLDialog) -> int | None:
    """Give the focused control.

    Args:
        window: The window.

    Returns:
        The control ID; ``None`` if no control has the focus (Kodi then drops the next key).
    """
    try:
        return window.getFocusId()
    except RuntimeError:  # The fake's way to say no control has the focus.
        return None


def _view(window: xbmcgui.WindowXMLDialog) -> View:
    """Read what the window shows.

    Args:
        window: The open window.

    Returns:
        The location, the rows, whether ``Select`` is enabled, and the focus.
    """
    control = _list(window)
    items = [control.getListItem(i) for i in range(control.size())]
    location = cast(xbmcgui.ControlLabel, window.getControl(common.FOLDER_LOCATION)).getLabel()
    return View(
        location,
        [(item.getLabel(), item.getLabel2(), item.getArt("icon")) for item in items],
        window.getControl(common.FOLDER_SELECT).fake_enabled,
        _focus(window),
    )


def _note(seen: list[View]) -> WindowEvent:
    """Make a window event that notes what the open window shows.

    Args:
        seen: Where to note it.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note it.

        Args:
            window: The open window.
        """
        seen.append(_view(window))

    return event


def _move(position: int) -> WindowEvent:
    """Make a window event: the user moves the cursor with the cursor keys; the focus stays.

    Args:
        position: The row it lands on.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Move the cursor.

        Args:
            window: The open window.
        """
        _list(window).selectItem(position)

    return event


def _open(position: int) -> Sequence[WindowEvent]:
    """Give the events of moving the cursor to a row and pressing OK on the remote.

    Args:
        position: The row.

    Returns:
        The events.
    """
    return (_move(position), OK_KEY)


# --- the Source list -------------------------------------------------------------------------


def test_window_starts_at_the_source_list_with_names_counts_and_folder_icons(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The Source roots, by name, each with its item count and the folder icon; no ``..``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "2024/a.jpg", "2024/b.mp4", "x.jpg", name="사진")
    _source(library_db, make_source, "y.jpg", kind="smb", name="share")
    seen: list[View] = []

    _choose(kodi, _note(seen), CANCEL)

    assert seen == [
        View(
            SOURCES,
            [("share", "1 items", FOLDER), ("사진", "3 items", FOLDER)],
            False,
            common.FOLDER_LIST,
        )
    ]


def test_current_value_does_not_change_the_starting_position(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A path row with a value still opens the window at the Source list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(library_db, make_source, "2024/a.jpg", name="사진")
    seen: list[View] = []

    _choose(kodi, _note(seen), CANCEL, current=f"{root}/2024")

    assert [(view.location, view.rows) for view in seen] == [
        (SOURCES, [("사진", "1 items", FOLDER)])
    ]


def test_restricted_sources_are_listed_in_the_management_window(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A Source that does not allow sharing, or is locked, is listed all the same (FR-060).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "a.jpg", name="공개")
    _source(library_db, make_source, "b.jpg", "c.jpg", name="비공개", allowsharing="false")
    _source(library_db, make_source, "d.jpg", name="잠금", lockmode=True)
    seen: list[View] = []

    _choose(kodi, _note(seen), CANCEL)

    assert [view.rows for view in seen] == [
        [("공개", "1 items", FOLDER), ("비공개", "2 items", FOLDER), ("잠금", "1 items", FOLDER)]
    ]


@pytest.mark.parametrize("with_source", [False, True], ids=["no-source", "source-without-records"])
def test_empty_library_lists_nothing_disables_select_and_focuses_cancel(
    kodi: fakekodi.State, make_source: SourceBuilder, with_source: bool
) -> None:
    """With nothing registered the list is empty, ``Select`` disabled, and ``Cancel`` focused.

    An empty list cannot take the focus; the focus goes to ``Cancel`` so OK closes the window.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        with_source: Whether ``sources.xml`` has a Source (with no registered file).
    """
    if with_source:
        make_source({}, name="사진")
    seen: list[View] = []

    chosen, _ = _choose(kodi, _note(seen), OK_KEY)

    assert seen == [View(SOURCES, [], False, common.FOLDER_CANCEL)]
    assert chosen is None


# --- entering and leaving folders ------------------------------------------------------------


def test_ok_on_a_source_lists_up_then_its_subfolders_in_natural_order_without_files(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """OK on a Source shows ``..`` then its subfolders by name, naturally; never its files.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(
        library_db,
        make_source,
        "x.jpg",
        "z.mp4",
        "10/a.jpg",
        "2/a.jpg",
        "2/b.jpg",
        "여행/깊은/c.jpg",
        name="사진",
    )
    seen: list[View] = []

    _choose(kodi, *_open(0), _note(seen), CANCEL)

    assert seen == [
        View(
            root,
            [UP, ("2", "2 items", FOLDER), ("10", "1 items", FOLDER), ("여행", "1 items", FOLDER)],
            True,
            common.FOLDER_LIST,
        )
    ]


def test_a_folder_holding_only_pictures_shows_only_up(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder without subfolders lists just ``..``: its pictures are not rows.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(library_db, make_source, "앨범/a.jpg", "앨범/b.mp4", "앨범/c.jpg", name="사진")
    seen: list[View] = []

    _choose(kodi, *_open(0), *_open(1), _note(seen), CANCEL)

    assert [(view.location, view.rows) for view in seen] == [(f"{root}/앨범", [UP])]


def test_up_goes_back_one_level_at_a_time_to_the_source_list(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Three levels down, each ``..`` lists the level above, the last one the Source list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(library_db, make_source, "가/나/다/a.jpg", "가/b.jpg", name="사진")
    seen: list[View] = []
    down = (*_open(0), *_open(1), *_open(1), *_open(1))
    up_and_note = (*_open(0), _note(seen))

    _choose(kodi, *down, _note(seen), *(up_and_note * 4), CANCEL)

    assert [(view.location, view.rows) for view in seen] == [
        (f"{root}/가/나/다", [UP]),
        (f"{root}/가/나", [UP, ("다", "1 items", FOLDER)]),
        (f"{root}/가", [UP, ("나", "1 items", FOLDER)]),
        (root, [UP, ("가", "2 items", FOLDER)]),
        (SOURCES, [("사진", "2 items", FOLDER)]),
    ]


def test_select_follows_the_open_folder_down_and_up(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``Select`` is disabled at the Source list, enabled inside a folder, disabled back up.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "가/a.jpg", name="사진")
    seen: list[View] = []

    down = (_note(seen), *_open(0), _note(seen), *_open(1), _note(seen))

    _choose(kodi, *down, *_open(0), *_open(0), _note(seen), CANCEL)

    assert [view.select_enabled for view in seen] == [False, True, True, False]


def test_every_list_change_keeps_the_focus_on_the_list(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """After entering and leaving folders the list still has the focus: the next OK acts at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "가/a.jpg", name="사진")
    seen: list[View] = []

    _choose(kodi, OK_KEY, _note(seen), OK_KEY, _note(seen), OK_KEY, _note(seen), CANCEL)

    assert [(view.location.rsplit("/", 1)[-1], view.focus) for view in seen] == [
        ("사진", common.FOLDER_LIST),
        (SOURCES, common.FOLDER_LIST),
        ("사진", common.FOLDER_LIST),
    ]


# --- choosing --------------------------------------------------------------------------------


def test_select_three_levels_down_returns_that_folders_key(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``Select`` returns the open folder, not its parent nor the row under the cursor.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = _source(library_db, make_source, "가/나/다/a.jpg", "가/나/라/b.jpg", name="사진")

    chosen, _ = _choose(kodi, *_open(0), *_open(1), *_open(1), _move(2), SELECT)

    assert chosen == f"{root}/가/나"


def test_select_at_a_source_roots_own_level_returns_the_roots_key(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Inside a Source root, ``Select`` returns the root itself.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "a.jpg", name="가족")
    root = _source(library_db, make_source, "b.jpg", name="사진")

    chosen, _ = _choose(kodi, *_open(1), SELECT)

    assert chosen == root


def test_a_click_on_the_disabled_select_at_the_source_list_does_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """There is no folder to pick at the Source list: a click on ``Select`` keeps it open.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "a.jpg", name="사진")
    seen: list[View] = []

    chosen, _ = _choose(kodi, SELECT, _note(seen), CANCEL)

    assert ([view.location for view in seen], chosen) == ([SOURCES], None)


@pytest.mark.parametrize("leave", [CANCEL, BACK, PREVIOUS], ids=["cancel", "back", "previous-menu"])
@pytest.mark.parametrize("depth", [0, 2], ids=["source-list", "inside-a-folder"])
def test_cancel_and_back_choose_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    leave: WindowEvent,
    depth: int,
) -> None:
    """``Cancel`` and back close the window without a choice, also with a folder open.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        leave: How the user leaves.
        depth: How many folders are open.
    """
    _source(library_db, make_source, "가/a.jpg", name="사진")
    down = [*_open(0), *_open(1)][: 2 * depth]

    chosen, window = _choose(kodi, *down, leave, current="/old/path")

    assert (chosen, window._open) == (None, False)


# --- names and paths -------------------------------------------------------------------------


def test_nfd_stored_hangul_folder_shows_and_returns_its_nfc_name(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder whose name is NFD on disk is listed, entered and chosen by its NFC key.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root = fakekodi.strip_credentials(make_source({}, name="사진").path).rstrip("/")
    nfd = unicodedata.normalize("NFD", "서울")
    add(
        library_db,
        record(f"{root}/서울/한강/a.jpg", root, rel_path=f"{nfd}/한강/a.jpg"),
        record(f"{root}/서울/b.jpg", root, rel_path=f"{nfd}/b.jpg"),
    )
    seen: list[View] = []

    chosen, _ = _choose(kodi, *_open(0), _note(seen), *_open(1), _note(seen), SELECT)

    assert [(view.location, view.rows) for view in seen] == [
        (root, [UP, ("서울", "2 items", FOLDER)]),
        (f"{root}/서울", [UP, ("한강", "1 items", FOLDER)]),
    ]
    assert chosen == f"{root}/서울"


def test_share_with_credentials_shows_and_returns_paths_without_them(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A Source path with ``user:pw@`` shows and gives its folders without the credentials.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _source(library_db, make_source, "여행/a.jpg", kind="smb", name="share")
    seen: list[View] = []

    chosen, _ = _choose(kodi, _note(seen), *_open(0), _note(seen), *_open(1), _note(seen), SELECT)

    assert [(view.location, view.rows) for view in seen] == [
        (SOURCES, [("share", "1 items", FOLDER)]),
        ("smb://nas/share", [UP, ("여행", "1 items", FOLDER)]),
        ("smb://nas/share/여행", [UP]),
    ]
    assert chosen == "smb://nas/share/여행"


def test_location_hides_user_info_even_in_a_key_that_carries_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The location goes through ``redact``: a key with ``user:pw@`` never shows the password.

    Identity keys are stored without credentials, so this guards against a broken key only: the
    Source list is stubbed to give such a root, and the records are stored under it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    root = "smb://user:secret@nas/share"
    add(library_db, record(f"{root}/여행/a.jpg", root))
    stub = sources.Sources([sources.SourceRoot(root, root, "share")], [])
    monkeypatch.setattr(sources, "load_sources", lambda: stub)
    seen: list[View] = []

    _choose(kodi, *_open(0), _note(seen), *_open(1), _note(seen), CANCEL)

    assert [view.location for view in seen] == [
        "smb://<CRED>@nas/share",
        "smb://<CRED>@nas/share/여행",
    ]


def test_long_location_keeps_its_end_after_an_ellipsis(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A path too long for the location shows "…" and its end; a short one shows whole.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    first, second, last = "가" * 40, "b" * 40, "마지막폴더"
    _source(library_db, make_source, f"{first}/{second}/{last}/a.jpg", kind="nfs", name="nas")
    key = f"nfs://nas/nas/{first}/{second}/{last}"
    seen: list[View] = []

    _choose(kodi, *_open(0), _note(seen), *_open(1), *_open(1), *_open(1), _note(seen), CANCEL)

    short, long = seen[0].location, seen[1].location
    assert short == "nfs://nas/nas"
    assert long.startswith("…") and long.endswith(f"/{second}/{last}")
    assert key.endswith(long[1:]) and len(long) < len(key)


# --- building the list -----------------------------------------------------------------------


def test_rows_are_built_offscreen_and_added_in_one_call_each_time(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each fill takes no GUI lock and hands the list all its rows in one ``addItems`` call.

    Kodi may run a frame at each GUI-locked call, and an item added alone is bound alone; an
    empty focused list would also lose the focus for good (T179, T180, T182).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _source(library_db, make_source, *(f"{n:03}/a.jpg" for n in range(300)), name="사진")
    _source(library_db, make_source, "b.jpg", name="share")
    calls: list[int] = []
    add_items = xbmcgui.ControlList.addItems

    def counting(self: xbmcgui.ControlList, items: Sequence[str | xbmcgui.ListItem]) -> None:
        """Note how many items one call adds, then add them.

        Args:
            self: The list.
            items: The items.
        """
        calls.append(len(items))
        add_items(self, items)

    monkeypatch.setattr(xbmcgui.ControlList, "addItems", counting)
    locks: list[int] = []

    _choose(kodi, *_open(1), lambda window: locks.append(kodi.gui_lock_calls), CANCEL)

    assert (calls, locks) == ([2, 301], [0])
