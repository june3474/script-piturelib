"""Schema versions and the steps between them (data-model §7, research R16).

The version lives in ``PRAGMA user_version``; 0 is an empty file. ``STEPS[n]`` takes version ``n``
to ``n + 1``, so the newest version this addon knows is ``len(STEPS)``.
"""

from __future__ import annotations

import sqlite3
from typing import Callable

from . import schema

Step = Callable[[sqlite3.Connection], None]

STEPS: list[Step] = [
    schema.create_v1,
    schema.add_condition_joiner,
    schema.add_file_size,
    schema.add_path_category,
    schema.add_member_indexes,
    schema.store_rep_date,
    schema.add_rep_date_sort,
    schema.add_folder_art,
]


def user_version(conn: sqlite3.Connection) -> int:
    """Read the schema version of the database.

    Args:
        conn: The connection.

    Returns:
        ``PRAGMA user_version``.
    """
    version: int = conn.execute("PRAGMA user_version").fetchone()[0]
    return version


def migrate(conn: sqlite3.Connection, target: int) -> None:
    """Run the steps from the current version up to ``target``, in order.

    Runs inside the caller's transaction (``BEGIN IMMEDIATE`` held by ``db.open_at``) and never
    commits, so a failing step leaves nothing behind once the caller rolls back.

    Args:
        conn: The connection holding the write lock.
        target: The version to reach; at most ``len(STEPS)``.
    """
    for version in range(user_version(conn), target):
        STEPS[version](conn)
        # PRAGMA takes no parameters; the value is an int from range().
        conn.execute(f"PRAGMA user_version = {version + 1:d}")
