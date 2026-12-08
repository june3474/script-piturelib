"""Tests for album names, display width and public IDs (tasks T017).

Rules come from PRD §7.5 and data-model §5: names are stripped and NFC-normalised, must not be
empty, and have a display width of at most 40 where East Asian Width W/F counts 2, combining marks
0 and everything else 1. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import re

import pytest
from picturelib.domain.names import (
    NAME_EMPTY,
    NAME_TOO_WIDE,
    cmp_key,
    display_width,
    is_system_id,
    is_user_id,
    new_public_id,
    normalize_name,
    validate_album_name,
    with_suffix,
)

GA = "\uac00"  # Hangul syllable GA, East Asian Width W
GA_NFD = "\u1100\u1161"  # the same syllable as conjoining jamo (widths W + N)
SAJIN_NFC = "\uc0ac\uc9c4"  # Korean "sajin" (photo), precomposed
SAJIN_NFD = "\u1109\u1161\u110c\u1175\u11ab"  # the same word as conjoining jamo
IDEOGRAPHIC_SPACE = "\u3000"
ACUTE = "\u0301"  # combining acute accent, category Mn
ENCLOSING_CIRCLE = "\u20dd"  # combining enclosing circle, category Me


@pytest.mark.parametrize(
    ("name", "want"),
    [
        pytest.param("  Trip  ", "Trip", id="spaces"),
        pytest.param(
            "\t" + SAJIN_NFC + IDEOGRAPHIC_SPACE, SAJIN_NFC, id="tab-and-ideographic-space"
        ),
        pytest.param(" " + SAJIN_NFD + " ", SAJIN_NFC, id="nfd-to-nfc"),
        pytest.param("a  b", "a  b", id="inner-spaces-kept"),
        pytest.param("", "", id="empty"),
    ],
)
def test_normalize_name_strips_and_composes(name: str, want: str) -> None:
    """The stored name is the input without outer whitespace, in NFC.

    Args:
        name: Name as the user typed it.
        want: Hand-derived stored value.
    """
    assert normalize_name(name) == want


@pytest.mark.parametrize(
    ("text", "want"),
    [
        pytest.param("", 0, id="empty"),
        pytest.param("a" * 40, 40, id="ascii-40"),
        pytest.param(GA * 20, 40, id="hangul-20"),
        pytest.param("\u6f22\u5b57", 4, id="kanji"),
        pytest.param("\uff21", 2, id="fullwidth-F"),
        pytest.param("\uff71", 1, id="halfwidth-katakana-H"),
        pytest.param("\u00b0", 1, id="ambiguous-A-counts-1"),
        pytest.param("\U0001f600", 2, id="emoji-W"),
        pytest.param("e" + ACUTE, 1, id="combining-Mn"),
        pytest.param("a" + ENCLOSING_CIRCLE, 1, id="combining-Me"),
        pytest.param("a" + GA, 3, id="mixed"),
    ],
)
def test_display_width(text: str, want: int) -> None:
    """W and F count 2, combining marks 0, everything else 1.

    Args:
        text: Text to measure.
        want: Hand-counted display width.
    """
    assert display_width(text) == want


@pytest.mark.parametrize(
    ("name", "want"),
    [
        pytest.param("Trip", None, id="plain"),
        pytest.param("  Trip  ", None, id="outer-spaces-not-rejected"),
        pytest.param("", NAME_EMPTY, id="empty"),
        pytest.param("   ", NAME_EMPTY, id="blank"),
        pytest.param(IDEOGRAPHIC_SPACE + "\t", NAME_EMPTY, id="unicode-blank"),
        pytest.param(GA * 20, None, id="hangul-20-is-40"),
        pytest.param(GA * 21, NAME_TOO_WIDE, id="hangul-21-is-42"),
        pytest.param(GA_NFD * 20, None, id="nfd-hangul-measured-after-nfc"),
        pytest.param("a" * 40, None, id="ascii-40"),
        pytest.param("a" * 41, NAME_TOO_WIDE, id="ascii-41"),
        pytest.param("a" * 39 + GA, NAME_TOO_WIDE, id="40-chars-41-wide"),
        pytest.param("a" * 40 + ACUTE, None, id="combining-adds-0"),
        pytest.param("  " + "a" * 40 + "  ", None, id="measured-after-strip"),
    ],
)
def test_validate_album_name(name: str, want: str | None) -> None:
    """A name is checked after stripping and NFC; empty and wider than 40 are rejected.

    Args:
        name: Name as the user typed it.
        want: Expected error code, or None when the name is valid.
    """
    assert validate_album_name(name) == want


@pytest.mark.parametrize(
    ("text", "want"),
    [
        pytest.param("Trip", "trip", id="lower"),
        pytest.param("TRIP", "trip", id="upper"),
        pytest.param("Stra\u00dfe", "strasse", id="casefold-sharp-s"),
        pytest.param("A\u0308", "\u00e4", id="nfd-latin"),
        pytest.param(SAJIN_NFD, SAJIN_NFC, id="nfd-hangul"),
        pytest.param(" Trip ", " trip ", id="no-strip"),
    ],
)
def test_cmp_key_is_nfc_casefold(text: str, want: str) -> None:
    """The comparison key is NFC followed by ``casefold()``.

    Args:
        text: Text to compare.
        want: Hand-derived comparison key.
    """
    assert cmp_key(text) == want


@pytest.mark.parametrize(
    ("name", "number", "want"),
    [
        pytest.param("Trip", 2, "Trip (2)", id="short"),
        pytest.param("Trip", 10, "Trip (10)", id="two-digit-number"),
        pytest.param("a" * 36, 2, "a" * 36 + " (2)", id="exactly-40"),
        pytest.param("a" * 37, 2, "a" * 36 + " (2)", id="41-cut-to-40"),
        pytest.param("a" * 40, 2, "a" * 36 + " (2)", id="ascii-40"),
        pytest.param("a" * 40, 10, "a" * 35 + " (10)", id="longer-suffix"),
        pytest.param(GA * 20, 2, GA * 18 + " (2)", id="hangul"),
        pytest.param("a" * 35 + GA * 2, 2, "a" * 35 + " (2)", id="wide-char-does-not-fit"),
        pytest.param(("e" + ACUTE) * 40, 2, ("e" + ACUTE) * 36 + " (2)", id="combining"),
    ],
)
def test_with_suffix_cuts_name_to_fit_width(name: str, number: int, want: str) -> None:
    """Appends `` (n)`` and cuts the name part so the whole stays within width 40.

    Args:
        name: Normalised album name.
        number: Suffix number.
        want: Hand-derived result.
    """
    assert with_suffix(name, number) == want


def test_new_public_id_is_lowercase_uuid() -> None:
    """User album IDs are canonical lowercase UUID strings."""
    public_id = new_public_id()
    pattern = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    assert re.fullmatch(pattern, public_id)
    assert is_user_id(public_id)


def test_new_public_id_differs_per_call() -> None:
    """Each new album gets its own ID."""
    assert new_public_id() != new_public_id()


@pytest.mark.parametrize(
    ("public_id", "want"),
    [
        pytest.param("system.recent", True, id="word"),
        pytest.param("system.recently-added", True, id="hyphen"),
        pytest.param("system.2024", True, id="digits"),
        pytest.param("system.", False, id="empty-name"),
        pytest.param("System.recent", False, id="upper-prefix"),
        pytest.param("system.Recent", False, id="upper-name"),
        pytest.param("system.a_b", False, id="underscore"),
        pytest.param("system.a.b", False, id="second-dot"),
        pytest.param("systemXrecent", False, id="dot-is-literal"),
        pytest.param("xsystem.recent", False, id="prefix-anchored"),
        pytest.param("system.recent\n", False, id="trailing-newline"),
        pytest.param("123e4567-e89b-12d3-a456-426614174000", False, id="uuid"),
    ],
)
def test_is_system_id(public_id: str, want: bool) -> None:
    r"""System IDs match ``^system\.[a-z0-9-]+$`` exactly.

    Args:
        public_id: Candidate public ID.
        want: Expected result.
    """
    assert is_system_id(public_id) is want


@pytest.mark.parametrize(
    ("public_id", "want"),
    [
        pytest.param("123e4567-e89b-12d3-a456-426614174000", True, id="lower"),
        pytest.param("123E4567-E89B-12D3-A456-426614174000", False, id="upper"),
        pytest.param("123E4567-e89b-12d3-a456-426614174000", False, id="upper-first-group"),
        pytest.param("123e4567-e89b-12d3-a456-42661417400A", False, id="upper-last-group"),
        pytest.param("123e4567e89b12d3a456426614174000", False, id="no-hyphens"),
        pytest.param("{123e4567-e89b-12d3-a456-426614174000}", False, id="braces"),
        pytest.param("123e4567-e89b-12d3-a456-42661417400", False, id="short"),
        pytest.param("123e4567-e89b-12d3-a456-4266141740000", False, id="long"),
        pytest.param("123e4567-e89b-12d3-a456-42661417400g", False, id="non-hex"),
        pytest.param("123e4567-e89b-12d3-a456-426614174000\n", False, id="trailing-newline"),
        pytest.param("system.recent", False, id="system"),
        pytest.param("", False, id="empty"),
    ],
)
def test_is_user_id(public_id: str, want: bool) -> None:
    """User IDs are lowercase hyphenated UUIDs.

    Args:
        public_id: Candidate public ID.
        want: Expected result.
    """
    assert is_user_id(public_id) is want
