"""Tests for the natural sort keys stored in ``path_sort`` and ``name_sort`` (tasks T016).

Research R7 fixes the key layout because the keys are persisted and compared by SQLite BINARY
(UTF-8 bytes); spec FR-053 fixes the order. Orders below are written by hand and checked by
sorting on the UTF-8 encoded keys, which is what an index on the column does.
"""

from __future__ import annotations

import pytest
from picturelib.domain.paths import name_sort_key, path_sort_key

SAJIN_NFC = "\uc0ac\uc9c4"  # "사진" (photo) as two precomposed Hangul syllables
SAJIN_NFD = "\u1109\u1161\u110c\u1175\u11ab"  # the same word as conjoining jamo


def _sort_paths(paths: list[str]) -> list[str]:
    """Sort paths the way SQLite orders the stored key column.

    Args:
        paths: Paths in any order.

    Returns:
        The paths ordered by the UTF-8 bytes of their ``path_sort_key``.
    """
    return sorted(paths, key=lambda p: path_sort_key(p).encode("utf-8"))


@pytest.mark.parametrize(
    "want",
    [
        pytest.param(["IMG_9.jpg", "IMG_10.jpg"], id="numbers-by-value"),
        pytest.param(["a.jpg", "B.jpg"], id="case-insensitive"),
        pytest.param(
            ["img006.jpg", "img007.jpg", "img7.jpg", "img8.jpg", "img010.jpg"], id="leading-zeros"
        ),
        pytest.param(["a/z.jpg", "a b/c.jpg", "a-b/c.jpg"], id="segment-first"),
        pytest.param(["Photos", "Photos/a.jpg"], id="shorter-path-first"),
        pytest.param(["a", "a1", "ab"], id="end-before-number-before-letter"),
        pytest.param(["B.jpg", "b.jpg"], id="case-only-codepoint-tiebreak"),
        pytest.param(["strasse.jpg", "straße.jpg", "strast.jpg"], id="casefold-not-lower"),
        pytest.param(["strasse1", "straße1", "strast1"], id="casefold-before-number"),
        pytest.param(
            [SAJIN_NFC + "/a.jpg", SAJIN_NFC + "2.jpg", SAJIN_NFC + "10.jpg"], id="hangul"
        ),
        pytest.param(["d/" + "9" * 99, "d/1" + "0" * 99], id="99-vs-100-digits"),
        pytest.param(["d/9", "d/10"], id="1-vs-2-digits"),
        pytest.param(
            ["2", "9" * 99, "1" + "0" * 99, "9" * 254, "1" + "0" * 254, "2" + "0" * 254],
            id="up-to-255-digits",
        ),
    ],
)
def test_path_sort_key_orders_naturally(want: list[str]) -> None:
    """Byte order of the keys equals the natural order of FR-053.

    Args:
        want: Paths in the expected order; they are sorted from the reverse order.
    """
    assert _sort_paths(list(reversed(want))) == want


def test_path_sort_key_layout() -> None:
    r"""Segments join with ``\x01``; numbers are ``\x02`` + 3-digit length; the tail is the path.

    The layout is persisted in the database, so a change needs a migration.
    """
    want = "photos\x01img_\x0200210.jpg\x01\x01Photos/IMG_10.jpg"
    assert path_sort_key("Photos/IMG_10.jpg") == want


def test_path_sort_key_drops_leading_zeros_from_number() -> None:
    """``007`` counts as the one-digit number ``7``; only the tail keeps the original zeros."""
    assert path_sort_key("img007") == "img\x020017\x01\x01img007"


def test_path_sort_key_normalises_hangul_to_nfc() -> None:
    """NFD and NFC spellings of a Korean path give the same NFC key, tail included."""
    want = "\x01" + SAJIN_NFC + "\x01\x01/" + SAJIN_NFC
    assert path_sort_key("/" + SAJIN_NFD) == want
    assert path_sort_key("/" + SAJIN_NFC) == want


def _sort_names(entries: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Sort ``(name, path)`` pairs the way SQLite orders the ``name_sort`` column.

    Args:
        entries: ``(file name, identity key)`` pairs in any order.

    Returns:
        The pairs ordered by the UTF-8 bytes of their ``name_sort_key``.
    """
    return sorted(entries, key=lambda e: name_sort_key(e[0], e[1]).encode("utf-8"))


@pytest.mark.parametrize(
    "want",
    [
        pytest.param([("IMG_9.jpg", "/b/IMG_9.jpg"), ("IMG_10.jpg", "/a/IMG_10.jpg")], id="name"),
        pytest.param([("A.jpg", "/y/A.jpg"), ("a.jpg", "/z/a.jpg")], id="tie-by-path"),
        pytest.param([("a.jpg", "/y/A.jpg"), ("A.jpg", "/z/A.jpg")], id="tie-ignores-name-case"),
        pytest.param([("A.jpg", "/y/A.jpg"), ("a.jpg", "/y/a.jpg")], id="tie-codepoint"),
        pytest.param([("a", "/z/a"), ("a b", "/a/a b")], id="shorter-name-first"),
    ],
)
def test_name_sort_key_orders_by_name_then_path(want: list[tuple[str, str]]) -> None:
    """File names sort naturally; equal names fall back to the NFC path's code points.

    Args:
        want: ``(name, path)`` pairs in the expected order.
    """
    assert _sort_names(list(reversed(want))) == want


def test_name_sort_key_layout() -> None:
    r"""The name key is the name's segment key, ``\x01\x01`` and the NFC path."""
    want = "img_\x0200210.jpg\x01\x01/p/IMG_10.jpg"
    assert name_sort_key("IMG_10.jpg", "/p/IMG_10.jpg") == want


def test_name_sort_key_normalises_hangul_to_nfc() -> None:
    """NFD name and path give the same key as their NFC spelling."""
    want = SAJIN_NFC + ".jpg\x01\x01/p/" + SAJIN_NFC + ".jpg"
    assert name_sort_key(SAJIN_NFD + ".jpg", "/p/" + SAJIN_NFD + ".jpg") == want
    assert name_sort_key(SAJIN_NFC + ".jpg", "/p/" + SAJIN_NFC + ".jpg") == want
