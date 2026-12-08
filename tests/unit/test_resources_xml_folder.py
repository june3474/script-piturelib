"""Tests for the folder selection window XML ``script-picturelib-folder.xml`` (task T263b).

The window cannot run here: its controls must have the IDs and types ``ui/folder_picker.py``
uses (``ui/common.py`` ``FOLDER_*``), or Kodi raises "Non-Existent Control" at run time. The file
is written by hand (no generator). Per album-manager-ui.md §4 the title and the current location
are at the top, the folder list in the middle and ``Select`` and ``Cancel`` below it; every stop
is reachable with the remote's arrows, also while ``Select`` is disabled (at the Source list),
and the window looks like the add-on's other windows: the helpers and the shared window table come
from ``test_resources_xml``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest
from picturelib.ui import common

from unit.test_resources_xml import (
    _CONTRAST,
    _EDGE,
    _LISTS,
    MEDIA,
    SCREEN,
    SKIN_TEXTURES,
    WINDOW_XML,
    _alpha,
    _difference,
    _middle,
    _on_screen,
    _overlap,
    _Rect,
    _rect,
    _row_pixel,
    _shown_label,
    _static_textures,
    _top_level,
)

_MOVES = ("onleft", "onright", "onup", "ondown")
_FOCUSABLE = ("button", "list", "scrollbar")
LIST = common.FOLDER_LIST
SELECT = common.FOLDER_SELECT
CANCEL = common.FOLDER_CANCEL


def _root() -> ET.Element:
    """Parse the folder selection window XML.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(WINDOW_XML["folder"]).getroot()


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


def _layout(name: str) -> ET.Element:
    """Give one item layout of the list.

    Args:
        name: ``itemlayout`` or ``focusedlayout``.

    Returns:
        The layout element.
    """
    (element,) = _control(LIST).findall(name)
    return element


def _bottom(rect: _Rect) -> int:
    """Give a rectangle's bottom edge.

    Args:
        rect: The rectangle.

    Returns:
        Its top plus its height.
    """
    return rect.top + rect.height


@pytest.fixture
def folder_rows(monkeypatch: pytest.MonkeyPatch) -> str:
    """Let the row compositing helpers of ``test_resources_xml`` read the folder list.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The list's key in their table of lists.
    """
    monkeypatch.setitem(_LISTS, "folder", ("folder", LIST))
    return "folder"


# --- controls --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (LIST, "list"),
        (SELECT, "button"),
        (CANCEL, "button"),
        (common.FOLDER_LOCATION, "label"),
        (common.FOLDER_SCROLLBAR, "scrollbar"),
    ],
    ids=["list", "select", "cancel", "location", "scrollbar"],
)
def test_folder_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID the window's Python uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id(control_id)] == [kind]


def test_folder_window_starts_with_the_focus_on_the_list() -> None:
    """``<defaultcontrol>`` is the list, so Kodi sends a lost focus back to it."""
    assert _root().findtext("defaultcontrol") == str(LIST)


@pytest.mark.parametrize(
    ("control_id", "shown"),
    [(SELECT, "Select this folder"), (CANCEL, "Cancel")],
    ids=["select", "cancel"],
)
def test_buttons_show_their_localized_labels(control_id: int, shown: str) -> None:
    """The buttons' labels are add-on strings (constitution VII).

    Args:
        control_id: The button.
        shown: Its English label.
    """
    assert _shown_label(_control(control_id)) == shown


def test_heading_is_the_localized_title() -> None:
    """The window's one label without an ID is the add-on string "Choose a folder"."""
    labels = [c for c in _top_level("folder") if c.get("type") == "label" and not c.get("id")]

    assert [_shown_label(c) for c in labels] == ["Choose a folder"]


def test_location_is_set_by_the_python_and_starts_empty() -> None:
    """The location label has no text of its own: the window writes the open folder into it."""
    assert _control(common.FOLDER_LOCATION).findtext("label", default="") == ""


# --- the layout (album-manager-ui.md §4) -----------------------------------------------------


