"""Tests for the date input window ``ui/date_window.py`` (tasks T238, T241).

Behavior per album-manager-ui.md §4 "날짜 입력 창": the title is the field's name with Kodi's
regional short date format, the date line shows the date in that format with the active block in
the accent colour, digits (buttons or the number keys) type into the active block, previous, next
and Backspace move and delete, OK gives ``YYYY-MM-DD`` and Cancel, Back and Esc give nothing. The
keyboard's Backspace reaches the window as Back with the button code ``0xF008``. The window runs
in the fake ``WindowXMLDialog`` with the controls of the real ``script-picturelib-date.xml`` (IDs,
types and default control read from the file); the regional format comes from the fake
``xbmc.getRegion``. The typing rules themselves are ``ui/date_entry.py``'s, tested in
``tests/unit/test_date_entry.py``. The same window enters a number, the day count of "In the
last N days" and the limit (T241): titled by the heading alone, one block, ``<`` and ``>``
hidden, OK gives an ``int``; its rules are ``ui/number_entry.py``'s, tested in
``tests/unit/test_number_entry.py``. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import WindowEvent
from picturelib.kodi import ui
from picturelib.ui import common, date_format, date_window

XML_NAME = "script-picturelib-date.xml"
XML = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i" / XML_NAME
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "button": xbmcgui.ControlButton,
    "label": xbmcgui.ControlLabel,
}
ACCENT = "[COLOR FF12B2E7]{}[/COLOR]"
OK = fakekodi.click(common.DATE_OK)
CANCEL = fakekodi.click(common.DATE_CANCEL)
PREVIOUS = fakekodi.click(common.DATE_PREVIOUS)
NEXT = fakekodi.click(common.DATE_NEXT)
BACKSPACE = fakekodi.click(common.DATE_BACKSPACE)
BACK = fakekodi.press(xbmcgui.ACTION_NAV_BACK)
ESC = fakekodi.press(xbmcgui.ACTION_PREVIOUS_MENU)
# The keyboard's Backspace: Kodi's keymap maps it to Back, the action keeps the key's code.
BACKSPACE_KEY = fakekodi.press(xbmcgui.ACTION_NAV_BACK, button_code=0xF008)
OK_KEY = fakekodi.press_ok()
DMY = {"dateshortraw": "DD/MM/YYYY"}
TODAY = "2026-12-01"


@pytest.fixture(autouse=True)
def _date_window(kodi: fakekodi.State) -> None:
    """Give the fake Kodi the controls and the default control of the real date window XML.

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


def _digit(digit: int) -> WindowEvent:
    """Make a window event: a click on a digit button.

    Args:
        digit: 0 to 9.

    Returns:
        The event.
    """
    return fakekodi.click(common.DATE_DIGIT + digit)


def _digits(text: str) -> list[WindowEvent]:
    """Make the window events of clicks on digit buttons.

    Args:
        text: The digits, in order.

    Returns:
        The events.
    """
    return [_digit(int(char)) for char in text]


def _run(
    kodi: fakekodi.State,
    current: str | None,
    *events: WindowEvent,
    heading: str = "Date taken",
    regions: dict[str, str] | None = None,
) -> tuple[str | None, xbmcgui.WindowXMLDialog]:
    """Open the date window with scripted input; it must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        current: The row's date, ``YYYY-MM-DD``, or ``None``.
        *events: The user's input, in order.
        heading: The field's name.
        regions: Kodi's regional settings ``getRegion`` answers; ``DD/MM/YYYY`` if not given.
            The format is read from them as the smart album manager reads it and passed in.

    Returns:
        What ``pick`` returned, and the window.
    """
    kodi.regions.update(DMY if regions is None else regions)
    fmt = date_format.parse(ui.regional_date_format())
    opened = len(kodi.windows)
    kodi.script_window(*events)
    picked = date_window.pick(heading, current, TODAY, fmt)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return picked, kodi.windows[opened]


def _label(window: xbmcgui.WindowXMLDialog, control_id: int) -> str:
    """Give the text of a label control.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        The text.
    """
    return cast(xbmcgui.ControlLabel, window.getControl(control_id)).getLabel()


def _line(seen: list[str]) -> WindowEvent:
    """Make a window event that notes the date line as it is now.

    Args:
        seen: Where to note it.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the date line.

        Args:
            window: The open window.
        """
        seen.append(_label(window, common.DATE_LINE))

    return event


# --- the title and the date line -------------------------------------------------------------


