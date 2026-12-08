"""The control IDs of the smart album manager's window ``script-picturelib-smart.xml`` (T121).

The one source of the ID scheme: the window (``ui/smart_manager.py``, which re-exports these
names) reads its controls with them, and ``tools/gen_smart_skin.py`` writes the XML from them, with
as many condition rows per category as the editing model allows (``smart_edit.MAX_ROWS``). The
XML's header comment documents the scheme. This module imports no Kodi module, so the tool can.

- A category's controls are its base plus a part: ``JOIN`` (AND/OR) for place, folder, album and
  path
  only (media is outside the expression and date is its first category, so neither has one),
  ``ADD`` ("+") for the four row categories. Media has its three radio buttons, no brackets.
- A condition row's controls are base + 10 * (row + 1) + a part: its group, field, operator,
  value, "-", its own open and close brackets (``ROW_OPEN``, ``ROW_CLOSE``; the window shows
  a category's open bracket on its first row and its close bracket on its last) and its AND/OR
  to the next row (``ROW_JOIN``, T235: in the close bracket's place, on every row but the last).
  Album and path rows have no field button; :func:`main_control` gives the control up and down
  lead to.
"""

from __future__ import annotations

from . import smart_edit

NAME = 20
POSTER = 21
POSTER_BUTTON = 22
CHECK = 41
CANCEL = 42
SCROLLBAR = 60
CONTENT = 70
# Each category's base; its controls are base + a part.
BASES = {
    "media": 100,
    "date": 200,
    "place": 300,
    "folder": 400,
    "album": 500,
    "path": 700,
}
JOIN, ADD = 3, 4
MEDIA_RADIOS = {
    smart_edit.MEDIA_ALL: 105,
    smart_edit.MEDIA_PICTURES: 106,
    smart_edit.MEDIA_VIDEOS: 107,
}
# A condition row's controls are base + 10 * (row + 1) + a part.
GROUP, FIELD, OPERATOR, VALUE, REMOVE, ROW_OPEN, ROW_CLOSE, ROW_JOIN = 0, 1, 2, 3, 4, 5, 6, 7
SORT_FIELD = 600
SORT_DIRECTION = 601
LIMIT = 610


def control(category: str, part: int) -> int:
    """Give the ID of a category's control.

    Args:
        category: The category name.
        part: ``JOIN`` (place, folder, album: date has no AND/OR control) or ``ADD`` (the row
            categories).

    Returns:
        The control ID.
    """
    return BASES[category] + part


def row_control(category: str, row: int, part: int) -> int:
    """Give the ID of a condition row's control.

    Args:
        category: The row category.
        row: The row's position, 0 to ``smart_edit.MAX_ROWS - 1``.
        part: ``GROUP``, ``FIELD`` (not album), ``OPERATOR``, ``VALUE``, ``REMOVE``,
            ``ROW_OPEN``, ``ROW_CLOSE`` or ``ROW_JOIN``.

    Returns:
        The control ID.
    """
    return BASES[category] + 10 * (row + 1) + part


def main_control(category: str, row: int) -> int:
    """Give the ID of a condition row's main control: its first button but a bracket.

    Up and down lead to it, and the window focuses it for the row.

    Args:
        category: The row category.
        row: The row's position, 0 to ``smart_edit.MAX_ROWS - 1``.

    Returns:
        The row's field; the operator of an album or path row, which has no field button.
    """
    return row_control(category, row, OPERATOR if category in ("album", "path") else FIELD)
