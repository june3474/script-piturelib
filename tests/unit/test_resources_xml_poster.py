"""Tests for the poster picker window XML ``script-picturelib-poster.xml`` (tasks T182).

The window cannot run here: its controls must have the IDs and types ``ui/poster_picker.py`` uses
(``ui/common.py`` ``POSTER_*``), or Kodi raises "Non-Existent Control" at run time. The preview
must follow the list's cursor by the skin alone (``Container(50).ListItem.Art(thumb)``), lie below
the Cancel button in the right column, at its bottom, level with the list's bottom edge (task T185),
and the window must look like the add-on's other windows:
the helpers and the shared window table come from ``test_resources_xml``.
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


def _root() -> ET.Element:
    """Parse the poster picker window XML.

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


def _layout(name: str) -> ET.Element:
    """Give one item layout of the list.

    Args:
        name: ``itemlayout`` or ``focusedlayout``.

    Returns:
        The layout element.
    """
    (element,) = _control(common.POSTER_LIST).findall(name)
    return element


@pytest.fixture
def poster_rows(monkeypatch: pytest.MonkeyPatch) -> str:
    """Let the row compositing helpers of ``test_resources_xml`` read the picker's list.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The list's key in their table of lists.
    """
    monkeypatch.setitem(_LISTS, "poster", ("poster", common.POSTER_LIST))
    return "poster"


# --- controls --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (common.POSTER_LIST, "list"),
        (common.POSTER_CANCEL, "button"),
        (common.POSTER_PREVIEW, "image"),
        (common.POSTER_SCROLLBAR, "scrollbar"),
    ],
    ids=["list", "cancel", "preview", "scrollbar"],
)
def test_poster_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID the picker uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id(control_id)] == [kind]


def test_poster_window_starts_with_the_focus_on_the_list() -> None:
    """``<defaultcontrol>`` is the list, so Kodi sends a lost focus back to it."""
    assert _root().findtext("defaultcontrol") == str(common.POSTER_LIST)


def test_cancel_button_shows_the_localized_cancel() -> None:
    """The Cancel button's label is the add-on string "Cancel" (constitution VII)."""
    assert _shown_label(_control(common.POSTER_CANCEL)) == "Cancel"


def test_heading_is_the_localized_poster() -> None:
    """The window's one label without an ID is the add-on string "Poster"."""
    labels = [c for c in _top_level("poster") if c.get("type") == "label" and not c.get("id")]

    assert [_shown_label(c) for c in labels] == ["Poster"]


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_rows_show_only_the_label(layout: str) -> None:
    """A row shows its label and no item art: the picture shows once, in the preview.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    labels = [c.findtext("label") for c in element.iter("control") if c.get("type") == "label"]
    textures = [t.text or "" for t in element.iter() if t.tag.startswith("texture")]

    assert labels == ["$INFO[ListItem.Label]"]
    assert [t for t in textures if "$INFO[" in t] == []


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_no_control_of_a_row_extends_beyond_the_row(layout: str) -> None:
    """Every control of a row lies inside the row, which is as wide as the list.

    Args:
        layout: The list's item layout element.
    """
    element = _layout(layout)
    row = _Rect(0, 0, int(element.get("width", "0")), int(element.get("height", "0")))

    assert row.width == _rect(_control(common.POSTER_LIST)).width
    assert [
        c.findtext("description") for c in element.iter("control") if not row.holds(_rect(c))
    ] == []


# --- the preview -----------------------------------------------------------------------------


def test_preview_shows_the_art_of_the_lists_cursor_row() -> None:
    """The skin alone follows the cursor: the preview reads the list's cursor item ``thumb``."""
    texture = _control(common.POSTER_PREVIEW).find("texture")

    assert texture is not None
    assert texture.text == f"$INFO[Container({common.POSTER_LIST}).ListItem.Art(thumb)]"


def test_preview_loads_in_the_background_and_falls_back_to_the_skins_picture_icon() -> None:
    """A slow picture (a share) loads off the GUI thread; one that fails shows a picture icon."""
    texture = _control(common.POSTER_PREVIEW).find("texture")

    assert texture is not None
    assert (texture.get("background"), texture.get("fallback")) == ("true", "DefaultPicture.png")