@pytest.mark.parametrize(
    ("regions", "title"),
    [
        ({"dateshortraw": "YYYY-MM-DD"}, "Date taken (YYYY-MM-DD)"),
        ({"dateshortraw": "DD/MM/YYYY"}, "Date taken (DD/MM/YYYY)"),
        ({"dateshortraw": "MM/DD/YYYY"}, "Date taken (MM/DD/YYYY)"),
        ({"dateshortraw": "D. M. YYYY"}, "Date taken (DD. MM. YYYY)"),
        ({"dateshort": "%d/%m/%Y"}, "Date taken (DD/MM/YYYY)"),
        ({}, "Date taken (YYYY-MM-DD)"),
    ],
    ids=["kodi21-iso", "kodi21-dmy", "kodi21-mdy", "kodi21-dotted", "kodi20-strftime", "none"],
)
def test_title_is_the_field_name_with_the_regional_format(
    kodi: fakekodi.State, regions: dict[str, str], title: str
) -> None:
    """The title shows the field and the format as the window takes it (two-digit day, month).

    Args:
        kodi: The fake Kodi state.
        regions: Kodi's regional settings.
        title: The title shown.
    """
    _, window = _run(kodi, "2024-03-05", CANCEL, regions=regions)

    assert _label(window, common.DATE_HEADING) == title


def test_title_keeps_a_korean_field_name_whole(kodi: fakekodi.State) -> None:
    """A Korean UI's field name reaches the title unchanged, the format after it.

    Args:
        kodi: The fake Kodi state.
    """
    _, window = _run(kodi, "2024-03-05", CANCEL, heading="촬영일")

    assert _label(window, common.DATE_HEADING) == "촬영일 (DD/MM/YYYY)"


@pytest.mark.parametrize(
    ("regions", "line"),
    [
        (DMY, f"{ACCENT.format('05')}/03/2024"),
        ({"dateshortraw": "YYYY-MM-DD"}, f"{ACCENT.format('2024')}-03-05"),
        ({"dateshortraw": "MM/DD/YYYY"}, f"{ACCENT.format('03')}/05/2024"),
        ({"dateshortraw": "D. M. YYYY"}, f"{ACCENT.format('05')}. 03. 2024"),
    ],
    ids=["dmy", "iso", "mdy", "dotted"],
)
def test_date_line_shows_the_current_date_in_the_format_first_block_in_the_accent(
    kodi: fakekodi.State, regions: dict[str, str], line: str
) -> None:
    """The date line starts on the row's date, in the regional order, the first block active.

    Args:
        kodi: The fake Kodi state.
        regions: Kodi's regional settings.
        line: The date line shown, with Kodi's colour tags.
    """
    _, window = _run(kodi, "2024-03-05", CANCEL, regions=regions)

    assert _label(window, common.DATE_LINE) == line


