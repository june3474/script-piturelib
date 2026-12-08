"""Tests for the standard album manager window ``ui/standard_manager.py`` (tasks T090, FR-038).

Behavior per album-manager-ui.md §1 and §3 and PRD §7.11.2. The window runs in the fake
``WindowXMLDialog``: its controls are those of the real ``script-picturelib-standard.xml`` (IDs
and types read from the file), and the user's keys and clicks are scripted window events. The
library is the real SQLite file of the fake ``addon_data``, read and changed through the real
album service and write job runner. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Iterator, NamedTuple, Sequence, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source, WindowEvent
from picturelib.domain.albums import Folder, Member, MemberAlbum, Picture
from picturelib.kodi import session, ui
from picturelib.library import albums
from picturelib.storage import albums as album_repo
from picturelib.storage import db, jobs, readmodels
from picturelib.ui import common, standard_manager
from unit.test_strings import parse_po

from integration.library_builder import add, add_records, empty_standard_album, record, user_album

XML_NAME = "script-picturelib-standard.xml"
SKIN_1080I = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i"
XML = SKIN_1080I / XML_NAME
# The poster picker that OK on the poster opens (T182).
PICKER_XML_NAME = "script-picturelib-poster.xml"
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "radiobutton": xbmcgui.ControlRadioButton,
    "label": xbmcgui.ControlLabel,
    "fadelabel": xbmcgui.ControlFadeLabel,
    "image": xbmcgui.ControlImage,
}
MEMBERS = common.STANDARD_MEMBERS
SOURCE = common.STANDARD_SOURCE
# The Save button (control STANDARD_OK; it read OK before T225).
SAVE = fakekodi.click(common.STANDARD_OK)
CANCEL = fakekodi.click(common.STANDARD_CANCEL)
ADD = fakekodi.click(common.STANDARD_ADD)
REMOVE = fakekodi.click(common.STANDARD_REMOVE)
NAME = fakekodi.click(common.STANDARD_NAME)
# OK on the poster thumbnail, which changes the poster (it replaced a "Change" button, 2026-11-19).
CHANGE = fakekodi.click(common.STANDARD_POSTER_CHANGE)
# The poster picker's Cancel button (T182).
PICKER_CANCEL = fakekodi.click(common.POSTER_CANCEL)
ALBUMS_TAB = fakekodi.click(common.STANDARD_ALBUMS_TAB)
FOLDERS_TAB = fakekodi.click(common.STANDARD_FOLDERS_TAB)
# The values of the window property naming the active tab (T177).
FOLDERS, ALBUMS = common.STANDARD_TAB_FOLDERS, common.STANDARD_TAB_ALBUMS
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
SPACE = fakekodi.press(xbmcgui.ACTION_PAUSE)
MENU = fakekodi.press(xbmcgui.ACTION_CONTEXT_MENU)
# The keyboard's Delete key: no keymap maps it for a script window, so Kodi delivers ACTION_NONE
# with the key's button code, KEY_VKEY 0xF000 | XBMCVK_DELETE 0x87 (Kodi 20.5 and 21.3 sources).
DELETE_KEY = fakekodi.key(0xF087)
# OK from a keyboard or remote: the focused control gets it; with none focused it is dropped (T180).
OK_KEY = fakekodi.press_ok()
VERSION = "PictureLib.LibraryVersion"
# What the path bar shows where there is no path (T177): the top level of ``Folders/Files``, and
# the ``Albums`` tab.
SOURCES_TEXT = "Picture Sources"
ALBUMS_TEXT = "User Albums"
SAVED = "Album saved."
# What OK on an album with no members shows, in an OK dialog (T188).
EMPTY = "The album is empty."
# What follows it, after a line break, when the members were all deleted meanwhile (T259).
VANISHED = "Deleted while you were editing:"
# What the poster shows for the automatic poster: the add-on's own icon, by absolute path.
AUTO_POSTER = f"{Path(__file__).resolve().parents[2]}/resources/skins/Default/media/poster_auto.png"
SourceBuilder = Callable[..., Source]


class Run(NamedTuple):
    """One run of the manager.

    Attributes:
        saved: What ``edit_album`` returned.
        window: The window, closed.
    """

    saved: bool
    window: xbmcgui.WindowXMLDialog


@pytest.fixture(autouse=True)
def _manager_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and default controls of the manager and picker XML.

    Args:
        kodi: The fake Kodi state.
    """
    for name in (XML_NAME, PICKER_XML_NAME):
        root = ET.parse(SKIN_1080I / name).getroot()
        kodi.window_layouts[name] = {
            int(control.get("id", "")): FAKE_CONTROLS.get(control.get("type", ""), xbmcgui.Control)
            for control in root.iter("control")
            if control.get("id")
        }
        kodi.window_default_controls[name] = int(root.findtext("defaultcontrol", default="0"))


