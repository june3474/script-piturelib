"""Tests for the date input window's state ``ui/date_entry.py`` (T237).

Contract: album-manager-ui §4 "날짜 입력 창". Keys in the helper :func:`_keys`: a digit presses
it, ``<`` is the previous block, ``>`` the next block, ``b`` backspace. Expected dates and lines
are hand-written; month lengths are the Gregorian ones (2024 leap, 2023 and 1900 not).
"""

from __future__ import annotations

import datetime
import itertools
import random

import pytest
from picturelib.ui import date_format
from picturelib.ui.date_entry import DateEntry

TODAY = "2026-12-01"


def _entry(fmt: str, initial: str | None = "2024-03-05", today: str = TODAY) -> DateEntry:
    """Build an entry on a format given as text.

    Args:
        fmt: The regional format, such as ``"DD/MM/YYYY"``.
        initial: The starting date.
        today: Today's date.

    Returns:
        The entry.
    """
    return DateEntry(date_format.parse(fmt), initial, today)


def _keys(entry: DateEntry, keys: str) -> DateEntry:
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


# --- start ---


@pytest.mark.parametrize(
    ("fmt", "text"),
    [
        ("YYYY-MM-DD", "2024-03-05"),
        ("DD/MM/YYYY", "05/03/2024"),
        ("MM/DD/YYYY", "03/05/2024"),
        ("D. M. YYYY", "05. 03. 2024"),
        ("YYYY'년 'MM'월 'DD'일'", "2024년 03월 05일"),
    ],
)
def test_starts_on_the_initial_date_in_the_formats_order(fmt: str, text: str) -> None:
    """The date line shows the initial date zero-padded in the format's order and literals.

    Args:
        fmt: The format.
        text: The expected date line.
    """
    entry = _entry(fmt)

    assert (entry.text, entry.value) == (text, "2024-03-05")


def test_template_is_the_normalised_format() -> None:
    """The window's title shows the format with two-digit day and month and four-digit year."""
    assert _entry("D. M. YYYY").template == "DD. MM. YYYY"


def test_without_initial_starts_on_today() -> None:
    """No current value starts on today."""
    assert _entry("DD/MM/YYYY", None, "2025-07-09").value == "2025-07-09"


@pytest.mark.parametrize(
    "initial",
    ["2024-02-30", "2023-02-29", "0000-01-01", "2024-13-01", "", "garbage", "20240305", "2024-3-5"],
)
def test_invalid_initial_starts_on_today(initial: str) -> None:
    """An initial value that is not a real ``YYYY-MM-DD`` date (year 1-9999) is replaced.

    Args:
        initial: The invalid initial value.
    """
    assert _entry("YYYY-MM-DD", initial, "2025-07-09").value == "2025-07-09"


@pytest.mark.parametrize("initial", ["0001-01-01", "9999-12-31", "2024-02-29"])
def test_boundary_initial_dates_are_kept(initial: str) -> None:
    """The first and last representable dates and a leap day are valid starts.

    Args:
        initial: The initial value.
    """
    assert _entry("YYYY-MM-DD", initial).value == initial


@pytest.mark.parametrize(
    ("fmt", "segments"),
    [
        (
            "YYYY-MM-DD",
            [("2024", True), ("-", False), ("03", False), ("-", False), ("05", False)],
        ),
        (
            "DD. MM. YYYY",
            [("05", True), (". ", False), ("03", False), (". ", False), ("2024", False)],
        ),
    ],
)
def test_first_block_is_active_and_nothing_is_typed(
    fmt: str, segments: list[tuple[str, bool]]
) -> None:
    """At the start the first block of the format is the active one.

    Args:
        fmt: The format.
        segments: The expected segments.
    """
    entry = _entry(fmt)

    assert (entry.segments(), entry.active, entry.typing) == (segments, 0, False)


# --- typing display ---


