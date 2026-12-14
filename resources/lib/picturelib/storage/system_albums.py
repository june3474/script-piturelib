"""The system album definitions and their results (tasks T071, PRD §7.6, data-model §7).

Each definition is a set of logical fields: the media types it keeps, the field it sorts by and
whether the configured count (50/100/200/500, PRD §7.14) caps it. The ``album`` table only holds
the rows and the definition version (``system_def_version``). There is no function that renames,
redefines or deletes a system album; the definitions are a read-only mapping.

- Sorted albums order by the stored column, descending, then by ``path_sort`` (natural path
  order, spec FR-053). Neither sort column can be missing: ``added_at`` is ``NOT NULL`` and the
  representative date ``rep_date`` falls back to it (schema version 6, T269).
- The random album reads the image IDs in SQL, in ID order, and shuffles them in Python with the
  caller's random source, so every call draws a new order and tests can seed it.

Every result is computed from the library as it is now.
"""

from __future__ import annotations

import random
import sqlite3
import types
from typing import Collection, Mapping, NamedTuple

from . import representative, schema

VERSION = schema.SYSTEM_DEF_VERSION

BY_REP_DATE = "rep_date"
BY_ADDED_AT = "added_at"
RANDOM = "random"

# The ORDER BY clause of each sort field; identifiers only, never a value.
_ORDER = {
    BY_REP_DATE: "rep_date DESC, path_sort",
    BY_ADDED_AT: "added_at DESC, path_sort",
    RANDOM: "id",
}


class Definition(NamedTuple):
    """One system album as logical fields.

    Attributes:
        media: The media types it keeps (``image``, ``video``).
        sort: :data:`BY_REP_DATE`, :data:`BY_ADDED_AT` or :data:`RANDOM`.
        counted: Whether the configured count caps the result.
    """

    media: tuple[str, ...]
    sort: str
    counted: bool


# PRD §7.6, in the order of its table (the order of the album list, external-lookup §2).
DEFINITIONS: Mapping[str, Definition] = types.MappingProxyType(
    {
        "system.all-pictures": Definition(("image",), BY_REP_DATE, False),
        "system.all-videos": Definition(("video",), BY_ADDED_AT, False),
        "system.all-media": Definition(("image", "video"), BY_REP_DATE, False),
        "system.recently-added": Definition(("image",), BY_ADDED_AT, True),
        "system.random": Definition(("image",), RANDOM, True),
    }
)


def _definition(public_id: str) -> Definition:
    """Find the definition of a system album.

    Args:
        public_id: The public ID.

    Returns:
        Its definition.

    Raises:
        ValueError: If no system album has this public ID.
    """
    definition = DEFINITIONS.get(public_id)
    if definition is None:
        raise ValueError(f"no system album {public_id!r}")
    return definition


def system_album_ids(
    conn: sqlite3.Connection,
    roots: Collection[str],
    public_id: str,
    count: int,
    rng: random.Random,
) -> list[int]:
    """List the pictures of a system album in album order.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The system album's public ID, such as ``system.recently-added``.
        count: The configured count; caps only the albums that use it.
        rng: The random source that shuffles ``system.random``; the others do not use it.

    Returns:
        The picture IDs, before the validity check (PRD §7.9).

    Raises:
        ValueError: If no system album has this public ID.
    """
    definition = _definition(public_id)
    marks = ", ".join("?" for _ in definition.media)
    limit = count if definition.counted and definition.sort != RANDOM else -1
    representative.use_roots(conn, roots)
    rows = conn.execute(
        f"SELECT id FROM picture WHERE {representative.visible(conn)} AND media_type IN ({marks})"
        f" ORDER BY {_ORDER[definition.sort]} LIMIT ?",
        (*definition.media, limit),
    )
    ids = [int(picture_id) for (picture_id,) in rows]
    if definition.sort == RANDOM:
        rng.shuffle(ids)
        del ids[count:]
    return ids


def result_count(
    conn: sqlite3.Connection, roots: Collection[str], public_id: str, count: int
) -> int:
    """Count the pictures of a system album in the database (PRD §7.5).

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The system album's public ID.
        count: The configured count; caps only the albums that use it.

    Returns:
        The number of pictures :func:`system_album_ids` would list.

    Raises:
        ValueError: If no system album has this public ID.
    """
    definition = _definition(public_id)
    marks = ", ".join("?" for _ in definition.media)
    representative.use_roots(conn, roots)
    shown = representative.visible(conn)
    (total,) = conn.execute(
        f"SELECT count(*) FROM picture WHERE {shown} AND media_type IN ({marks})",
        definition.media,
    ).fetchone()
    return min(int(total), count) if definition.counted else int(total)
