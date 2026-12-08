"""Tests for the exclusion path repository ``storage/exclusions.py`` (tasks T059, PRD §7.3.3).

Exclusion paths are the identity keys a removal marked "never add again", each a ``file`` or a
``folder``. They are stored apart from the glob patterns and taken literally: ``*`` and ``[`` are
plain characters. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import unicodedata

import fakekodi
import pytest
from picturelib.storage import db, exclusions
from picturelib.storage.exclusions import Exclusion

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
SEOUL_NFC = "서울"


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Fix the clock in UTC, so ``added_at`` is a known literal.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


def _add(conn: sqlite3.Connection, identity_key: str, kind: str) -> None:
    """Add one exclusion path in its own transaction.

    Args:
        conn: A library connection.
        identity_key: The path's identity key.
        kind: ``file`` or ``folder``.
    """
    with db.transaction(conn):
        exclusions.add(conn, identity_key, kind)


def test_added_paths_are_listed_with_kind_and_time_in_natural_order(
    library_db: sqlite3.Connection,
) -> None:
    """``list_all`` gives every path with its kind and when it was added, in natural path order.

    Args:
        library_db: A library connection.
    """
    _add(library_db, "/m/Photos/IMG_10.jpg", "file")
    _add(library_db, "/m/Photos/b", "folder")
    _add(library_db, "/m/Photos/IMG_9.jpg", "file")

    assert exclusions.list_all(library_db) == [
        Exclusion("/m/Photos/b", "folder", "2023-11-14 22:13:20"),
        Exclusion("/m/Photos/IMG_9.jpg", "file", "2023-11-14 22:13:20"),
        Exclusion("/m/Photos/IMG_10.jpg", "file", "2023-11-14 22:13:20"),
    ]


def test_all_keys_is_the_set_of_identity_keys(library_db: sqlite3.Connection) -> None:
    """``all_keys`` gives the keys only, for direct lookups during a scan.

    Args:
        library_db: A library connection.
    """
    _add(library_db, "/m/Photos/a.jpg", "file")
    _add(library_db, "/m/Photos/sub", "folder")

    assert exclusions.all_keys(library_db) == {"/m/Photos/a.jpg", "/m/Photos/sub"}


def test_empty_list_has_no_keys(library_db: sqlite3.Connection) -> None:
    """A new library has no exclusion path.

    Args:
        library_db: A library connection.
    """
    assert (exclusions.list_all(library_db), exclusions.all_keys(library_db)) == ([], set())


def test_adding_a_path_again_keeps_one_entry_with_its_first_time(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """A second add of the same key keeps one row and its first ``added_at``; the kind is updated.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    _add(library_db, "/m/Photos/x", "file")
    kodi.set_time(EPOCH + 86_400)

    _add(library_db, "/m/Photos/x", "folder")

    assert exclusions.list_all(library_db) == [
        Exclusion("/m/Photos/x", "folder", "2023-11-14 22:13:20")
    ]


def test_remove_deletes_only_that_path(library_db: sqlite3.Connection) -> None:
    """Removing a folder path leaves the paths below it, which were added on their own.

    Args:
        library_db: A library connection.
    """
    _add(library_db, "/m/Photos/sub", "folder")
    _add(library_db, "/m/Photos/sub/a.jpg", "file")

    with db.transaction(library_db):
        exclusions.remove(library_db, "/m/Photos/sub")

    assert exclusions.all_keys(library_db) == {"/m/Photos/sub/a.jpg"}


def test_removing_an_unknown_path_changes_nothing(library_db: sqlite3.Connection) -> None:
    """Removing a key that is not listed is not an error.

    Args:
        library_db: A library connection.
    """
    _add(library_db, "/m/Photos/a.jpg", "file")

    with db.transaction(library_db):
        exclusions.remove(library_db, "/m/Photos/A.jpg")

    assert exclusions.all_keys(library_db) == {"/m/Photos/a.jpg"}


def test_korean_and_pattern_characters_round_trip_literally(
    library_db: sqlite3.Connection,
) -> None:
    """Hangul keys come back as stored (NFC, UTF-8); ``*``, ``[``, ``'`` and ``%`` stay plain.

    Args:
        library_db: A library connection.
    """
    keys = [f"smb://nas/{SEOUL_NFC}/[2024] *best*", "/m/it's 100%_done"]
    for key in keys:
        _add(library_db, key, "folder")

    found = exclusions.all_keys(library_db)

    assert found == set(keys)
    assert all(unicodedata.is_normalized("NFC", key) for key in found)
    with db.transaction(library_db):
        exclusions.remove(library_db, "/m/it's 100%_done")
    assert exclusions.all_keys(library_db) == {f"smb://nas/{SEOUL_NFC}/[2024] *best*"}


def test_kind_must_be_file_or_folder(library_db: sqlite3.Connection) -> None:
    """Any other kind is refused before it reaches the table.

    Args:
        library_db: A library connection.
    """
    with pytest.raises(ValueError, match="'glob'"), db.transaction(library_db):
        exclusions.add(library_db, "/m/Photos/a.jpg", "glob")

    assert exclusions.all_keys(library_db) == set()