def test_location_lies_between_the_title_bar_and_the_list() -> None:
    """The current location sits under the title, above the folder list, without touching it."""
    title = [c for c in _top_level("folder") if c.findtext("description") == "Title bar"]
    location, rows = _rect(_control(common.FOLDER_LOCATION)), _rect(_control(LIST))

    assert len(title) == 1
    assert _bottom(_rect(title[0])) <= location.top
    assert _bottom(location) <= rows.top


@pytest.mark.parametrize("button", [SELECT, CANCEL], ids=["select", "cancel"])
def test_buttons_lie_below_the_list_and_its_scroll_bar(button: int) -> None:
    """``Select`` and ``Cancel`` sit under the list, overlapping neither it nor its scroll bar.

    Args:
        button: The button.
    """
    shown = _rect(_control(button))

    assert shown.top >= _bottom(_rect(_control(LIST)))
    assert shown.top >= _bottom(_rect(_control(common.FOLDER_SCROLLBAR)))


def test_select_is_left_of_cancel_on_one_row() -> None:
    """The two buttons share a row, ``Select`` first, without overlapping."""
    select, cancel = _rect(_control(SELECT)), _rect(_control(CANCEL))

    assert (select.top, select.height) == (cancel.top, cancel.height)
    assert select.left + select.width <= cancel.left


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_rows_show_the_icon_the_name_and_the_count(layout: str) -> None:
    """A row shows the item's icon (the folder icon or ``..``'s), its name and its count.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    labels = [c.findtext("label") for c in element.iter("control") if c.get("type") == "label"]
    images = [c for c in element.iter("control") if c.get("type") == "image"]
    icons = [c.findtext("texture") for c in images if c.findtext("texture") != "white.png"]

    assert labels == ["$INFO[ListItem.Label]", "$INFO[ListItem.Label2]"]
    assert icons == ["$INFO[ListItem.Icon]"]


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_icon_name_and_count_sit_side_by_side_in_that_order(layout: str) -> None:
    """The icon comes before the name, the count after it; none overlaps another.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    controls = list(element.iter("control"))
    (icon,) = [c for c in controls if c.findtext("texture") == "$INFO[ListItem.Icon]"]
    (name,) = [c for c in controls if c.findtext("label") == "$INFO[ListItem.Label]"]
    (count,) = [c for c in controls if c.findtext("label") == "$INFO[ListItem.Label2]"]
    icon_rect, name_rect, count_rect = _rect(icon), _rect(name), _rect(count)

    assert icon_rect.left + icon_rect.width <= name_rect.left
    assert name_rect.left + name_rect.width <= count_rect.left
    assert count.findtext("align") == "right"


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_no_control_of_a_row_extends_beyond_the_row(layout: str) -> None:
    """Every control of a row lies inside the row, which is as wide as the list.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    row = _Rect(0, 0, int(element.get("width", "0")), int(element.get("height", "0")))

    assert row.width == _rect(_control(LIST)).width
    assert [
        c.findtext("description") or c.findtext("label") or c.findtext("texture")
        for c in element.iter("control")
        if not row.holds(_rect(c))
    ] == []


# --- the scroll bar --------------------------------------------------------------------------


def test_list_pages_with_the_scroll_bar() -> None:
    """The list drives the scroll bar (``<pagecontrol>``), which then shows where the rows are."""
    assert _control(LIST).findtext("pagecontrol") == str(common.FOLDER_SCROLLBAR)


def test_scroll_bar_hides_while_every_row_fits() -> None:
    """``showonepage`` false: ``GUIScrollBarControl::IsVisible`` hides it on a single page."""
    bar = _control(common.FOLDER_SCROLLBAR)

    assert (bar.findtext("showonepage"), bar.findtext("orientation")) == ("false", "vertical")


def test_scroll_bar_runs_beside_the_list_from_its_top_to_its_bottom() -> None:
    """The scroll bar is right of the list and as tall as it."""
    rows, bar = _rect(_control(LIST)), _rect(_control(common.FOLDER_SCROLLBAR))

    assert rows.left + rows.width <= bar.left
    assert (bar.top, bar.height) == (rows.top, rows.height)


# --- navigation with the remote --------------------------------------------------------------


def _moves(control: ET.Element) -> dict[str, str]:
    """Give a control's moves.

    Args:
        control: The control.

    Returns:
        ``onleft`` and the others it sets, to their text.
    """
    return {m.tag: m.text or "" for m in control if m.tag in _MOVES}


def _land(start: int, move: str, disabled: frozenset[int]) -> int | None:
    """Follow an arrow as Kodi's ``CGUIWindow::OnMove`` does.

    A move to a control that cannot take the focus (a disabled button) goes on with that
    control's own move in the same direction; a move back to a control already passed, or to
    none, leaves the focus where it is.

    Args:
        start: The focused control.
        move: The arrow, such as ``onright``.
        disabled: The controls that cannot take the focus.

    Returns:
        The control that takes the focus; ``None`` if the focus stays.
    """
    passed = [start]
    current = start
    while True:
        target = _moves(_control(current)).get(move)
        if target is None or int(target) in passed:
            return None
        current = int(target)
        if current not in disabled:
            return current
        passed.append(current)


_ENABLED: frozenset[int] = frozenset()
_NO_SELECT = frozenset({SELECT})


@pytest.mark.parametrize(
    ("start", "move", "disabled", "end"),
    [
        (LIST, "onright", _ENABLED, SELECT),
        (LIST, "ondown", _ENABLED, SELECT),
        (LIST, "onleft", _ENABLED, CANCEL),
        (SELECT, "onright", _ENABLED, CANCEL),
        (SELECT, "onup", _ENABLED, LIST),
        (SELECT, "onleft", _ENABLED, LIST),
        (CANCEL, "onleft", _ENABLED, SELECT),
        (CANCEL, "onup", _ENABLED, LIST),
        (CANCEL, "onright", _ENABLED, LIST),
        (LIST, "onright", _NO_SELECT, CANCEL),
        (LIST, "ondown", _NO_SELECT, CANCEL),
        (LIST, "onleft", _NO_SELECT, CANCEL),
        (CANCEL, "onleft", _NO_SELECT, LIST),
        (CANCEL, "onup", _NO_SELECT, LIST),
        (CANCEL, "onright", _NO_SELECT, LIST),
    ],
    ids=[
        "list-right-select",
        "list-down-select",
        "list-left-cancel",
        "select-right-cancel",
        "select-up-list",
        "select-left-list",
        "cancel-left-select",
        "cancel-up-list",
        "cancel-right-list",
        "disabled-list-right-cancel",
        "disabled-list-down-cancel",
        "disabled-list-left-cancel",
        "disabled-cancel-left-list",
        "disabled-cancel-up-list",
        "disabled-cancel-right-list",
    ],
)
def test_arrows_reach_every_stop_with_select_enabled_or_disabled(
    start: int, move: str, disabled: frozenset[int], end: int
) -> None:
    """The remote's arrows go between the list, ``Select`` and ``Cancel``.

    At the Source list ``Select`` is disabled and cannot take the focus: Kodi then carries the
    move on through it, so ``Cancel`` and the list must still be reachable.

    Args:
        start: The focused control.
        move: The arrow.
        disabled: The controls that cannot take the focus.
        end: Where the focus lands.
    """
    assert _land(start, move, disabled) == end


def test_move_simulation_stops_at_a_loop() -> None:
    """``_land`` leaves the focus where it is when a move comes back to where it started."""
    assert _land(LIST, "onup", _ENABLED) is None


def test_no_move_leads_to_the_scroll_bar() -> None:
    """The keys never focus the scroll bar: only the mouse drags it."""
    bar = str(common.FOLDER_SCROLLBAR)
    others = [c for c in _root().iter("control") if c.get("id") != bar]

    assert [c.get("id") for c in others if bar in _moves(c).values()] == []


def test_every_move_leads_to_a_control_that_takes_the_focus() -> None:
    """Every move names a list, a button or the scroll bar of the window."""
    focusable = {c.get("id") for c in _root().iter("control") if c.get("type") in _FOCUSABLE}
    moves = [(c.get("id"), m) for c in _root().iter("control") for m in _moves(c).values()]

    assert [(control_id, m) for control_id, m in moves if m not in focusable] == []


# --- the cursor row (as in the album list) ---------------------------------------------------


@pytest.mark.parametrize("other", ["row", "focus"])
def test_cursor_without_focus_is_told_apart_from_other_rows(folder_rows: str, other: str) -> None:
    """With the focus on a button, the cursor's row differs from a plain row and the focused one.

    Args:
        folder_rows: The list's key for the compositing helpers.
        other: The row state it must differ from.
    """
    middle = _middle(folder_rows)
    cursor = _row_pixel(folder_rows, "cursor", middle)

    assert _difference(cursor, _row_pixel(folder_rows, other, middle)) >= _CONTRAST


def test_focused_cursor_row_differs_from_a_plain_row(folder_rows: str) -> None:
    """With the focus on the list, the cursor's row shows the focus bar.

    Args:
        folder_rows: The list's key for the compositing helpers.
    """
    middle = _middle(folder_rows)
    focus, row = _row_pixel(folder_rows, "focus", middle), _row_pixel(folder_rows, "row", middle)

    assert _difference(focus, row) >= _CONTRAST


def test_cursor_without_focus_has_a_strip_at_its_left_edge(folder_rows: str) -> None:
    """The cursor's row has an accent strip at its left edge, as in the album list.

    Args:
        folder_rows: The list's key for the compositing helpers.
    """
    edge = _row_pixel(folder_rows, "cursor", _EDGE)
    middle = _row_pixel(folder_rows, "cursor", _middle(folder_rows))

    assert _difference(edge, middle) >= _CONTRAST


# --- the look (a dialog like the add-on's other windows) -------------------------------------


def test_window_dims_the_whole_screen_behind_it() -> None:
    """The first control covers the screen with a semi-transparent image: the screen dims."""
    root = _root()
    first = root.findall("./controls/control")[0]

    assert (first.get("type"), _on_screen(root, first)) == ("image", SCREEN)
    assert 0 < _alpha(first) < 255


def test_window_is_centred_on_the_screen() -> None:
    """The border, the window's second image, has as much screen left as right, above as below."""
    root = _root()
    border = _on_screen(root, root.findall("./controls/control")[1])

    assert border.left * 2 + border.width == SCREEN[2]
    assert border.top * 2 + border.height == SCREEN[3]


