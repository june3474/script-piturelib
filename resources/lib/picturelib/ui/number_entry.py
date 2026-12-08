"""The state of a number entered in the date window, without Kodi (T241).

Contract: album-manager-ui §4 "날짜 입력 창", which also enters the day count of "In the last N
days" and the smart album's limit. The line is one block of digits, always active, without a
format. It starts on the current number; the first digit typed replaces it and later ones append,
up to five (36500 is the largest valid day count, 10000 the largest limit); a sixth starts a new
number. Nothing is clamped or checked: the ranges are the Check's job, so 0 and 99999 come back
as typed. With the typed digits all deleted the line shows the current number again.
"""

from __future__ import annotations

# The digits of the largest valid number, the day count 36500.
_MAX_DIGITS = 5


class NumberEntry:
    """The number being entered in the date window: a day count or a limit."""

    def __init__(self, initial: int | None) -> None:
        """Start on the current number, nothing typed.

        Args:
            initial: The number, or ``None`` (the line is then empty).
        """
        self._initial = initial
        self._typed = ""

    @property
    def template(self) -> None:
        """No format: the window's title is the heading alone and its ``<``, ``>`` are hidden."""
        return None

    @property
    def value(self) -> str | None:
        """The number as text without leading zeros; the initial one if nothing is typed.

        ``None`` with nothing typed and no initial number.
        """
        if self._typed:
            return str(int(self._typed))
        return None if self._initial is None else str(self._initial)

    def segments(self) -> list[tuple[str, bool]]:
        """Return the line as one active block: the typed digits, else the initial number.

        Returns:
            One ``(text, True)`` pair; the text is empty with nothing typed and no initial.
        """
        if self._typed or self._initial is None:
            return [(self._typed, True)]
        return [(str(self._initial), True)]

    def press_digit(self, digit: int) -> None:
        """Type a digit; after five typed digits it starts a new number.

        Args:
            digit: 0 to 9.

        Raises:
            ValueError: If ``digit`` is not 0 to 9.
        """
        if not 0 <= digit <= 9:
            raise ValueError(f"not a digit: {digit}")
        if len(self._typed) == _MAX_DIGITS:
            self._typed = ""
        self._typed += str(digit)

    def previous(self) -> None:
        """Do nothing: there is no other block."""

    def next(self) -> None:
        """Do nothing: there is no other block."""

    def backspace(self) -> None:
        """Drop the last typed digit, if any."""
        self._typed = self._typed[:-1]