def test_preview_keeps_the_pictures_aspect_ratio() -> None:
    """The picture is shown whole and undistorted, whatever its shape."""
    assert _control(common.POSTER_PREVIEW).findtext("aspectratio") == "keep"


def test_preview_lies_below_the_cancel_button_without_overlapping_it() -> None:
    """The preview starts under the Cancel button."""
    cancel, preview = _rect(_control(common.POSTER_CANCEL)), _rect(_control(common.POSTER_PREVIEW))

    assert preview.top >= cancel.top + cancel.height


def test_preview_lies_in_the_right_column_under_the_cancel_button() -> None:
    """The preview is no wider than the Cancel button and within its left and right edges."""
    cancel, preview = _rect(_control(common.POSTER_CANCEL)), _rect(_control(common.POSTER_PREVIEW))

    assert cancel.left <= preview.left
    assert preview.left + preview.width <= cancel.left + cancel.width


def _described(description: str) -> ET.Element:
    """Give the window's one top-level control with a description.

    Args:
        description: The text of its ``<description>``.

    Returns:
        The control.
    """
    (control,) = [c for c in _top_level("poster") if c.findtext("description") == description]
    return control


def test_preview_frame_sits_at_the_bottom_level_with_the_lists_bottom_edge() -> None:
    """The preview's frame ends where the list ends, as the Cancel button starts where it starts."""
    frame, rows = _rect(_described("Preview frame")), _rect(_control(common.POSTER_LIST))

    assert frame.top + frame.height == rows.top + rows.height


@pytest.mark.parametrize(
    "inner",
    ["Preview background", "Preview of the picture the list's cursor is on"],
    ids=["background", "picture"],
)
def test_preview_frame_surrounds_its_inner_part_with_equal_margins(inner: str) -> None:
    """The background and the picture lie inside the frame, with one margin on all four sides.

    Args:
        inner: The inner control's description.
    """
    frame, part = _rect(_described("Preview frame")), _rect(_described(inner))
    margins = {
        part.left - frame.left,
        part.top - frame.top,
        frame.left + frame.width - (part.left + part.width),
        frame.top + frame.height - (part.top + part.height),
    }

    assert len(margins) == 1
    assert min(margins) > 0


@pytest.mark.parametrize("other", [common.POSTER_LIST, common.POSTER_SCROLLBAR])
def test_preview_overlaps_neither_the_list_nor_the_scroll_bar(other: int) -> None:
    """The preview never covers a row of the list or the scroll bar.

    Args:
        other: The list or the scroll bar.
    """
    preview = _rect(_control(common.POSTER_PREVIEW))

    assert not _overlap(preview, _rect(_control(other)))


# --- the scroll bar --------------------------------------------------------------------------


def test_list_pages_with_the_scroll_bar() -> None:
    """The list drives the scroll bar (``<pagecontrol>``), which then shows where the rows are."""
    assert _control(common.POSTER_LIST).findtext("pagecontrol") == str(common.POSTER_SCROLLBAR)


def test_scroll_bar_hides_while_every_row_fits() -> None:
    """``showonepage`` false: ``GUIScrollBarControl::IsVisible`` hides it on a single page."""
    assert _control(common.POSTER_SCROLLBAR).findtext("showonepage") == "false"


def test_scroll_bar_is_vertical() -> None:
    """The list scrolls up and down, and so does its scroll bar."""
    assert _control(common.POSTER_SCROLLBAR).findtext("orientation") == "vertical"


def test_scroll_bar_runs_beside_the_list_from_its_top_to_its_bottom() -> None:
    """The scroll bar is right of the list, left of the Cancel button, as tall as the list."""
    rows, bar = _rect(_control(common.POSTER_LIST)), _rect(_control(common.POSTER_SCROLLBAR))
    cancel = _rect(_control(common.POSTER_CANCEL))

    assert rows.left + rows.width <= bar.left
    assert bar.left + bar.width <= cancel.left
    assert (bar.top, bar.height) == (rows.top, rows.height)