def test_date_line_repaints_after_each_press_with_only_the_active_block_coloured(
    kodi: fakekodi.State,
) -> None:
    """Next moves the colour; a typed digit shows with the format letter it still lacks.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[str] = []

    _run(
        kodi,
        "2024-03-05",
        NEXT,
        _line(seen),
        _digit(1),
        _line(seen),
        BACKSPACE,
        _line(seen),
        CANCEL,
    )

    assert seen == [
        f"05/{ACCENT.format('03')}/2024",
        f"05/{ACCENT.format('1M')}/2024",
        f"05/{ACCENT.format('03')}/2024",
    ]


def test_without_a_current_date_the_window_starts_on_today(kodi: fakekodi.State) -> None:
    """A row without a value opens on today's date, which OK gives back as it is.

    Args:
        kodi: The fake Kodi state.
    """
    picked, window = _run(kodi, None, OK)

    assert picked == "2026-12-01"
    assert _label(window, common.DATE_LINE) == f"{ACCENT.format('01')}/12/2026"


# --- the buttons -----------------------------------------------------------------------------


def test_digit_buttons_fill_the_blocks_and_move_on_by_themselves(kodi: fakekodi.State) -> None:
    """Two digits fill the day, two the month, four the year; each full block moves on.

    Args:
        kodi: The fake Kodi state.
    """
    picked, _ = _run(kodi, "2024-03-05", *_digits("17081999"), OK)

    assert picked == "1999-08-17"


def test_a_digit_no_second_one_could_follow_moves_on_at_once(kodi: fakekodi.State) -> None:
    """Day 4 is a whole day and month 2 a whole month: each moves on after one digit.

    Args:
        kodi: The fake Kodi state.
    """
    picked, _ = _run(kodi, "2024-03-05", *_digits("422030"), OK)

    assert picked == "2030-02-04"


def test_february_31_becomes_the_last_day_of_february(kodi: fakekodi.State) -> None:
    """Typing 31 with the month at February keeps the date real: 29 in 2024.

    Args:
        kodi: The fake Kodi state.
    """
    picked, _ = _run(kodi, "2024-02-10", *_digits("31"), OK)

    assert picked == "2024-02-29"


@pytest.mark.parametrize(
    ("moves", "picked"),
    [
        ([NEXT], "2024-11-05"),
        ([NEXT, NEXT, PREVIOUS], "2024-11-05"),
        ([PREVIOUS], "2024-03-11"),
        ([NEXT, BACKSPACE], "2024-03-11"),
    ],
    ids=["next", "next-next-previous", "previous-at-the-first", "backspace-without-typing"],
)
def test_previous_next_and_backspace_choose_the_block_typed_into(
    kodi: fakekodi.State, moves: list[WindowEvent], picked: str
) -> None:
    """``11`` goes into the block the buttons made active; previous stops at the first block.

    Args:
        kodi: The fake Kodi state.
        moves: The button presses before the digits.
        picked: The date OK gives.
    """
    result, _ = _run(kodi, "2024-03-05", *moves, *_digits("11"), OK)

    assert result == picked


def test_next_stops_at_the_last_block(kodi: fakekodi.State) -> None:
    """Three nexts leave the year active: four digits then make the year.

    Args:
        kodi: The fake Kodi state.
    """
    picked, _ = _run(kodi, "2024-03-05", NEXT, NEXT, NEXT, *_digits("1999"), OK)

    assert picked == "1999-03-05"


def test_backspace_button_drops_the_last_typed_digit(kodi: fakekodi.State) -> None:
    """``1``, Backspace, ``28``: the day is 28, not 12.

    Args:
        kodi: The fake Kodi state.
    """
    picked, _ = _run(kodi, "2024-03-05", _digit(1), BACKSPACE, *_digits("28"), OK)

    assert picked == "2024-03-28"


# --- OK, Cancel, Back ------------------------------------------------------------------------


def test_ok_finishes_a_half_typed_block(kodi: fakekodi.State) -> None:
    """OK while the day shows ``1D`` gives day 01.

    Args:
        kodi: The fake Kodi state.
    """
    picked, _ = _run(kodi, "2024-03-05", _digit(1), OK)

    assert picked == "2024-03-01"


@pytest.mark.parametrize("leave", [CANCEL, BACK, ESC], ids=["cancel", "back", "esc"])
def test_cancel_back_and_esc_after_typing_give_nothing(
    kodi: fakekodi.State, leave: WindowEvent
) -> None:
    """Whatever was typed, Cancel, the remote's Back and Esc close without a date.

    Args:
        kodi: The fake Kodi state.
        leave: How the user leaves.
    """
    picked, _ = _run(kodi, "2024-03-05", *_digits("1708"), leave)

    assert picked is None


def test_focus_starts_on_ok_so_enter_gives_the_date_shown(kodi: fakekodi.State) -> None:
    """OK has the focus as the window opens; Enter (Select) right away gives the row's date.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[object] = []

    def focus(window: xbmcgui.WindowXMLDialog) -> None:
        """Note the focused control.

        Args:
            window: The open window.
        """
        seen.append(window.getFocusId())

    picked, _ = _run(kodi, "2024-03-05", focus, OK_KEY)

    assert (seen, picked) == ([common.DATE_OK], "2024-03-05")


def test_enter_after_typing_gives_the_typed_date(kodi: fakekodi.State) -> None:
    """Typing on the number keys does not move the focus: Enter then presses OK.

    Args:
        kodi: The fake Kodi state.
    """
    keys = [fakekodi.press(xbmcgui.REMOTE_1), fakekodi.press(xbmcgui.REMOTE_7)]

    picked, _ = _run(kodi, "2024-03-05", *keys, OK_KEY)

    assert picked == "2024-03-17"


