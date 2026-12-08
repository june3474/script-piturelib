"""The records the user sees: one per file, of the current Sources (PRD §7.2, data-model §4).

A file below nested Sources has one record per owning Source (research R6). Lists and counts use
one record per file, its representative record: of the records whose owning Source is a current
Source (``sources.xml``), the one with the smallest ``id``. Records of other Sources are never
used, not even as the representative; they wait for Clean or the automatic update to delete them
(PRD §7.4.1).

- :func:`use_roots` puts the current Source roots in the connection's temporary table
  ``current_root``. A statement then reads any number of roots without binding them: SQLite 3.31
  binds at most 999 values per statement.
- :func:`visible` gives a condition on the table ``picture`` that keeps the representative
  records. It is part of each query's ``WHERE``, so it applies before sorting, grouping, ``LIMIT``
  and counting: a file is never listed or counted twice, and pages never overlap or skip one. The
  ``NOT EXISTS`` probe uses the ``identity_key`` index (which ends in ``id``) and finds no smaller
  record for a file with one record, the common case. The unary ``+`` keeps SQLite from probing
  the ``(source_root, identity_key)`` index once per current root instead: with a thousand roots
  that is a thousand look-ups per record.
- :func:`hide_below` makes a connection treat the restricted Source roots as not there (T246);
  only the lookup lists and the slideshow call it. As Kodi's ``CUtil::GetMatchingSource`` decides,
  the deepest current roots containing a file or folder rule it, compared without ASCII case: a
  key is hidden iff ``paths.kodi_refuses`` says so (any restricted one of equally deep roots), so
  an open Source nested in a restricted one is shown (decision 2026-12-05) and a folder spelled
  ``Photos/Private`` is hidden by a restricted ``photos/private`` (T251). The ranges are cut at
  the boundaries: the current roots and the library's spellings of the roots at or below a
  restricted one, found by index probes. The temporary table ``hidden_root`` holds disjoint
  ``identity_key`` ranges, each hidden boundary's range minus those of the boundaries nested in
  it. Records owned by a restricted root are never a representative, not even of a shown file:
  their access root must reach no item or check. The conditions probe those tables only on a
  connection that hides a root (``db.LibraryConnection.hides_roots``); elsewhere they are the
  same text as before T246, so a library with no restricted Source pays nothing (an
  always-present guard cost 1-8% per query on 100,000 records, a probe query per condition added
  statements to counted paths), and :func:`hide_below` runs no probe. On such a
  connection :func:`owned` keeps the records of open owners (a smart album's candidates),
  :func:`folder_hidden` tells the folders a restricted root decides and :func:`nested_in_hidden`
  the roots below a hidden folder.
- :data:`CURRENT` keeps every record of a current Source, representative or not: a nested Source
  added after the outer one owns records though none of them represents its file.
- :func:`record_of` and :func:`any_below` resolve an imported picture or folder member (and a
  poster) to what the merged library holds (export-format §4).
"""

from __future__ import annotations

import os
import sqlite3
from typing import Iterable, cast

from ..domain import paths
from . import db

CURRENT = "picture.source_root IN temp.current_root"
_REPRESENTATIVE = (
    f"{CURRENT} AND NOT EXISTS (SELECT 1 FROM picture AS older"
    " WHERE older.identity_key = picture.identity_key AND older.id < picture.id"
    " AND +older.source_root IN temp.current_root)"
)
_SHOWN_REPRESENTATIVE = (
    f"{CURRENT} AND picture.source_root NOT IN temp.hidden_owner"
    " AND NOT EXISTS (SELECT 1 FROM picture AS older"
    " WHERE older.identity_key = picture.identity_key AND older.id < picture.id"
    " AND +older.source_root IN temp.current_root"
    " AND +older.source_root NOT IN temp.hidden_owner)"
    " AND NOT EXISTS (SELECT 1 FROM temp.hidden_root AS hidden"
    " WHERE picture.identity_key >= hidden.low AND picture.identity_key < hidden.high)"
)
# The first identity key from a text on: one seek in the ``identity_key`` index (T251).
_FIRST_FROM = "SELECT identity_key FROM picture WHERE identity_key >= ? ORDER BY 1 LIMIT 1"


def _hiding(conn: sqlite3.Connection) -> bool:
    """Tell whether :func:`hide_below` hid a root on a connection.

    Args:
        conn: A library connection.

    Returns:
        True if it did.
    """
    return isinstance(conn, db.LibraryConnection) and conn.hides_roots


def visible(conn: sqlite3.Connection) -> str:
    """Give the condition on ``picture`` that keeps the records the connection shows.

    Args:
        conn: A library connection, the current Source roots loaded (:func:`use_roots`).

    Returns:
        A fixed condition: the representative records of the current Sources; on a connection
        :func:`hide_below` set up, chosen among the records of open owners, of the files whose
        deciding root is open.
    """
    return _SHOWN_REPRESENTATIVE if _hiding(conn) else _REPRESENTATIVE


