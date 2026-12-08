"""Tests for the date input window XML ``script-picturelib-date.xml`` (tasks T238).

The window cannot run here: its controls must have the IDs and types ``ui/date_window.py`` uses
(``ui/common.py`` ``DATE_*``), or Kodi raises "Non-Existent Control" at run time. Per
album-manager-ui §4 "날짜 입력 창": a title, the date line, the digit buttons 3 x 4 (1 2 3 / 4 5 6 /
7 8 9 / previous 0 next), then Backspace, OK and Cancel; the focus starts on OK, and the arrows
move within that grid without wrapping or leaving it. It looks like the poster picker, whose
colours and fonts it takes. The helpers and the shared window table come from
``test_resources_xml``.
"""

from __future__ import annotations

import itertools
import re
import xml.etree.ElementTree as ET

import pytest
import xbmcaddon
from picturelib.ui import common

from unit.test_resources_xml import (
    SCREEN,
    WINDOW_XML,
    _on_screen,
    _overlap,
    _Rect,
    _rect,
    _top_level,
)

_MOVES = ("onleft", "onright", "onup", "ondown")
_DIGITS = [common.DATE_DIGIT + digit for digit in range(10)]
# The buttons as they sit on the screen, row by row.
_GRID = [
    [common.DATE_DIGIT + 1, common.DATE_DIGIT + 2, common.DATE_DIGIT + 3],
    [common.DATE_DIGIT + 4, common.DATE_DIGIT + 5, common.DATE_DIGIT + 6],
    [common.DATE_DIGIT + 7, common.DATE_DIGIT + 8, common.DATE_DIGIT + 9],
    [common.DATE_PREVIOUS, common.DATE_DIGIT + 0, common.DATE_NEXT],
    [common.DATE_BACKSPACE, common.DATE_OK, common.DATE_CANCEL],
]
_BUTTONS = [control_id for row in _GRID for control_id in row]
_ADDON = re.compile(r"^\$ADDON\[script\.picturelib (\d+)\]$")
_NUMBER = re.compile(r"^\$NUMBER\[(\d+)\]$")


def _root() -> ET.Element:
    """Parse the date window XML.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(WINDOW_XML["date"]).getroot()


def _poster() -> ET.Element:
    """Parse the poster picker window XML, whose look the date window takes.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(WINDOW_XML["poster"]).getroot()


def _controls_with_id(control_id: int) -> list[ET.Element]:
    """Find the window's controls with an ID.

    Args:
        control_id: The control ID.

    Returns:
        The ``<control>`` elements with that ID, in document order.
    """
    return [c for c in _root().iter("control") if c.get("id") == str(control_id)]


def _control(control_id: int) -> ET.Element:
    """Give the window's one control with an ID.

    Args:
        control_id: The control ID.

    Returns:
        The control.
    """
    (control,) = _controls_with_id(control_id)
    return control


def _described(root: ET.Element, description: str) -> ET.Element:
    """Give a window's one top-level control with a description.

    Args:
        root: The ``<window>`` element.
        description: The text of its ``<description>``.

    Returns:
        The control.
    """
    (control,) = [
        c for c in root.findall("./controls/control") if c.findtext("description") == description
    ]
    return control


def _shown(control: ET.Element) -> str:
    """Give the text Kodi shows for a control's static ``<label>``, as ``en_gb`` shows it.

    Kodi takes a label that is a bare number for one of its own strings
    (``CGUIControlFactory::GetInfoLabelFromElement``, 20.5 and 21.3), so a digit is written
    ``$NUMBER[n]``, which ``CGUIInfoLabel::ReplaceLocalize`` turns into the number itself.

    Args:
        control: The control.

    Returns:
        The text.
    """
    text = control.findtext("label", default="")
    assert not text.isdigit(), f"control {control.get('id')}: Kodi would show its string {text}"
    addon, number = _ADDON.match(text), _NUMBER.match(text)
    if addon:
        return xbmcaddon.Addon().getLocalizedString(int(addon.group(1)))
    return number.group(1) if number else text


def _moves(control: ET.Element) -> dict[str, str]:
    """Give a control's moves.

    Args:
        control: The control.

    Returns:
        ``onleft`` and the others it sets, to their text.
    """
    return {m.tag: m.text or "" for m in control if m.tag in _MOVES}


# --- controls --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (common.DATE_HEADING, "label"),
        (common.DATE_LINE, "label"),
        *[(control_id, "button") for control_id in _BUTTONS],
    ],
)
def test_date_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID the window uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id(control_id)] == [kind]


def test_digit_buttons_are_ten_ids_from_the_base() -> None:
    """The digit buttons are ``DATE_DIGIT + 0`` to ``+ 9``, none of them another control."""
    others = [common.DATE_PREVIOUS, common.DATE_NEXT, common.DATE_BACKSPACE, common.DATE_OK]
    others += [common.DATE_CANCEL, common.DATE_HEADING, common.DATE_LINE]

    assert set(_DIGITS).isdisjoint(others)
    assert len(set(others)) == len(others)


