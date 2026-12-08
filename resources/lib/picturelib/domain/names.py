"""Album names, display width and public IDs (PRD §7.5, data-model §5).

A name is stored stripped and in NFC, must not be empty and may be at most 40 columns wide, where
East Asian Width W and F count 2, combining marks 0 and every other character 1. The same width is
used to validate names in the UI and to cut imported names that get a number suffix.
"""

from __future__ import annotations

import re
import unicodedata
import uuid

NAME_EMPTY = "empty"
NAME_TOO_WIDE = "too_wide"

MAX_NAME_WIDTH = 40

_SYSTEM_ID = re.compile(r"system\.[a-z0-9-]+")
_USER_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def normalize_name(name: str) -> str:
    """Give the value a name is validated and stored as.

    Args:
        name: Name as the user typed it.

    Returns:
        The name without leading and trailing whitespace, in NFC.
    """
    return unicodedata.normalize("NFC", name.strip())


def _char_width(char: str) -> int:
    """Measure one character.

    Args:
        char: A single character.

    Returns:
        0 for a combining mark, 2 for East Asian Width W or F, otherwise 1.
    """
    if unicodedata.category(char) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def display_width(text: str) -> int:
    """Measure the display width of a text.

    Args:
        text: Text to measure.

    Returns:
        The sum of the character widths.
    """
    return sum(_char_width(char) for char in text)


def validate_album_name(name: str) -> str | None:
    """Check an album name, after normalisation, against the rules that need no database.

    Uniqueness is checked by the repository through ``cmp_key``.

    Args:
        name: Name as the user typed it.

    Returns:
        ``NAME_EMPTY`` or ``NAME_TOO_WIDE``, or None when the name is valid.
    """
    normalized = normalize_name(name)
    if not normalized:
        return NAME_EMPTY
    if display_width(normalized) > MAX_NAME_WIDTH:
        return NAME_TOO_WIDE
    return None


def cmp_key(text: str) -> str:
    """Build the comparison key used for name uniqueness and string conditions.

    Args:
        text: Text to compare.

    Returns:
        The text in NFC, then case-folded.
    """
    return unicodedata.normalize("NFC", text).casefold()


def with_suffix(name: str, number: int) -> str:
    """Append a `` (n)`` suffix, cutting the name part so the result stays within width 40.

    Args:
        name: Normalised album name.
        number: Suffix number, 2 or more.

    Returns:
        The name with the suffix, its end cut until the whole fits ``MAX_NAME_WIDTH``.
    """
    suffix = f" ({number})"
    room = MAX_NAME_WIDTH - display_width(suffix)
    while display_width(name) > room:
        name = name[:-1]
    return name + suffix


def new_public_id() -> str:
    """Create a public ID for a new user album.

    Returns:
        A random UUID in lower-case canonical form.
    """
    return str(uuid.uuid4())


def is_system_id(public_id: str) -> bool:
    """Tell whether a public ID has the system album form.

    Args:
        public_id: Candidate public ID.

    Returns:
        True for ``system.`` followed by lower-case letters, digits and hyphens.
    """
    return _SYSTEM_ID.fullmatch(public_id) is not None


def is_user_id(public_id: str) -> bool:
    """Tell whether a public ID has the user album form.

    Args:
        public_id: Candidate public ID.

    Returns:
        True for a lower-case hyphenated UUID.
    """
    return _USER_ID.fullmatch(public_id) is not None