def owned(conn: sqlite3.Connection, table: str) -> str:
    """Give the condition that keeps the records of the current Sources the connection may use.

    Args:
        conn: A library connection, the current Source roots loaded (:func:`use_roots`).
        table: The name or alias of the ``picture`` table the condition reads.

    Returns:
        A fixed condition: the records owned by a current Source root, on a connection
        :func:`hide_below` set up only those of an open one.
    """
    current = f"{table}.source_root IN temp.current_root"
    if not _hiding(conn):
        return current
    return f"{current} AND {table}.source_root NOT IN temp.hidden_owner"


def folder_hidden(conn: sqlite3.Connection, folder_key: str) -> bool:
    """Tell whether a folder is not there for the connection: its deciding root is restricted.

    Args:
        conn: A library connection.
        folder_key: The folder's identity key, NFC.

    Returns:
        True only on a connection :func:`hide_below` set up, for a folder Kodi refuses because
        of a restricted root (``paths.kodi_refuses``); no query runs elsewhere.
    """
    if not _hiding(conn):
        return False
    inside = folder_key + "/"
    row = conn.execute(
        "SELECT 1 FROM temp.hidden_root WHERE low <= ? AND high > ? LIMIT 1", (inside, inside)
    ).fetchone()
    return row is not None


def nested_in_hidden(conn: sqlite3.Connection) -> list[str]:
    """List the Source roots, as the library spells them, below a folder that is not there.

    Such a root cannot be reached by browsing from the roots above it, so the root folders offer
    it (whether it is there itself is :func:`folder_hidden`'s to say).

    Args:
        conn: A library connection.

    Returns:
        The current Source roots and their library spellings strictly below a hidden one, only
        on a connection :func:`hide_below` set up; none elsewhere. No query runs.
    """
    if not _hiding(conn):
        return []
    return list(cast(db.LibraryConnection, conn).below_hidden)


def record_of(conn: sqlite3.Connection, roots: Iterable[str], identity_key: str) -> int | None:
    """Find a file's representative record among the current Source roots.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        identity_key: The file's identity key.

    Returns:
        The record's ID; ``None`` if no current Source has a record of the file.
    """
    use_roots(conn, roots)
    row = conn.execute(
        f"SELECT id FROM picture WHERE identity_key = ? AND {visible(conn)}", (identity_key,)
    ).fetchone()
    return None if row is None else int(row[0])


def any_below(conn: sqlite3.Connection, roots: Iterable[str], folder_key: str) -> bool:
    """Tell whether a current Source has a record below a folder, at any depth.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_key: The folder's identity key.

    Returns:
        True if such a record exists.
    """
    use_roots(conn, roots)
    row = conn.execute(
        f"SELECT 1 FROM picture WHERE {CURRENT} AND identity_key >= ? AND identity_key < ? LIMIT 1",
        paths.folder_range(folder_key),
    ).fetchone()
    return row is not None