def test_date_window_starts_with_the_focus_on_ok_always() -> None:
    """``<defaultcontrol always="true">`` is OK: Enter (Select) presses OK, not a digit."""
    default = _root().find("defaultcontrol")

    assert default is not None
    assert (default.text, default.get("always")) == (str(common.DATE_OK), "true")


@pytest.mark.parametrize(
    ("control_id", "shown"),
    [
        *[(common.DATE_DIGIT + digit, str(digit)) for digit in range(10)],
        (common.DATE_PREVIOUS, "<"),
        (common.DATE_NEXT, ">"),
        (common.DATE_BACKSPACE, "Backspace"),
        (common.DATE_OK, "OK"),
        (common.DATE_CANCEL, "Cancel"),
    ],
)
def test_buttons_show_their_labels(control_id: int, shown: str) -> None:
    """Digits show their number, previous and next ``<`` and ``>``, the rest add-on strings.

    Args:
        control_id: The button.
        shown: What it shows.
    """
    assert _shown(_control(control_id)) == shown


def test_shown_label_refuses_a_bare_number() -> None:
    """``<label>1</label>`` would show Kodi's string 1, not "1": the helper above says so."""
    with pytest.raises(AssertionError, match="string 1"):
        _shown(ET.fromstring("<control><label>1</label></control>"))


@pytest.mark.parametrize("control_id", [common.DATE_HEADING, common.DATE_LINE])
def test_heading_and_date_line_are_set_by_the_python_and_centred(control_id: int) -> None:
    """The title and the date line have no text of their own and centre what they get.

    Args:
        control_id: The label.
    """
    label = _control(control_id)

    assert (label.findtext("label", default=""), label.findtext("align")) == ("", "center")


def test_date_line_is_white_on_a_darker_box() -> None:
    """The date line is white text inside the box below the title bar."""
    line = _control(common.DATE_LINE)
    box = _described(_root(), "Date box")
    texture = box.find("texture")

    assert line.findtext("textcolor") == "FFFFFFFF"
    assert _rect(box).holds(_rect(line))
    assert texture is not None and texture.get("colordiffuse") == "FF232830"


# --- geometry --------------------------------------------------------------------------------


def test_window_is_centred_on_the_screen() -> None:
    """The border, the window's second image, has as much screen left as right, above as below."""
    root = _root()
    border = _on_screen(root, root.findall("./controls/control")[1])

    assert border.left * 2 + border.width == SCREEN[2]
    assert border.top * 2 + border.height == SCREEN[3]


def test_every_control_lies_inside_the_panel_and_on_the_screen() -> None:
    """Every control but the dimmed screen lies in the panel, which lies on the screen."""
    root = _root()
    controls = _top_level("date")
    panel = _rect(_described(root, "Panel"))
    screen = _Rect(*SCREEN)

    assert screen.holds(_on_screen(root, _described(root, "Panel")))
    assert [
        c.get("id") or c.findtext("description") for c in controls[3:] if not panel.holds(_rect(c))
    ] == []


def test_no_two_buttons_or_labels_overlap() -> None:
    """The buttons, the title and the date line each have their own place."""
    ids = [*_BUTTONS, common.DATE_HEADING, common.DATE_LINE]
    rects = {control_id: _rect(_control(control_id)) for control_id in ids}

    assert [(a, b) for a, b in itertools.combinations(ids, 2) if _overlap(rects[a], rects[b])] == []


def test_title_date_line_and_buttons_come_in_that_order_from_the_top() -> None:
    """The title is above the date box, the date box above the first row of buttons."""
    heading, box = _rect(_control(common.DATE_HEADING)), _rect(_described(_root(), "Date box"))
    first_row = min(_rect(_control(control_id)).top for control_id in _BUTTONS)

    assert heading.top + heading.height <= box.top
    assert box.top + box.height <= first_row


@pytest.mark.parametrize("row", range(len(_GRID)))
def test_each_row_of_buttons_shares_one_top_and_runs_left_to_right(row: int) -> None:
    """A row's three buttons are level and in order: 1 2 3, ..., previous 0 next, ⌫ OK Cancel.

    Args:
        row: The row, from the top.
    """
    rects = [_rect(_control(control_id)) for control_id in _GRID[row]]

    assert len({r.top for r in rects}) == 1
    assert rects[0].left < rects[1].left < rects[2].left