@pytest.mark.parametrize(
    ("fmt", "keys", "text"),
    [
        ("YYYY-MM-DD", "2", "2YYY-03-05"),
        ("YYYY-MM-DD", "20", "20YY-03-05"),
        ("YYYY-MM-DD", "202", "202Y-03-05"),
        ("YYYY-MM-DD", "20240", "2024-0M-05"),
        ("YYYY-MM-DD", "20241", "2024-1M-05"),
        ("YYYY-MM-DD", "2024011", "2024-01-1D"),
        ("DD/MM/YYYY", "1", "1D/03/2024"),
        ("DD/MM/YYYY", "120", "12/0M/2024"),
        ("DD/MM/YYYY", "121019", "12/10/19YY"),
        ("MM/DD/YYYY", "1", "1M/05/2024"),
        ("MM/DD/YYYY", "103", "10/3D/2024"),
        ("DD. MM. YYYY", "3", "3D. 03. 2024"),
    ],
)
def test_block_being_typed_shows_its_digits_then_the_format_letters(
    fmt: str, keys: str, text: str
) -> None:
    """A block being typed shows what was typed, then the letters of the missing positions.

    Args:
        fmt: The format.
        keys: The keys pressed.
        text: The expected date line.
    """
    assert _keys(_entry(fmt), keys).text == text


def test_first_digit_clears_the_block_and_marks_it_typed() -> None:
    """The block's old value is not kept: ``1`` in a day of 05 reads ``1D``, not ``51``."""
    entry = _keys(_entry("DD/MM/YYYY"), "1")

    assert (entry.typing, entry.segments()[0]) == (True, ("1D", True))


def test_segments_mark_only_the_active_block() -> None:
    """After moving to the month the month block is the active one, literals never are."""
    entry = _keys(_entry("DD/MM/YYYY"), ">")

    assert entry.segments() == [
        ("05", False),
        ("/", False),
        ("03", True),
        ("/", False),
        ("2024", False),
    ]


# --- completion and auto-advance ---


@pytest.mark.parametrize(
    ("fmt", "keys", "active", "typing", "value"),
    [
        ("YYYY-MM-DD", "1999", 1, False, "1999-03-05"),
        ("YYYY-MM-DD", "19991", 1, True, "1999-01-05"),
        ("YYYY-MM-DD", "199911", 2, False, "1999-11-05"),
        ("DD/MM/YYYY", "21", 1, False, "2024-03-21"),
        ("DD/MM/YYYY", "3", 0, True, "2024-03-03"),
        ("DD/MM/YYYY", "30", 1, False, "2024-03-30"),
        ("DD/MM/YYYY", "4", 1, False, "2024-03-04"),
        ("DD/MM/YYYY", "9", 1, False, "2024-03-09"),
        ("DD/MM/YYYY", "0", 0, True, "2024-03-01"),
        ("MM/DD/YYYY", "2", 1, False, "2024-02-05"),
        ("MM/DD/YYYY", "9", 1, False, "2024-09-05"),
        ("MM/DD/YYYY", "1", 0, True, "2024-01-05"),
        ("MM/DD/YYYY", "0", 0, True, "2024-01-05"),
        ("MM/DD/YYYY", "12", 1, False, "2024-12-05"),
    ],
    ids=[
        "year-4-digits",
        "year-then-month-1-waits",
        "year-then-month",
        "day-2-digits",
        "day-3-waits",
        "day-30",
        "day-4-completes",
        "day-9-completes",
        "day-0-waits",
        "month-2-completes",
        "month-9-completes",
        "month-1-waits",
        "month-0-waits",
        "month-2-digits",
    ],
)
def test_completed_block_takes_its_number_and_moves_on(
    fmt: str, keys: str, active: int, typing: bool, value: str
) -> None:
    """A block is complete when full, or when no second digit could follow (day 4-9, month 2-9).

    Args:
        fmt: The format.
        keys: The keys pressed.
        active: The expected active block.
        typing: Whether the active block is still being typed.
        value: The expected date (a block still being typed counted as finished).
    """
    entry = _keys(_entry(fmt), keys)

    assert (entry.active, entry.typing, entry.value) == (active, typing, value)


def test_single_digit_day_completes_as_two_digits() -> None:
    """``5`` in the day block becomes ``05`` and the month becomes active."""
    entry = _keys(_entry("DD/MM/YYYY", "2024-03-21"), "5")

    assert (entry.text, entry.active) == ("05/03/2024", 1)


def test_last_block_stays_active_after_it_completes() -> None:
    """Completing the last block ends typing but does not move or wrap."""
    entry = _keys(_entry("YYYY-MM-DD"), "20240307")

    assert (entry.text, entry.active, entry.typing) == ("2024-03-07", 2, False)


def test_typing_again_in_a_completed_last_block_starts_over() -> None:
    """After the last block completed, the next digit clears it again."""
    entry = _keys(_entry("YYYY-MM-DD"), "202403071")

    assert (entry.text, entry.typing) == ("2024-03-1D", True)