def use_roots(conn: sqlite3.Connection, roots: Iterable[str]) -> None:
    """Make a set of roots the current Source roots that :func:`visible` reads.

    Args:
        conn: A library connection; the table is its own and lives until it closes.
        roots: The identity keys of the current Source roots, compared exactly.
    """
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS current_root (root TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM temp.current_root")
    conn.executemany(
        "INSERT OR IGNORE INTO temp.current_root (root) VALUES (?)", ((root,) for root in roots)
    )


def _hidden_ranges(restricted: Iterable[str], roots: Iterable[str]) -> list[tuple[str, str]]:
    """Give the ``identity_key`` ranges that are not there.

    Each hidden boundary's range, minus the ranges of the boundaries nested in it, whatever
    their own state: a hidden one gives its own ranges. The ranges are disjoint.

    Args:
        restricted: The hidden boundaries (:func:`hide_below`).
        roots: Every boundary: the current Source roots and their spellings.

    Returns:
        ``(low, high)`` pairs; a key is hidden iff ``low <= key < high`` for one of them.
    """
    every = set(roots)
    ranges: list[tuple[str, str]] = []
    for root in restricted:
        low, high = paths.folder_range(root)
        cuts = sorted(paths.folder_range(key) for key in every if paths.is_under(root, key))
        for cut_low, cut_high in cuts:
            if low < cut_low:
                ranges.append((low, cut_low))
            low = max(low, cut_high)
        if low < high:
            ranges.append((low, high))
    return ranges


def _spelled(char: str) -> str:
    """Give the characters Kodi takes for one character of an ASCII-folded path, in binary order.

    Args:
        char: One character, ASCII letters in lower case.

    Returns:
        Its upper and lower case for an ASCII letter (upper sorts first); the character alone
        otherwise.
    """
    return char.upper() + char if "a" <= char <= "z" else char


def _next_candidate(key: str, start: int, folded: str) -> str | None:
    """Give the smallest text above ``key`` that can begin with a spelling of a folded path.

    Its first ``start`` characters match ``folded`` without ASCII case. Some text above ``key``
    keeps a prefix ``key[:i]`` (``i <= start``) and has a larger spelling of ``folded[i]`` at
    ``i``: the longest such prefix, the smallest such character and the smallest spelling of the
    rest give the smallest text.

    Args:
        key: An identity key, or ``""``.
        start: The first place where ``key`` does not spell ``folded``; ``len(folded) - 1`` to
            skip every key beginning with ``key[:len(folded)]``.
        folded: The path without ASCII case.

    Returns:
        The text; ``None`` when no spelling sorts above ``key``.
    """
    for place in range(start, -1, -1):
        current = key[place] if place < len(key) else ""
        larger = [char for char in _spelled(folded[place]) if char > current]
        if larger:
            rest = "".join(_spelled(char)[0] for char in folded[place + 1 :])
            return key[:place] + larger[0] + rest
    return None


def _spellings(conn: sqlite3.Connection, root: str) -> list[str]:
    """Find how the library spells a Source root: the folders Kodi takes for it (T251).

    The identity keys are visited in index order, from one candidate to the next above it
    (:func:`_next_candidate`): each probe is one index seek, and the probes are about as many as
    the spellings and the places where a key leaves them, whatever the library's size.

    Args:
        conn: A library connection.
        root: The root's identity key.

    Returns:
        The prefixes of identity keys that equal ``root`` without ASCII case and are followed by
        ``/``, in binary order.
    """
    folded = paths.without_ascii_case(root)
    size = len(folded)
    found: list[str] = []
    low = _next_candidate("", 0, folded)
    while low is not None:
        row = conn.execute(_FIRST_FROM, (low,)).fetchone()
        if row is None:
            break
        key = str(row[0])
        spelled = len(os.path.commonprefix([paths.without_ascii_case(key[:size]), folded]))
        if spelled < size:
            low = _next_candidate(key, spelled, folded)
        elif key[size:].startswith("/"):
            found.append(key[:size])
            low = _next_candidate(key, size - 1, folded)
        elif key[size : size + 1] < "/":
            low = key[:size] + "/"
        else:
            low = _next_candidate(key, size - 1, folded)
    return found


def _boundaries(
    conn: sqlite3.Connection, restricted: frozenset[str], roots: list[str]
) -> tuple[set[str], set[str]]:
    """Give the folders where the deciding Source can change, as the library spells them.

    Every current root, and the library spellings of each root at or below a restricted one
    without ASCII case: only there can a restricted root decide. Below a boundary and above the
    next one, the same roots contain every key, so :func:`paths.kodi_refuses` says the same.

    Args:
        conn: A library connection.
        restricted: The identity keys of the restricted Source roots.
        roots: The identity keys of every current Source root.

    Returns:
        Every boundary, and those at or below a restricted root: the only ones that can be
        hidden.
    """
    folded = [paths.without_ascii_case(root) for root in restricted]
    inside = [r for r in roots if paths.containing_roots(folded, paths.without_ascii_case(r))]
    candidates = set(inside).union(*(_spellings(conn, root) for root in inside))
    return set(roots) | candidates, candidates


def hide_below(conn: sqlite3.Connection, restricted: Iterable[str], roots: Iterable[str]) -> None:
    """Treat restricted Source roots as not there in :func:`visible`, for the connection's life.

    Unlike :func:`use_roots`, this is set once per connection: only the lookup lists and the
    slideshow call it, each on a connection of its own (T246). A key is hidden iff
    :func:`paths.kodi_refuses` says so for it; with nothing restricted no query runs.

    Args:
        conn: A connection :func:`db.connect` opened.
        restricted: The identity keys of the restricted Source roots; none hides nothing.
        roots: The identity keys of every current Source root: a root nested in a restricted
            one decides for what is below it.
    """
    owners = frozenset(restricted)
    every = list(roots)
    boundaries, candidates = _boundaries(conn, owners, every) if owners else (set(), set())
    hidden = [key for key in candidates if paths.kodi_refuses(owners, every, key)]
    below = [key for key in boundaries if any(paths.is_under(top, key) for top in hidden)]
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS hidden_root (low TEXT PRIMARY KEY, high TEXT NOT NULL)"
    )
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS hidden_owner (root TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM temp.hidden_root")
    conn.execute("DELETE FROM temp.hidden_owner")
    conn.executemany(
        "INSERT OR IGNORE INTO temp.hidden_root (low, high) VALUES (?, ?)",
        _hidden_ranges(hidden, boundaries),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO temp.hidden_owner (root) VALUES (?)", ((o,) for o in owners)
    )
    library = cast(db.LibraryConnection, conn)
    library.hides_roots = bool(owners)
    library.below_hidden = tuple(sorted(below))
