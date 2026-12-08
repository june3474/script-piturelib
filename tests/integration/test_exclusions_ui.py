"""Tests for the setting "Manage excluded paths" (tasks T063, T192, PRD §7.3.3, spec FR-021).

The settings button runs ``RunScript(script.picturelib,action=manage_exclusions)``. It lists the
exclusion paths in the add-on's own window (T192): Enter, Space and 0 select or deselect the
cursor's path, and OK releases the selected ones in one ``exclusion_edit`` write job, so the next
scan registers them again. The window runs in the fake ``WindowXMLDialog``: its controls are those
of the real ``script-picturelib-exclusions.xml`` (IDs and types read from the file, with its
default control), and the user's keys and clicks are scripted window events. Every expected value
is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source, WindowEvent
from picturelib import entry
from picturelib.kodi import session
from picturelib.library.scan import ScanResult, scan
from picturelib.storage import db
from picturelib.storage import exclusions as exclusion_repo
from picturelib.ui import common, exclusions

SCRIPT = "/kodi/addons/script.picturelib/default.py"
SAJIN_NFC = "사진"  # "사진" (photo)
ADDED = "2023-11-14 22:13:20"
XML_NAME = "script-picturelib-exclusions.xml"
XML = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i" / XML_NAME
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "label": xbmcgui.ControlLabel,
    "image": xbmcgui.ControlImage,
}
LIST = common.EXCLUSIONS_LIST
# Enter on a keyboard (or OK on a remote): the focused control gets a click, as Kodi does it.
ENTER = fakekodi.press_ok()
SPACE = fakekodi.press(xbmcgui.ACTION_PAUSE)  # Space in Kodi's global keymap
ZERO = fakekodi.press(xbmcgui.REMOTE_0)
OK = fakekodi.click(common.EXCLUSIONS_OK)
CANCEL = fakekodi.click(common.EXCLUSIONS_CANCEL)
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
TOGGLES = [ENTER, SPACE, ZERO]
TOGGLE_IDS = ["enter", "space", "zero"]

JpegBuilder = Callable[..., bytes]


@pytest.fixture(autouse=True)
def _exclusions_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and the default control of the real picker XML.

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


def _exclude(conn: sqlite3.Connection, *paths: tuple[str, str]) -> None:
    """Add exclusion paths, as a removal with "never add again" does.

    Args:
        conn: A library connection.
        *paths: ``(identity_key, kind)`` pairs.
    """
    with db.transaction(conn):
        for key, kind in paths:
            exclusion_repo.add(conn, key, kind)


def _three(conn: sqlite3.Connection) -> None:
    """Exclude ``/m/a.jpg``, the folder ``/m/b`` and ``/m/c.jpg``, shown in that order.

    Args:
        conn: A library connection.
    """
    _exclude(conn, ("/m/a.jpg", "file"), ("/m/b", "folder"), ("/m/c.jpg", "file"))


def _listed(conn: sqlite3.Connection) -> list[str]:
    """List the excluded identity keys.

    Args:
        conn: A library connection.

    Returns:
        The keys, in natural path order.
    """
    return [exclusion.identity_key for exclusion in exclusion_repo.list_all(conn)]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _jobs(conn: sqlite3.Connection) -> list[tuple[object, object, object]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, label, status)`` per job, in request order.
    """
    rows = conn.execute("SELECT kind, label, status FROM write_job ORDER BY id").fetchall()
    return [(row[0], row[1], row[2]) for row in rows]


def _run(kodi: fakekodi.State, *events: WindowEvent) -> None:
    """Run the setting with scripted input; the window must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        *events: The user's input, in order.
    """
    kodi.script_window(*events)
    exclusions.run()
    assert not kodi.window_events, "the window closed before all scripted input was used"


def _list(window: xbmcgui.WindowXMLDialog) -> xbmcgui.ControlList:
    """Give the picker's list.

    Args:
        window: The window.

    Returns:
        The list.
    """
    return cast(xbmcgui.ControlList, window.getControl(LIST))


def _rows(window: xbmcgui.WindowXMLDialog) -> list[str]:
    """List what each row shows.

    Args:
        window: The window.

    Returns:
        The labels, in list order.
    """
    control = _list(window)
    return [control.getListItem(i).getLabel() for i in range(control.size())]


def _selected(window: xbmcgui.WindowXMLDialog) -> list[str]:
    """List the rows shown selected (``ListItem.IsSelected``).

    Args:
        window: The window.

    Returns:
        Their labels, in list order.
    """
    control = _list(window)
    items = [control.getListItem(i) for i in range(control.size())]
    return [item.getLabel() for item in items if item.isSelected()]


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


