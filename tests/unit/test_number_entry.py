"""Tests for a number's state in the date window ``ui/number_entry.py`` (T241).

The date window also enters the day count of "In the last N days" and the limit: one block of
digits, no format. Keys in the helper :func:`_keys`: a digit presses it, ``<`` is previous, ``>``
next and ``b`` backspace. The ranges (1-36500 days, 1-10,000 items) are the Check's job, not the
entry's: 0 and 99999 come back as typed. Expected lines and values are hand-written.
"""

from __future__ import annotations

import pytest
from picturelib.ui.number_entry import NumberEntry


def _keys(entry: NumberEntry, keys: str) -> NumberEntry:
    """Press keys on an entry.

    Args:
        entry: The entry.
        keys: Digits, ``<`` (previous), ``>`` (next) and ``b`` (backspace).

    Returns:
        The same entry, for chaining.
    """
    for key in keys:
        if key == "<":
            entry.previous()
        elif key == ">":
            entry.next()
        elif key == "b":
            entry.backspace()
        else:
            entry.press_digit(int(key))
    return entry


@pytest.mark.parametrize(
    ("initial", "keys", "line", "value"),
    [
        (30, "", "30", "30"),
        (0, "", "0", "0"),
        (None, "", "", None),
        (30, "7", "7", "7"),
        (30, "12", "12", "12"),
        (None, "12", "12", "12"),
        (30, "36500", "36500", "36500"),
        (30, "123456", "6", "6"),
        (30, "1234567", "67", "67"),
        (30, "99999", "99999", "99999"),
        (30, "0", "0", "0"),
        (30, "000", "000", "0"),
        (30, "007", "007", "7"),
        (30, "12b", "1", "1"),
        (30, "1b", "30", "30"),
        (30, "1b5", "5", "5"),
        (None, "1b", "", None),
        (30, "b", "30", "30"),
        (None, "b", "", None),
        (30, "bb1", "1", "1"),
        (30, "<>", "30", "30"),
        (None, "<>", "", None),
        (30, "1<2>3", "123", "123"),
    ],
    ids=[
        "initial-shown",
        "initial-zero",
        "no-initial-empty",
        "first-digit-replaces",
        "later-digits-append",
        "no-initial-typed",
        "five-digits",
        "sixth-digit-starts-anew",
        "after-the-sixth-appends",
        "no-clamp-high",
        "zero-kept",
        "zeros-are-zero",
        "leading-zeros",
        "backspace-drops-last",
        "backspace-to-initial",
        "after-backspace-to-initial-replaces",
        "backspace-to-empty",
        "backspace-untouched",
        "backspace-untouched-empty",
        "backspaces-then-digit",
        "previous-next-untouched",
        "previous-next-empty",
        "previous-next-while-typing",
    ],
)
def test_keys_give_the_line_and_the_value(
    initial: int | None, keys: str, line: str, value: str | None
) -> None:
    """The one block, always active, shows the typed digits or the initial number.

    Args:
        initial: The number the entry starts on.
        keys: The keys pressed.
        line: The line shown.
        value: The number OK gives, as text; ``None`` for none.
    """
    entry = _keys(NumberEntry(initial), keys)

    assert (entry.segments(), entry.value) == ([(line, True)], value)


@pytest.mark.parametrize("digit", [-1, 10])
def test_a_non_digit_is_refused(digit: int) -> None:
    """Only 0 to 9 are digits; the entry stays as it was.

    Args:
        digit: The wrong digit.
    """
    entry = NumberEntry(30)

    with pytest.raises(ValueError, match="not a digit"):
        entry.press_digit(digit)
    assert entry.segments() == [("30", True)]
