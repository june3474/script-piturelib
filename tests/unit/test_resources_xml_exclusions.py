"""Tests for the excluded paths picker window XML ``script-picturelib-exclusions.xml`` (T192).

The window cannot run here: its controls must have the IDs and types ``ui/exclusions.py`` uses
(``ui/common.py`` ``EXCLUSIONS_*``), or Kodi raises "Non-Existent Control" at run time. Under the
list, inside the panel, a fixed hint says which keys select paths, after a lightbulb, as in the
album list; selected rows look as they do in the album list; the window looks like the add-on's
other windows. The helpers and the shared window table come from ``test_resources_xml``.
"""

from __future__ import annotations

import itertools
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
    _argb,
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
HEADING = "Select excluded paths to include again"
HINT = "Press Enter, Space or 0 to select or deselect paths."


def _root() -> ET.Element:
    """Parse the excluded paths picker window XML.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(WINDOW_XML["exclusions"]).getroot()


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
    (element,) = _control(common.EXCLUSIONS_LIST).findall(name)
    return element


def _labels() -> list[ET.Element]:
    """Give the window's top-level labels without an ID: the texts the Python never sets.

    Returns:
        The label controls, in document order.
    """
    return [c for c in _top_level("exclusions") if c.get("type") == "label" and not c.get("id")]


def _labelled(text: str) -> ET.Element:
    """Give the window's one top-level label without an ID that shows a text.

    Args:
        text: The text it shows in English.

    Returns:
        The label control.
    """
    (label,) = [c for c in _labels() if _shown_label(c) == text]
    return label


def _hint_icon() -> ET.Element:
    """Give the window's one image of ``bulb.png``.

    Returns:
        The image control, searched in the whole window, list layouts included.
    """
    (icon,) = [
        c
        for c in _root().iter("control")
        if c.get("type") == "image" and c.findtext("texture") == "bulb.png"
    ]
    return icon


def _bottom(rect: _Rect) -> int:
    """Give the y just below a rectangle.

    Args:
        rect: The rectangle.

    Returns:
        Its top plus its height.
    """
    return rect.top + rect.height


def _list_panel() -> _Rect:
    """Give the lighter panel the list lies on.

    Returns:
        The last opaque image of the window holding the list.
    """
    rows = _rect(_control(common.EXCLUSIONS_LIST))
    return [
        _rect(c)
        for c in _top_level("exclusions")
        if c.get("type") == "image" and _alpha(c) == 255 and _rect(c).holds(rows)
    ][-1]


@pytest.fixture
def exclusion_rows(monkeypatch: pytest.MonkeyPatch) -> str:
    """Let the row compositing helpers of ``test_resources_xml`` read the picker's list.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The list's key in their table of lists.
    """
    monkeypatch.setitem(_LISTS, "exclusions", ("exclusions", common.EXCLUSIONS_LIST))
    return "exclusions"


# --- controls --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (common.EXCLUSIONS_LIST, "list"),
        (common.EXCLUSIONS_OK, "button"),
        (common.EXCLUSIONS_CANCEL, "button"),
        (common.EXCLUSIONS_SCROLLBAR, "scrollbar"),
    ],
    ids=["list", "ok", "cancel", "scrollbar"],
)
def test_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID the picker uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id(control_id)] == [kind]


def test_control_ids_are_unique() -> None:
    """No two controls share an ID: Kodi would find only the first."""
    ids = [c.get("id", "") for c in _root().iter("control") if c.get("id")]

    assert sorted(ids) == sorted(set(ids))


def test_window_starts_with_the_focus_on_the_list() -> None:
    """``<defaultcontrol>`` is the list, so Kodi sends a lost focus back to it."""
    assert _root().findtext("defaultcontrol") == str(common.EXCLUSIONS_LIST)


@pytest.mark.parametrize(
    ("control_id", "shown"),
    [(common.EXCLUSIONS_OK, "OK"), (common.EXCLUSIONS_CANCEL, "Cancel")],
    ids=["ok", "cancel"],
)
def test_buttons_show_their_localized_labels(control_id: int, shown: str) -> None:
    """The buttons' labels are add-on strings (constitution VII).

    Args:
        control_id: The button.
        shown: Its English label.
    """
    assert _shown_label(_control(control_id)) == shown


def test_fixed_texts_are_the_heading_then_the_hint() -> None:
    """The window's labels without an ID show the setting's heading and the key hint."""
    assert [_shown_label(c) for c in _labels()] == [HEADING, HINT]


def test_heading_lies_above_the_list() -> None:
    """The heading is in the title bar, above the list's top edge."""
    heading, rows = _rect(_labelled(HEADING)), _rect(_control(common.EXCLUSIONS_LIST))

    assert _bottom(heading) <= rows.top