def test_scroll_bar_draws_its_bar_apart_from_its_background() -> None:
    """The bar stands out from the track; focused it turns the accent colour; no nib is drawn."""
    bar = _control(common.POSTER_SCROLLBAR)

    def tint(tag: str) -> tuple[int, int, int]:
        """Give the colour a scroll bar texture tints ``white.png`` with.

        Args:
            tag: The texture element.

        Returns:
            The colour.
        """
        texture = bar.find(tag)
        assert texture is not None and texture.text == "white.png", tag
        return _argb(texture.get("colordiffuse", "FFFFFFFF"))[1]

    track = tint("texturesliderbackground")
    assert _difference(tint("texturesliderbar"), track) >= _CONTRAST
    assert tint("texturesliderbarfocus") == (0x12, 0xB2, 0xE7)
    assert [(bar.findtext(t) or "") for t in ("textureslidernib", "textureslidernibfocus")] == [
        "",
        "",
    ]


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
    others = [c for c in _root().iter("control") if c.get("id") != str(common.POSTER_SCROLLBAR)]

    assert [c.get("id") for c in others if str(common.POSTER_SCROLLBAR) in _moves(c).values()] == []


@pytest.mark.parametrize(
    ("start", "end"),
    [(common.POSTER_LIST, common.POSTER_CANCEL), (common.POSTER_CANCEL, common.POSTER_LIST)],
    ids=["list", "cancel"],
)
@pytest.mark.parametrize("move", ["onleft", "onright"])
def test_left_and_right_go_between_the_list_and_cancel(start: int, end: int, move: str) -> None:
    """← and → move between the list and the Cancel button, the window's two stops.

    Args:
        start: The focused control.
        end: Where the arrow takes the focus.
        move: The arrow.
    """
    assert _moves(_control(start)).get(move) == str(end)


def test_every_move_leads_to_a_control_that_takes_the_focus() -> None:
    """Every move names a list, a button or the scroll bar of the window."""
    focusable = {c.get("id") for c in _root().iter("control") if c.get("type") in _FOCUSABLE}
    moves = [(c.get("id"), m) for c in _root().iter("control") for m in _moves(c).values()]

    assert [(control_id, m) for control_id, m in moves if m not in focusable] == []


# --- the cursor row (as in the album list) ---------------------------------------------------


@pytest.mark.parametrize("other", ["row", "focus"])
def test_cursor_without_focus_is_told_apart_from_other_rows(poster_rows: str, other: str) -> None:
    """With the focus on Cancel, the cursor's row differs from a plain row and the focused one.

    Args:
        poster_rows: The list's key for the compositing helpers.
        other: The row state it must differ from.
    """
    middle = _middle(poster_rows)
    cursor = _row_pixel(poster_rows, "cursor", middle)

    assert _difference(cursor, _row_pixel(poster_rows, other, middle)) >= _CONTRAST


def test_focused_cursor_row_differs_from_a_plain_row(poster_rows: str) -> None:
    """With the focus on the list, the cursor's row shows the focus bar.

    Args:
        poster_rows: The list's key for the compositing helpers.
    """
    middle = _middle(poster_rows)
    focus, row = _row_pixel(poster_rows, "focus", middle), _row_pixel(poster_rows, "row", middle)

    assert _difference(focus, row) >= _CONTRAST


def test_cursor_without_focus_has_a_strip_at_its_left_edge(poster_rows: str) -> None:
    """The cursor's row has an accent strip at its left edge, as in the album list.

    Args:
        poster_rows: The list's key for the compositing helpers.
    """
    edge = _row_pixel(poster_rows, "cursor", _EDGE)
    middle = _row_pixel(poster_rows, "cursor", _middle(poster_rows))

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
    controls = _top_level("poster")
    panels = [_rect(c) for c in controls if c.get("type") == "image" and _alpha(c) == 255]
    with_id = [c for c in controls if c.get("id")]

    floating = [c.get("id") for c in with_id if not any(p.holds(_rect(c)) for p in panels)]
    assert (len(with_id), floating) == (4, [])


def test_every_control_lies_inside_the_border() -> None:
    """Every control but the dimmed screen lies inside the window's border image."""
    controls = _top_level("poster")
    border = _rect(controls[1])

    assert [
        c.get("id") or c.findtext("description") for c in controls[2:] if not border.holds(_rect(c))
    ] == []


def test_window_uses_only_textures_the_add_on_ships() -> None:
    """Every texture the window names is in the add-on's media folder, but the skin's own ones."""
    textures = _static_textures("poster")

    assert textures - SKIN_TEXTURES
    assert sorted(t for t in textures - SKIN_TEXTURES if not (MEDIA / t).is_file()) == []
