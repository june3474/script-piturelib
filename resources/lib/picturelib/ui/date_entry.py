"""The state of the add-on's date input window, without Kodi (T237).

Contract: album-manager-ui §4 "날짜 입력 창". The date line has three blocks, day (two digits),
month (two) and year (four), in the order and with the literals of the regional format
(:mod:`.date_format`). Digits fill the active block; a full block, or one no further digit could
make valid (day 4-9, month 2-9 as the first digit), takes its number clamped to a real date and
hands over to the next block. Day 1..days of the month, month 1..12, year 1..9999; after any
month or year change the day is clamped again, so the date is always valid.
"""

from __future__ import annotations

import calendar
import datetime
import re

from .date_format import DAY, MONTH, TEXT, WIDTHS, YEAR, DateFormat, block

_LETTERS = {DAY: "D", MONTH: "M", YEAR: "Y"}
# The first digit after which no second one could follow: day 40+, month 20+ do not exist.
_COMPLETE_FIRST_DIGIT = {DAY: 4, MONTH: 2}
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _iso_date(text: str | None) -> datetime.date | None:
    """Read a ``YYYY-MM-DD`` date.

    Args:
        text: The date, or ``None``.

    Returns:
        The date, or ``None`` if ``text`` is not a real date in exactly that form.
    """
    if text is None or not _ISO_DATE.match(text):
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def _clamp(number: int, low: int, high: int) -> int:
    """Keep a number within bounds.

    Args:
        number: The number.
        low: The smallest allowed.
        high: The largest allowed.

    Returns:
        The number, moved to the nearest bound if outside.
    """
    return max(low, min(number, high))


def _days(year: int, month: int) -> int:
    """Return the number of days of a month.

    Args:
        year: The year.
        month: The month, 1-12.

    Returns:
        28 to 31.
    """
    return calendar.monthrange(year, month)[1]


def _with(date: datetime.date, kind: str, number: int) -> datetime.date:
    """Set one block of a date, clamped, with the day clamped to the resulting month.

    Args:
        date: The date before.
        kind: ``"day"``, ``"month"`` or ``"year"``.
        number: The typed number.

    Returns:
        The new date.
    """
    if kind == DAY:
        return date.replace(day=_clamp(number, 1, _days(date.year, date.month)))
    year, month = date.year, date.month
    if kind == MONTH:
        month = _clamp(number, 1, 12)
    else:
        year = _clamp(number, 1, 9999)
    return datetime.date(year, month, min(date.day, _days(year, month)))


class DateEntry:
    """The date being entered in the date window."""

    def __init__(self, fmt: DateFormat, initial: str | None, today: str) -> None:
        """Start on ``initial`` if it is a valid date, else on ``today``; the first block active.

        Args:
            fmt: The regional format.
            initial: The date to start on, ``YYYY-MM-DD``, or ``None``.
            today: Today's device-local date, ``YYYY-MM-DD``.
        """
        self._format = fmt
        self._date = _iso_date(initial) or datetime.date.fromisoformat(today)
        self._active = 0
        self._typed = ""

    @property
    def template(self) -> str:
        """The format as shown to the user, such as ``"DD/MM/YYYY"``."""
        return self._format.template

    @property
    def text(self) -> str:
        """The date line as shown."""
        return "".join(text for text, _ in self.segments())

    @property
    def active(self) -> int:
        """The active block's position in display order, 0 to 2."""
        return self._active

    @property
    def typing(self) -> bool:
        """Whether the active block is being typed (has typed digits)."""
        return bool(self._typed)

    @property
    def value(self) -> str:
        """The date, ``YYYY-MM-DD``; a block being typed counts as ``next`` would finish it."""
        return self._finished().isoformat()

    def segments(self) -> list[tuple[str, bool]]:
        """Return the date line as ``(text, active)`` pairs in display order.

        A block not being typed shows its number zero-padded; the block being typed shows the
        typed digits followed by the format letters of the missing positions (``1D``, ``20YY``).

        Returns:
            The pairs; only the active block is active, literals never are.
        """
        numbers: dict[str, int] = {
            DAY: self._date.day,
            MONTH: self._date.month,
            YEAR: self._date.year,
        }
        segments: list[tuple[str, bool]] = []
        for part in self._format.parts:
            if part.kind == TEXT:
                segments.append((part.text, False))
                continue
            width = WIDTHS[part.kind]
            active = self._format.order.index(part.kind) == self._active
            if active and self._typed:
                shown = self._typed + _LETTERS[part.kind] * (width - len(self._typed))
            else:
                shown = block(part.kind, numbers[part.kind])
            segments.append((shown, active))
        return segments

    def press_digit(self, digit: int) -> None:
        """Type a digit into the active block; a completed block moves to the next one.

        Args:
            digit: 0 to 9.

        Raises:
            ValueError: If ``digit`` is not 0 to 9.
        """
        if not 0 <= digit <= 9:
            raise ValueError(f"not a digit: {digit}")
        self._typed += str(digit)
        kind = self._kind()
        first = _COMPLETE_FIRST_DIGIT.get(kind, 10)
        if len(self._typed) == WIDTHS[kind] or (len(self._typed) == 1 and digit >= first):
            self.next()

    def previous(self) -> None:
        """Finish the block being typed and make the previous block active (none at the first)."""
        self._finish()
        self._active = max(0, self._active - 1)

    def next(self) -> None:
        """Finish the block being typed and make the next block active (none at the last)."""
        self._finish()
        self._active = min(2, self._active + 1)

    def backspace(self) -> None:
        """Drop the last typed digit, or make the previous block active if none is typed.

        With the last typed digit dropped the block shows its value from before the typing.
        """
        if self._typed:
            self._typed = self._typed[:-1]
        else:
            self._active = max(0, self._active - 1)

    def _kind(self) -> str:
        """Return the active block's kind.

        Returns:
            ``"day"``, ``"month"`` or ``"year"``.
        """
        return self._format.order[self._active]

    def _finished(self) -> datetime.date:
        """Return the date with the block being typed finished, without changing the state.

        Returns:
            The date.
        """
        if not self._typed:
            return self._date
        return _with(self._date, self._kind(), int(self._typed))

    def _finish(self) -> None:
        """Give the block being typed its number and end the typing."""
        self._date = self._finished()
        self._typed = ""
