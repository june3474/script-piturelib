"""Tests for the smart album manager's control ID scheme ``ui/smart_controls.py`` (T121).

The window and the skin generator share these IDs; the expected IDs are hand-written literals of
the scheme: a category's base (date 200, place 300, folder 400, album 500), and row ``r``'s
controls at base + 10 * (r + 1) + part.
"""

from __future__ import annotations

import pytest
from picturelib.ui import smart_controls as ids


@pytest.mark.parametrize(
    ("category", "row", "opening", "closing"),
    [
        ("date", 0, 215, 216),
        ("place", 2, 335, 336),
        ("album", 5, 565, 566),
        ("path", 5, 765, 766),
    ],
)
def test_each_row_has_its_own_open_and_close_bracket(
    category: str, row: int, opening: int, closing: int
) -> None:
    """A row's brackets are parts 5 and 6 of the row, after its ``-`` (part 4).

    Args:
        category: The row category.
        row: The row.
        opening: The open bracket's ID.
        closing: The close bracket's ID.
    """
    assert (
        ids.row_control(category, row, ids.ROW_OPEN),
        ids.row_control(category, row, ids.ROW_CLOSE),
    ) == (
        opening,
        closing,
    )


@pytest.mark.parametrize(
    ("category", "row", "join"),
    [("date", 0, 217), ("folder", 4, 457), ("album", 5, 567), ("path", 5, 767)],
)
def test_each_row_has_its_own_and_or_button_after_its_close_bracket(
    category: str, row: int, join: int
) -> None:
    """A row's AND/OR to the next row (T235) is part 7 of the row, after its close bracket (6).

    Args:
        category: The row category.
        row: The row.
        join: The AND/OR button's ID.
    """
    assert ids.row_control(category, row, ids.ROW_JOIN) == join


@pytest.mark.parametrize(
    ("category", "row", "main"),
    [
        ("date", 0, 211),
        ("place", 3, 341),
        ("folder", 5, 461),
        ("album", 0, 512),
        ("album", 5, 562),
        ("path", 0, 712),
        ("path", 5, 762),
    ],
)
def test_a_rows_main_control_is_its_field_but_a_fixed_subject_rows_is_its_operator(
    category: str, row: int, main: int
) -> None:
    """Album and path rows have fixed subjects, so vertical movement takes their operators.

    Args:
        category: The row category.
        row: The row.
        main: The main control's ID.
    """
    assert ids.main_control(category, row) == main
