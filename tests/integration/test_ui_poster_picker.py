"""Tests for the poster picker window ``ui/poster_picker.py`` (tasks T182).

The picker runs in the fake ``WindowXMLDialog``: its controls are those of the real
``script-picturelib-poster.xml`` (IDs and types read from the file, with its default control),
and the user's keys and clicks are scripted window events. The preview follows the cursor in the
skin alone (``Container(50).ListItem.Art(thumb)``, checked in ``test_resources_xml_poster``), so
here each row must carry its picture as ``thumb`` art. Every expected value is a hand-written
literal.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import WindowEvent
from picturelib.ui import common, poster_picker
from picturelib.ui.poster_picker import Choice

XML_NAME = "script-picturelib-poster.xml"
XML = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i" / XML_NAME
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "label": xbmcgui.ControlLabel,
    "image": xbmcgui.ControlImage,
}
LIST = common.POSTER_LIST
CANCEL = fakekodi.click(common.POSTER_CANCEL)
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
# OK from a keyboard or remote: the focused control gets it; with none focused it is dropped.
OK_KEY = fakekodi.press_ok()
AUTO_ICON = "/addon/resources/skins/Default/media/poster_auto.png"
CHOICES = [
    Choice("Auto (first picture)", AUTO_ICON),
    Choice("가족 여행 「제주」.jpg", "/m/사진/가족 여행 「제주」.jpg"),
    Choice("b.jpg", "smb://nas/pics/b.jpg"),
]


@pytest.fixture(autouse=True)
def _picker_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and the default control of the real poster picker XML.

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


def _pick(
    kodi: fakekodi.State, choices: list[Choice], current: int, *events: WindowEvent
) -> int | None:
    """Open the picker with scripted input; it must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        choices: The choices.
        current: The choice the cursor starts on.
        *events: The user's input, in order.

    Returns:
        What ``pick`` returned.
    """
    kodi.script_window(*events)
    chosen = poster_picker.pick(choices, current)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return chosen


def _list(window: xbmcgui.WindowXMLDialog) -> xbmcgui.ControlList:
    """Give the picker's list.

    Args:
        window: The window.

    Returns:
        The list.
    """
    return cast(xbmcgui.ControlList, window.getControl(LIST))


def _rows(window: xbmcgui.WindowXMLDialog) -> list[tuple[str, str]]:
    """List what each row shows, and the picture the preview shows for it.

    Args:
        window: The window.

    Returns:
        ``(label, thumb art)`` per row, in list order.
    """
    control = _list(window)
    items = [control.getListItem(i) for i in range(control.size())]
    return [(item.getLabel(), item.getArt("thumb")) for item in items]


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


def _point(position: int) -> WindowEvent:
    """Make a window event: the mouse moves over a row, which focuses the list there.

    Args:
        position: The row.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the list at the row.

        Args:
            window: The open window.
        """
        window.setFocusId(LIST)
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


def test_rows_show_each_choices_label_with_its_picture_in_the_given_order(
    kodi: fakekodi.State,
) -> None:
    """Each row shows its label and carries its picture as ``thumb`` art, for the preview.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    _pick(kodi, CHOICES, 0, _note(seen, _rows), BACK)

    assert seen == [
        [
            ("Auto (first picture)", "/addon/resources/skins/Default/media/poster_auto.png"),
            ("가족 여행 「제주」.jpg", "/m/사진/가족 여행 「제주」.jpg"),
            ("b.jpg", "smb://nas/pics/b.jpg"),
        ]
    ]


@pytest.mark.parametrize("current", [0, 1, 2], ids=["first", "middle", "last"])
def test_window_opens_with_the_cursor_on_current_and_the_focus_on_the_list(
    kodi: fakekodi.State, current: int
) -> None:
    """The cursor starts on the current choice, and the list has the focus.

    Args:
        kodi: The fake Kodi state.
        current: The current choice.
    """
    seen: list[object] = []

    def look(window: xbmcgui.WindowXMLDialog) -> object:
        """Note the cursor and the focus.

        Args:
            window: The open window.

        Returns:
            The cursor's row and the focused control.
        """
        return _list(window).getSelectedPosition(), _focus(window)

    _pick(kodi, CHOICES, current, _note(seen, look), BACK)

    assert seen == [(current, LIST)]