def _note(seen: list[object], look: Callable[[xbmcgui.WindowXMLDialog], object]) -> WindowEvent:
    """Make a window event that notes something the open window shows.

    Args:
        seen: Where to note it.
        look: What to note.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note it.

        Args:
            window: The open window.
        """
        seen.append(look(window))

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


def _do_focus(control_id: int) -> WindowEvent:
    """Make a window event: the user moves the focus with the arrows to a control.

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


# --- what the window shows -------------------------------------------------------------------


def test_lists_every_excluded_path_in_natural_order_folders_marked(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Files show as their path, folders with a trailing ``/``; Korean names stay as they are.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _exclude(
        library_db,
        ("smb://nas/pics/trip10", "folder"),
        (f"smb://nas/pics/{SAJIN_NFC}.jpg", "file"),
        ("smb://nas/pics/trip9/a.jpg", "file"),
    )
    seen: list[object] = []

    _run(kodi, _note(seen, _rows), BACK)

    assert seen == [
        ["smb://nas/pics/trip9/a.jpg", "smb://nas/pics/trip10/", "smb://nas/pics/사진.jpg"]
    ]
    assert len(kodi.windows) == 1


def test_window_opens_with_the_cursor_on_the_first_row_the_focus_on_the_list(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The list has the focus at once, its cursor on the first path, nothing selected.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _three(library_db)
    seen: list[object] = []

    def look(window: xbmcgui.WindowXMLDialog) -> object:
        """Note the cursor, the focus and the selection.

        Args:
            window: The open window.

        Returns:
            What it noted.
        """
        return _list(window).getSelectedPosition(), _focus(window), _selected(window)

    _run(kodi, _note(seen, look), BACK)

    assert seen == [(0, LIST, [])]


def test_rows_are_built_without_taking_the_gui_lock(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The rows are built offscreen and added in one call, as in the poster picker (T182).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _three(library_db)
    seen: list[object] = []

    _run(kodi, _note(seen, lambda window: kodi.gui_lock_calls), BACK)

    assert seen == [0]


# --- selecting -------------------------------------------------------------------------------


@pytest.mark.parametrize("toggle", TOGGLES, ids=TOGGLE_IDS)
def test_toggle_key_selects_the_cursor_row(
    kodi: fakekodi.State, library_db: sqlite3.Connection, toggle: WindowEvent
) -> None:
    """Enter, Space and 0 each select the path on the cursor's row.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        toggle: The key.
    """
    _three(library_db)
    seen: list[object] = []

    _run(kodi, _move(1), toggle, _move(2), toggle, _note(seen, _selected), BACK)

    assert seen == [["/m/b/", "/m/c.jpg"]]


@pytest.mark.parametrize("toggle", TOGGLES, ids=TOGGLE_IDS)
def test_toggle_key_twice_deselects_the_row(
    kodi: fakekodi.State, library_db: sqlite3.Connection, toggle: WindowEvent
) -> None:
    """Pressed again on a selected row, the key deselects it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        toggle: The key.
    """
    _three(library_db)
    seen: list[object] = []

    _run(kodi, _move(1), toggle, toggle, _note(seen, _selected), BACK)

    assert seen == [[]]


@pytest.mark.parametrize("toggle", [SPACE, ZERO], ids=["space", "zero"])
def test_toggle_key_on_a_button_selects_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, toggle: WindowEvent
) -> None:
    """Space or 0 with a button focused does not touch the list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        toggle: The key.
    """
    _three(library_db)
    seen: list[object] = []

    _run(kodi, _do_focus(common.EXCLUSIONS_CANCEL), toggle, _note(seen, _selected), BACK)

    assert seen == [[]]


@pytest.mark.parametrize("toggle", TOGGLES, ids=TOGGLE_IDS)
def test_first_key_after_opening_is_not_lost(
    kodi: fakekodi.State, library_db: sqlite3.Connection, toggle: WindowEvent
) -> None:
    """A key pressed at once selects the first path: the list has the focus (T179, T180).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        toggle: The key.
    """
    _three(library_db)

    _run(kodi, toggle, OK)

    assert _listed(library_db) == ["/m/b", "/m/c.jpg"]


# --- OK, Cancel and Back ---------------------------------------------------------------------


@pytest.mark.parametrize("toggle", TOGGLES, ids=TOGGLE_IDS)
def test_ok_releases_exactly_the_selected_paths_and_notifies_their_count(
    kodi: fakekodi.State, library_db: sqlite3.Connection, toggle: WindowEvent
) -> None:
    """Only the selected paths leave the list; the notice counts them and says to scan.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        toggle: The key.
    """
    _three(library_db)

    _run(kodi, toggle, _move(2), toggle, _move(1), OK)

    assert _listed(library_db) == ["/m/b"]
    assert _notifications(kodi) == ["No longer excluded: 2. Scan to add them."]


def test_ok_after_a_deselect_releases_only_the_rows_still_selected(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Select the first and third path, then deselect the first: OK releases only the third.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _three(library_db)

    _run(kodi, SPACE, _move(2), SPACE, _move(0), SPACE, _move(1), OK)

    assert _listed(library_db) == ["/m/a.jpg", "/m/b"]
    assert _notifications(kodi) == ["No longer excluded: 1. Scan to add them."]


def test_release_is_one_exclusion_edit_job_and_keeps_the_library_version(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The change goes through the write queue; the picture list did not change, so no signal.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _exclude(library_db, ("/m/a.jpg", "file"), ("/m/b", "folder"))
    version = session.get_home_property("PictureLib.LibraryVersion")

    _run(kodi, SPACE, _move(1), SPACE, OK)

    assert _jobs(library_db) == [("exclusion_edit", "Manage excluded paths", "succeeded")]
    assert session.get_home_property("PictureLib.LibraryVersion") == version


@pytest.mark.parametrize(
    "events",
    [[OK], [SPACE, _move(2), SPACE, CANCEL], [SPACE, BACK]],
    ids=["ok-with-none-selected", "cancel", "back"],
)
def test_ok_with_nothing_selected_cancel_or_back_change_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, events: list[WindowEvent]
) -> None:
    """No job, no notice, no question; the list stays and the window closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        events: The user's input.
    """
    _three(library_db)

    _run(kodi, *events)

    assert _listed(library_db) == ["/m/a.jpg", "/m/b", "/m/c.jpg"]
    assert (_jobs(library_db), kodi.dialog_calls) == ([], [])


def test_empty_list_says_so_without_a_window(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """With no exclusion path there is nothing to pick: a notice instead of an empty window.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    exclusions.run()

    assert kodi.windows == []
    assert _notifications(kodi) == ["No excluded paths."]


