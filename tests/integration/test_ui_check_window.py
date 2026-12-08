"""Tests for the smart album manager's Check result window ``ui/check_window.py`` (tasks T116).

Behavior per album-manager-ui.md §4 (``Check``) and PRD §7.11.3: after a successful check, a
window titled with the result count and its unit lists the result pictures (file name, folder
without credentials); OK accepts, Cancel and back do not. The window runs in the fake
``WindowXMLDialog`` with the controls of the real ``script-picturelib-check.xml`` (IDs and types
read from the file, with its default control). Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source, WindowEvent
from picturelib.library import albums
from picturelib.storage.readmodels import FolderView
from picturelib.ui import check_window, common

from integration.library_builder import add, record

XML_NAME = "script-picturelib-check.xml"
XML = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i" / XML_NAME
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "label": xbmcgui.ControlLabel,
}
OK = fakekodi.click(common.CHECK_OK)
CANCEL = fakekodi.click(common.CHECK_CANCEL)
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
PREVIOUS = fakekodi.press(xbmcgui.ACTION_PREVIOUS_MENU)
# OK from a keyboard or remote: the focused control gets it.
OK_KEY = fakekodi.press_ok()
SourceBuilder = Callable[..., Source]


@pytest.fixture(autouse=True)
def _check_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and the default control of the real Check window XML.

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


def _run(kodi: fakekodi.State, ids: list[int], *events: WindowEvent) -> tuple[bool, object]:
    """Open the Check window on result pictures with scripted input; it must close by the end.

    Args:
        kodi: The fake Kodi state.
        ids: The result picture IDs, in result order.
        *events: The user's input, in order.

    Returns:
        What ``confirm`` returned, and the window.
    """
    opened = len(kodi.windows)
    kodi.script_window(*events)
    accepted = check_window.confirm(albums.CheckListing([], ids, len(ids)))
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return accepted, kodi.windows[opened]


def _label(window: object, control_id: int) -> str:
    """Give the label of a label or button control.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        The label.
    """
    shown = cast(xbmcgui.WindowXMLDialog, window).getControl(control_id)
    return cast(xbmcgui.ControlLabel, shown).getLabel()


def _rows(window: object) -> list[tuple[str, str]]:
    """List what each row of the result list shows.

    Args:
        window: The window.

    Returns:
        ``(label, label2)`` per row, in list order.
    """
    shown = cast(xbmcgui.WindowXMLDialog, window).getControl(common.CHECK_LIST)
    control = cast(xbmcgui.ControlList, shown)
    items = [control.getListItem(i) for i in range(control.size())]
    return [(item.getLabel(), item.getLabel2()) for item in items]


def _icons(window: object) -> list[str]:
    """List the icon art of each result row.

    Args:
        window: The window.

    Returns:
        Icon paths in list order; picture rows have an empty icon.
    """
    shown = cast(xbmcgui.WindowXMLDialog, window).getControl(common.CHECK_LIST)
    control = cast(xbmcgui.ControlList, shown)
    return [control.getListItem(i).getArt("icon") for i in range(control.size())]


def _run_listing(
    kodi: fakekodi.State, listing: albums.CheckListing, *events: WindowEvent
) -> tuple[bool, object]:
    """Open the Check window on a complete folder/picture listing.

    Args:
        kodi: The fake Kodi state.
        listing: The checked folder and picture result.
        *events: The user's input, in order.

    Returns:
        What ``confirm`` returned, and the window.
    """
    opened = len(kodi.windows)
    kodi.script_window(*events)
    accepted = check_window.confirm(listing)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return accepted, kodi.windows[opened]


def _focus(window: object) -> int | None:
    """Give the focused control.

    Args:
        window: The window.

    Returns:
        The control ID; ``None`` if no control has the focus.
    """
    try:
        return cast(xbmcgui.WindowXMLDialog, window).getFocusId()
    except RuntimeError:  # The fake's way to say no control has the focus.
        return None


def _pictures(
    conn: sqlite3.Connection, make_source: SourceBuilder, *files: str, **source: object
) -> tuple[str, dict[str, int]]:
    """Register pictures of a new Source.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        *files: The files, relative to the Source root.
        **source: Options of the Source builder, such as ``kind="smb"``.

    Returns:
        The Source root's identity key and the record IDs by relative path.
    """
    root = fakekodi.strip_credentials(make_source({}, **source).path).rstrip("/")
    ids = add(conn, *(record(f"{root}/{file}", root) for file in files))
    return root, {key[len(root) + 1 :]: i for key, i in ids.items() if key.startswith(root + "/")}


def test_title_shows_the_result_count_with_its_unit(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The title is the result count with "items", as the album list counts albums.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.mp4", "c.jpg")

    _, window = _run(kodi, [ids["c.jpg"], ids["a.jpg"], ids["b.mp4"]], CANCEL)

    assert _label(window, common.CHECK_HEADING) == "Result: 3 items"


def test_thousands_in_the_count_are_separated(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A count of a thousand or more has its thousands separated, as in the album list.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, *(f"{n:04}.jpg" for n in range(1234)))

    _, window = _run(kodi, sorted(ids.values()), CANCEL)

    assert _label(window, common.CHECK_HEADING) == "Result: 1,234 items"


def test_rows_list_the_pictures_in_result_order_with_their_folders(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Each row shows the file name, and its folder as the second label, in result order.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "a.jpg", "여행 「제주」/가족.jpg", "b.mp4")

    _, window = _run(kodi, [ids["여행 「제주」/가족.jpg"], ids["b.mp4"], ids["a.jpg"]], CANCEL)

    assert _rows(window) == [
        ("가족.jpg", f"{root}/여행 「제주」"),
        ("b.mp4", root),
        ("a.jpg", root),
    ]


def test_folder_rows_come_before_pictures_with_icons_and_counts(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """An ``are in`` listing shows subfolders first with folder icons, then unchanged pictures.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "a.jpg", "b.mp4")
    folders = [
        FolderView(f"{root}/가족", "가족", root, 3, ids["a.jpg"], ids["a.jpg"]),
        FolderView(f"{root}/Trip", "Trip", root, 1, None, ids["b.mp4"]),
    ]

    _, window = _run_listing(
        kodi, albums.CheckListing(folders, [ids["b.mp4"], ids["a.jpg"]], 4), CANCEL
    )

    assert _rows(window) == [
        ("가족", "3 items"),
        ("Trip", "1 items"),
        ("b.mp4", root),
        ("a.jpg", root),
    ]
    assert _icons(window) == ["DefaultFolder.png", "DefaultFolder.png", "", ""]
    assert _label(window, common.CHECK_HEADING) == "Result: 4 items"


