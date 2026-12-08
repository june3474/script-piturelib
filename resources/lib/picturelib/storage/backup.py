"""Backups of the library database before migrations and imports (research R16).

Backups go to ``backups/`` next to the database file, named
``MyPictures-<YYYYMMDD-HHMMSS>-<reason>.db`` in local time. Only the newest three are kept.
"""

from __future__ import annotations

import os
import sqlite3
import time

KEEP = 3
_PREFIX = "MyPictures-"
_SUFFIX = ".db"


class BackupError(Exception):
    """The backup could not be written; the operation that needed it must not start."""


def backup(conn: sqlite3.Connection, reason: str) -> str:
    """Copy the database with SQLite's online backup API, then drop all but the newest three.

    Call it with a connection that is not holding the write lock: under WAL a reading connection
    copies the last committed state while another connection holds the lock (research R16).

    Args:
        conn: A connection to the library file.
        reason: A short ASCII word for the file name, such as ``"migrate"`` or ``"import"``.

    Returns:
        The backup file path.

    Raises:
        BackupError: If the folder or the file could not be written.
    """
    database = conn.execute("PRAGMA database_list").fetchone()[2]
    folder = os.path.join(os.path.dirname(database), "backups")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time()))
    path = os.path.join(folder, f"{_PREFIX}{stamp}-{reason}{_SUFFIX}")
    try:
        os.makedirs(folder, exist_ok=True)
        target = sqlite3.connect(path)
        try:
            conn.backup(target)
        finally:
            target.close()
    except (OSError, sqlite3.Error) as error:
        raise BackupError(f"backup failed: {error}") from error
    _prune(folder)
    return path


def _prune(folder: str) -> None:
    """Delete all backups in a folder but the newest :data:`KEEP`; leave other files alone.

    The names start with the timestamp, so name order is age order.

    Args:
        folder: The backups folder.
    """
    names = sorted(
        name for name in os.listdir(folder) if name.startswith(_PREFIX) and name.endswith(_SUFFIX)
    )
    for name in names[:-KEEP]:
        os.remove(os.path.join(folder, name))