# --- picking ---------------------------------------------------------------------------------


@pytest.mark.parametrize("current", [0, 2], ids=["first", "last"])
def test_first_keyboard_ok_picks_the_current_choice(kodi: fakekodi.State, current: int) -> None:
    """OK pressed at once picks the cursor's choice: no key is lost to a list without focus.

    Kodi focuses the default control while the list is still empty, which fails; the picker
    focuses the list after filling it (T179, T180).

    Args:
        kodi: The fake Kodi state.
        current: The current choice.
    """
    assert _pick(kodi, CHOICES, current, OK_KEY) == current


def test_keyboard_ok_on_a_moved_cursor_picks_that_row(kodi: fakekodi.State) -> None:
    """The cursor keys move the cursor; OK then picks the row it is on.

    Args:
        kodi: The fake Kodi state.
    """
    assert _pick(kodi, CHOICES, 0, _move(2), _move(1), OK_KEY) == 1


def test_mouse_click_on_a_row_picks_it(kodi: fakekodi.State) -> None:
    """A click on a row picks it: the mouse puts the cursor there first.

    Args:
        kodi: The fake Kodi state.
    """
    assert _pick(kodi, CHOICES, 2, _point(1), fakekodi.click(LIST)) == 1


def test_cancel_button_picks_nothing(kodi: fakekodi.State) -> None:
    """The Cancel button closes the picker without a choice, wherever the cursor is.

    Args:
        kodi: The fake Kodi state.
    """
    assert _pick(kodi, CHOICES, 0, _move(2), CANCEL) is None


@pytest.mark.parametrize(
    "action", [xbmcgui.ACTION_NAV_BACK, xbmcgui.ACTION_PREVIOUS_MENU], ids=["back", "menu"]
)
def test_back_picks_nothing(kodi: fakekodi.State, action: int) -> None:
    """Back closes the picker without a choice, as in Kodi.

    Args:
        kodi: The fake Kodi state.
        action: The back action.
    """
    assert _pick(kodi, CHOICES, 1, fakekodi.press(action)) is None


def test_keyboard_ok_on_cancel_picks_nothing(kodi: fakekodi.State) -> None:
    """With the focus moved to the Cancel button, OK there closes without a choice.

    Args:
        kodi: The fake Kodi state.
    """
    to_cancel = _do_focus(common.POSTER_CANCEL)

    assert _pick(kodi, CHOICES, 1, to_cancel, OK_KEY) is None


# --- many choices ----------------------------------------------------------------------------

MANY = 3000


def test_many_choices_fill_the_list_without_taking_the_gui_lock(kodi: fakekodi.State) -> None:
    """3,000 rows are built offscreen: none takes Kodi's GUI lock, which may cost a frame each.

    The cursor, the focus and the choice are right all the same.

    Args:
        kodi: The fake Kodi state.
    """
    choices = [Choice(f"{i:04}.jpg", f"/m/P/{i:04}.jpg") for i in range(MANY)]
    seen: list[object] = []

    def look(window: xbmcgui.WindowXMLDialog) -> object:
        """Note the GUI locks taken so far, the rows, the cursor and the focus.

        Args:
            window: The open window.

        Returns:
            What it noted, the GUI locks first, before anything here reads an item.
        """
        locks = kodi.gui_lock_calls
        control = _list(window)
        last = control.getListItem(MANY - 1)
        shown = (last.getLabel(), last.getArt("thumb"))
        return locks, control.size(), shown, control.getSelectedPosition(), _focus(window)

    chosen = _pick(kodi, choices, MANY - 1, _note(seen, look), OK_KEY)

    assert seen == [(0, 3000, ("2999.jpg", "/m/P/2999.jpg"), 2999, LIST)]
    assert chosen == 2999
