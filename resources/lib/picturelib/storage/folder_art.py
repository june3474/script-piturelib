"""The ``folder_art`` table: what the last scan saw of each folder's picture files (task T275).

One row per folder a scan listed (data-model §3): the name of its ``folder.jpg`` and a fingerprint
of its image files. A lookup reads it instead of the file system (external-lookup §8.2). Every
function binds every value as a parameter; writes run in the caller's transaction.
"""

from __future__ import annotations

import sqlite3
from typing import Mapping, NamedTuple, Sequence

# The most values one statement binds: SQLite before 3.32 allows 999.
_MAX_BOUND = 900


class FolderArt(NamedTuple):
    """What a scan saw of one folder's picture files.

    Attributes:
        folder_jpg: The name of its ``folder.jpg`` as the disk spells it, or ``None``.
        images: The fingerprint of its image files; compared, never read.
    """

    folder_jpg: str | None
    images: str


def load(conn: sqlite3.Connection, keys: Sequence[str]) -> dict[str, FolderArt]:
    """Read the rows of folders.

    Args:
        conn: A library connection.
        keys: The folders' identity keys, NFC.

    Returns:
        The row by folder key; folders no scan has listed are left out.
    """
    found: dict[str, FolderArt] = {}
    for start in range(0, len(keys), _MAX_BOUND):
        chunk = keys[start : start + _MAX_BOUND]
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT folder_key, folder_jpg, images FROM folder_art WHERE folder_key IN ({marks})",
            chunk,
        )
        found.update((str(key), FolderArt(name, str(images))) for key, name, images in rows)
    return found


def store(conn: sqlite3.Connection, rows: Mapping[str, FolderArt]) -> None:
    """Write rows, replacing those the folders have.

    Args:
        conn: A library connection, in the caller's transaction.
        rows: The row by folder key.
    """
    conn.executemany(
        "INSERT INTO folder_art (folder_key, folder_jpg, images) VALUES (?, ?, ?)"
        " ON CONFLICT (folder_key) DO UPDATE"
        " SET folder_jpg = excluded.folder_jpg, images = excluded.images",
        ((key, art.folder_jpg, art.images) for key, art in rows.items()),
    )