# --- the write job ---------------------------------------------------------------------------


def test_release_waiting_behind_another_job_that_the_user_cancels_releases_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The release waits for the running job; cancel in "Waiting" keeps the exclusion.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _exclude(library_db, ("/m/a.jpg", "file"))
    with db.transaction(library_db, immediate=True):
        library_db.execute(
            "INSERT INTO write_job (kind, label, session, status, requested_at)"
            " VALUES ('scan', 'Scan', ?, 'running', ?)",
            (session.session_id(), ADDED),
        )
    session.write_heartbeat(1)
    kodi.cancel_progress_when = lambda updates: True

    _run(kodi, SPACE, OK)

    assert _listed(library_db) == ["/m/a.jpg"]
    assert _notifications(kodi) == []


def test_failed_release_keeps_every_path_and_says_it_failed(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A release that fails half-way is rolled back: the error shows, no "released" notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _three(library_db)
    real = exclusion_repo.remove

    def failing_remove(conn: sqlite3.Connection, identity_key: str) -> None:
        """Release the first path for real, then fail as a full disk would.

        Args:
            conn: The job's connection.
            identity_key: The path to release.

        Raises:
            sqlite3.OperationalError: For any path but ``/m/a.jpg``.
        """
        if identity_key != "/m/a.jpg":
            raise sqlite3.OperationalError("database or disk is full")
        real(conn, identity_key)

    monkeypatch.setattr(exclusion_repo, "remove", failing_remove)

    _run(kodi, SPACE, _move(1), SPACE, OK)

    assert _listed(library_db) == ["/m/a.jpg", "/m/b", "/m/c.jpg"]
    assert [c.method for c in kodi.dialog_calls] == ["ok"]
    assert _jobs(library_db) == [("exclusion_edit", "Manage excluded paths", "failed")]


def test_released_folder_is_registered_by_the_next_scan(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """FR-021: a released folder's pictures (NFD Korean names on disk) are scanned in again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    nfd = unicodedata.normalize("NFD", SAJIN_NFC)
    source = make_source({f"{nfd}/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    _exclude(library_db, (f"{source.local_dir}/{SAJIN_NFC}", "folder"))
    assert scan([source.path]) == ScanResult(1, 0, 1, 0, [], [], False)

    _run(kodi, SPACE, OK)

    assert scan([source.path]) == ScanResult(1, 0, 0, 0, [], [], False)


def test_settings_button_runs_the_manage_exclusions_action(
    kodi: fakekodi.State, library_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``RunScript(script.picturelib,action=manage_exclusions)`` opens this window.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _exclude(library_db, ("/m/a.jpg", "file"))
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=manage_exclusions"])
    seen: list[object] = []
    kodi.script_window(_note(seen, _rows), BACK)

    entry.run_default()

    assert seen == [["/m/a.jpg"]]