# --- the rows: one line each -----------------------------------------------------------------


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_rows_show_only_the_path_on_one_line(layout: str) -> None:
    """A row shows its label, the path, and nothing from item art; it never wraps.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    labels = [c for c in element.iter("control") if c.get("type") == "label"]
    textures = [t.text or "" for t in element.iter() if t.tag.startswith("texture")]

    assert [c.findtext("label") for c in labels] == ["$INFO[ListItem.Label]"]
    assert [c.findtext("wrapmultiline") for c in labels] == [None]
    assert [t for t in textures if "$INFO[" in t] == []


@pytest.mark.parametrize(("layout", "scroll"), [("itemlayout", None), ("focusedlayout", "true")])
def test_a_long_path_scrolls_only_on_the_cursor_row(layout: str, scroll: str | None) -> None:
    """As in the standard manager's lists, the cursor's row scrolls a long path; others cut it.

    Args:
        layout: The list's item layout element.
        scroll: Its label's ``<scroll>``.
    """
    (label,) = [c for c in _layout(layout).iter("control") if c.get("type") == "label"]

    assert label.findtext("scroll") == scroll


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_no_control_of_a_row_extends_beyond_the_row(layout: str) -> None:
    """Every control of a row lies inside the row, which is as wide as the list.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    row = _Rect(0, 0, int(element.get("width", "0")), int(element.get("height", "0")))

    assert row.width == _rect(_control(common.EXCLUSIONS_LIST)).width
    assert [
        c.findtext("description") for c in element.iter("control") if not row.holds(_rect(c))
    ] == []


# --- selected rows and the cursor (as in the album list) -------------------------------------


def test_selected_row_shows_the_album_lists_selection_tint(exclusion_rows: str) -> None:
    """A selected row has the album list's 31 % accent tint over the same list background."""
    middle = _middle(exclusion_rows)

    assert _row_pixel(exclusion_rows, "row", middle) == (0x23, 0x28, 0x30)
    assert _row_pixel(exclusion_rows, "row-selected", middle) == (30, 83, 105)


@pytest.mark.parametrize(
    ("state", "other"),
    [
        ("cursor", "row"),
        ("cursor", "row-selected"),
        ("cursor", "focus"),
        ("cursor-selected", "row-selected"),
        ("cursor-selected", "cursor"),
        ("cursor-selected", "focus-selected"),
        ("focus", "row"),
    ],
)
def test_cursor_row_is_told_apart_from_other_rows(
    exclusion_rows: str, state: str, other: str
) -> None:
    """The cursor's row differs from other rows, with the focus on the list or on a button.

    Args:
        exclusion_rows: The list's key for the compositing helpers.
        state: The cursor row's state.
        other: The state it must differ from.
    """
    middle = _middle(exclusion_rows)
    difference = _difference(
        _row_pixel(exclusion_rows, state, middle), _row_pixel(exclusion_rows, other, middle)
    )

    assert difference >= _CONTRAST


@pytest.mark.parametrize("state", ["cursor", "cursor-selected"])
def test_cursor_without_focus_has_a_strip_at_its_left_edge(exclusion_rows: str, state: str) -> None:
    """The cursor's row has an accent strip at its left edge, over the selection tint too.

    Args:
        exclusion_rows: The list's key for the compositing helpers.
        state: The cursor row's state.
    """
    edge = _row_pixel(exclusion_rows, state, _EDGE)
    middle = _row_pixel(exclusion_rows, state, _middle(exclusion_rows))

    assert _difference(edge, middle) >= _CONTRAST


# --- the hint (as in the album list) ---------------------------------------------------------


def test_hint_is_outside_the_list_so_it_never_scrolls() -> None:
    """The hint and its icon are controls of the window, not of the list's rows."""
    rows = list(_control(common.EXCLUSIONS_LIST).iter("control"))

    assert _labelled(HINT) not in rows
    assert _hint_icon() not in rows


@pytest.mark.parametrize("part", ["text", "icon"])
def test_hint_lies_on_the_list_panel_below_the_list(part: str) -> None:
    """The hint's text and icon are inside the list's lighter panel, below the list's bottom.

    Args:
        part: The hint's text or its icon.
    """
    shown = _rect(_labelled(HINT) if part == "text" else _hint_icon())

    assert _list_panel().holds(shown)
    assert shown.top >= _bottom(_rect(_control(common.EXCLUSIONS_LIST)))