# --- the keys --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "picked"),
    [
        (xbmcgui.REMOTE_0, "1000-03-05"),
        (xbmcgui.REMOTE_1, "1111-03-05"),
        (xbmcgui.REMOTE_2, "1222-03-05"),
        (xbmcgui.REMOTE_3, "1333-03-05"),
        (xbmcgui.REMOTE_4, "1444-03-05"),
        (xbmcgui.REMOTE_5, "1555-03-05"),
        (xbmcgui.REMOTE_6, "1666-03-05"),
        (xbmcgui.REMOTE_7, "1777-03-05"),
        (xbmcgui.REMOTE_8, "1888-03-05"),
        (xbmcgui.REMOTE_9, "1999-03-05"),
    ],
    ids=[str(digit) for digit in range(10)],
)
def test_number_keys_type_their_digit(kodi: fakekodi.State, key: int, picked: str) -> None:
    """Each number key (``Number0``-``Number9``: ``REMOTE_0``-``REMOTE_9``) types its digit.

    The year comes first: ``1``, then the key three times.

    Args:
        kodi: The fake Kodi state.
        key: The key's action.
        picked: The date OK gives.
    """
    keys = [fakekodi.press(xbmcgui.REMOTE_1), *[fakekodi.press(key)] * 3]

    result, _ = _run(kodi, "2024-03-05", *keys, OK, regions={"dateshortraw": "YYYY-MM-DD"})

    assert result == picked


def test_keyboard_backspace_deletes_and_keeps_the_window_open(kodi: fakekodi.State) -> None:
    """Back with the Backspace key's code deletes the last digit; the window stays for OK.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[str] = []

    picked, _ = _run(kodi, "2024-03-05", _digit(1), BACKSPACE_KEY, _line(seen), *_digits("28"), OK)

    assert (seen, picked) == ([f"{ACCENT.format('05')}/03/2024"], "2024-03-28")


@pytest.mark.parametrize("code", [0, 0xF087], ids=["remote", "other-key"])
def test_back_without_the_backspace_code_cancels(kodi: fakekodi.State, code: int) -> None:
    """Back from the remote (no code) or with another key's code closes without a date.

    Args:
        kodi: The fake Kodi state.
        code: The action's button code.
    """
    picked, _ = _run(kodi, "2024-03-05", _digit(1), fakekodi.press(xbmcgui.ACTION_NAV_BACK, code))

    assert picked is None


# --- a number: the day count and the limit (T241) --------------------------------------------


def _run_number(
    kodi: fakekodi.State, current: int | None, *events: WindowEvent, heading: str = "Days"
) -> tuple[int | None, xbmcgui.WindowXMLDialog]:
    """Open the window for a number with scripted input; it must close by the end of it.

    Args:
        kodi: The fake Kodi state.
        current: The number to start on, or ``None``.
        *events: The user's input, in order.
        heading: The title text.

    Returns:
        What ``pick_number`` returned, and the window.
    """
    opened = len(kodi.windows)
    kodi.script_window(*events)
    picked = date_window.pick_number(heading, current)
    assert not kodi.window_events, "the window closed before all scripted input was used"
    return picked, kodi.windows[opened]


def _visible(window: xbmcgui.WindowXMLDialog, control_id: int) -> bool:
    """Tell whether a control is shown.

    Args:
        window: The window.
        control_id: The control.

    Returns:
        Whether it is visible.
    """
    return window.getControl(control_id).fake_visible


@pytest.mark.parametrize(
    "heading",
    ["Days", "일수", "Limit", "개수 제한"],
    ids=["days", "korean-days", "limit", "korean-limit"],
)
def test_number_title_is_the_heading_alone(kodi: fakekodi.State, heading: str) -> None:
    """A number has no format: the title is the heading as given, without parentheses.

    Args:
        kodi: The fake Kodi state.
        heading: The title text.
    """
    _, window = _run_number(kodi, 30, CANCEL, heading=heading)

    assert _label(window, common.DATE_HEADING) == heading


@pytest.mark.parametrize(
    ("current", "line"),
    [(30, ACCENT.format("30")), (None, ACCENT.format(""))],
    ids=["count", "none"],
)
def test_number_line_shows_the_current_count_in_the_accent(
    kodi: fakekodi.State, current: int | None, line: str
) -> None:
    """The line starts on the current number, the one block in the accent; empty without one.

    Args:
        kodi: The fake Kodi state.
        current: The current number.
        line: The line shown, with Kodi's colour tags.
    """
    _, window = _run_number(kodi, current, CANCEL)

    assert _label(window, common.DATE_LINE) == line


@pytest.mark.parametrize(
    ("typed", "picked"),
    [("45", 45), ("0", 0), ("99999", 99999), ("007", 7), ("123456", 6)],
    ids=["count", "zero", "beyond-the-range", "leading-zeros", "sixth-digit"],
)
def test_number_digit_buttons_replace_the_count_and_ok_gives_it_as_a_number(
    kodi: fakekodi.State, typed: str, picked: int
) -> None:
    """Typed digits replace the current 30; OK gives the number unchecked, as an ``int``.

    Args:
        kodi: The fake Kodi state.
        typed: The digits clicked.
        picked: The count OK gives.
    """
    result, _ = _run_number(kodi, 30, *_digits(typed), OK)

    assert (result, type(result)) == (picked, int)


@pytest.mark.parametrize(
    ("key", "picked"),
    [
        (xbmcgui.REMOTE_0, 10),
        (xbmcgui.REMOTE_1, 11),
        (xbmcgui.REMOTE_2, 12),
        (xbmcgui.REMOTE_3, 13),
        (xbmcgui.REMOTE_4, 14),
        (xbmcgui.REMOTE_5, 15),
        (xbmcgui.REMOTE_6, 16),
        (xbmcgui.REMOTE_7, 17),
        (xbmcgui.REMOTE_8, 18),
        (xbmcgui.REMOTE_9, 19),
    ],
    ids=[str(digit) for digit in range(10)],
)
def test_number_number_keys_type_their_digit(kodi: fakekodi.State, key: int, picked: int) -> None:
    """Each number key types its digit into the number: ``1``, then the key.

    Args:
        kodi: The fake Kodi state.
        key: The key's action.
        picked: The count OK gives.
    """
    keys = [fakekodi.press(xbmcgui.REMOTE_1), fakekodi.press(key)]

    result, _ = _run_number(kodi, 30, *keys, OK_KEY)

    assert result == picked


@pytest.mark.parametrize("delete", [BACKSPACE, BACKSPACE_KEY], ids=["button", "keyboard"])
def test_number_backspace_drops_the_last_digit_and_keeps_the_window_open(
    kodi: fakekodi.State, delete: WindowEvent
) -> None:
    """``45``, Backspace: the line shows ``4``; ``6`` and OK then give 46.

    Args:
        kodi: The fake Kodi state.
        delete: The Backspace button or the keyboard's Backspace.
    """
    seen: list[str] = []

    picked, _ = _run_number(kodi, 30, *_digits("45"), delete, _line(seen), _digit(6), OK)

    assert (seen, picked) == ([ACCENT.format("4")], 46)


def test_number_backspace_of_every_typed_digit_shows_the_count_again(kodi: fakekodi.State) -> None:
    """``4``, Backspace: the line shows the current 30 again, which OK gives.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[str] = []

    picked, _ = _run_number(kodi, 30, _digit(4), BACKSPACE, _line(seen), OK)

    assert (seen, picked) == ([ACCENT.format("30")], 30)


