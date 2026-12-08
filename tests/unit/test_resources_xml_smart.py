"""Tests for the smart album manager's window XML files (tasks T116, T121).

``script-picturelib-smart.xml`` (the manager) and ``script-picturelib-check.xml`` (its Check
result window) cannot run here: their controls must have the IDs and types ``ui/smart_manager.py``
(its ID constants) and ``ui/check_window.py`` (``ui/common.py`` ``CHECK_*``) use, or Kodi raises
"Non-Existent Control" at run time. The manager's keyboard moves are followed as Kodi follows them
(``CGUIWindow::OnMove``, Kodi 20.5 and 21.3): a move to a control that cannot take the focus, hidden
or disabled, goes on with that control's own move the same way. The shared window checks (textures,
dimmed screen, opaque panels) are in ``test_resources_xml``.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest
import xbmcaddon
from picturelib.ui import common, smart_edit
from picturelib.ui import smart_manager as sm

from unit.test_resources_xml import WINDOW_XML, _shown_label

_MOVES = ("onleft", "onright", "onup", "ondown")
_FOCUSABLE = ("button", "radiobutton", "list")
# A row's buttons, left to right; album and path rows have no field button. The AND/OR to the
# next row and the close bracket share a column (T235): the window shows one of them.
_ROW_CATEGORIES = ("date", "place", "folder", "album", "path")
_ROW_BUTTONS = {
    "date": (sm.ROW_OPEN, sm.FIELD, sm.OPERATOR, sm.VALUE, sm.ROW_JOIN, sm.ROW_CLOSE, sm.REMOVE),
    "place": (sm.ROW_OPEN, sm.FIELD, sm.OPERATOR, sm.VALUE, sm.ROW_JOIN, sm.ROW_CLOSE, sm.REMOVE),
    "folder": (sm.ROW_OPEN, sm.FIELD, sm.OPERATOR, sm.VALUE, sm.ROW_JOIN, sm.ROW_CLOSE, sm.REMOVE),
    "album": (sm.ROW_OPEN, sm.OPERATOR, sm.VALUE, sm.ROW_JOIN, sm.ROW_CLOSE, sm.REMOVE),
    "path": (sm.ROW_OPEN, sm.OPERATOR, sm.VALUE, sm.ROW_JOIN, sm.ROW_CLOSE, sm.REMOVE),
}
_HEADING_LABEL = re.compile(r"^\$ADDON\[script\.picturelib (\d+)\](:?)$")


def _root(name: str) -> ET.Element:
    """Parse one of the two window XML files.

    Args:
        name: ``smart`` or ``check``.

    Returns:
        The root ``<window>`` element.
    """
    return ET.parse(WINDOW_XML[name]).getroot()


def _controls_with_id(name: str, control_id: int) -> list[ET.Element]:
    """Find a window's controls with an ID.

    Args:
        name: ``smart`` or ``check``.
        control_id: The control ID.

    Returns:
        The ``<control>`` elements with that ID, in document order.
    """
    return [c for c in _root(name).iter("control") if c.get("id") == str(control_id)]


def _control(name: str, control_id: int) -> ET.Element:
    """Give a window's one control with an ID.

    Args:
        name: ``smart`` or ``check``.
        control_id: The control ID.

    Returns:
        The control.
    """
    (control,) = _controls_with_id(name, control_id)
    return control


def _used_by_the_manager() -> dict[int, str]:
    """List the controls ``ui/smart_manager.py`` uses, with the type each must have.

    Returns:
        The control type by ID.
    """
    used = {
        sm.NAME: "button",
        sm.POSTER: "image",
        sm.POSTER_BUTTON: "button",
        sm.CHECK: "button",
        sm.CANCEL: "button",
        sm.SCROLLBAR: "scrollbar",
        sm.CONTENT: "grouplist",
        sm.SORT_FIELD: "button",
        sm.SORT_DIRECTION: "button",
        sm.LIMIT: "button",
    }
    used.update({radio: "radiobutton" for radio in sm.MEDIA_RADIOS.values()})
    for category in _ROW_CATEGORIES:
        used[sm.control(category, sm.ADD)] = "button"
        if category != "date":
            used[sm.control(category, sm.JOIN)] = "button"
        for row in range(smart_edit.MAX_ROWS):
            used[sm.row_control(category, row, sm.GROUP)] = "group"
            buttons = _ROW_BUTTONS[category]
            used.update({sm.row_control(category, row, part): "button" for part in buttons})
    return used


def _shown_heading(control: ET.Element) -> str:
    """Give the text a label shows: an add-on string, maybe followed by a colon.

    Args:
        control: The label.

    Returns:
        The localized text, with the colon if the label has one.
    """
    match = _HEADING_LABEL.match(control.findtext("label", default=""))
    assert match is not None, f"label {control.get('id')} is no $ADDON[] string"
    return xbmcaddon.Addon().getLocalizedString(int(match.group(1))) + match.group(2)


def _lines() -> list[ET.Element]:
    """Give the lines of the content, top to bottom.

    Returns:
        The grouplist's direct children.
    """
    return _control("smart", sm.CONTENT).findall("control")


def _line_of(control_id: int) -> int:
    """Find the line a control is on.

    Args:
        control_id: The control.

    Returns:
        The line's position in the content.
    """
    (index,) = [
        i
        for i, line in enumerate(_lines())
        if any(c.get("id") == str(control_id) for c in line.iter("control"))
    ]
    return index


# --- the manager: controls -------------------------------------------------------------------


@pytest.mark.parametrize(("control_id", "kind"), sorted(_used_by_the_manager().items()))
def test_manager_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID the manager uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/smart_manager.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id("smart", control_id)] == [kind]


def test_manager_window_has_no_control_id_the_python_does_not_know() -> None:
    """No ID in the XML is outside the scheme: a typo leaves a control the Python never sets."""
    ids = {int(c.get("id", "")) for c in _root("smart").iter("control") if c.get("id")}

    assert sorted(ids - set(_used_by_the_manager())) == []


def test_no_two_manager_controls_share_an_id() -> None:
    """Kodi finds the first control of an ID: a second one would never be set or focused."""
    ids = [c.get("id", "") for c in _root("smart").iter("control") if c.get("id")]

    assert sorted(i for i in set(ids) if ids.count(i) > 1) == []


@pytest.mark.parametrize(
    "control_id",
    [101, 102, 201, 202, 203, 301, 302, 309, 511, 561, 711, 761],
    ids=[
        "media-open",
        "media-close",
        "date-open",
        "date-close",
        "date-join",
        "place-open",
        "place-close",
        "place-notice",
        "album-row-0-field",
        "album-row-5-field",
        "path-row-0-field",
        "path-row-5-field",
    ],
)
def test_controls_the_layout_does_not_have_are_not_in_the_xml(control_id: int) -> None:
    """Media has no brackets; brackets are on the rows; date has no AND/OR; album no field.

    Nor is there the location-off notice line (309): place is always enabled (user 2026-12-01).

    Args:
        control_id: An ID of the scheme that has no control (2026-12-01).
    """
    assert _controls_with_id("smart", control_id) == []


@pytest.mark.parametrize("category", _ROW_CATEGORIES)
def test_no_category_has_a_seventh_row(category: str) -> None:
    """A category shows at most the model's rows (six, user 2026-11-28): the next has no control.

    Args:
        category: The row category.
    """
    beyond = smart_edit.MAX_ROWS
    seventh = [sm.row_control(category, beyond, part) for part in range(8)]

    assert [i for i in seventh if _controls_with_id("smart", i)] == []


def test_manager_window_starts_with_the_focus_on_the_name() -> None:
    """``<defaultcontrol>`` is the name, at the top, where the Python focuses too."""
    assert _root("smart").findtext("defaultcontrol") == str(sm.NAME)


def test_content_is_a_vertical_grouplist_scrolled_by_its_scroll_bar() -> None:
    """The content scrolls vertically, its scroll bar its page control, shown only on overflow."""
    content = _control("smart", sm.CONTENT)
    bar = _control("smart", sm.SCROLLBAR)

    assert (content.findtext("orientation"), content.findtext("pagecontrol")) == (
        "vertical",
        str(sm.SCROLLBAR),
    )
    assert (bar.findtext("orientation"), bar.findtext("showonepage")) == ("vertical", "false")


def test_every_line_of_the_content_is_a_group_of_fixed_height() -> None:
    """A grouplist overrides the up and down moves of its direct children, not of their children.

    So each line is a group with a height, and the controls keep the moves the XML gives them;
    the lines are 50 pixels high, the separator line 32 and the sort line 65 (its 15 px gap).
    """
    assert {(c.get("type"), c.findtext("height")) for c in _lines()} == {
        ("group", "50"),
        ("group", "32"),
        ("group", "65"),
    }


def _separator() -> ET.Element:
    """Give the separator line: the line right below the path ``+``.

    Returns:
        The line's group.
    """
    return _lines()[_line_of(sm.control("path", sm.ADD)) + 1]


def test_separator_line_lies_between_the_path_plus_and_the_sort_line() -> None:
    """A 2 px line across the content, in a 32 px group nothing on it can take the focus."""
    separator = _separator()
    (image,) = separator.findall("control")
    texture = image.find("texture")

    assert _line_of(sm.SORT_FIELD) == _line_of(sm.control("path", sm.ADD)) + 2
    assert (separator.findtext("height"), image.get("type")) == ("32", "image")
    assert (image.findtext("width"), image.findtext("height")) == ("1500", "2")
    assert texture is not None and texture.get("colordiffuse") == "FF3C4450"


def test_separator_image_has_as_much_space_above_as_below() -> None:
    """The 2 px line is in the middle of its 32 px line: 15 px above it and 15 below (user)."""
    separator = _separator()
    (image,) = separator.findall("control")
    top, height = int(image.findtext("top", "")), int(image.findtext("height", ""))

    assert (top, int(separator.findtext("height", "")) - top - height) == (15, 15)


def test_sort_line_leaves_a_15_px_gap_above_the_limit_line() -> None:
    """The sort line is 50 + 15 px high, its controls at its top: 15 px free above the limit line.

    The limit line is the next line, so the gap is the sort line's lower 15 px (user 2026-12-01).
    """
    lines = _lines()
    sort = lines[_line_of(sm.SORT_FIELD)]
    controls = sort.findall("control")

    assert _line_of(sm.LIMIT) == _line_of(sm.SORT_FIELD) + 1
    assert sort.findtext("height") == "65"
    assert {(c.findtext("top"), c.findtext("height")) for c in controls} == {("0", "50")}


@pytest.mark.parametrize("category", _ROW_CATEGORIES)
@pytest.mark.parametrize("row", range(6))
def test_each_row_group_holds_its_rows_buttons_left_to_right(category: str, row: int) -> None:
    """Hiding a row's group hides its brackets, field, operator, value, AND/OR and ``-``.

    Args:
        category: The row category.
        row: The row.
    """
    group = _control("smart", sm.row_control(category, row, sm.GROUP))

    assert [int(c.get("id", "")) for c in group.findall("control") if c.get("id")] == [
        sm.row_control(category, row, part) for part in _ROW_BUTTONS[category]
    ]


@pytest.mark.parametrize(
    ("part", "left", "width"),
    [
        (sm.ROW_OPEN, "60", "100"),
        (sm.FIELD, "180", "280"),
        (sm.OPERATOR, "480", "280"),
        (sm.VALUE, "780", "380"),
        (sm.ROW_JOIN, "1180", "100"),
        (sm.ROW_CLOSE, "1180", "100"),
        (sm.REMOVE, "1400", "100"),
    ],
    ids=["open", "field", "operator", "value", "join", "close", "minus"],
)
def test_row_controls_stand_in_their_columns(part: int, left: str, width: str) -> None:
    """Open bracket, field, operator, value, AND/OR or close bracket, ``-``: the mock's columns.

    The AND/OR to the next row stands where the close bracket does (user's mock, T235).

    Args:
        part: The row control.
        left: Its x position in the 1500 px line.
        width: Its width.
    """
    control = _control("smart", sm.row_control("folder", 3, part))

    assert (control.findtext("left"), control.findtext("width")) == (left, width)


@pytest.mark.parametrize("row", range(6))
def test_album_rows_show_the_picture_clip_where_other_rows_have_their_field(row: int) -> None:
    """An album row has a fixed text, no button, in the field's column (2026-12-01).

    Args:
        row: The album row.
    """
    group = _control("smart", sm.row_control("album", row, sm.GROUP))
    labels = [c for c in group.findall("control") if c.get("type") == "label"]

    assert [(c.get("id"), c.findtext("left"), _shown_heading(c)) for c in labels] == [
        (None, "180", "The Picture/Clip")
    ]


@pytest.mark.parametrize("row", range(6))
def test_album_rows_centre_the_picture_clip_in_the_field_column(row: int) -> None:
    """An album row's "The Picture/Clip" is centred in the 280 px field column (user 2026-12-01).

    Args:
        row: The album row.
    """
    group = _control("smart", sm.row_control("album", row, sm.GROUP))
    (label,) = [c for c in group.findall("control") if c.get("type") == "label"]

    assert (label.findtext("width"), label.findtext("align")) == ("280", "center")


def test_content_headings_stay_at_the_left() -> None:
    """Only fixed row subjects are centred; content headings are not."""
    headings = [
        _shown_heading(c)
        for line in _lines()
        for c in line.findall("control")
        if c.get("type") == "label" and not c.get("id")
        if c.findtext("align") not in (None, "left")
    ]

    assert headings == ["The Picture/Clip"] * 6 + ["Items"] * 6


@pytest.mark.parametrize(
    "control_id",
    [
        sm.row_control("date", 0, sm.REMOVE),
        sm.row_control("album", 5, sm.REMOVE),
        *(sm.control(category, sm.ADD) for category in _ROW_CATEGORIES),
    ],
)
def test_minus_and_plus_stand_at_the_right_edge_with_the_sign_centred(control_id: int) -> None:
    """``-`` and ``+`` end at the content's right edge (1500), their sign in the middle.

    Args:
        control_id: A ``-`` or ``+`` button.
    """
    control = _control("smart", control_id)

    assert [control.findtext(tag) for tag in ("left", "width", "align")] == [
        "1400",
        "100",
        "center",
    ]


@pytest.mark.parametrize("category", ["place", "folder", "album", "path"])
def test_and_or_buttons_are_centred_in_the_content(category: str) -> None:
    """AND/OR is in the middle of the 1500 px line (680 + 140 / 2 = 750), its text centred.

    Args:
        category: A category with an AND/OR button.
    """
    control = _control("smart", sm.control(category, sm.JOIN))

    assert [control.findtext(tag) for tag in ("left", "width", "align")] == [
        "680",
        "140",
        "center",
    ]


@pytest.mark.parametrize("row", range(6))
@pytest.mark.parametrize("category", _ROW_CATEGORIES)
def test_a_rows_and_or_has_its_text_centred_like_the_other_buttons(category: str, row: int) -> None:
    """The AND/OR between rows is centred, without the brackets' offset (T235).

    Args:
        category: The row category.
        row: The row.
    """
    control = _control("smart", sm.row_control(category, row, sm.ROW_JOIN))

    assert (control.findtext("align"), control.findtext("textoffsetx")) == ("center", None)


def test_a_rows_and_or_starts_with_the_localized_and() -> None:
    """Until the window sets it, a row's AND/OR reads AND, the category AND/OR's string."""
    assert _shown_label(_control("smart", sm.row_control("place", 1, sm.ROW_JOIN))) == "AND"


@pytest.mark.parametrize(("part", "align"), [(sm.ROW_OPEN, "right"), (sm.ROW_CLOSE, "left")])
@pytest.mark.parametrize("category", _ROW_CATEGORIES)
def test_brackets_lean_towards_the_condition_they_enclose(
    category: str, part: int, align: str
) -> None:
    """An open bracket's text stands at its right, a close bracket's at its left, off the edge.

    Args:
        category: The row category.
        part: The bracket.
        align: Its text alignment.
    """
    control = _control("smart", sm.row_control(category, 2, part))

    assert control.findtext("align") == align
    assert int(control.findtext("textoffsetx", default="0")) > 0


@pytest.mark.parametrize(
    ("control_id", "shown"),
    [
        (sm.CANCEL, "Cancel"),
        (sm.control("date", sm.ADD), "+"),
        (sm.row_control("album", 5, sm.REMOVE), "-"),
        (sm.MEDIA_RADIOS["all"], "All"),
        (sm.MEDIA_RADIOS["pictures"], "Pictures"),
        (sm.MEDIA_RADIOS["videos"], "Videos"),
    ],
    ids=["cancel", "plus", "minus", "all", "pictures", "videos"],
)
def test_manager_fixed_labels_are_localized(control_id: int, shown: str) -> None:
    """Labels the Python never sets are add-on strings (constitution VII).

    Args:
        control_id: The control.
        shown: Its English label.
    """
    assert _shown_label(_control("smart", control_id)) == shown


def test_manager_headings_are_localized() -> None:
    """The labels without an ID: headings (a category's with a colon) and the album rows' text."""
    labels = [
        _shown_heading(c)
        for c in _root("smart").iter("control")
        if c.get("type") == "label" and not c.get("id")
    ]

    assert labels == [
        "Album name",
        "Poster",
        "Media type",
        "Date:",
        "Place:",
        "Folder:",
        "Album:",
        *["The Picture/Clip"] * 6,
        "Path:",
        *["Items"] * 6,
        "Sort:",
        "Limit:",
    ]


@pytest.mark.parametrize("line", [sm.MEDIA_RADIOS["all"], sm.SORT_FIELD, sm.LIMIT])
def test_media_sort_and_limit_headings_stand_at_the_left_edge(line: int) -> None:
    """The headings of the media, sort and limit lines are in line with the category headings.

    Args:
        line: A control of the line.
    """
    (heading,) = [
        c for c in _lines()[_line_of(line)].findall("control") if c.get("type") == "label"
    ]

    assert (heading.findtext("left"), heading.findtext("width")) == ("0", "380")


def test_no_label_shows_the_location_off_notice() -> None:
    """Place is always enabled, so no label tells place conditions have no value (string 30350)."""
    labels = [c.findtext("label", default="") for c in _root("smart").iter("control")]

    assert [label for label in labels if "30350" in label] == []


_CATEGORY_IDS = {
    "date": 30301,
    "place": 30302,
    "folder": 30303,
    "album": 30304,
    "path": 30366,
}


def _heading_line(category: str) -> int:
    """Find a category's heading line.

    Args:
        category: The row category.

    Returns:
        The line's position in the content.
    """
    heading = f"$ADDON[script.picturelib {_CATEGORY_IDS[category]}]:"
    (index,) = [
        i
        for i, line in enumerate(_lines())
        if any(c.findtext("label") == heading for c in line.findall("control"))
    ]
    return index


@pytest.mark.parametrize(
    ("category", "above", "rows_below"),
    [
        ("date", sm.MEDIA_RADIOS["all"], 1),
        ("place", sm.control("place", sm.JOIN), 1),
        ("folder", sm.control("folder", sm.JOIN), 1),
        ("album", sm.control("album", sm.JOIN), 1),
        ("path", sm.control("path", sm.JOIN), 1),
    ],
)
def test_each_heading_line_lies_under_the_and_or_and_over_the_rows(
    category: str, above: int, rows_below: int
) -> None:
    """Date's heading is under the media line; the others' under their AND/OR line.

    Each category's first row is right under its heading: place has no notice line any more.

    Args:
        category: The row category.
        above: A control on the line right above the heading.
        rows_below: How many lines down from the heading the first row is.
    """
    heading = _heading_line(category)

    assert _line_of(above) == heading - 1
    assert _line_of(sm.row_control(category, 0, sm.GROUP)) == heading + rows_below


# --- the manager: keyboard moves --------------------------------------------------------------


def _focusable() -> dict[int, ET.Element]:
    """Give the manager's controls that can take the focus.

    Returns:
        The buttons and radio buttons, by ID.
    """
    return {
        int(c.get("id", "")): c
        for c in _root("smart").iter("control")
        if c.get("id") and c.get("type") in _FOCUSABLE
    }


def _target(control_id: int, move: str) -> int | None:
    """Read one move of a control.

    Args:
        control_id: The control.
        move: ``onleft``, ``onright``, ``onup`` or ``ondown``.

    Returns:
        The control it names; ``None`` if it sets no such move.
    """
    text = _focusable()[control_id].findtext(move)
    return None if text is None else int(text)


def _press(start: int, move: str, unfocusable: set[int]) -> int:
    """Follow one arrow press as ``CGUIWindow::OnMove`` does (Kodi 20.5 and 21.3).

    A target that cannot take the focus passes the move on with its own move the same way; a
    target already passed, or no move, leaves the focus where it is.

    Args:
        start: The focused control.
        move: The arrow's move.
        unfocusable: The controls that cannot take the focus: hidden or disabled.

    Returns:
        The control focused after the press.
    """
    passed, current = [start], start
    while True:
        target = _target(current, move)
        if target is None or target in passed:
            return start
        if target not in unfocusable:
            return target
        passed.append(target)
        current = target


def _walk(start: int, move: str, unfocusable: set[int]) -> list[int]:
    """Press one arrow until the focus stays.

    Args:
        start: The focused control.
        move: The arrow's move.
        unfocusable: The controls that cannot take the focus.

    Returns:
        Every control focused on the way, the start not included.
    """
    path: list[int] = []
    current = start
    while True:
        following = _press(current, move, unfocusable)
        if following == current:
            return path
        path.append(following)
        current = following


def _hidden(shown: dict[str, int]) -> set[int]:
    """Give the controls the window hides for the rows each category shows.

    Rows beyond the count are hidden with their groups; of the rows shown, only the first keeps
    its open bracket, only the last its close bracket, and every one but the last its AND/OR.

    Args:
        shown: How many rows each category shows; the others one, as every category shows one.

    Returns:
        The hidden controls that could take the focus.
    """
    hidden = set()
    for category in _ROW_CATEGORIES:
        count = shown.get(category, 1)
        for row in range(count, 6):
            hidden |= {sm.row_control(category, row, part) for part in _ROW_BUTTONS[category]}
        hidden |= {sm.row_control(category, row, sm.ROW_OPEN) for row in range(1, count)}
        hidden |= {sm.row_control(category, row, sm.ROW_CLOSE) for row in range(count - 1)}
        hidden.add(sm.row_control(category, count - 1, sm.ROW_JOIN))
    return hidden


def _without_conditions(*categories: str) -> set[int]:
    """Give the controls the manager disables in categories without conditions.

    Args:
        *categories: The row categories.

    Returns:
        Their rows' brackets and, but for date, their AND/OR.
    """
    disabled = set()
    for category in categories:
        for row in range(6):
            disabled |= {sm.row_control(category, row, p) for p in (sm.ROW_OPEN, sm.ROW_CLOSE)}
        if category != "date":
            disabled.add(sm.control(category, sm.JOIN))
    return disabled


NEW_ALBUM = _hidden({}) | _without_conditions(*_ROW_CATEGORIES)


def test_every_move_leads_to_a_control_that_takes_the_focus() -> None:
    """Each move names a button or radio button of the window: never the scroll bar."""
    focusable = _focusable()
    targets = {(i, m): _target(i, m) for i in focusable for m in _MOVES}

    assert [k for k, t in targets.items() if t is not None and t not in focusable] == []


def test_every_control_is_reachable_from_the_name_when_all_are_shown() -> None:
    """With every row shown and every control enabled, the arrows reach every control."""
    reached, todo = set(), [sm.NAME]
    while todo:
        control_id = todo.pop()
        reached.add(control_id)
        todo += [t for m in _MOVES if (t := _press(control_id, m, set())) not in reached]

    assert sorted(set(_focusable()) - reached) == []


def test_down_through_a_new_album_visits_each_blank_row_and_plus() -> None:
    """In a new album, down from the name visits media, each blank row's main control and ``+``.

    The AND/OR buttons are disabled (no conditions), so they are passed.
    """
    assert _walk(sm.NAME, "ondown", NEW_ALBUM) == [
        105,
        211,
        204,
        311,
        304,
        411,
        404,
        512,
        504,
        712,
        704,
        600,
        610,
        41,
    ]


def test_up_through_a_new_album_comes_back_the_same_way() -> None:
    """Up from Check visits the same controls in reverse, ending on the name."""
    assert _walk(sm.CHECK, "onup", NEW_ALBUM) == [
        610,
        600,
        704,
        712,
        504,
        512,
        404,
        411,
        304,
        311,
        204,
        211,
        105,
        sm.NAME,
    ]


def test_down_through_a_category_with_rows_visits_and_or_rows_and_plus() -> None:
    """With two place rows with conditions, down from the date ``+`` visits AND/OR, both, ``+``."""
    unfocusable = _hidden({"place": 2}) | _without_conditions("date", "folder", "album", "path")

    assert _walk(204, "ondown", unfocusable)[:5] == [303, 311, 321, 304, 411]


def test_down_with_every_row_shown_visits_every_line_in_order() -> None:
    """With six rows everywhere and all enabled, down visits each line once, top to bottom."""
    lines = [20, 105]
    lines += [211, 221, 231, 241, 251, 261, 204]
    lines += [303, 311, 321, 331, 341, 351, 361, 304]
    lines += [403, 411, 421, 431, 441, 451, 461, 404]
    lines += [503, 512, 522, 532, 542, 552, 562, 504]
    lines += [703, 712, 722, 732, 742, 752, 762, 704]
    lines += [600, 610, 41]

    assert _walk(sm.NAME, "ondown", set()) == lines[1:]
    assert _walk(sm.CHECK, "onup", set()) == lines[-2::-1]


@pytest.mark.parametrize(
    ("start", "up", "down"),
    [
        (216, 105, 221),
        (217, 105, 221),
        (214, 105, 221),
        (515, 503, 522),
        (514, 503, 522),
        (537, 522, 542),
        (566, 552, 504),
        (567, 552, 504),
    ],
    ids=[
        "date-close",
        "date-join",
        "date-minus",
        "album-open",
        "album-minus",
        "album-middle-join",
        "album-last-close",
        "album-last-join",
    ],
)
def test_up_and_down_from_any_control_of_a_row_go_to_the_lines_above_and_below(
    start: int, up: int, down: int
) -> None:
    """Every control of a row moves up and down as its main control does (all shown).

    Args:
        start: A row control.
        up: Where up leads.
        down: Where down leads.
    """
    assert (_press(start, "onup", set()), _press(start, "ondown", set())) == (up, down)


def test_a_full_category_is_still_walked_through_its_rows() -> None:
    """With six rows ``+`` is disabled: down goes from the last row to the next category."""
    unfocusable = _hidden({"folder": 6}) | _without_conditions("date", "place", "album") | {404}

    assert _press(461, "ondown", unfocusable) == 512


def test_location_off_skips_the_whole_place_category() -> None:
    """With every place control disabled, down from the date ``+`` lands on the folder row."""
    place = {sm.control("place", part) for part in (sm.JOIN, sm.ADD)}
    place |= {sm.row_control("place", 0, part) for part in _ROW_BUTTONS["place"]}
    unfocusable = NEW_ALBUM | place

    assert _press(204, "ondown", unfocusable) == 411


@pytest.mark.parametrize("row", range(6))
@pytest.mark.parametrize("category", _ROW_CATEGORIES)
def test_a_rows_moves_go_value_and_or_close_bracket_minus_and_back(category: str, row: int) -> None:
    """Right goes value, AND/OR, close bracket, ``-``; left the other way (T235).

    The window shows one of AND/OR and the close bracket; the hidden one is passed on.

    Args:
        category: The row category.
        row: The row.
    """
    value, join, close, minus = (
        sm.row_control(category, row, part)
        for part in (sm.VALUE, sm.ROW_JOIN, sm.ROW_CLOSE, sm.REMOVE)
    )

    assert [_target(i, "onright") for i in (value, join, close)] == [join, close, minus]
    assert [_target(i, "onleft") for i in (minus, close, join)] == [close, join, value]


def test_right_along_a_one_row_category_visits_both_brackets() -> None:
    """Right goes open, field, operator, value, close, ``-``; a hidden value is passed.

    The only row is the last: its AND/OR is hidden and passed.
    """
    hidden = _hidden({})

    assert _walk(215, "onright", hidden) == [211, 212, 213, 216, 214]
    assert _walk(215, "onright", hidden | {213}) == [211, 212, 216, 214]


def test_left_and_right_along_a_middle_row_pass_its_hidden_brackets() -> None:
    """On the second of three rows both brackets are hidden: AND/OR stands between value and -."""
    unfocusable = _hidden({"date": 3})

    assert _walk(221, "onright", unfocusable) == [222, 223, 227, 224]
    assert _walk(224, "onleft", unfocusable) == [227, 223, 222, 221]


def test_the_first_of_two_rows_shows_and_or_and_the_last_its_close_bracket() -> None:
    """Right along the first of two rows meets AND/OR; along the second, the close bracket."""
    unfocusable = _hidden({"place": 2})

    assert _walk(315, "onright", unfocusable) == [311, 312, 313, 317, 314]
    assert _walk(321, "onright", unfocusable) == [322, 323, 326, 324]
    assert _walk(324, "onleft", unfocusable) == [326, 323, 322, 321]


def test_an_album_row_goes_from_its_open_bracket_to_its_operator() -> None:
    """An album row has no field button: open, operator, value, close, ``-``, and back."""
    hidden = _hidden({})

    assert _walk(515, "onright", hidden) == [512, 513, 516, 514]
    assert _walk(514, "onleft", hidden) == [516, 513, 512, 515]


def test_media_line_goes_along_its_three_radios() -> None:
    """Right and left along the media line visit its three radio buttons, and end there."""
    assert _walk(105, "onright", set()) == [106, 107]
    assert _walk(107, "onleft", set()) == [106, 105]


# --- the Check result window -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("control_id", "kind"),
    [
        (common.CHECK_HEADING, "label"),
        (common.CHECK_NOTE, "label"),
        (common.CHECK_OK, "button"),
        (common.CHECK_CANCEL, "button"),
        (common.CHECK_LIST, "list"),
        (common.CHECK_SCROLLBAR, "scrollbar"),
    ],
    ids=["heading", "note", "ok", "cancel", "list", "scrollbar"],
)
def test_check_window_has_each_control_once_with_its_type(control_id: int, kind: str) -> None:
    """Every control ID the Check window uses is in the XML once, as the right control type.

    Args:
        control_id: The ``ui/common.py`` constant.
        kind: The control type it must have.
    """
    assert [c.get("type") for c in _controls_with_id("check", control_id)] == [kind]


def test_check_window_starts_with_the_focus_on_ok() -> None:
    """``<defaultcontrol>`` is OK, also for a result of 0 pictures, whose list takes no focus."""
    assert _root("check").findtext("defaultcontrol") == str(common.CHECK_OK)


@pytest.mark.parametrize(
    ("control_id", "shown"), [(common.CHECK_OK, "OK"), (common.CHECK_CANCEL, "Cancel")]
)
def test_check_window_buttons_are_localized(control_id: int, shown: str) -> None:
    """OK and Cancel are add-on strings.

    Args:
        control_id: The button.
        shown: Its English label.
    """
    assert _shown_label(_control("check", control_id)) == shown


def test_check_list_is_scrolled_by_its_scroll_bar_shown_only_on_overflow() -> None:
    """The result list names its vertical scroll bar, which hides while every row fits."""
    bar = _control("check", common.CHECK_SCROLLBAR)

    assert _control("check", common.CHECK_LIST).findtext("pagecontrol") == str(
        common.CHECK_SCROLLBAR
    )
    assert (bar.findtext("orientation"), bar.findtext("showonepage")) == ("vertical", "false")


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_check_rows_show_the_file_name_and_the_folder(layout: str) -> None:
    """Each row shows its label (the file name) and its second label (the folder).

    Args:
        layout: The row layout.
    """
    (element,) = _control("check", common.CHECK_LIST).findall(layout)
    shown = [c.findtext("label") for c in element.findall("control") if c.get("type") == "label"]

    assert shown == ["$INFO[ListItem.Label]", "$INFO[ListItem.Label2]"]


@pytest.mark.parametrize("layout", ["itemlayout", "focusedlayout"])
def test_check_folder_rows_show_their_icon_without_adding_one_to_picture_rows(layout: str) -> None:
    """Only rows marked as folders render their ``DefaultFolder.png`` icon.

    Args:
        layout: The row layout.
    """
    (element,) = _control("check", common.CHECK_LIST).findall(layout)
    icons = [c for c in element.findall("control") if c.get("type") == "image"]
    folder_icons = [icon for icon in icons if icon.findtext("texture") == "$INFO[ListItem.Icon]"]

    assert len(folder_icons) == 1
    assert folder_icons[0].findtext("visible") == ("String.IsEqual(ListItem.Property(folder),true)")