def test_whole_date_typed_in_day_month_year_order() -> None:
    """Typing all eight digits in a DD/MM/YYYY format gives the date."""
    entry = _keys(_entry("DD/MM/YYYY"), "25121999")

    assert (entry.value, entry.text) == ("1999-12-25", "25/12/1999")


# --- clamping ---


@pytest.mark.parametrize(
    ("fmt", "initial", "keys", "value"),
    [
        ("DD/MM/YYYY", "2024-03-05", "00", "2024-03-01"),
        ("DD/MM/YYYY", "2024-04-05", "35", "2024-04-30"),
        ("DD/MM/YYYY", "2024-03-05", "39", "2024-03-31"),
        ("DD/MM/YYYY", "2024-02-05", "31", "2024-02-29"),
        ("DD/MM/YYYY", "2023-02-05", "30", "2023-02-28"),
        ("MM/DD/YYYY", "2024-03-05", "13", "2024-12-05"),
        ("MM/DD/YYYY", "2024-03-05", "00", "2024-01-05"),
        ("YYYY-MM-DD", "2024-03-05", "0000", "0001-03-05"),
        ("YYYY-MM-DD", "2024-03-05", "9999", "9999-03-05"),
    ],
    ids=[
        "day-00",
        "day-35-april",
        "day-39-march",
        "day-31-leap-feb",
        "day-30-feb",
        "month-13",
        "month-00",
        "year-0000",
        "year-9999",
    ],
)
def test_completed_block_is_clamped_to_a_real_date(
    fmt: str, initial: str, keys: str, value: str
) -> None:
    """Day 1..days of the month, month 1..12, year 1..9999.

    Args:
        fmt: The format.
        initial: The starting date.
        keys: The keys pressed.
        value: The expected date.
    """
    assert _keys(_entry(fmt, initial), keys).value == value


def test_clamped_block_shows_its_clamped_number() -> None:
    """The line shows the clamped number, not what was typed."""
    assert _keys(_entry("DD/MM/YYYY", "2024-04-05"), "35").text == "30/04/2024"


@pytest.mark.parametrize(
    ("fmt", "initial", "keys", "value"),
    [
        ("YYYY-MM-DD", "2024-01-31", ">02", "2024-02-29"),
        ("YYYY-MM-DD", "2023-01-31", ">02", "2023-02-28"),
        ("YYYY-MM-DD", "2024-03-31", ">04", "2024-04-30"),
        ("YYYY-MM-DD", "2024-02-29", "2023", "2023-02-28"),
        ("YYYY-MM-DD", "2024-02-29", "1900", "1900-02-28"),
        ("YYYY-MM-DD", "2024-02-29", "2000", "2000-02-29"),
        ("DD/MM/YYYY", "2024-02-29", ">>2023", "2023-02-28"),
        ("DD/MM/YYYY", "2024-01-31", ">2", "2024-02-29"),
    ],
    ids=[
        "month-to-leap-feb",
        "month-to-feb",
        "month-to-april",
        "year-to-common",
        "year-to-1900",
        "year-to-2000",
        "day-first-year-change",
        "day-first-month-change",
    ],
)
def test_day_is_clamped_again_after_month_or_year_change(
    fmt: str, initial: str, keys: str, value: str
) -> None:
    """Changing the month or year keeps the day within the new month's length at once.

    Args:
        fmt: The format.
        initial: The starting date.
        keys: The keys pressed.
        value: The expected date.
    """
    entry = _keys(_entry(fmt, initial), keys)

    assert entry.value == value


def test_reclamped_day_is_shown_at_once() -> None:
    """The day block shows the clamped day right after the month changed."""
    assert _keys(_entry("DD/MM/YYYY", "2024-01-31"), ">2").text == "29/02/2024"


# --- previous / next ---