@pytest.fixture
def other(library_db: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Open a second connection to the library, as another interpreter would.

    Args:
        library_db: Creates the library first.

    Yields:
        The connection; closed after the test.
    """
    conn = db.open_library()
    yield conn
    conn.close()


# --- helpers ---------------------------------------------------------------------------------


def _run(kodi: fakekodi.State, public_id: str | None, *events: WindowEvent) -> Run:
    """Open the manager with scripted input; it must close by the end of it.

    Events run in the window open at the time: the poster picker while it is open (T182).

    Args:
        kodi: The fake Kodi state.
        public_id: The album to edit, or ``None`` for a new one.
        *events: The user's input, in order.

    Returns:
        The result and the manager window, the first window the run opened.
    """
    opened = len(kodi.windows)
    kodi.script_window(*events)
    saved = standard_manager.edit_album(public_id)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return Run(saved, kodi.windows[opened])


def _control_list(window: xbmcgui.WindowXMLDialog, control_id: int) -> xbmcgui.ControlList:
    """Give a list control.

    Args:
        window: The window.
        control_id: The list.

    Returns:
        The list.
    """
    return cast(xbmcgui.ControlList, window.getControl(control_id))


def _items(window: xbmcgui.WindowXMLDialog, control_id: int) -> list[xbmcgui.ListItem]:
    """List the items of a list control.

    Args:
        window: The window.
        control_id: The list.

    Returns:
        The items, in list order.
    """
    control = _control_list(window, control_id)
    return [control.getListItem(i) for i in range(control.size())]


def _labels(window: xbmcgui.WindowXMLDialog, control_id: int) -> list[str]:
    """List the labels of a list control.

    Args:
        window: The window.
        control_id: The list.

    Returns:
        The labels, in list order.
    """
    return [item.getLabel() for item in _items(window, control_id)]


def _rows(window: xbmcgui.WindowXMLDialog, control_id: int) -> list[tuple[str, str, str]]:
    """List what each item of a list control shows.

    Args:
        window: The window.
        control_id: The list.

    Returns:
        ``(label, label2, icon)`` per item, in list order.
    """
    return [(i.getLabel(), i.getLabel2(), i.getArt("icon")) for i in _items(window, control_id)]


def _selected(window: xbmcgui.WindowXMLDialog, control_id: int) -> list[str]:
    """List the labels shown selected (``ListItem.IsSelected``).

    Args:
        window: The window.
        control_id: The list.

    Returns:
        The labels, in list order.
    """
    return [item.getLabel() for item in _items(window, control_id) if item.isSelected()]


def _label(window: xbmcgui.WindowXMLDialog, control_id: int) -> str:
    """Give the label of a button or label control.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        The label.
    """
    return cast(xbmcgui.ControlLabel, window.getControl(control_id)).getLabel()


def _path_labels(window: xbmcgui.WindowXMLDialog) -> list[str]:
    """Give the labels the path bar's fade label cycles through.

    Args:
        window: The window.

    Returns:
        The labels, in the order added.
    """
    return list(cast(xbmcgui.ControlFadeLabel, window.getControl(common.STANDARD_PATH)).fake_labels)


def _path(window: xbmcgui.WindowXMLDialog) -> str:
    """Give the path the path bar shows: its fade label's one label.

    Args:
        window: The window.

    Returns:
        The label; empty if there is none.
    """
    labels = _path_labels(window)
    assert len(labels) <= 1, f"the path bar cycles through {labels}"
    return labels[0] if labels else ""


def _poster(window: xbmcgui.WindowXMLDialog) -> str:
    """Give the image the poster control shows.

    Args:
        window: The window.

    Returns:
        The image path; empty for none.
    """
    return cast(xbmcgui.ControlImage, window.getControl(common.STANDARD_POSTER)).fake_image


def _picker_rows(window: xbmcgui.WindowXMLDialog) -> list[tuple[str, str]]:
    """List what each row of the open poster picker shows, and its preview picture (T182).

    Args:
        window: The poster picker.

    Returns:
        ``(label, thumb art)`` per row, in list order.
    """
    return [(i.getLabel(), i.getArt("thumb")) for i in _items(window, common.POSTER_LIST)]


def _picker_cursor(window: xbmcgui.WindowXMLDialog) -> int:
    """Give the row the open poster picker's cursor is on (T182).

    Args:
        window: The poster picker.

    Returns:
        The position.
    """
    return _control_list(window, common.POSTER_LIST).getSelectedPosition()


def _at(control_id: int, position: int) -> WindowEvent:
    """Make a window event: the user moves to a list position.

    Args:
        control_id: The list.
        position: The position.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the list at the position.

        Args:
            window: The open window.
        """
        window.setFocusId(control_id)
        _control_list(window, control_id).selectItem(position)

    return event


def _move(control_id: int, position: int) -> WindowEvent:
    """Make a window event: the user moves a list's cursor with the cursor keys (T180).

    Unlike :func:`_at`, a mouse move, it focuses nothing: the focus stays where it is.

    Args:
        control_id: The list.
        position: The position it lands on.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Move the cursor.

        Args:
            window: The open window.
        """
        _control_list(window, control_id).selectItem(position)

    return event


def _focus(window: xbmcgui.WindowXMLDialog) -> int | None:
    """Give the focused control (T180).

    Args:
        window: The window.

    Returns:
        The control ID; ``None`` if no control has the focus (Kodi then drops the next key).
    """
    try:
        return window.getFocusId()
    except RuntimeError:  # The fake's way to say no control has the focus.
        return None


def _choose(position: int) -> list[WindowEvent]:
    """Make window events: in the poster picker, the user moves to a row and presses OK (T182).

    Args:
        position: The row: 0 for "Auto (first picture)", then the pictures.

    Returns:
        The events.
    """
    return [_move(common.POSTER_LIST, position), OK_KEY]


def _open(position: int) -> WindowEvent:
    """Make a window event: the user presses OK on a source panel item.

    Args:
        position: The item's position.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the item and click it.

        Args:
            window: The open window.
        """
        _at(SOURCE, position)(window)
        window.onClick(SOURCE)

    return event


def _pick(control_id: int, *positions: int) -> list[WindowEvent]:
    """Make window events: the user selects list positions with Space, in order.

    Args:
        control_id: The list.
        *positions: The positions.

    Returns:
        The events.
    """
    events: list[WindowEvent] = []
    for position in positions:
        events += [_at(control_id, position), SPACE]
    return events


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


def _do(action: Callable[[], object]) -> WindowEvent:
    """Make a window event: something else happens while the window is open.

    Args:
        action: What happens.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Do it.

        Args:
            window: The open window.
        """
        action()

    return event


def _discard() -> WindowEvent:
    """Make a window event: Cancel, the user answering yes to "Discard your changes?".

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Script yes, then click Cancel.

        Args:
            window: The open window.
        """
        fakekodi.state.script_dialog("yesno", True)
        CANCEL(window)

    return event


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


def _pictures(
    conn: sqlite3.Connection, make_source: SourceBuilder, *files: str, name: str = "pics1"
) -> tuple[str, dict[str, int]]:
    """Register pictures of a new Source.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        *files: The files, relative to the Source root.
        name: The Source name, also its folder name.

    Returns:
        The Source root and the record IDs by relative path.
    """
    root = str(make_source({}, name=name).local_dir)
    ids = add(conn, *(record(f"{root}/{file}", root) for file in files))
    return root, {key[len(root) + 1 :]: i for key, i in ids.items() if key.startswith(root + "/")}


def _picture(conn: sqlite3.Connection, picture_id: int) -> Picture:
    """Build the picture member of a record.

    Args:
        conn: A library connection.
        picture_id: The record.

    Returns:
        The member.
    """
    (row,) = readmodels.picture_rows(conn, [picture_id], readmodels.LocationMode.OFF)
    return Picture(row.id, row.identity_key)


def _album_id(conn: sqlite3.Connection, public_id: str) -> int:
    """Give an album's internal ID.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        The ID.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return row.id


def _save(
    conn: sqlite3.Connection, name: str, members: Sequence[Member], poster: int | None = None
) -> str:
    """Save a new standard album through the service.

    Args:
        conn: A library connection.
        name: Its name.
        members: Its members.
        poster: Its designated poster.

    Returns:
        Its public ID.
    """
    return albums.save_standard(conn, None, name, poster, members).public_id


def _stored(conn: sqlite3.Connection, public_id: str) -> tuple[str, int | None, list[Member]]:
    """Read a standard album as stored.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        Its name, designated poster and members.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return str(row.name), row.poster_id, album_repo.members(conn, row.id)


def _user_albums(conn: sqlite3.Connection) -> list[str]:
    """List the user album names in the library.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    return sorted(str(row.name) for row in readmodels.album_rows(conn) if row.type != "system")


def _new_album(conn: sqlite3.Connection) -> str:
    """Find the album the manager saved under the default name.

    Args:
        conn: A library connection.

    Returns:
        The public ID of ``New Album``.
    """
    (row,) = [row for row in readmodels.album_rows(conn) if row.name == "New Album"]
    return row.public_id


def _delete_picture(conn: sqlite3.Connection, picture_id: int) -> None:
    """Delete a record, as another task (clean, auto update) would; its members go with it.

    Args:
        conn: A library connection.
        picture_id: The record.
    """
    with db.transaction(conn):
        conn.execute("DELETE FROM picture WHERE id = ?", (picture_id,))


# --- opening ---------------------------------------------------------------------------------


def test_new_album_is_named_new_album_and_has_no_members_or_poster(kodi: fakekodi.State) -> None:
    """A new album starts as ``New Album`` (localized), empty, with the automatic poster's icon.

    Args:
        kodi: The fake Kodi state.
    """
    run = _run(kodi, None, CANCEL)

    assert _label(run.window, common.STANDARD_NAME) == "New Album"
    assert (_labels(run.window, MEMBERS), _poster(run.window)) == ([], AUTO_POSTER)


def test_editing_shows_the_name_poster_and_members_in_the_order_added(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """An album opens with its stored name, designated poster and members (PRD §7.11.2).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "a.jpg", "b.mp4", "2024/x.jpg")
    child = empty_standard_album(library_db, "가족")
    members: list[Member] = [
        _picture(library_db, ids["b.mp4"]),
        Folder(f"{root}/2024"),
        MemberAlbum(_album_id(library_db, child)),
        _picture(library_db, ids["a.jpg"]),
    ]
    trip = _save(library_db, "Trip", members, poster=ids["a.jpg"])

    run = _run(kodi, trip, CANCEL)

    assert _label(run.window, common.STANDARD_NAME) == "Trip"
    assert _poster(run.window) == f"{root}/a.jpg"
    assert _rows(run.window, MEMBERS) == [
        ("b.mp4", "", "DefaultVideo.png"),
        ("2024", "1 items", "DefaultFolder.png"),
        ("가족", "0 items", "DefaultSets.png"),
        ("a.jpg", "", "DefaultPicture.png"),
    ]


def test_folder_and_album_members_show_their_counts_as_the_source_panel_does(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder member counts its files at any depth; an album member, its result (T175).

    The album holds one member, the folder, yet its result is the folder's two files: the count
    is the one the ``Albums`` tab shows, not the number of members.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "여행/a.jpg", "여행/05/b.mp4", "c.jpg")
    child = _save(library_db, "가족", [Folder(f"{root}/여행")])
    members: list[Member] = [Folder(f"{root}/여행"), MemberAlbum(_album_id(library_db, child))]
    trip = _save(library_db, "Trip", members)

    run = _run(kodi, trip, CANCEL)

    assert _rows(run.window, MEMBERS) == [
        ("여행", "2 items", "DefaultFolder.png"),
        ("가족", "2 items", "DefaultSets.png"),
    ]


def test_folder_member_without_registered_pictures_any_more_shows_zero_items(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder member whose pictures were all removed from the library shows ``0 items``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "2024/x.jpg", "a.jpg")
    trip = _save(library_db, "Trip", [Folder(f"{root}/2024")])
    _delete_picture(library_db, ids["2024/x.jpg"])

    run = _run(kodi, trip, CANCEL)

    assert _rows(run.window, MEMBERS) == [("2024", "0 items", "DefaultFolder.png")]


def _after_members_read(monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> None:
    """Run an action once, right after the manager's first read of an album's members returns.

    The real read still runs; the action stands for another interpreter (a background scan)
    writing between that read and the manager's next ones.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        action: What to do in between.
    """
    real = album_repo.members
    pending = [action]

    def reading(conn: sqlite3.Connection, album_id: int) -> list[Member]:
        """Read the members, then run the action the first time.

        Args:
            conn: The manager's connection.
            album_id: The album.

        Returns:
            The members, as read.
        """
        read = real(conn, album_id)
        while pending:
            pending.pop()()
        return read

    monkeypatch.setattr(album_repo, "members", reading)


def test_member_picture_deleted_by_another_task_while_opening_shows_the_album_as_read(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    other: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A member picture deleted between the members and their rows still opens the window.

    The album is read in one snapshot, so the window shows the members as they were.

    Catches: separate reads, where the picture's row is gone and the window fails to open.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        other: Another interpreter's connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    trip, ids = _three(library_db, make_source)
    _after_members_read(monkeypatch, lambda: _delete_picture(other, ids["b.jpg"]))

    run = _run(kodi, trip, CANCEL)

    assert _labels(run.window, MEMBERS) == ["a.jpg", "b.jpg", "c.jpg"]


def test_member_album_deleted_by_another_task_while_opening_shows_the_album_as_read(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    other: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A member album deleted between the members and the album rows still opens the window.

    Catches: separate reads, where the album's row is gone and the window fails to open.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        other: Another interpreter's connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    child = _save(library_db, "가족", [_picture(library_db, ids["a.jpg"])])
    members: list[Member] = [
        MemberAlbum(_album_id(library_db, child)),
        _picture(library_db, ids["a.jpg"]),
    ]
    trip = _save(library_db, "Trip", members)
    _after_members_read(monkeypatch, lambda: albums.delete_albums(other, [child]))

    run = _run(kodi, trip, CANCEL)

    assert _rows(run.window, MEMBERS) == [
        ("가족", "1 items", "DefaultSets.png"),
        ("a.jpg", "", "DefaultPicture.png"),
    ]


def test_poster_on_a_share_is_shown_without_credentials(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A designated poster on ``smb://user:pw@`` shows without the credentials (constitution III).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, kind="smb", name="pics")
    ids = add(library_db, record("smb://nas/pics/a.jpg", "smb://nas/pics"))
    poster = ids["smb://nas/pics/a.jpg"]
    trip = _save(library_db, "Trip", [_picture(library_db, poster)], poster=poster)

    run = _run(kodi, trip, CANCEL)

    assert _poster(run.window) == "smb://nas/pics/a.jpg"


def test_unknown_album_says_it_no_longer_exists_without_opening(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """An album deleted before the manager opens is reported; no window, nothing saved.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    gone = empty_standard_album(library_db, "Gone")
    albums.delete_albums(library_db, [gone])

    saved = standard_manager.edit_album(gone)

    assert (saved, kodi.windows) == (False, [])
    assert _notices(kodi) == ["This album no longer exists."]


def test_window_opens_with_the_focus_on_the_source_panel(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The source panel has the focus as the window opens; the ``Folders/Files`` tab is on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    seen: list[object] = []

    def look(window: xbmcgui.WindowXMLDialog) -> object:
        """Note the focus and the tab states.

        Args:
            window: The open window.

        Returns:
            The focused control and whether each tab shows on.
        """
        tabs = (common.STANDARD_FOLDERS_TAB, common.STANDARD_ALBUMS_TAB)
        states = [cast(xbmcgui.ControlRadioButton, window.getControl(t)).isSelected() for t in tabs]
        return window.getFocusId(), states

    _run(kodi, None, _note(seen, look), CANCEL)

    assert seen == [(SOURCE, [True, False])]


def test_smart_album_is_not_opened_by_the_standard_manager(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Only standard albums open here: a smart album's ID is reported like a missing album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    sea = user_album(library_db, "Sea", "smart")

    saved = standard_manager.edit_album(sea)

    assert (saved, kodi.windows, _notices(kodi)) == (False, [], ["This album no longer exists."])


def test_designated_poster_of_a_source_gone_from_kodi_shows_the_automatic_poster_icon(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A poster whose Source left ``sources.xml`` has no current path: the automatic icon shows.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    gone = "/gone/P"
    old = add(library_db, record(f"{gone}/old.jpg", gone))[f"{gone}/old.jpg"]
    trip = _save(library_db, "Trip", [_picture(library_db, old)])
    with db.transaction(library_db):  # designated while its Source was still in sources.xml
        library_db.execute(
            "UPDATE album SET poster_picture_id = ? WHERE public_id = ?", (old, trip)
        )

    run = _run(kodi, trip, CANCEL)

    assert (_poster(run.window), _labels(run.window, MEMBERS)) == (AUTO_POSTER, ["old.jpg"])


def test_other_actions_leave_the_window_as_it_is(kodi: fakekodi.State) -> None:
    """Actions the manager does not handle (here OK as an action) neither close nor change it.

    Args:
        kodi: The fake Kodi state.
    """
    _run(kodi, None, fakekodi.press(xbmcgui.ACTION_SELECT_ITEM), CANCEL)

    assert kodi.dialog_calls == []


# --- the Folders/Files tab -------------------------------------------------------------------


def test_top_level_lists_the_source_roots_with_registered_pictures_and_their_counts(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Only Sources holding registered files are listed; counts include every folder below.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg", "2024/x.jpg", "2024/05/y.mp4", name="Seoul")
    make_source({"unregistered.jpg": b"x"}, name="Busan")
    _pictures(library_db, make_source, "b.jpg", name="Jeju")

    run = _run(kodi, None, CANCEL)

    assert _rows(run.window, SOURCE) == [
        ("Jeju", "1 items", "DefaultFolder.png"),
        ("Seoul", "3 items", "DefaultFolder.png"),
    ]
    assert _path(run.window) == SOURCES_TEXT


def test_folder_lists_the_parent_entry_its_subfolders_then_its_own_files(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """OK on a folder opens it: ``..``, subfolders with counts, then its files; the path shows.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "b.jpg", "2024/x.jpg", "a.mp4", "10/z.jpg")
    seen: list[object] = []

    _run(
        kodi,
        None,
        _open(0),
        _note(seen, lambda w: (_rows(w, SOURCE), _path(w))),
        _open(2),
        _note(seen, lambda w: (_rows(w, SOURCE), _path(w))),
        CANCEL,
    )

    assert seen == [
        (
            [
                ("..", "", "DefaultFolderBack.png"),
                ("10", "1 items", "DefaultFolder.png"),
                ("2024", "1 items", "DefaultFolder.png"),
                ("a.mp4", "", "DefaultVideo.png"),
                ("b.jpg", "", "DefaultPicture.png"),
            ],
            root,
        ),
        (
            [("..", "", "DefaultFolderBack.png"), ("x.jpg", "", "DefaultPicture.png")],
            f"{root}/2024",
        ),
    ]


def test_folder_without_its_own_pictures_counts_those_below_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder holding only subfolders shows their total; it is listed with no file of its own.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "2024/05/a.jpg", "2024/06/b.jpg", "2024/06/c.jpg")
    seen: list[object] = []

    _run(kodi, None, _open(0), _note(seen, lambda w: _rows(w, SOURCE)), CANCEL)

    assert seen == [[("..", "", "DefaultFolderBack.png"), ("2024", "3 items", "DefaultFolder.png")]]


def test_nested_source_is_at_the_top_and_inside_the_outer_source_counting_files_once(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A Source inside another is a root and a folder of it; its file counts once (PRD §4.1).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    outer = str(make_source({}, name="N").local_dir)
    inner = str(make_source({}, name="N/Trip").local_dir)
    add_records(
        library_db,
        record(f"{outer}/a.jpg", outer),
        record(f"{outer}/Trip/x.jpg", outer),
        record(f"{inner}/x.jpg", inner),
    )
    seen: list[object] = []

    run = _run(kodi, None, _note(seen, lambda w: _rows(w, SOURCE)), _open(0), CANCEL)

    assert seen == [
        [("N", "2 items", "DefaultFolder.png"), ("Trip", "1 items", "DefaultFolder.png")]
    ]
    assert _rows(run.window, SOURCE) == [
        ("..", "", "DefaultFolderBack.png"),
        ("Trip", "1 items", "DefaultFolder.png"),
        ("a.jpg", "", "DefaultPicture.png"),
    ]


def test_path_of_a_share_folder_shows_without_credentials(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The current path of an ``smb://user:pw@`` Source carries no credentials.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, kind="smb", name="pics")
    add(library_db, record("smb://nas/pics/2024/a.jpg", "smb://nas/pics"))

    run = _run(kodi, None, _open(0), _open(1), CANCEL)

    assert _path(run.window) == "smb://nas/pics/2024"


def test_path_bar_names_the_list_where_there_is_no_path(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """At the top level the bar says "Picture Sources", on ``Albums`` "User Albums" (T177).

    Inside a folder it shows the folder's path; going up or back to ``Folders/Files`` at the top
    level brings "Picture Sources" back.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "2024/x.jpg")
    empty_standard_album(library_db, "A")
    seen: list[object] = []
    look = _note(seen, _path)

    _run(
        kodi, None, look, _open(0), look, BACK, look, ALBUMS_TAB, look, FOLDERS_TAB, look, CANCEL,
    )  # fmt: skip

    assert seen == [SOURCES_TEXT, root, SOURCES_TEXT, ALBUMS_TEXT, SOURCES_TEXT]


def test_opening_a_folder_and_going_up_replaces_the_path(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Each listing replaces the path bar's text: the fade label never cycles through old paths.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "여행/x.jpg", name="사진")
    seen: list[object] = []
    look = _note(seen, _path_labels)

    _run(kodi, None, _open(0), look, _open(1), look, BACK, look, CANCEL)

    assert seen == [[root], [f"{root}/여행"], [root]]


def test_no_registered_source_shows_an_empty_panel_with_the_focus_on_the_tab(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Without registered pictures the panel is empty and the ``Folders/Files`` tab has focus.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({"a.jpg": b"x"})
    focus: list[object] = []

    run = _run(kodi, None, _note(focus, lambda w: w.getFocusId()), SPACE, ADD, CANCEL)

    assert focus == [common.STANDARD_FOLDERS_TAB]
    assert (_labels(run.window, SOURCE), _labels(run.window, MEMBERS)) == ([], [])
    assert kodi.dialog_calls == []


def test_parent_entry_goes_up_one_folder(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """OK on ``..`` lists the parent folder, then the top level.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "2024/x.jpg")
    seen: list[object] = []
    look = _note(seen, lambda w: (_labels(w, SOURCE), _path(w)))

    _run(kodi, None, _open(0), _open(1), _open(0), look, _open(0), look, CANCEL)

    assert seen == [(["..", "2024"], root), (["pics1"], SOURCES_TEXT)]


def test_back_on_the_source_panel_goes_up_then_cancels_at_the_top(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Back lists the parent folder; at the top level it is ``Cancel`` (no change: just closes).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "2024/x.jpg")
    seen: list[object] = []
    look = _note(seen, lambda w: _path(w))

    run = _run(kodi, None, _open(0), _open(1), look, BACK, look, BACK, look, BACK)

    assert seen == [f"{root}/2024", root, SOURCES_TEXT]
    assert (run.saved, kodi.dialog_calls) == (False, [])


@pytest.mark.parametrize("key", [xbmcgui.ACTION_NAV_BACK, xbmcgui.ACTION_PREVIOUS_MENU])
def test_back_outside_the_source_panel_is_cancel_even_in_a_folder(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, key: int
) -> None:
    """With the focus on the album panel, back closes even while the source panel is in a folder.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        key: The back action.
    """
    _pictures(library_db, make_source, "2024/x.jpg")

    run = _run(kodi, None, _open(0), _at(MEMBERS, 0), fakekodi.press(key))

    assert (run.saved, kodi.dialog_calls) == (False, [])


def test_back_from_a_nested_source_opened_at_the_top_returns_to_the_top(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Going up retraces the way in: a nested Source opened at the top goes back to the top.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    outer = str(make_source({}, name="N").local_dir)
    inner = str(make_source({}, name="N/Trip").local_dir)
    add_records(library_db, record(f"{outer}/Trip/x.jpg", outer), record(f"{inner}/x.jpg", inner))
    seen: list[object] = []

    _run(kodi, None, _open(1), BACK, _note(seen, lambda w: _labels(w, SOURCE)), CANCEL)

    assert seen == [["N", "Trip"]]


def test_folder_counts_have_thousands_separators(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A large count is shown as ``1,234 items``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, *(f"{n:04}.jpg" for n in range(1234)))

    run = _run(kodi, None, CANCEL)

    assert _rows(run.window, SOURCE) == [("pics1", "1,234 items", "DefaultFolder.png")]


# --- the source list keeps the focus as it is listed again (T180) -----------------------------
# A list Kodi finds empty while it has the focus loses it for good (Control 51 "has been asked to
# focus, but it can't"), and the next key only focuses it again. Kodi may run a frame at each
# GUI-locked call, as building an item, so the list must never be empty between two such calls.


def test_keyboard_ok_on_a_folder_opens_it_and_the_source_list_keeps_the_focus(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The window opens with the source list focused on ``pics1``: OK opens it, focus kept.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "2024/x.jpg")
    seen: list[object] = []

    _run(kodi, None, OK_KEY, _note(seen, lambda w: (_focus(w), _path(w))), CANCEL)

    assert seen == [(SOURCE, root)]


def test_keyboard_ok_right_after_opening_a_folder_opens_the_next_one(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """OK opens ``pics1``; the cursor moved down to ``2024``, the next OK opens it at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "2024/x.jpg")
    seen: list[object] = []

    _run(kodi, None, OK_KEY, _move(SOURCE, 1), OK_KEY, _note(seen, _path), CANCEL)

    assert seen == [f"{root}/2024"]


@pytest.mark.parametrize("up", [OK_KEY, BACK], ids=["ok-on-parent", "back"])
def test_going_up_keeps_the_focus_on_the_source_list(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    up: WindowEvent,
) -> None:
    """In ``pics1``, the cursor on ``..``: OK there, or back, lists the top level, focus kept.

    The list is focused at ``..`` by a mouse move first, so only the way up is under test.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        up: How the user goes up.
    """
    _pictures(library_db, make_source, "2024/x.jpg")
    seen: list[object] = []
    look = _note(seen, lambda w: (_focus(w), _path(w)))

    _run(kodi, None, _open(0), _at(SOURCE, 0), up, look, CANCEL)

    assert seen == [(SOURCE, SOURCES_TEXT)]


# --- the Albums tab --------------------------------------------------------------------------


def test_albums_tab_lists_user_albums_but_the_edited_one(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """System albums and the album being edited are not offered; counts are result counts.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    pictures = [_picture(library_db, ids["a.jpg"]), _picture(library_db, ids["b.jpg"])]
    _save(library_db, "Zoo 10", pictures)
    empty_standard_album(library_db, "Zoo 9")
    edited = empty_standard_album(library_db, "Edited")

    run = _run(kodi, edited, ALBUMS_TAB, CANCEL)

    assert _rows(run.window, SOURCE) == [
        ("Zoo 9", "0 items", "DefaultSets.png"),
        ("Zoo 10", "2 items", "DefaultSets.png"),
    ]
    assert _path(run.window) == ALBUMS_TEXT


def test_new_album_is_offered_every_user_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """With nothing being edited yet, every user album is offered.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "B")
    empty_standard_album(library_db, "A")

    run = _run(kodi, None, ALBUMS_TAB, CANCEL)

    assert _labels(run.window, SOURCE) == ["A", "B"]


def test_tabs_show_which_one_is_on_and_switching_keeps_the_folder(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Each tab click turns it on and the other off; back on ``Folders/Files``, the folder stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "2024/x.jpg")
    empty_standard_album(library_db, "A")
    seen: list[object] = []

    def look(window: xbmcgui.WindowXMLDialog) -> object:
        """Note the tab states and the listing.

        Args:
            window: The open window.

        Returns:
            Whether each tab shows on, and the source labels.
        """
        tabs = (common.STANDARD_FOLDERS_TAB, common.STANDARD_ALBUMS_TAB)
        states = [cast(xbmcgui.ControlRadioButton, window.getControl(t)).isSelected() for t in tabs]
        return states, _labels(window, SOURCE)

    run = _run(
        kodi, None, _open(0), ALBUMS_TAB, _note(seen, look), ALBUMS_TAB, _note(seen, look),
        FOLDERS_TAB, _note(seen, look), CANCEL,
    )  # fmt: skip

    assert seen == [
        ([False, True], ["A"]),
        ([False, True], ["A"]),
        ([True, False], ["..", "2024"]),
    ]
    assert _path(run.window) == root


def _tab_property(window: xbmcgui.WindowXMLDialog) -> str:
    """Give the window property the skin reads to send ← and ↑ to the active tab (T177).

    Args:
        window: The window.

    Returns:
        Its value; empty if it is not set.
    """
    return window.getProperty(common.STANDARD_TAB_PROPERTY)


def test_active_tab_is_published_as_a_window_property_for_the_skin(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The property is ``folders`` as the window opens, then follows each tab click.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    empty_standard_album(library_db, "A")
    seen: list[object] = []
    look = _note(seen, _tab_property)

    _run(kodi, None, look, ALBUMS_TAB, look, FOLDERS_TAB, look, CANCEL)

    assert seen == [FOLDERS, ALBUMS, FOLDERS]


def test_opening_a_folder_and_going_up_keep_the_folders_tab_property(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Each listing of ``Folders/Files``, in a folder or back at the top, keeps ``folders``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "2024/x.jpg")
    seen: list[object] = []
    look = _note(seen, _tab_property)

    _run(kodi, None, _open(0), look, _open(1), look, BACK, look, BACK, look, CANCEL)

    assert seen == [FOLDERS, FOLDERS, FOLDERS, FOLDERS]


def test_switching_tabs_clears_the_source_selection(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A selection does not carry over to the other tab: ``→`` then adds the focused item only.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    empty_standard_album(library_db, "A")
    empty_standard_album(library_db, "B")

    run = _run(kodi, None, *_pick(SOURCE, 0), ALBUMS_TAB, _at(SOURCE, 1), ADD, _discard())

    assert _labels(run.window, MEMBERS) == ["B"]
    assert _selected(run.window, SOURCE) == []


def test_albums_tab_shows_no_folder_path_and_back_there_is_cancel(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """With a folder open on ``Folders/Files``, the ``Albums`` tab shows no path; back closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "2024/x.jpg")
    empty_standard_album(library_db, "A")
    seen: list[object] = []

    run = _run(
        kodi, None, _open(0), _open(1), ALBUMS_TAB, _at(SOURCE, 0),
        _note(seen, lambda w: _path(w)), BACK,
    )  # fmt: skip

    assert seen == [ALBUMS_TEXT]
    assert (run.saved, kodi.dialog_calls) == (False, [])


# --- adding: the → button --------------------------------------------------------------------


def test_add_appends_the_selected_items_in_selection_order(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Selected items are added at the end in the order selected; the selection clears.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg", "b.jpg", "2024/x.jpg")
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _open(0),
        *_pick(SOURCE, 3, 1, 2),
        ADD,
        _note(seen, lambda w: _selected(w, SOURCE)),
        *_pick(SOURCE, 2),
        _at(MEMBERS, 0),
        ADD,
        _discard(),
    )

    assert seen == [[]]
    assert _rows(run.window, MEMBERS) == [
        ("b.jpg", "", "DefaultPicture.png"),
        ("2024", "1 items", "DefaultFolder.png"),
        ("a.jpg", "", "DefaultPicture.png"),
    ]
    assert _notices(kodi) == ["Already in the album, not added: 1"]


def test_add_without_a_selection_adds_the_focused_item(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """With nothing selected, ``→`` adds the focused item; a top-level Source is a folder.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")

    run = _run(kodi, None, _at(SOURCE, 0), ADD, SAVE)

    assert _rows(run.window, MEMBERS) == [("pics1", "1 items", "DefaultFolder.png")]
    root = str(kodi.sources[0].local_dir)
    assert _stored(library_db, _new_album(library_db))[2] == [Folder(root)]


def test_add_acts_on_the_selection_not_on_a_different_cursor_item(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``a.jpg`` selected, the cursor moved on to ``b.jpg``: ``→`` adds ``a.jpg`` only (T176).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg", "b.jpg")

    run = _run(kodi, None, _open(0), *_pick(SOURCE, 1), _at(SOURCE, 2), ADD, _discard())

    assert _labels(run.window, MEMBERS) == ["a.jpg"]


def test_adding_the_same_items_again_skips_them_and_says_how_many(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Members already in the album are skipped; the notice counts them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg", "b.jpg", "c.jpg")
    pick = [*_pick(SOURCE, 1, 2), ADD]

    run = _run(kodi, None, _open(0), *pick, *_pick(SOURCE, 3, 2, 1), ADD, _discard())

    assert _labels(run.window, MEMBERS) == ["a.jpg", "b.jpg", "c.jpg"]
    assert _notices(kodi) == ["Already in the album, not added: 2"]


def test_the_same_file_through_a_nested_source_is_already_in_the_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A file reached through the outer and the nested Source is one member (PRD §7.2).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    outer = str(make_source({}, name="N").local_dir)
    inner = str(make_source({}, name="N/Trip").local_dir)
    add_records(library_db, record(f"{outer}/Trip/x.jpg", outer), record(f"{inner}/x.jpg", inner))
    up_then_into_n = [_open(0), _open(0)]

    run = _run(
        kodi, None, _open(1), _at(SOURCE, 1), ADD, *up_then_into_n, _open(1), _at(SOURCE, 1), ADD,
        _discard(),
    )  # fmt: skip

    assert _labels(run.window, MEMBERS) == ["x.jpg"]
    assert _notices(kodi) == ["Already in the album, not added: 1"]


def test_a_member_stored_as_another_record_of_the_file_is_already_in_the_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A picture member is the file, whichever of its records the album stored (PRD §7.2).

    The album stores the nested Source's record; the panel offers the outer one (smaller ID, the
    representative).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    outer = str(make_source({}, name="N").local_dir)
    inner = str(make_source({}, name="N/Trip").local_dir)
    _, nested = add_records(
        library_db, record(f"{outer}/Trip/x.jpg", outer), record(f"{inner}/x.jpg", inner)
    )
    trip = _save(library_db, "Trip", [Picture(nested, f"{outer}/Trip/x.jpg")])

    run = _run(kodi, trip, _open(1), _at(SOURCE, 1), ADD, CANCEL)

    assert _labels(run.window, MEMBERS) == ["x.jpg"]
    assert _notices(kodi) == ["Already in the album, not added: 1"]


def test_add_of_albums_from_the_albums_tab(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Albums are added like files and folders, and saved as album members.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    a = empty_standard_album(library_db, "A")
    b = empty_standard_album(library_db, "B")

    run = _run(kodi, None, ALBUMS_TAB, *_pick(SOURCE, 1, 0), ADD, SAVE)

    assert _rows(run.window, MEMBERS) == [
        ("B", "0 items", "DefaultSets.png"),
        ("A", "0 items", "DefaultSets.png"),
    ]
    stored = _stored(library_db, _new_album(library_db))[2]
    assert stored == [MemberAlbum(_album_id(library_db, b)), MemberAlbum(_album_id(library_db, a))]


def test_parent_entry_is_never_selected_or_added(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``..`` cannot be selected, and ``→`` on it adds nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    kodi.script_dialog("contextmenu", 0)
    seen: list[object] = []
    look = _note(seen, lambda w: _selected(w, SOURCE))

    run = _run(
        kodi, None, _open(0), *_pick(SOURCE, 0), look, _at(SOURCE, 0), MENU, look, ADD, CANCEL
    )

    assert seen == [[], []]
    assert _labels(run.window, MEMBERS) == []
    assert [call.method for call in kodi.dialog_calls] == ["contextmenu"]


def test_items_deleted_since_they_were_listed_are_not_added(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``→`` checks the items are still registered (``check_members``) and adds only those.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    gone = _do(lambda: _delete_picture(library_db, ids["a.jpg"]))

    run = _run(kodi, None, _open(0), *_pick(SOURCE, 1, 2), gone, ADD, _discard())

    assert _labels(run.window, MEMBERS) == ["b.jpg"]
    assert _notices(kodi) == ["Not in the library, not added: 1"]


# --- selection (research R14) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "action_id",
    [xbmcgui.ACTION_HIGHLIGHT_ITEM, xbmcgui.ACTION_PAUSE, xbmcgui.REMOTE_0],
    ids=["highlight", "space", "remote-0"],
)
@pytest.mark.parametrize("panel", [SOURCE, MEMBERS], ids=["source", "members"])
def test_toggle_keys_select_and_deselect_on_both_panels(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    action_id: int,
    panel: int,
) -> None:
    """Each toggle key selects the focused item of either panel; pressed again, deselects it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        action_id: The toggle action.
        panel: The list.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    pictures = [_picture(library_db, ids["a.jpg"]), _picture(library_db, ids["b.jpg"])]
    trip = _save(library_db, "Trip", pictures)
    toggle = fakekodi.press(action_id)
    seen: list[object] = []
    look = _note(seen, lambda w: _selected(w, panel))
    first, second = (1, 2) if panel == SOURCE else (0, 1)

    _run(
        kodi, trip, _open(0), _at(panel, second), toggle, _at(panel, first), toggle, look,
        _at(panel, second), toggle, look, CANCEL,
    )  # fmt: skip

    assert seen == [["a.jpg", "b.jpg"], ["a.jpg"]]


def test_toggle_key_on_a_button_selects_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Space with a button focused does not touch either list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")

    def focus_save(window: xbmcgui.WindowXMLDialog) -> None:
        """Move to Save without clicking it.

        Args:
            window: The open window.
        """
        window.setFocusId(common.STANDARD_OK)

    run = _run(kodi, None, focus_save, SPACE, MENU, CANCEL)

    assert (_selected(run.window, SOURCE), kodi.dialog_calls) == ([], [])


@pytest.mark.parametrize(("answer", "selected"), [(0, ["pics1"]), (-1, [])])
def test_source_context_menu_offers_select_deselect(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    answer: int,
    selected: list[str],
) -> None:
    """The source panel menu has "Select/Deselect" only; picking it toggles, back does not.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        answer: The menu answer.
        selected: The labels shown selected afterwards.
    """
    _pictures(library_db, make_source, "a.jpg")
    kodi.script_dialog("contextmenu", answer)

    run = _run(kodi, None, _at(SOURCE, 0), MENU, CANCEL)

    assert _calls(kodi, "contextmenu") == [{"list": ["Select/Deselect"]}]
    assert _selected(run.window, SOURCE) == selected


# --- removing members ------------------------------------------------------------------------


def _three(conn: sqlite3.Connection, make_source: SourceBuilder) -> tuple[str, dict[str, int]]:
    """Save an album ``Trip`` of ``a.jpg``, ``b.jpg``, ``c.jpg``.

    Args:
        conn: A library connection.
        make_source: The Source builder.

    Returns:
        Its public ID and the record IDs by file name.
    """
    _, ids = _pictures(conn, make_source, "a.jpg", "b.jpg", "c.jpg")
    members: list[Member] = [_picture(conn, ids[f]) for f in ("a.jpg", "b.jpg", "c.jpg")]
    return _save(conn, "Trip", members), ids


def test_delete_removes_the_selected_members(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``Delete`` takes the selected members out; the rest keep their order and are saved.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, ids = _three(library_db, make_source)

    run = _run(kodi, trip, *_pick(MEMBERS, 2, 0), REMOVE, SAVE)

    assert (_labels(run.window, MEMBERS), _selected(run.window, MEMBERS)) == (["b.jpg"], [])
    assert _stored(library_db, trip)[2] == [_picture(library_db, ids["b.jpg"])]
    assert run.saved is True


def test_delete_without_a_selection_removes_the_focused_member(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """With nothing selected, ``Delete`` removes the focused member.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _ = _three(library_db, make_source)

    run = _run(kodi, trip, _at(MEMBERS, 1), REMOVE, _discard())

    assert _labels(run.window, MEMBERS) == ["a.jpg", "c.jpg"]


def _menu_remove(window: xbmcgui.WindowXMLDialog) -> None:
    """Pick "Remove" in the album panel's context menu.

    Args:
        window: The open window.
    """
    fakekodi.state.script_dialog("contextmenu", 1)
    MENU(window)


@pytest.mark.parametrize(
    "remove", [REMOVE, DELETE_KEY, _menu_remove], ids=["delete-button", "delete-key", "menu"]
)
def test_removal_acts_on_the_selection_not_on_a_different_cursor_member(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    remove: WindowEvent,
) -> None:
    """``a.jpg`` selected, the cursor moved on to ``c.jpg``: only ``a.jpg`` goes (T176).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        remove: How the user removes.
    """
    trip, _ = _three(library_db, make_source)

    run = _run(kodi, trip, *_pick(MEMBERS, 0), _at(MEMBERS, 2), remove, _discard())

    assert _labels(run.window, MEMBERS) == ["b.jpg", "c.jpg"]


def test_focus_stays_in_place_after_removing_the_last_member(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Removing the last member moves the focus to the new last one, not to the top.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _ = _three(library_db, make_source)
    seen: list[object] = []
    look = _note(seen, lambda w: _control_list(w, MEMBERS).getSelectedPosition())

    _run(kodi, trip, _at(MEMBERS, 2), REMOVE, look, _discard())

    assert seen == [1]


# The album panel is listed again after a removal. While it had the focus it keeps it, at the same
# position; only once it is empty does the focus go to the source panel, or to its first tab if
# that is empty too. The Delete button keeps the focus it has (T180).


@pytest.mark.parametrize("remove", [DELETE_KEY, _menu_remove], ids=["delete-key", "menu"])
@pytest.mark.parametrize(("position", "after"), [(1, 1), (2, 1)], ids=["middle", "last"])
def test_removing_from_the_album_panel_keeps_its_focus_at_the_same_position(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    remove: WindowEvent,
    position: int,
    after: int,
) -> None:
    """The focused member goes; the album panel keeps the focus on the next (or new last) one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        remove: How the user removes.
        position: The focused member's position.
        after: The position focused afterwards.
    """
    trip, _ = _three(library_db, make_source)
    seen: list[object] = []
    look = _note(seen, lambda w: (_focus(w), _control_list(w, MEMBERS).getSelectedPosition()))

    _run(kodi, trip, _at(MEMBERS, position), remove, look, _discard())

    assert seen == [(MEMBERS, after)]


@pytest.mark.parametrize("remove", [DELETE_KEY, _menu_remove], ids=["delete-key", "menu"])
def test_removing_every_member_from_the_album_panel_moves_the_focus_to_the_source_panel(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    remove: WindowEvent,
) -> None:
    """All three members selected and removed: the album panel is empty, the source panel focused.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        remove: How the user removes.
    """
    trip, _ = _three(library_db, make_source)
    seen: list[object] = []
    look = _note(seen, lambda w: (_focus(w), _labels(w, MEMBERS)))

    _run(kodi, trip, *_pick(MEMBERS, 0, 1, 2), remove, look, _discard())

    assert seen == [(SOURCE, [])]


def test_emptying_the_album_panel_with_an_empty_source_panel_focuses_the_folders_tab(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The only member's Source left ``sources.xml``: the source panel is empty, so the tab.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    gone = "/gone/P"
    old = add(library_db, record(f"{gone}/old.jpg", gone))[f"{gone}/old.jpg"]
    trip = _save(library_db, "Trip", [_picture(library_db, old)])
    seen: list[object] = []
    look = _note(seen, lambda w: (_focus(w), _labels(w, SOURCE), _labels(w, MEMBERS)))

    _run(kodi, trip, _at(MEMBERS, 0), DELETE_KEY, look, _discard())

    assert seen == [(common.STANDARD_FOLDERS_TAB, [], [])]


def test_emptying_the_album_panel_with_the_delete_button_keeps_the_focus_on_the_button(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """All three members selected, then ``Delete`` clicked: the focus stays on ``Delete``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _ = _three(library_db, make_source)
    seen: list[object] = []

    _run(kodi, trip, *_pick(MEMBERS, 0, 1, 2), REMOVE, _note(seen, _focus), _discard())

    assert seen == [common.STANDARD_REMOVE]


@pytest.mark.parametrize(
    ("answer", "members", "selected"),
    [
        (1, ["a.jpg", "c.jpg"], []),
        (0, ["a.jpg", "b.jpg", "c.jpg"], ["b.jpg"]),
        (-1, ["a.jpg", "b.jpg", "c.jpg"], []),
    ],
    ids=["remove", "select", "back"],
)
def test_member_context_menu_offers_select_deselect_and_remove(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    answer: int,
    members: list[str],
    selected: list[str],
) -> None:
    """The album panel menu has "Select/Deselect" and "Remove".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        answer: The menu answer.
        members: The member labels afterwards.
        selected: The members shown selected afterwards.
    """
    trip, _ = _three(library_db, make_source)
    kodi.script_dialog("contextmenu", answer)

    run = _run(kodi, trip, _at(MEMBERS, 1), MENU, _discard() if answer == 1 else CANCEL)

    assert _calls(kodi, "contextmenu") == [{"list": ["Select/Deselect", "Remove"]}]
    assert (_labels(run.window, MEMBERS), _selected(run.window, MEMBERS)) == (members, selected)


def test_delete_key_on_the_album_panel_removes_the_selected_members(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The Delete key does what ``Delete`` does: the selected members go, the rest are saved.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, ids = _three(library_db, make_source)

    run = _run(kodi, trip, *_pick(MEMBERS, 2, 0), DELETE_KEY, SAVE)

    assert (_labels(run.window, MEMBERS), _selected(run.window, MEMBERS)) == (["b.jpg"], [])
    assert _stored(library_db, trip)[2] == [_picture(library_db, ids["b.jpg"])]


def test_delete_key_without_a_selection_removes_the_focused_member(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """With nothing selected, the Delete key removes the focused member.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _ = _three(library_db, make_source)

    run = _run(kodi, trip, _at(MEMBERS, 1), DELETE_KEY, _discard())

    assert _labels(run.window, MEMBERS) == ["a.jpg", "c.jpg"]


@pytest.mark.parametrize(
    "control_id",
    [
        SOURCE,
        common.STANDARD_NAME,
        common.STANDARD_POSTER_CHANGE,
        common.STANDARD_ADD,
        common.STANDARD_REMOVE,
        common.STANDARD_OK,
    ],
    ids=["source", "name", "poster", "add", "remove", "ok"],
)
def test_delete_key_outside_the_album_panel_removes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    control_id: int,
) -> None:
    """With the focus off the album panel the Delete key does nothing, even with members selected.

    Cancel then closes without asking: nothing changed.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        control_id: The focused control.
    """
    trip, _ = _three(library_db, make_source)

    def focus(window: xbmcgui.WindowXMLDialog) -> None:
        """Move the focus without clicking.

        Args:
            window: The open window.
        """
        window.setFocusId(control_id)

    run = _run(kodi, trip, *_pick(MEMBERS, 0), focus, DELETE_KEY, CANCEL)

    assert _labels(run.window, MEMBERS) == ["a.jpg", "b.jpg", "c.jpg"]
    assert (_calls(kodi, "yesno"), run.saved) == ([], False)


def test_delete_key_on_an_empty_album_panel_does_nothing(kodi: fakekodi.State) -> None:
    """The Delete key on a new album's empty panel changes nothing: Cancel closes without asking.

    Args:
        kodi: The fake Kodi state.
    """

    def focus_members(window: xbmcgui.WindowXMLDialog) -> None:
        """Move the focus to the empty album panel.

        Args:
            window: The open window.
        """
        window.setFocusId(MEMBERS)

    run = _run(kodi, None, focus_members, DELETE_KEY, CANCEL)

    assert (_labels(run.window, MEMBERS), kodi.dialog_calls) == ([], [])


# --- the poster ------------------------------------------------------------------------------


def test_change_offers_auto_then_the_members_images_expanded_and_saves_the_pick(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The poster lists "Auto (first picture)" and the images of the members as edited.

    Folder pictures come in path order, each file once; videos are left out.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "a.jpg", "c.mp4", "2024/x.jpg", "2024/05/y.jpg")
    seen: list[object] = []
    picker = [_note(seen, _picker_rows), _note(seen, _picker_cursor), *_choose(1)]

    run = _run(kodi, None, _open(0), *_pick(SOURCE, 1, 3, 2), ADD, CHANGE, *picker, SAVE)

    assert seen == [
        [
            ("Auto (first picture)", AUTO_POSTER),
            ("y.jpg", f"{root}/2024/05/y.jpg"),
            ("x.jpg", f"{root}/2024/x.jpg"),
            ("a.jpg", f"{root}/a.jpg"),
        ],
        0,
    ]
    assert _calls(kodi, "select") == []
    assert _poster(run.window) == f"{root}/2024/05/y.jpg"
    assert _stored(library_db, _new_album(library_db))[1] == ids["2024/05/y.jpg"]


def test_change_preselects_the_poster_and_auto_clears_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The designated poster is preselected; picking "Auto (first picture)" saves none.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    pictures: list[Member] = [_picture(library_db, ids[f]) for f in ("a.jpg", "b.jpg")]
    trip = _save(library_db, "Trip", pictures, poster=ids["b.jpg"])
    seen: list[object] = []

    run = _run(kodi, trip, CHANGE, _note(seen, _picker_cursor), *_choose(0), SAVE)

    assert seen == [2]
    assert (_poster(run.window), _stored(library_db, trip)[1]) == (AUTO_POSTER, None)


def test_change_of_an_empty_album_offers_auto_only_and_cancel_keeps_the_poster(
    kodi: fakekodi.State,
) -> None:
    """Without members only "Auto (first picture)" is offered; cancel is no change.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    run = _run(kodi, None, CHANGE, _note(seen, _picker_rows), PICKER_CANCEL, CANCEL)

    assert seen == [[("Auto (first picture)", AUTO_POSTER)]]
    assert (run.saved, _poster(run.window)) == (False, AUTO_POSTER)


@pytest.mark.parametrize("leave", [PICKER_CANCEL, BACK], ids=["cancel", "back"])
def test_leaving_the_picker_without_a_choice_keeps_the_designated_poster(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    leave: WindowEvent,
) -> None:
    """Cancel or back in the picker, even on another row, changes nothing: Cancel asks nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        leave: How the user leaves the picker.
    """
    root, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    pictures: list[Member] = [_picture(library_db, ids[f]) for f in ("a.jpg", "b.jpg")]
    trip = _save(library_db, "Trip", pictures, poster=ids["b.jpg"])
    seen: list[object] = []

    picker = [_move(common.POSTER_LIST, 1), leave]
    run = _run(kodi, trip, CHANGE, *picker, _note(seen, _poster), CANCEL)

    assert (seen, _calls(kodi, "yesno")) == ([f"{root}/b.jpg"], [])
    assert (run.saved, _stored(library_db, trip)[1]) == (False, ids["b.jpg"])


def test_poster_choices_on_a_share_show_without_credentials(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A picture on ``smb://user:pw@`` is previewed by its path without credentials (III).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    make_source({}, kind="smb", name="pics")
    ids = add(library_db, record("smb://nas/pics/가족/a.jpg", "smb://nas/pics"))
    trip = _save(library_db, "Trip", [_picture(library_db, ids["smb://nas/pics/가족/a.jpg"])])
    seen: list[object] = []

    _run(kodi, trip, CHANGE, _note(seen, _picker_rows), PICKER_CANCEL, CANCEL)

    assert seen == [[("Auto (first picture)", AUTO_POSTER), ("a.jpg", "smb://nas/pics/가족/a.jpg")]]


def _with_poster(
    conn: sqlite3.Connection, make_source: SourceBuilder
) -> tuple[str, str, dict[str, int]]:
    """Save Trip of ``a.jpg``, ``b.jpg`` and folder ``f`` (``f/x.jpg``) with ``b.jpg`` as poster.

    Args:
        conn: A library connection.
        make_source: The Source builder.

    Returns:
        Trip's public ID, the Source root and the record IDs by relative path.
    """
    root, ids = _pictures(conn, make_source, "a.jpg", "b.jpg", "f/x.jpg")
    members: list[Member] = [_picture(conn, ids["a.jpg"]), _picture(conn, ids["b.jpg"])]
    return _save(conn, "Trip", [*members, Folder(f"{root}/f")], ids["b.jpg"]), root, ids


def test_removing_the_posters_member_shows_auto_at_once_and_saves_none(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Once no member reaches the poster, the window shows "Auto (first picture)" and saves it.

    The poster then preselects "Auto (first picture)": the edit holds no poster.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _, ids = _with_poster(library_db, make_source)
    seen: list[object] = []
    look = [_note(seen, _poster), CHANGE, _note(seen, _picker_cursor), PICKER_CANCEL]

    run = _run(kodi, trip, _at(MEMBERS, 1), REMOVE, *look, SAVE)

    assert seen == [AUTO_POSTER, 0]
    assert (run.saved, _stored(library_db, trip)[1]) == (True, None)


def test_removing_the_posters_member_of_a_new_album_shows_auto(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A new album: ``b`` picked as poster, then removed, shows "Auto (first picture)".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, _ = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    seen: list[object] = []
    look = _note(seen, _poster)

    picked = [_open(0), *_pick(SOURCE, 1, 2), ADD, CHANGE, *_choose(2)]

    _run(kodi, None, *picked, look, _at(MEMBERS, 1), REMOVE, look, _discard())

    assert seen == [f"{root}/b.jpg", AUTO_POSTER]


@pytest.mark.parametrize(
    ("position", "poster"), [(0, "b.jpg"), (2, "b.jpg"), (1, "f/x.jpg")], ids=["a", "f", "b"]
)
def test_removing_a_member_that_does_not_reach_the_poster_keeps_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    position: int,
    poster: str,
) -> None:
    """Removing ``a``, or folder ``f`` with poster ``b``, or ``b`` with poster ``f/x``, keeps it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        position: The removed member (``a``, ``b``, folder ``f``).
        poster: The designated poster, by relative path.
    """
    trip, root, ids = _with_poster(library_db, make_source)
    members = _stored(library_db, trip)[2]
    albums.save_standard(library_db, trip, "Trip", ids[poster], members)
    seen: list[object] = []

    run = _run(kodi, trip, _at(MEMBERS, position), REMOVE, _note(seen, _poster), SAVE)

    assert seen == [f"{root}/{poster}"]
    assert (run.saved, _stored(library_db, trip)[1]) == (True, ids[poster])


def test_removing_the_folder_holding_the_poster_shows_auto(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Poster ``f/x`` reached only through folder ``f``: removing ``f`` shows and saves none.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _, ids = _with_poster(library_db, make_source)
    albums.save_standard(library_db, trip, "Trip", ids["f/x.jpg"], _stored(library_db, trip)[2])
    seen: list[object] = []

    run = _run(kodi, trip, _at(MEMBERS, 2), REMOVE, _note(seen, _poster), SAVE)

    assert (seen, _stored(library_db, trip)[1]) == ([AUTO_POSTER], None)
    assert run.saved is True


def test_adding_then_removing_a_member_with_a_poster_is_no_change(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The Source root added and removed again leaves the poster ``b``: Cancel asks nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, root, _ = _with_poster(library_db, make_source)
    seen: list[object] = []

    run = _run(
        kodi, trip, _at(SOURCE, 0), ADD, _at(MEMBERS, 3), REMOVE, _note(seen, _poster), CANCEL
    )

    assert (run.saved, _calls(kodi, "yesno"), seen) == (False, [], [f"{root}/b.jpg"])


def test_removing_a_member_of_an_album_deleted_meanwhile_is_reported_and_closes(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """With a poster designated, a removal reads the album, which is gone: the window closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _, _ = _with_poster(library_db, make_source)
    gone = _do(lambda: albums.delete_albums(library_db, [trip]))

    run = _run(kodi, trip, gone, _at(MEMBERS, 0), REMOVE)

    assert (run.saved, _notices(kodi)) == (False, ["This album no longer exists."])


# --- the name --------------------------------------------------------------------------------


def test_name_opens_the_keyboard_on_the_current_name_and_saves_what_was_typed(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """OK on the name opens the keyboard; the typed name shows and is saved.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    kodi.script_dialog("input", "가족 여행")

    run = _run(kodi, None, NAME, _at(SOURCE, 0), ADD, SAVE)

    assert [(c["heading"], c["defaultt"]) for c in _calls(kodi, "input")] == [
        ("Album name", "New Album")
    ]
    assert _label(run.window, common.STANDARD_NAME) == "가족 여행"
    assert _user_albums(library_db) == ["가족 여행"]


def test_keyboard_cancel_keeps_the_name(kodi: fakekodi.State) -> None:
    """Back in the keyboard (Kodi returns an empty text) changes nothing.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.script_dialog("input", "")

    run = _run(kodi, None, NAME, CANCEL)

    assert (_label(run.window, common.STANDARD_NAME), run.saved) == ("New Album", False)
    assert [call.method for call in kodi.dialog_calls] == ["input"]


# --- Save: validation and saving -------------------------------------------------------------


def test_window_leaves_the_save_button_the_skins_save_label(kodi: fakekodi.State) -> None:
    """The Python never relabels the Save button (T225): Kodi shows the skin's ``Save``.

    The XML test pins the skin's label; the fake builds controls without it, so a label the
    Python never set reads empty, at opening and after a refused Save alike.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    def save_label(window: xbmcgui.WindowXMLDialog) -> str:
        """Give the Save button's label.

        Args:
            window: The open window.

        Returns:
            The label.
        """
        return _label(window, common.STANDARD_OK)

    _run(kodi, None, _note(seen, save_label), SAVE, _note(seen, save_label), CANCEL)

    assert seen == ["", ""]


def test_save_saves_a_new_album_as_a_write_job_and_closes(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Save saves through an ``album_edit`` job, says so, signals widgets and returns True.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    before = xbmcgui.Window(10000).getProperty(VERSION)

    run = _run(kodi, None, _open(0), *_pick(SOURCE, 2, 1), ADD, SAVE)

    assert run.saved is True
    picked = [_picture(library_db, ids["b.jpg"]), _picture(library_db, ids["a.jpg"])]
    assert _stored(library_db, _new_album(library_db)) == ("New Album", None, picked)
    jobs_run = library_db.execute("SELECT kind, label, status FROM write_job").fetchall()
    assert [tuple(job) for job in jobs_run] == [("album_edit", "Save album", "succeeded")]
    assert _notices(kodi) == [SAVED]
    assert xbmcgui.Window(10000).getProperty(VERSION) not in ("", before)


def test_save_renames_an_album_keeping_its_public_id(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Renaming keeps the public ID (FR-023).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    trip = _save(library_db, "Trip", [_picture(library_db, ids["a.jpg"])])
    kodi.script_dialog("input", "Holiday")

    run = _run(kodi, trip, NAME, SAVE)

    assert run.saved is True
    assert _stored(library_db, trip) == ("Holiday", None, [_picture(library_db, ids["a.jpg"])])


def test_longest_name_is_saved(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A name 40 columns wide (20 CJK characters) is allowed (PRD §7.5).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    kodi.script_dialog("input", "가" * 20)

    run = _run(kodi, None, NAME, _at(SOURCE, 0), ADD, SAVE)

    assert (run.saved, _user_albums(library_db)) == (True, ["가" * 20])


@pytest.mark.parametrize(
    ("typed", "notice"),
    [
        ("   ", "Enter an album name."),
        ("A" * 41, "Album names can be at most 40 characters wide (20 for CJK characters)."),
        ("가" * 21, "Album names can be at most 40 characters wide (20 for CJK characters)."),
        ("  trip ", "An album named trip already exists."),
    ],
    ids=["blank", "41-columns", "21-cjk", "duplicate-by-case"],
)
def test_name_errors_keep_the_window_open_and_save_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, typed: str, notice: str
) -> None:
    """A refused name is reported; nothing is saved and the edit goes on.

    The new album holds Trip, so that it is not refused for having no members (T188).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        typed: The name typed.
        notice: The expected notice.
    """
    empty_standard_album(library_db, "Trip")
    kodi.script_dialog("input", typed)

    run = _run(kodi, None, NAME, ALBUMS_TAB, _at(SOURCE, 0), ADD, SAVE, _discard())

    assert (_notices(kodi), run.saved, _user_albums(library_db)) == ([notice], False, ["Trip"])


def test_blank_name_is_refused_before_any_write_job(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The rules that need no library are checked first: no job is queued for them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    kodi.script_dialog("input", "  ")

    _run(kodi, None, NAME, SAVE, _discard())

    assert library_db.execute("SELECT COUNT(*) FROM write_job").fetchone()[0] == 0


def test_cycle_through_two_albums_names_the_albums_and_saves_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Adding A to B, where A holds B, is refused on Save with the albums along the cycle (FR-026).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    b = empty_standard_album(library_db, "B")
    _save(library_db, "A", [MemberAlbum(_album_id(library_db, b))])

    run = _run(kodi, b, ALBUMS_TAB, _at(SOURCE, 0), ADD, SAVE, _discard())

    assert _notices(kodi) == ["An album cannot contain itself. Not saved: B > A > B"]
    assert (run.saved, _stored(library_db, b)) == (False, ("B", None, []))


def test_member_deleted_during_the_edit_is_left_out_and_counted(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A member whose picture was deleted while editing is not saved; the notice counts it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, ids = _three(library_db, make_source)
    gone = _do(lambda: _delete_picture(library_db, ids["b.jpg"]))

    run = _run(kodi, trip, gone, SAVE)

    assert run.saved is True
    expected = [_picture(library_db, ids["a.jpg"]), _picture(library_db, ids["c.jpg"])]
    assert _stored(library_db, trip)[2] == expected
    assert _notices(kodi) == ["Album saved. Deleted items left out: 1"]


def test_album_deleted_during_the_edit_is_reported_and_the_window_closes(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Save on an album deleted meanwhile saves nothing, says why and closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    trip = _save(library_db, "Trip", [_picture(library_db, ids["a.jpg"])])
    gone = _do(lambda: albums.delete_albums(library_db, [trip]))
    kodi.script_dialog("input", "Holiday")

    run = _run(kodi, trip, NAME, gone, SAVE)

    assert (run.saved, _user_albums(library_db)) == (False, [])
    assert _notices(kodi) == ["This album no longer exists."]


def test_poster_change_on_an_album_deleted_meanwhile_is_reported_and_closes(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """The poster candidates of an album deleted meanwhile cannot be read: the window closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    trip = empty_standard_album(library_db, "Trip")
    gone = _do(lambda: albums.delete_albums(library_db, [trip]))

    run = _run(kodi, trip, gone, CHANGE)

    assert (run.saved, _notices(kodi)) == (False, ["This album no longer exists."])
    assert kodi.windows == [run.window]


def test_save_waits_for_a_running_write_job_then_saves(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    other: sqlite3.Connection,
    make_source: SourceBuilder,
) -> None:
    """Behind another task the "Waiting" window shows; the save runs when that task ends.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        other: Another interpreter's connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    running = jobs.enqueue(other, "scan", "Scan", session.session_id())
    assert jobs.try_acquire(other, running, session.session_id())
    session.write_heartbeat(running)

    def finish(timeout: float) -> None:
        """End the other task during the first wait.

        Args:
            timeout: The wait's timeout.
        """
        jobs.finish(other, running, "succeeded")
        session.clear_heartbeat(running)

    kodi.on_wait = finish

    run = _run(kodi, None, _at(SOURCE, 0), ADD, SAVE)

    assert [record.heading for record in kodi.progress] == ["Waiting"]
    assert (run.saved, _user_albums(library_db), _notices(kodi)) == (True, ["New Album"], [SAVED])


def test_cancel_in_the_waiting_window_saves_nothing_and_keeps_editing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    other: sqlite3.Connection,
    make_source: SourceBuilder,
) -> None:
    """Cancelling the wait leaves the window open with the edit; nothing is saved.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        other: Another interpreter's connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")
    running = jobs.enqueue(other, "scan", "Scan", session.session_id())
    assert jobs.try_acquire(other, running, session.session_id())
    session.write_heartbeat(running)
    kodi.cancel_progress_when = lambda updates: True
    kodi.on_wait = lambda timeout: None
    kodi.script_dialog("input", "Trip")

    run = _run(kodi, None, NAME, _at(SOURCE, 0), ADD, SAVE, _discard())

    assert [record.heading for record in kodi.progress] == ["Waiting"]
    assert (run.saved, _user_albums(library_db), _notices(kodi)) == (False, [], [])
    assert _label(run.window, common.STANDARD_NAME) == "Trip"


def test_save_failing_midway_changes_nothing_and_keeps_editing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure after the album row was written rolls the whole save back (FR-052 message).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    trip, ids = _three(library_db, make_source)
    before = _stored(library_db, trip)
    real = album_repo.replace_members

    def fail_after_writing(conn: sqlite3.Connection, album_id: int, edited: list[Member]) -> int:
        """Write the members, then fail as a full disk would.

        Args:
            conn: The job's connection.
            album_id: The album.
            edited: The members.

        Raises:
            sqlite3.OperationalError: Always, after the real write.
        """
        real(conn, album_id, edited)
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(album_repo, "replace_members", fail_after_writing)
    kodi.script_dialog("input", "Holiday")

    run = _run(kodi, trip, NAME, _at(MEMBERS, 0), REMOVE, SAVE, _discard())

    assert (run.saved, _stored(library_db, trip)) == (False, before)
    assert [c["message"] for c in _calls(kodi, "ok")] == [
        "Save album failed: database or disk is full. Try again."
    ]
    assert _notices(kodi) == []


# --- Save with no members (T188) -------------------------------------------------------------


def _ok_messages(kodi: fakekodi.State) -> list[object]:
    """List the texts shown in OK dialogs.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The texts, in order.
    """
    return [args["message"] for args in _calls(kodi, "ok")]


SETTING = pytest.mark.parametrize("setting", [False, True], ids=["setting-off", "setting-on"])


@SETTING
def test_new_album_with_no_members_is_refused_with_an_ok_dialog_and_stays_open(
    kodi: fakekodi.State, library_db: sqlite3.Connection, setting: bool
) -> None:
    """Save on a new album with no members says it is empty; nothing is saved, the edit goes on.

    The scripted Cancel after Save closing the window shows the window stayed open; with the edit
    unchanged it asks nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        setting: The "Delete empty albums automatically" setting.
    """
    kodi.settings["delete_empty_albums"] = setting

    run = _run(kodi, None, SAVE, CANCEL)

    assert [call.method for call in kodi.dialog_calls] == ["ok"]
    assert _ok_messages(kodi) == [EMPTY]
    assert (run.saved, _user_albums(library_db)) == (False, [])


@SETTING
def test_album_edited_to_no_members_is_refused_and_keeps_its_stored_members(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, setting: bool
) -> None:
    """Save on Trip with every member removed says it is empty; the window and library keep theirs.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        setting: The "Delete empty albums automatically" setting.
    """
    trip, ids = _three(library_db, make_source)
    kodi.settings["delete_empty_albums"] = setting
    seen: list[object] = []

    run = _run(
        kodi,
        trip,
        *_pick(MEMBERS, 0, 1, 2),
        REMOVE,
        SAVE,
        _note(seen, lambda window: _labels(window, MEMBERS)),
        _discard(),
    )

    assert (_ok_messages(kodi), _notices(kodi)) == ([EMPTY], [])
    assert [c["message"] for c in _calls(kodi, "yesno")] == ["Discard your changes?"]
    assert (seen, run.saved) == ([[]], False)
    stored = [_picture(library_db, ids[f]) for f in ("a.jpg", "b.jpg", "c.jpg")]
    assert _stored(library_db, trip) == ("Trip", None, stored)


@pytest.mark.parametrize("new", [True, False], ids=["new", "edit"])
def test_album_with_no_members_runs_no_write_job_and_signals_no_widget(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, new: bool
) -> None:
    """The refusal comes before the save: no ``album_edit`` job is queued, the version stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        new: Whether the album is new.
    """
    trip, _ = _three(library_db, make_source)
    before = xbmcgui.Window(10000).getProperty(VERSION)
    # A new album opens with no members: unchanged, Cancel closes it without asking.
    edit = [SAVE, CANCEL] if new else [*_pick(MEMBERS, 0, 1, 2), REMOVE, SAVE, _discard()]

    _run(kodi, None if new else trip, *edit)

    assert _ok_messages(kodi) == [EMPTY]
    assert library_db.execute("SELECT COUNT(*) FROM write_job").fetchone()[0] == 0
    assert xbmcgui.Window(10000).getProperty(VERSION) == before


def test_after_the_empty_album_notice_adding_a_member_saves(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The notice does not stop a later Save: with a member added the album saves as usual.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")

    run = _run(kodi, None, SAVE, _open(0), _at(SOURCE, 1), ADD, SAVE)

    assert (_ok_messages(kodi), _notices(kodi), run.saved) == ([EMPTY], [SAVED], True)
    assert _stored(library_db, _new_album(library_db))[2] == [_picture(library_db, ids["a.jpg"])]


def test_blank_name_and_no_members_reports_the_name_only(kodi: fakekodi.State) -> None:
    """The name is checked first: a blank name is the one thing reported, in a notification.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.script_dialog("input", "  ")

    _run(kodi, None, NAME, SAVE, _discard())

    assert (_notices(kodi), _ok_messages(kodi)) == (["Enter an album name."], [])


@SETTING
def test_album_with_members_saves_without_the_empty_album_notice(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, setting: bool
) -> None:
    """Members left after a removal: Save saves and closes, with no OK dialog.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        setting: The "Delete empty albums automatically" setting.
    """
    trip, _ = _three(library_db, make_source)
    kodi.settings["delete_empty_albums"] = setting

    run = _run(kodi, trip, _at(MEMBERS, 0), REMOVE, SAVE)

    assert (_ok_messages(kodi), _notices(kodi), run.saved) == ([], [SAVED], True)


@pytest.mark.parametrize("closing", [CANCEL, BACK], ids=["cancel", "back"])
def test_leaving_an_album_with_no_members_shows_no_empty_album_notice(
    kodi: fakekodi.State, closing: WindowEvent
) -> None:
    """Cancel or back on a renamed new album with no members asks to discard, nothing more.

    Args:
        kodi: The fake Kodi state.
        closing: How the user leaves.
    """
    kodi.script_dialog("input", "Trip")
    kodi.script_dialog("yesno", True)

    _run(kodi, None, NAME, closing)

    assert [call.method for call in kodi.dialog_calls] == ["input", "yesno"]


# --- Save deletes no album; members all deleted meanwhile (T258) -----------------------------


def _yes_no_messages(kodi: fakekodi.State) -> list[object]:
    """List the questions asked with yes/no dialogs.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The texts, in order.
    """
    return [args["message"] for args in _calls(kodi, "yesno")]


def _stray(conn: sqlite3.Connection) -> Picture:
    """Register ``/m/Q/q.jpg``, of a Source Kodi does not have: no album result counts it.

    An album whose only member it is has a member but no pictures: it is not empty (T258), so
    the manager saves it like any album, whatever "Delete empty albums automatically" says.

    Args:
        conn: A library connection.

    Returns:
        Its picture member.
    """
    return Picture(add(conn, record("/m/Q/q.jpg", "/m/Q"))["/m/Q/q.jpg"], "/m/Q/q.jpg")


def _with_stray(conn: sqlite3.Connection, make_source: SourceBuilder) -> tuple[str, dict[str, int]]:
    """Save an album ``Trip`` of ``a.jpg`` and the stray ``q.jpg``: without ``a.jpg``, no pictures.

    Args:
        conn: A library connection.
        make_source: The Source builder.

    Returns:
        Its public ID and the record IDs by file name (``a.jpg``, ``b.jpg``; ``q.jpg``).
    """
    _, ids = _pictures(conn, make_source, "a.jpg", "b.jpg")
    stray = _stray(conn)
    ids["q.jpg"] = stray.picture_id
    return _save(conn, "Trip", [_picture(conn, ids["a.jpg"]), stray]), ids


@SETTING
def test_album_left_without_pictures_saves_without_asking_or_deleting(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, setting: bool
) -> None:
    """Trip keeps only ``q.jpg``, which counts no picture: Save saves it as usual and closes.

    Catches: a save that still asks about deleting empty albums (#30246), deletes the album it
    saved, or says how many albums it deleted (#30248) instead of "Album saved.".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        setting: The "Delete empty albums automatically" setting.
    """
    trip, ids = _with_stray(library_db, make_source)
    kodi.settings["delete_empty_albums"] = setting
    before = xbmcgui.Window(10000).getProperty(VERSION)

    run = _run(kodi, trip, _at(MEMBERS, 0), REMOVE, SAVE)

    assert (_yes_no_messages(kodi), _ok_messages(kodi), _notices(kodi)) == ([], [], [SAVED])
    assert run.saved is True
    assert _stored(library_db, trip) == ("Trip", None, [_picture(library_db, ids["q.jpg"])])
    assert xbmcgui.Window(10000).getProperty(VERSION) not in ("", before)


def test_saving_an_album_without_pictures_keeps_the_parent_holding_only_it(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Parent holds only Trip; Trip saved with only ``q.jpg``: both stay, nothing is asked.

    Catches: a save that cascades to the albums holding the saved one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, _ = _with_stray(library_db, make_source)
    _save(library_db, "Parent", [MemberAlbum(_album_id(library_db, trip))])
    kodi.settings["delete_empty_albums"] = True

    run = _run(kodi, trip, _at(MEMBERS, 0), REMOVE, SAVE)

    assert (_yes_no_messages(kodi), _notices(kodi), run.saved) == ([], [SAVED], True)
    assert _user_albums(library_db) == ["Parent", "Trip"]


def test_new_album_holding_only_an_empty_album_saves_and_deletes_neither(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """가족 여행 ("family trip") holds only Empty, which has no members: both stay.

    Catches: a save that deletes the albums empty already, or the saved one for holding only an
    empty album.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Empty")
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("input", "가족 여행")

    run = _run(kodi, None, NAME, ALBUMS_TAB, _at(SOURCE, 0), ADD, SAVE)

    assert (_yes_no_messages(kodi), _notices(kodi), run.saved) == ([], [SAVED], True)
    assert _user_albums(library_db) == ["Empty", "가족 여행"]


@SETTING
def test_new_album_whose_members_were_all_deleted_meanwhile_is_refused_as_empty(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, setting: bool
) -> None:
    """``a.jpg`` added, then deleted by another task before Save: "The album is empty.", naming it.

    Nothing is saved and the edit goes on without the member (FR-054, T258, T259). Back to how it
    opened (``New Album``, no member), Cancel closes it without asking.

    Catches: saving a new album left without members once the deleted ones are left out.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        setting: The "Delete empty albums automatically" setting.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    kodi.settings["delete_empty_albums"] = setting
    gone = _do(lambda: _delete_picture(library_db, ids["a.jpg"]))
    seen: list[object] = []

    run = _run(
        kodi,
        None,
        _open(0),
        _at(SOURCE, 1),
        ADD,
        gone,
        SAVE,
        _note(seen, lambda window: _labels(window, MEMBERS)),
        CANCEL,
    )

    assert (_ok_messages(kodi), _notices(kodi)) == ([f"{EMPTY}[CR]{VANISHED} a.jpg"], [])
    assert _yes_no_messages(kodi) == []
    assert (seen, run.saved, _user_albums(library_db)) == ([[]], False, [])


@SETTING
def test_edited_album_whose_members_were_all_deleted_meanwhile_is_refused_and_not_renamed(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder, setting: bool
) -> None:
    """Trip (``a.jpg``) renamed Holiday; ``a.jpg`` is deleted before Save: refused as empty.

    Catches: writing the new name before refusing, or saving the album without members.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        setting: The "Delete empty albums automatically" setting.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    trip = _save(library_db, "Trip", [_picture(library_db, ids["a.jpg"])])
    kodi.settings["delete_empty_albums"] = setting
    gone = _do(lambda: _delete_picture(library_db, ids["a.jpg"]))
    kodi.script_dialog("input", "Holiday")

    run = _run(kodi, trip, NAME, gone, SAVE, _discard())

    assert (_ok_messages(kodi), _notices(kodi)) == ([f"{EMPTY}[CR]{VANISHED} a.jpg"], [])
    assert run.saved is False
    assert _stored(library_db, trip) == ("Trip", None, [])


# --- the refusal names the members deleted meanwhile (T259) ----------------------------------


def _delete_pictures(conn: sqlite3.Connection, picture_ids: Sequence[int]) -> WindowEvent:
    """Make a window event: another task deletes records while the window is open.

    Args:
        conn: A library connection.
        picture_ids: The records.

    Returns:
        The event.
    """

    def delete() -> None:
        """Delete them, one transaction each."""
        for picture_id in picture_ids:
            _delete_picture(conn, picture_id)

    return _do(delete)


def _all_deleted(
    conn: sqlite3.Connection, make_source: SourceBuilder, files: Sequence[str]
) -> tuple[str, WindowEvent]:
    """Save ``Trip`` of pictures, and the event of another task deleting them all.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        files: The file names, in the order added.

    Returns:
        Trip's public ID and the event.
    """
    _, ids = _pictures(conn, make_source, *files)
    trip = _save(conn, "Trip", [_picture(conn, ids[file]) for file in files])
    return trip, _delete_pictures(conn, [ids[file] for file in files])


def test_refusal_names_the_members_deleted_meanwhile_by_their_panel_labels(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Trip of the folder 여행 ("trip"), ``y.jpg`` and the album Old, all deleted meanwhile.

    The dialog names them as the album panel showed them: the folder's name (not its path), the
    file name (not the identity key), the album's name though the album is gone.

    Catches: names read again from the library (Old has none any more), paths instead of labels,
    another order or separator.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "여행/x.jpg", "y.jpg", "z.jpg")
    old = _save(library_db, "Old", [_picture(library_db, ids["z.jpg"])])
    members: list[Member] = [
        Folder(f"{root}/여행"),
        _picture(library_db, ids["y.jpg"]),
        MemberAlbum(_album_id(library_db, old)),
    ]
    trip = _save(library_db, "Trip", members)
    pictures_gone = _delete_pictures(library_db, [ids["여행/x.jpg"], ids["y.jpg"]])
    album_gone = _do(lambda: albums.delete_albums(library_db, [old]))

    _run(kodi, trip, pictures_gone, album_gone, SAVE, _discard())

    assert _ok_messages(kodi) == [f"{EMPTY}[CR]{VANISHED} 여행, y.jpg, Old"]


@pytest.mark.parametrize(
    ("files", "named"),
    [
        ("abcde", "a.jpg, b.jpg, c.jpg, d.jpg, e.jpg"),
        ("abcdef", "a.jpg, b.jpg, c.jpg, d.jpg, e.jpg and 1 more"),
        ("abcdefgh", "a.jpg, b.jpg, c.jpg, d.jpg, e.jpg and 3 more"),
    ],
    ids=["5", "6", "8"],
)
def test_refusal_names_up_to_five_members_and_counts_the_rest(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    files: str,
    named: str,
) -> None:
    """Five names at most, joined with ", "; beyond five, "and N more" after the first five.

    Catches: listing every name, cutting at another number, or a wrong count of the rest.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        files: The letters of Trip's pictures, all deleted meanwhile.
        named: What the dialog says after "Deleted while you were editing:".
    """
    trip, gone = _all_deleted(library_db, make_source, [f"{letter}.jpg" for letter in files])

    _run(kodi, trip, gone, SAVE, _discard())

    assert _ok_messages(kodi) == [f"{EMPTY}[CR]{VANISHED} {named}"]


def test_after_the_refusal_the_panel_drops_them_and_a_second_save_names_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Back in the window the panel is empty; Save again says only "The album is empty.".

    Catches: members deleted meanwhile still shown (and named again) after the refusal.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, gone = _all_deleted(library_db, make_source, ["a.jpg", "b.jpg", "c.jpg"])
    seen: list[object] = []

    run = _run(
        kodi,
        trip,
        gone,
        SAVE,
        _note(seen, lambda window: _labels(window, MEMBERS)),
        SAVE,
        _discard(),
    )

    assert _ok_messages(kodi) == [f"{EMPTY}[CR]{VANISHED} a.jpg, b.jpg, c.jpg", EMPTY]
    assert (seen, run.saved, _user_albums(library_db)) == ([[]], False, ["Trip"])


def test_after_the_refusal_cancel_asks_to_discard_the_edit_of_a_stored_album(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Trip opened with ``a.jpg``; refused, the panel lost it: the edit differs, Cancel asks.

    Catches: the refusal taken as the new starting point, closing without asking.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, gone = _all_deleted(library_db, make_source, ["a.jpg"])

    _run(kodi, trip, gone, SAVE, _discard())

    assert _yes_no_messages(kodi) == ["Discard your changes?"]


def test_refusal_naming_the_members_deleted_meanwhile_reads_as_written_in_korean(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In Korean: "앨범이 비어 있습니다." then "편집하는 사이 삭제되어 빠진 항목: ... 외 2개".

    Kodi in Korean is stood in for by ``ui.tr`` returning the ``ko_kr`` ``msgstr``.

    Catches: a Korean wording that drifts from the user's, or the rest joined another way.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = fakekodi.REPO_ROOT / "resources/language/resource.language.ko_kr/strings.po"
    korean = {i: msgstr for i, (_, msgstr) in parse_po(path.read_text(encoding="utf-8")).items()}
    trip, gone = _all_deleted(library_db, make_source, [f"{c}.jpg" for c in "abcdefg"])
    monkeypatch.setattr(ui, "tr", korean.__getitem__)

    _run(kodi, trip, gone, SAVE, _discard())

    assert _ok_messages(kodi) == [
        "앨범이 비어 있습니다.[CR]편집하는 사이 삭제되어 빠진 항목: "
        "a.jpg, b.jpg, c.jpg, d.jpg, e.jpg 외 2개"
    ]


def test_album_with_a_duplicate_name_is_refused_without_asking(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The duplicate name is reported; nothing asks about deleting albums.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    trip, ids = _with_stray(library_db, make_source)
    _save(library_db, "Holiday", [_picture(library_db, ids["a.jpg"])])
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("input", "holiday")

    run = _run(kodi, trip, NAME, _at(MEMBERS, 0), REMOVE, SAVE, _discard())

    assert _yes_no_messages(kodi) == ["Discard your changes?"]
    assert _notices(kodi) == ["An album named holiday already exists."]
    assert (run.saved, _user_albums(library_db)) == (False, ["Holiday", "Trip"])


# --- Cancel ----------------------------------------------------------------------------------


@pytest.mark.parametrize("new", [True, False], ids=["new", "edit"])
def test_cancel_without_changes_closes_silently(
    kodi: fakekodi.State, library_db: sqlite3.Connection, new: bool
) -> None:
    """No change: Cancel closes without a question; nothing is saved or queued.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        new: Whether the album is new.
    """
    trip = empty_standard_album(library_db, "Trip")

    run = _run(kodi, None if new else trip, CANCEL)

    assert (run.saved, kodi.dialog_calls, _user_albums(library_db)) == (False, [], ["Trip"])
    assert library_db.execute("SELECT COUNT(*) FROM write_job").fetchone()[0] == 0


@pytest.mark.parametrize("closing", [CANCEL, BACK], ids=["cancel", "back"])
def test_cancel_after_a_change_asks_to_discard_and_no_keeps_editing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, closing: WindowEvent
) -> None:
    """After a change, Cancel or back asks "Discard your changes?"; no stays, yes closes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        closing: How the user tries to leave.
    """
    kodi.script_dialog("input", "Trip")
    kodi.script_dialog("yesno", False)
    kodi.script_dialog("yesno", True)

    run = _run(kodi, None, NAME, closing, closing)

    assert [c["message"] for c in _calls(kodi, "yesno")] == ["Discard your changes?"] * 2
    assert (run.saved, _user_albums(library_db)) == (False, [])


def test_changing_only_the_poster_asks_to_discard(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A new poster alone is a change: Cancel asks before discarding it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    trip = _save(library_db, "Trip", [_picture(library_db, ids["a.jpg"])])

    run = _run(kodi, trip, CHANGE, *_choose(1), _discard())

    assert [c["message"] for c in _calls(kodi, "yesno")] == ["Discard your changes?"]
    assert (run.saved, _stored(library_db, trip)[1]) == (False, None)


def test_change_undone_is_no_change(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Adding a member and removing it again leaves nothing to discard.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _pictures(library_db, make_source, "a.jpg")

    run = _run(kodi, None, _at(SOURCE, 0), ADD, _at(MEMBERS, 0), REMOVE, CANCEL)

    assert (run.saved, _calls(kodi, "yesno")) == (False, [])


def test_click_on_a_control_without_a_command_does_nothing(kodi: fakekodi.State) -> None:
    """A click Kodi reports for another control (a member, the background) is ignored.

    Args:
        kodi: The fake Kodi state.
    """
    _run(kodi, None, fakekodi.click(MEMBERS), fakekodi.click(9000), CANCEL)

    assert kodi.dialog_calls == []
