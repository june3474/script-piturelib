"""Kodi's regional short date format, read for the add-on's date input window (T237).

Kodi gives the format in two forms (``xbmc.getRegion``, ``ModuleXbmc.cpp``):

- Kodi 21 ``dateshortraw``: Kodi's own format (``LangInfo.cpp`` ``shortDateFormats``, parsed by
  ``CDateTime::GetAsLocalizedDate``): ``D``/``DD`` day, ``M``/``MM`` month, ``mmm`` month name,
  ``YY``/``YYYY`` year, ``'quoted'`` text (``''`` is one quote), anything else literal.
- Kodi 20 ``dateshort``: the same format after string replaces into strftime style, such as
  ``%d/%m/%Y`` or ``%-d-mmm-YY`` (``%#d`` on Windows).

:func:`parse` reads both and never raises; a format without exactly one day, month and year
is replaced by :data:`DEFAULT`. The date window always takes two-digit days and months and
four-digit years, so the parsed format is normalised to ``DD``, ``MM`` and ``YYYY``.

:func:`render` shows a stored ``YYYY-MM-DD`` date in a format, as the date window shows it (T240);
:func:`block` is the one zero-padded number text both use.
"""

from __future__ import annotations

import datetime
import re
from typing import NamedTuple, Optional, Tuple

DAY = "day"
MONTH = "month"
YEAR = "year"
TEXT = "text"


class Part(NamedTuple):
    """One part of a date format.

    Attributes:
        kind: ``"day"``, ``"month"``, ``"year"`` or ``"text"``.
        text: The literal text of a ``"text"`` part; empty for the others.
    """

    kind: str
    text: str = ""


class DateFormat(NamedTuple):
    """A normalised date format: one day, one month and one year with literals between.

    Attributes:
        parts: The parts in display order.
    """

    parts: tuple[Part, ...]

    @property
    def order(self) -> tuple[str, ...]:
        """The three numeric kinds in display order, such as ``("year", "month", "day")``."""
        return tuple(part.kind for part in self.parts if part.kind != TEXT)

    @property
    def template(self) -> str:
        """The format as shown to the user, such as ``"DD/MM/YYYY"``."""
        return "".join(_LETTERS.get(part.kind, part.text) for part in self.parts)


_LETTERS = {DAY: "DD", MONTH: "MM", YEAR: "YYYY"}
WIDTHS = {DAY: 2, MONTH: 2, YEAR: 4}
"""The digits of each block: day and month two, year four."""
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
# strftime directive letters that are date blocks; any other directive is dropped.
_DIRECTIVES = {"d": DAY, "m": MONTH, "b": MONTH, "B": MONTH, "Y": YEAR, "y": YEAR}
# Kodi's run letters (either case); a run of three or more D is a weekday name.
_RUNS = {"d": DAY, "m": MONTH, "y": YEAR}
_Token = Tuple[Optional[Part], int]


def _directive(text: str, start: int) -> _Token:
    """Read a strftime directive after its ``%``.

    Args:
        text: The format.
        start: The index after the ``%``.

    Returns:
        The block, or ``None`` for any other directive, and the index after the directive.
    """
    end = start + 1 if text[start : start + 1] in ("-", "#") else start
    letter = text[end : end + 1]
    kind = _DIRECTIVES.get(letter) if letter else None
    return (Part(kind) if kind else None), end + 1


def _quoted(text: str, start: int) -> _Token:
    """Read quoted text after its opening quote; ``''`` in it is one quote.

    Args:
        text: The format.
        start: The index after the opening quote.

    Returns:
        The text (``None`` if empty) and the index after the closing quote; unterminated text
        runs to the end.
    """
    chars: list[str] = []
    index = start
    while index < len(text):
        if text[index] != "'":
            chars.append(text[index])
            index += 1
        elif text[index + 1 : index + 2] == "'":
            chars.append("'")
            index += 2
        else:
            index += 1
            break
    return (Part(TEXT, "".join(chars)) if chars else None), index


def _run(text: str, start: int) -> _Token:
    """Read a run of one Kodi letter (``D``, ``d``, ``M``, ``m``, ``Y`` or ``y``).

    Args:
        text: The format.
        start: The index of the run's first letter.

    Returns:
        The block, or ``None`` for a weekday name, and the index after the run.
    """
    letter = text[start]
    end = start
    while end < len(text) and text[end] == letter:
        end += 1
    kind = _RUNS[letter.lower()]
    if kind == DAY and end - start > 2:
        return None, end
    return Part(kind), end


def _token(text: str, start: int) -> _Token:
    """Read one token of a Kodi or strftime format.

    Args:
        text: The format.
        start: The index of the token.

    Returns:
        The part (``None`` if dropped) and the index after the token.
    """
    char = text[start]
    if char == "%":
        return _directive(text, start + 1)
    if char == "'":
        return _quoted(text, start + 1)
    if char.lower() in _RUNS:
        return _run(text, start)
    return Part(TEXT, char), start + 1


def _scan(text: str) -> list[Part]:
    """Split a format into parts, merging adjacent literals.

    Args:
        text: The format.

    Returns:
        The parts, blocks not yet checked.
    """
    parts: list[Part] = []
    index = 0
    while index < len(text):
        part, index = _token(text, index)
        if part is None:
            continue
        if part.kind == TEXT and parts and parts[-1].kind == TEXT:
            parts[-1] = Part(TEXT, parts[-1].text + part.text)
        else:
            parts.append(part)
    return parts


def parse(text: str) -> DateFormat:
    """Read a Kodi or strftime date format.

    Args:
        text: The format, as ``getRegion('dateshortraw')`` or Kodi 20 ``getRegion('dateshort')``
            gives it.

    Returns:
        The normalised format, or :data:`DEFAULT` if it has not exactly one day, month and year.
    """
    parsed = DateFormat(tuple(_scan(text)))
    if sorted(parsed.order) != [DAY, MONTH, YEAR]:
        return DEFAULT
    return parsed


DEFAULT = DateFormat(
    (Part(YEAR), Part(TEXT, "-"), Part(MONTH), Part(TEXT, "-"), Part(DAY)),
)


def block(kind: str, number: int) -> str:
    """Give a block's number as shown, zero-padded to the block's width.

    Args:
        kind: ``"day"``, ``"month"`` or ``"year"``.
        number: The block's number.

    Returns:
        The text, such as ``"05"`` or ``"0099"``.
    """
    return f"{number:0{WIDTHS[kind]}}"


def render(fmt: DateFormat, value: str) -> str:
    """Show a stored date in a format, as the date window shows it.

    Args:
        fmt: The format.
        value: The stored date, ``YYYY-MM-DD``.

    Returns:
        The date in the format, such as ``"05/03/2024"``; ``value`` unchanged if it is not a real
        date in exactly the ``YYYY-MM-DD`` form.
    """
    if not _ISO_DATE.match(value):
        return value
    try:
        date = datetime.date.fromisoformat(value)
    except ValueError:
        return value
    numbers = {DAY: date.day, MONTH: date.month, YEAR: date.year}
    return "".join(
        part.text if part.kind == TEXT else block(part.kind, numbers[part.kind])
        for part in fmt.parts
    )