def test_only_folder_rows_carry_the_property_the_skin_shows_the_icon_by(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The check XML shows the icon where ``ListItem.Property(folder)`` is ``true``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    root, ids = _pictures(library_db, make_source, "a.jpg")
    folders = [FolderView(f"{root}/여행", "여행", root, 2, None, ids["a.jpg"])]

    _, window = _run_listing(kodi, albums.CheckListing(folders, [ids["a.jpg"]], 2), CANCEL)

    shown = cast(xbmcgui.WindowXMLDialog, window).getControl(common.CHECK_LIST)
    control = cast(xbmcgui.ControlList, shown)
    marks = [control.getListItem(i).getProperty("folder") for i in range(control.size())]
    assert marks == ["true", ""]


def test_listed_limit_applies_to_folders_and_pictures_together(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Folder rows consume the shared cap while the title keeps the listing's full count.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(check_window, "LISTED", 2)
    root, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")
    folders = [FolderView(f"{root}/가족", "가족", root, 4, ids["a.jpg"], ids["a.jpg"])]

    _, window = _run_listing(
        kodi, albums.CheckListing(folders, [ids["b.jpg"], ids["a.jpg"]], 3), CANCEL
    )

    assert _rows(window) == [("가족", "4 items"), ("b.jpg", root)]
    assert _label(window, common.CHECK_HEADING) == "Result: 3 items"
    assert _label(window, common.CHECK_NOTE) == "Showing the first 2."


def test_folder_of_a_share_shows_without_credentials(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A picture on a share whose Source path holds credentials shows its folder without them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "x/a.jpg", kind="smb", name="share")

    _, window = _run(kodi, [ids["x/a.jpg"]], CANCEL)

    assert _rows(window) == [("a.jpg", "smb://nas/share/x")]


@pytest.mark.parametrize(
    ("leave", "accepted"),
    [([OK], True), ([OK_KEY], True), ([CANCEL], False), ([BACK], False), ([PREVIOUS], False)],
    ids=["ok", "ok-key-on-the-start-focus", "cancel", "back", "previous-menu"],
)
def test_only_ok_accepts_the_result(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    leave: list[WindowEvent],
    accepted: bool,
) -> None:
    """OK (the focus starts on it) accepts; Cancel and back close without accepting.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        leave: How the user leaves.
        accepted: What ``confirm`` returns.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")

    result, window = _run(kodi, [ids["a.jpg"]], *leave)

    assert (result, cast(xbmcgui.WindowXMLDialog, window)._open) == (accepted, False)


def test_window_opens_with_the_focus_on_ok(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The focus starts on OK, so OK on the remote accepts at once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, "a.jpg")
    seen: list[int | None] = []

    _run(kodi, [ids["a.jpg"]], lambda window: seen.append(_focus(window)), CANCEL)

    assert seen == [common.CHECK_OK]


def test_empty_result_is_shown_with_its_count_and_ok_accepts(kodi: fakekodi.State) -> None:
    """A result of 0 pictures still opens the window, titled with 0, and OK accepts it.

    Args:
        kodi: The fake Kodi state.
    """
    accepted, window = _run(kodi, [], OK_KEY)

    assert (accepted, _label(window, common.CHECK_HEADING), _rows(window)) == (
        True,
        "Result: 0 items",
        [],
    )


def test_a_large_result_lists_only_its_first_pictures_and_says_so(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Beyond the listed cap, only the first pictures are listed; the title keeps the full count.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(check_window, "LISTED", 2)
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg", "c.jpg")

    _, window = _run(kodi, [ids["c.jpg"], ids["b.jpg"], ids["a.jpg"]], CANCEL)

    assert [label for label, _ in _rows(window)] == ["c.jpg", "b.jpg"]
    assert _label(window, common.CHECK_HEADING) == "Result: 3 items"
    assert _label(window, common.CHECK_NOTE) == "Showing the first 2."


def test_a_result_within_the_cap_lists_every_picture_and_says_nothing_more(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A result exactly at the cap lists every picture, with no "first" note.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(check_window, "LISTED", 2)
    _, ids = _pictures(library_db, make_source, "a.jpg", "b.jpg")

    _, window = _run(kodi, [ids["a.jpg"], ids["b.jpg"]], CANCEL)

    assert ([label for label, _ in _rows(window)], _label(window, common.CHECK_NOTE)) == (
        ["a.jpg", "b.jpg"],
        "",
    )


def test_rows_are_built_without_taking_the_gui_lock(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Rows are built offscreen and added in one call: no GUI-locked call per row (T182).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    _, ids = _pictures(library_db, make_source, *(f"{n:03}.jpg" for n in range(300)))
    seen: list[int] = []

    _run(kodi, sorted(ids.values()), lambda window: seen.append(kodi.gui_lock_calls), CANCEL)

    assert seen == [0]