@pytest.mark.parametrize("column", range(3))
def test_each_column_of_buttons_shares_one_left_and_runs_top_to_bottom(column: int) -> None:
    """The buttons line up in three columns, the rows in order from the top.

    Args:
        column: The column, from the left.
    """
    rects = [_rect(_control(row[column])) for row in _GRID]

    assert len({r.left for r in rects}) == 1
    assert [r.top for r in rects] == sorted({r.top for r in rects})


def test_all_buttons_have_one_size() -> None:
    """Every button of the grid is as wide and as tall as every other."""
    assert len({_rect(_control(c))[2:] for c in _BUTTONS}) == 1


# --- navigation ------------------------------------------------------------------------------


def _neighbour(row: int, column: int, move: str) -> int:
    """Give the button an arrow leads to from a grid cell: the next cell, or the cell itself.

    Args:
        row: The cell's row.
        column: The cell's column.
        move: ``onleft``, ``onright``, ``onup`` or ``ondown``.

    Returns:
        The button's ID; at the grid's edge the focus stays (no wrap, no escape).
    """
    step = {"onleft": (0, -1), "onright": (0, 1), "onup": (-1, 0), "ondown": (1, 0)}[move]
    to_row, to_column = row + step[0], column + step[1]
    if 0 <= to_row < len(_GRID) and 0 <= to_column < 3:
        return _GRID[to_row][to_column]
    return _GRID[row][column]


@pytest.mark.parametrize("move", _MOVES)
@pytest.mark.parametrize(
    ("row", "column"), [(row, column) for row in range(len(_GRID)) for column in range(3)]
)
def test_arrows_move_to_the_neighbouring_button_and_stop_at_the_edge(
    row: int, column: int, move: str
) -> None:
    """Each arrow goes to the next button of the grid, or stays at the grid's edge.

    Args:
        row: The focused button's row.
        column: Its column.
        move: The arrow.
    """
    moves = _moves(_control(_GRID[row][column]))

    assert moves.get(move) == str(_neighbour(row, column, move))


@pytest.mark.parametrize(("there", "back"), [("onleft", "onright"), ("onup", "ondown")])
def test_every_arrow_has_its_way_back(there: str, back: str) -> None:
    """Left from X to Y means right from Y to X; up from X to Y means down from Y to X.

    Args:
        there: One arrow.
        back: The opposite arrow.
    """
    broken = []
    for control_id in _BUTTONS:
        moves = _moves(_control(control_id))
        for one, other in ((there, back), (back, there)):
            target = moves[one]
            if target != str(control_id) and _moves(_control(int(target)))[other] != str(
                control_id
            ):
                broken.append((control_id, one, target))

    assert broken == []


def test_only_the_buttons_take_the_focus() -> None:
    """No move leads to the title, the date line or any control outside the window's buttons."""
    targets = {t for c in _root().iter("control") for t in _moves(c).values()}

    assert targets <= {str(control_id) for control_id in _BUTTONS}


# --- the look (as the poster picker) ---------------------------------------------------------


@pytest.mark.parametrize("description", ["Border", "Panel", "Title bar"])
def test_frame_has_the_poster_pickers_colours(description: str) -> None:
    """The border, the panel and the title bar are tinted as the poster picker's.

    Args:
        description: The frame image.
    """

    def tint(root: ET.Element) -> str | None:
        """Give the frame image's tint in a window.

        Args:
            root: The window.

        Returns:
            Its ``colordiffuse``.
        """
        texture = _described(root, description).find("texture")
        assert texture is not None and texture.text == "white.png"
        return texture.get("colordiffuse")

    assert tint(_root()) == tint(_poster())


_BUTTON_LOOK = ("font", "align", "aligny", "textcolor", "focusedcolor")


def _button_look(button: ET.Element) -> tuple[object, ...]:
    """Give what a button looks like: its text style and its two textures.

    Args:
        button: The button.

    Returns:
        The text settings, then each texture's file and tint.
    """
    textures = [button.find(tag) for tag in ("texturefocus", "texturenofocus")]
    return (
        *[button.findtext(tag) for tag in _BUTTON_LOOK],
        *[(t.text, t.get("colordiffuse")) if t is not None else None for t in textures],
    )


@pytest.mark.parametrize("control_id", _BUTTONS)
def test_buttons_look_like_the_poster_pickers_cancel(control_id: int) -> None:
    """Every button has the poster picker's Cancel font, colours and textures.

    Args:
        control_id: The button.
    """
    (cancel,) = [c for c in _poster().iter("control") if c.get("id") == str(common.POSTER_CANCEL)]

    assert _button_look(_control(control_id)) == _button_look(cancel)


def test_every_text_uses_font13() -> None:
    """Kodi's fallback font, as in the poster picker: every label and button uses font13."""
    texts = [c for c in _root().iter("control") if c.get("type") in ("label", "button")]

    assert [c.get("id") for c in texts if c.findtext("font") != "font13"] == []
    assert len(texts) == 2 + len(_BUTTONS)