def test_every_control_of_the_window_sits_on_an_opaque_panel() -> None:
    """Each control with an ID lies inside an opaque image: none floats on the dimmed screen."""
    controls = _top_level("folder")
    panels = [_rect(c) for c in controls if c.get("type") == "image" and _alpha(c) == 255]
    with_id = [c for c in controls if c.get("id")]

    floating = [c.get("id") for c in with_id if not any(p.holds(_rect(c)) for p in panels)]
    assert (len(with_id), floating) == (5, [])


def test_every_control_lies_inside_the_border() -> None:
    """Every control but the dimmed screen lies inside the window's border image."""
    controls = _top_level("folder")
    border = _rect(controls[1])

    assert [
        c.get("id") or c.findtext("description") for c in controls[2:] if not border.holds(_rect(c))
    ] == []


def test_list_and_buttons_do_not_overlap() -> None:
    """No two of the list, its scroll bar, the location and the buttons overlap."""
    ids = [LIST, common.FOLDER_SCROLLBAR, common.FOLDER_LOCATION, SELECT, CANCEL]
    rects = {i: _rect(_control(i)) for i in ids}

    assert [(a, b) for a in ids for b in ids if a < b and _overlap(rects[a], rects[b])] == []


def test_window_uses_only_textures_the_add_on_ships() -> None:
    """Every texture the window names is in the add-on's media folder, but the skin's own ones."""
    textures = _static_textures("folder")

    assert textures - SKIN_TEXTURES
    assert sorted(t for t in textures - SKIN_TEXTURES if not (MEDIA / t).is_file()) == []