@pytest.mark.parametrize(
    ("fmt", "keys", "text", "active"),
    [
        ("DD/MM/YYYY", "3>", "03/03/2024", 1),
        ("DD/MM/YYYY", "1<", "01/03/2024", 0),
        ("MM/DD/YYYY", "1>", "01/05/2024", 1),
        ("YYYY-MM-DD", "20>", "0020-03-05", 1),
        ("YYYY-MM-DD", "7>", "0007-03-05", 1),
        ("YYYY-MM-DD", ">>1>", "2024-03-01", 2),
        ("YYYY-MM-DD", ">1<", "2024-01-05", 0),
    ],
    ids=["day-next", "day-previous", "month-next", "year-2", "year-1", "last-next", "back"],
)
def test_previous_and_next_finish_the_block_with_its_digits(
    fmt: str, keys: str, text: str, active: int
) -> None:
    """A block being typed takes the digits it has (``3`` -> ``03``), then the active block moves.

    Args:
        fmt: The format.
        keys: The keys pressed.
        text: The expected date line.
        active: The expected active block.
    """
    entry = _keys(_entry(fmt), keys)

    assert (entry.text, entry.active, entry.typing) == (text, active, False)


@pytest.mark.parametrize(
    ("keys", "active"),
    [(">", 1), (">>", 2), (">>>", 2), (">>>>", 2), ("<", 0), (">><", 1), (">><<<", 0)],
)
def test_previous_and_next_stop_at_the_ends(keys: str, active: int) -> None:
    """The active block does not wrap from the last to the first or back.

    Args:
        keys: The keys pressed.
        active: The expected active block.
    """
    entry = _keys(_entry("DD/MM/YYYY"), keys)

    assert (entry.active, entry.value) == (active, "2024-03-05")


def test_next_on_the_last_block_still_finishes_it() -> None:
    """At the last block ``next`` does not move but ends the typing."""
    entry = _keys(_entry("YYYY-MM-DD"), ">>1>")

    assert (entry.active, entry.typing, entry.text) == (2, False, "2024-03-01")


def test_previous_on_the_first_block_still_finishes_it() -> None:
    """At the first block ``previous`` does not move but ends the typing."""
    entry = _keys(_entry("DD/MM/YYYY"), "2<")

    assert (entry.active, entry.typing, entry.text) == (0, False, "02/03/2024")


# --- backspace ---


def test_backspace_drops_the_last_typed_digit() -> None:
    """``20`` then backspace leaves ``2`` typed."""
    entry = _keys(_entry("YYYY-MM-DD"), "20b")

    assert (entry.text, entry.typing, entry.active) == ("2YYY-03-05", True, 0)


def test_backspace_of_the_only_digit_restores_the_value_from_before() -> None:
    """With no digit left the block is no longer typed and shows its old value."""
    entry = _keys(_entry("YYYY-MM-DD"), "2b")

    assert (entry.text, entry.typing, entry.active, entry.value) == (
        "2024-03-05",
        False,
        0,
        "2024-03-05",
    )


def test_backspace_without_typing_moves_to_the_previous_block() -> None:
    """Nothing typed: backspace makes the previous block active, no value changes."""
    entry = _keys(_entry("DD/MM/YYYY"), ">>b")

    assert (entry.active, entry.typing, entry.text) == (1, False, "05/03/2024")


def test_backspace_on_the_first_block_without_typing_changes_nothing() -> None:
    """At the first block with nothing typed, backspace does nothing."""
    entry = _keys(_entry("DD/MM/YYYY"), "b")

    assert (entry.active, entry.typing, entry.text) == (0, False, "05/03/2024")


def test_backspace_after_auto_advance_goes_back_without_changing_the_typed_block() -> None:
    """After ``5`` completed the day, backspace returns to the day, which keeps 05."""
    entry = _keys(_entry("DD/MM/YYYY", "2024-03-21"), "5b")

    assert (entry.active, entry.typing, entry.text) == (0, False, "05/03/2024")


def test_typing_after_backspace_starts_the_block_over() -> None:
    """Backspace to the previous block, then a digit clears that block."""
    entry = _keys(_entry("YYYY-MM-DD"), ">b1")

    assert entry.text == "1YYY-03-05"


# --- value while typing ---


@pytest.mark.parametrize(
    ("fmt", "keys", "value", "text"),
    [
        ("DD/MM/YYYY", "3", "2024-03-03", "3D/03/2024"),
        ("YYYY-MM-DD", "20", "0020-03-05", "20YY-03-05"),
        ("MM/DD/YYYY", "1", "2024-01-05", "1M/05/2024"),
        ("DD/MM/YYYY", "0", "2024-03-01", "0D/03/2024"),
        ("YYYY-MM-DD", "0", "0001-03-05", "0YYY-03-05"),
    ],
)
def test_value_counts_the_block_being_typed_without_changing_the_state(
    fmt: str, keys: str, value: str, text: str
) -> None:
    """``value`` finishes the typed block as ``next`` would, but the entry stays as it was.

    Args:
        fmt: The format.
        keys: The keys pressed.
        value: The expected value.
        text: The expected date line, still being typed.
    """
    entry = _keys(_entry(fmt), keys)

    assert entry.value == value
    assert (entry.text, entry.typing, entry.active) == (text, True, 0)