def test_hint_icon_lies_left_of_the_hint_text_without_overlapping_it() -> None:
    """The lightbulb comes first in the hint's row, and the text starts after it."""
    icon, hint = _rect(_hint_icon()), _rect(_labelled(HINT))

    assert icon.left + icon.width <= hint.left
    assert not _overlap(icon, hint)


def test_hint_icon_is_centred_in_the_hint_row() -> None:
    """The icon lies inside the hint's row, as far from its top as from its bottom."""
    icon, hint = _rect(_hint_icon()), _rect(_labelled(HINT))

    assert hint.top <= icon.top and _bottom(icon) <= _bottom(hint)
    assert icon.top * 2 + icon.height == hint.top * 2 + hint.height


def test_hint_icon_is_tinted_the_hint_text_colour() -> None:
    """The white icon is drawn in the hint's text colour, alpha included."""
    texture = _hint_icon().find("texture")
    assert texture is not None

    assert _argb(texture.get("colordiffuse", "FFFFFFFF")) == _argb(
        _labelled(HINT).findtext("textcolor", "")
    )


def test_hint_text_stands_out_from_the_list_panel(exclusion_rows: str) -> None:
    """The hint's colour differs from the panel under it by at least :data:`_CONTRAST`.

    Args:
        exclusion_rows: The list's key for the compositing helpers.
    """
    colour = _argb(_labelled(HINT).findtext("textcolor", ""))[1]
    under = _row_pixel(exclusion_rows, "row", _middle(exclusion_rows))

    assert _difference(colour, under) >= _CONTRAST


# --- the scroll bar --------------------------------------------------------------------------


def test_list_pages_with_the_scroll_bar() -> None:
    """The list drives the scroll bar (``<pagecontrol>``), which then shows where the rows are."""
    pagecontrol = _control(common.EXCLUSIONS_LIST).findtext("pagecontrol")

    assert pagecontrol == str(common.EXCLUSIONS_SCROLLBAR)


def test_scroll_bar_hides_while_every_row_fits() -> None:
    """``showonepage`` false: ``GUIScrollBarControl::IsVisible`` hides it on a single page."""
    assert _control(common.EXCLUSIONS_SCROLLBAR).findtext("showonepage") == "false"


def test_scroll_bar_is_vertical() -> None:
    """The list scrolls up and down, and so does its scroll bar."""
    assert _control(common.EXCLUSIONS_SCROLLBAR).findtext("orientation") == "vertical"


def test_scroll_bar_runs_beside_the_list_from_its_top_to_its_bottom() -> None:
    """The scroll bar is right of the list, left of the buttons, as tall as the list."""
    rows = _rect(_control(common.EXCLUSIONS_LIST))
    bar = _rect(_control(common.EXCLUSIONS_SCROLLBAR))
    ok = _rect(_control(common.EXCLUSIONS_OK))

    assert rows.left + rows.width <= bar.left
    assert bar.left + bar.width <= ok.left
    assert (bar.top, bar.height) == (rows.top, rows.height)


def test_scroll_bar_draws_only_the_add_ons_textures_and_no_nib() -> None:
    """The track and bar are textures in ../media; the nib textures are set empty."""
    bar = _control(common.EXCLUSIONS_SCROLLBAR)

    for tag in ("texturesliderbackground", "texturesliderbar", "texturesliderbarfocus"):
        assert (MEDIA / bar.findtext(tag, "")).is_file(), tag
    for tag in ("textureslidernib", "textureslidernibfocus"):
        assert bar.find(tag) is not None and not bar.findtext(tag), tag


# --- the buttons -----------------------------------------------------------------------------


def test_cancel_lies_below_ok_in_the_right_column() -> None:
    """OK comes first, Cancel under it, both at the same left edge and width."""
    ok, cancel = _rect(_control(common.EXCLUSIONS_OK)), _rect(_control(common.EXCLUSIONS_CANCEL))

    assert (ok.left, ok.width) == (cancel.left, cancel.width)
    assert _bottom(ok) <= cancel.top


# --- navigation ------------------------------------------------------------------------------


def _moves(control: ET.Element) -> dict[str, str]:
    """Give a control's moves.

    Args:
        control: The control.

    Returns:
        ``onleft`` and the others it sets, to their text.
    """
    return {m.tag: m.text or "" for m in control if m.tag in _MOVES}


def test_no_move_leads_to_the_scroll_bar() -> None:
    """The keys never focus the scroll bar: only the mouse drags it."""
    bar = str(common.EXCLUSIONS_SCROLLBAR)
    others = [c for c in _root().iter("control") if c.get("id") != bar]

    assert [c.get("id") for c in others if bar in _moves(c).values()] == []