@pytest.mark.parametrize(("current", "picked"), [(30, 30), (None, None)], ids=["count", "none"])
def test_number_ok_without_typing_gives_the_count_or_nothing(
    kodi: fakekodi.State, current: int | None, picked: int | None
) -> None:
    """OK on an untouched window gives the current number; without one, nothing (no change).

    Args:
        kodi: The fake Kodi state.
        current: The current number.
        picked: What OK gives.
    """
    result, _ = _run_number(kodi, current, OK)

    assert result == picked


@pytest.mark.parametrize("leave", [CANCEL, BACK, ESC], ids=["cancel", "back", "esc"])
def test_number_cancel_back_and_esc_after_typing_give_nothing(
    kodi: fakekodi.State, leave: WindowEvent
) -> None:
    """Whatever was typed, Cancel, the remote's Back and Esc close without a number.

    Args:
        kodi: The fake Kodi state.
        leave: How the user leaves.
    """
    picked, _ = _run_number(kodi, 30, *_digits("45"), leave)

    assert picked is None


def test_number_window_hides_previous_and_next(kodi: fakekodi.State) -> None:
    """One block has no other to move to: ``<`` and ``>`` are hidden.

    Args:
        kodi: The fake Kodi state.
    """
    _, window = _run_number(kodi, 30, CANCEL)

    assert (_visible(window, common.DATE_PREVIOUS), _visible(window, common.DATE_NEXT)) == (
        False,
        False,
    )


def test_date_window_shows_previous_and_next(kodi: fakekodi.State) -> None:
    """A date has three blocks: ``<`` and ``>`` stay shown.

    Args:
        kodi: The fake Kodi state.
    """
    _, window = _run(kodi, "2024-03-05", CANCEL)

    assert (_visible(window, common.DATE_PREVIOUS), _visible(window, common.DATE_NEXT)) == (
        True,
        True,
    )