def test_value_of_a_typed_year_clamps_a_leap_day() -> None:
    """A year being typed that is not a leap year counts Feb 29 as Feb 28."""
    entry = _keys(_entry("YYYY-MM-DD", "2024-02-29"), "202")

    assert entry.value == "0202-02-28"


# --- input checks ---


@pytest.mark.parametrize("digit", [-1, 10, 42])
def test_press_digit_outside_0_to_9_is_refused(digit: int) -> None:
    """Only one decimal digit can be pressed; the entry stays as it was.

    Args:
        digit: The invalid digit.
    """
    entry = _entry("YYYY-MM-DD")

    with pytest.raises(ValueError, match=str(digit)):
        entry.press_digit(digit)
    assert (entry.text, entry.typing) == ("2024-03-05", False)


# --- invariants ---

INVARIANT_FORMATS = ["YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY", "DD. MM. YYYY"]
INVARIANT_STARTS = ["2024-02-29", "0001-01-01", "9999-12-31", "2023-01-31"]
KEYS = "0123456789<>b"


def _check_invariants(entry: DateEntry, keys: str) -> None:
    """Assert what must hold after every key.

    Args:
        entry: The entry.
        keys: The keys pressed so far, for the failure message.
    """
    datetime.date.fromisoformat(entry.value)
    assert len(entry.value) == 10, keys
    assert "".join(text for text, _ in entry.segments()) == entry.text, keys
    assert sum(active for _, active in entry.segments()) == 1, keys
    assert 0 <= entry.active <= 2, keys


@pytest.mark.parametrize("fmt", ["YYYY-MM-DD", "DD/MM/YYYY"])
@pytest.mark.parametrize("start", INVARIANT_STARTS)
def test_every_three_key_sequence_keeps_a_valid_date(fmt: str, start: str) -> None:
    """All 13**3 sequences of three keys keep the invariants after each key.

    Year-first and day-first orders; the random test below covers all formats.

    Args:
        fmt: The format.
        start: The starting date.
    """
    for keys in itertools.product(KEYS, repeat=3):
        entry = _entry(fmt, start)
        for index in range(3):
            _keys(entry, keys[index])
            _check_invariants(entry, "".join(keys[: index + 1]))


@pytest.mark.parametrize("fmt", INVARIANT_FORMATS)
@pytest.mark.parametrize("start", INVARIANT_STARTS)
def test_random_key_sequences_keep_a_valid_date(fmt: str, start: str) -> None:
    """Long random sequences keep the invariants after each key.

    Args:
        fmt: The format.
        start: The starting date.
    """
    rng = random.Random(f"{fmt}{start}")
    for _ in range(150):
        entry = _entry(fmt, start)
        keys = ""
        for _ in range(rng.randint(1, 20)):
            key = rng.choice(KEYS)
            keys += key
            _keys(entry, key)
            _check_invariants(entry, keys)


# --- the row's value button shows what the window shows (T240) ---

PINNED_FORMATS = [
    "DD/MM/YYYY",
    "MM/DD/YYYY",
    "YYYY/MM/DD",
    "D/M/YYYY",
    "YYYY-MM-DD",
    "YYYY-M-D",
    "D. M. YYYY",
    "D-mmm-YY",
    "%d/%m/%Y",
    "%-d. %-m. %Y",
    "%#d/%#m/%Y",
    "YYYY'년 'MM'월 'DD'일'",
    "",
]
PINNED_DATES = ["2024-03-05", "0099-11-09", "0001-01-01", "9999-12-31", "2024-02-29"]


@pytest.mark.parametrize("fmt", PINNED_FORMATS)
@pytest.mark.parametrize("value", PINNED_DATES)
def test_render_gives_the_date_line_the_window_opens_with(fmt: str, value: str) -> None:
    """``date_format.render`` (the row's button) and the window's first date line never differ.

    Args:
        fmt: The format.
        value: The stored date.
    """
    parsed = date_format.parse(fmt)

    assert date_format.render(parsed, value) == DateEntry(parsed, value, TODAY).text