@pytest.mark.parametrize(
    ("start", "move", "end"),
    [
        (common.EXCLUSIONS_LIST, "onleft", common.EXCLUSIONS_OK),
        (common.EXCLUSIONS_LIST, "onright", common.EXCLUSIONS_OK),
        (common.EXCLUSIONS_OK, "onleft", common.EXCLUSIONS_LIST),
        (common.EXCLUSIONS_OK, "onright", common.EXCLUSIONS_LIST),
        (common.EXCLUSIONS_OK, "ondown", common.EXCLUSIONS_CANCEL),
        (common.EXCLUSIONS_CANCEL, "onleft", common.EXCLUSIONS_LIST),
        (common.EXCLUSIONS_CANCEL, "onright", common.EXCLUSIONS_LIST),
        (common.EXCLUSIONS_CANCEL, "onup", common.EXCLUSIONS_OK),
    ],
)
def test_arrows_go_between_the_list_and_the_buttons(start: int, move: str, end: int) -> None:
    """← and → move between the list and the buttons; ↑ and ↓ between OK and Cancel.

    Args:
        start: The focused control.
        move: The arrow.
        end: Where the arrow takes the focus.
    """
    assert _moves(_control(start)).get(move) == str(end)


def test_every_move_leads_to_a_control_that_takes_the_focus() -> None:
    """Every move names a list, a button or the scroll bar of the window."""
    focusable = {c.get("id") for c in _root().iter("control") if c.get("type") in _FOCUSABLE}
    moves = [(c.get("id"), m) for c in _root().iter("control") for m in _moves(c).values()]

    assert [(control_id, m) for control_id, m in moves if m not in focusable] == []


# --- the look (a dialog like the add-on's other windows) -------------------------------------


def test_nothing_shown_overlaps_anything_else() -> None:
    """The heading, list, scroll bar, buttons, hint and icon each have their own place."""
    shown = {
        "heading": _rect(_labelled(HEADING)),
        "list": _rect(_control(common.EXCLUSIONS_LIST)),
        "scrollbar": _rect(_control(common.EXCLUSIONS_SCROLLBAR)),
        "ok": _rect(_control(common.EXCLUSIONS_OK)),
        "cancel": _rect(_control(common.EXCLUSIONS_CANCEL)),
        "hint": _rect(_labelled(HINT)),
        "icon": _rect(_hint_icon()),
    }

    assert [
        (a, b)
        for (a, first), (b, second) in itertools.combinations(shown.items(), 2)
        if _overlap(first, second)
    ] == []


def test_window_dims_the_whole_screen_behind_it() -> None:
    """The first control covers the screen with a semi-transparent image: the screen dims."""
    root = _root()
    first = root.findall("./controls/control")[0]

    assert (first.get("type"), _on_screen(root, first)) == ("image", SCREEN)
    assert 0 < _alpha(first) < 255


def test_window_is_centred_on_the_screen_and_fits_it() -> None:
    """The border, the window's second image, is centred on the 1920 x 1080 screen, inside it."""
    root = _root()
    border = _on_screen(root, root.findall("./controls/control")[1])

    assert border.left * 2 + border.width == SCREEN[2]
    assert border.top * 2 + border.height == SCREEN[3]
    assert _Rect(*SCREEN).holds(border)
    assert border.left > 0 and border.top > 0


def test_every_control_of_the_window_sits_on_an_opaque_panel() -> None:
    """Each control with an ID lies inside an opaque image: none floats on the dimmed screen."""
    controls = _top_level("exclusions")
    panels = [_rect(c) for c in controls if c.get("type") == "image" and _alpha(c) == 255]
    with_id = [c for c in controls if c.get("id")]

    floating = [c.get("id") for c in with_id if not any(p.holds(_rect(c)) for p in panels)]
    assert (len(with_id), floating) == (4, [])


def test_every_control_lies_inside_the_border() -> None:
    """Every control but the dimmed screen lies inside the window's border image."""
    controls = _top_level("exclusions")
    border = _rect(controls[1])

    assert [
        c.get("id") or c.findtext("description") for c in controls[2:] if not border.holds(_rect(c))
    ] == []


def test_window_uses_only_textures_the_add_on_ships() -> None:
    """Every texture the window names is in the add-on's media folder, but the skin's own ones."""
    textures = _static_textures("exclusions")

    assert textures - SKIN_TEXTURES
    assert sorted(t for t in textures - SKIN_TEXTURES if not (MEDIA / t).is_file()) == []
