"""The exclusion path repository: the ``exclusion_path`` table (tasks T059, PRD §7.3.3).

An exclusion path is the identity key of a file or folder that a removal marked "never add again".
It is matched exactly (``library/exclusions.is_excluded``), never as a pattern. Every function runs
in the caller's transaction and binds every value as a parameter.
"""

from __future__ import annotations

import sqlite3
from typing import NamedTuple

from ..domain import paths, times

KINDS = ("file", "folder")


class Exclusion(NamedTuple):
    """One exclusion path.

    Attributes:
        identity_key: The excluded file or folder; a folder excludes everything below it.
        kind: ``file`` or ``folder``.
        added_at: When it was first added, local time.
    """

    identity_key: str
    kind: str
    added_at: str


def add(conn: sqlite3.Connection, identity_key: str, kind: str) -> None:
    """Add an exclusion path; adding a listed path again only updates its kind.

    Args:
        conn: A library connection, in the caller's transaction.
        identity_key: The file's or folder's identity key.
        kind: ``file`` or ``folder``.

    Raises:
        ValueError: If ``kind`` is neither.
    """
    if kind not in KINDS:
        raise ValueError(f"not an exclusion kind: {kind!r}")
    conn.execute(
        "INSERT INTO exclusion_path (identity_key, kind, added_at) VALUES (?, ?, ?)"
        " ON CONFLICT (identity_key) DO UPDATE SET kind = excluded.kind",
        (identity_key, kind, times.now_local()),
    )


def remove(conn: sqlite3.Connection, identity_key: str) -> None:
    """Remove an exclusion path; paths listed below it stay. An unlisted key is ignored.

    Args:
        conn: A library connection, in the caller's transaction.
        identity_key: The listed identity key.
    """
    conn.execute("DELETE FROM exclusion_path WHERE identity_key = ?", (identity_key,))


def list_all(conn: sqlite3.Connection) -> list[Exclusion]:
    """List the exclusion paths for the "Manage excluded paths" setting.

    Args:
        conn: A library connection.

    Returns:
        Every path, in natural path order (research R7).
    """
    rows = conn.execute("SELECT identity_key, kind, added_at FROM exclusion_path").fetchall()
    found = [Exclusion(str(key), str(kind), str(added_at)) for key, kind, added_at in rows]
    return sorted(found, key=lambda exclusion: paths.path_sort_key(exclusion.identity_key))


def all_keys(conn: sqlite3.Connection) -> set[str]:
    """Give the identity keys of the exclusion paths, for direct lookups during a scan.

    Args:
        conn: A library connection.

    Returns:
        The keys.
    """
    return {str(key) for (key,) in conn.execute("SELECT identity_key FROM exclusion_path")}
