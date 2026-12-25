"""Persistence, SQL evaluation, counting, and deletion cleanup for smart albums.

A file is in a smart album's result if any of its records of a current Source meets the
definition; it is listed once, as its representative record (smart-album-query §3 rule 6).
:func:`smart_ids` and :func:`smart_count` ask that with an uncorrelated
``identity_key IN (SELECT ... WHERE <condition>)``, never with a correlated ``EXISTS`` over
``identity_key``: for a condition that has an index of its own (``media_type``, ``country``, ...)
SQLite then searches that index once per outer row, so the cost grows with the square of the
library (745 ms at 2,000 records, minutes at 30,000). The evidence and the alternatives are in
``specs/001-picturelib/research.md``, R17 addendum (2026-11-28); a step-count test of
``tests/integration/test_smart_storage.py`` fails if the query turns quadratic again.

A definition without date, place, folder, album or path conditions (none at all, or the media
type alone) is an empty smart album (T227, ``SmartQuery.is_empty_definition``): both functions
answer it without a query, so everything that resolves or counts a smart album (the lookup, the
slideshow, the album list, ``album`` conditions, standard albums with a smart member, the
empty-album cascade) follows. ``All`` is never compiled to the whole library for such a
definition.

A ``path under`` condition is an indexed binary identity-key range, while ``path in`` compares
the indexed direct-parent key. A definition holding an ``in`` path condition is stored and read
with its sort, which orders its pictures, but no limit (smart-album-query §3 rule 7).
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, timedelta
from typing import Collection, Mapping, NamedTuple, Sequence, cast

from ..domain import names
from ..domain.smart import (
    All,
    Category,
    Combine,
    Condition,
    Expr,
    SmartQuery,
    Sort,
    Term,
    tidy_parens,
)
from . import representative

_CATEGORY_NAMES = ("media", "date", "place", "folder", "album", "path")
_TEXT_COLUMNS = {
    "country": "candidate.country_cmp",
    "city": "candidate.city_cmp",
    "folder1": "candidate.folder1_cmp",
    "folder2": "candidate.folder2_cmp",
    "folder3": "candidate.folder3_cmp",
    "folder4": "candidate.folder4_cmp",
    "folder5": "candidate.folder5_cmp",
    "last_folder": "candidate.last_folder_cmp",
}
_DATE_COLUMNS = {
    "taken": "candidate.taken_at",
    "added": "candidate.added_at",
    "rep_date": "candidate.rep_date",
}
_SORT_COLUMNS = {
    "file_name": ("substr(picture.name_sort, 1, instr(picture.name_sort, char(1) || char(1)) - 1)"),
    "path": "picture.path_sort",
    # The date the year lists and "Date" conditions use, so all three agree on a picture.
    "rep_date": "picture.rep_date",
    "added_at": "picture.added_at",
    "taken_at": "picture.taken_at",
}


class PathCondition(NamedTuple):
    """A stored smart-album path condition.

    Attributes:
        id: The condition row ID.
        album_id: The owning album's internal ID.
        album_name: The owning album's name.
        value: The folder identity key, without credentials.
    """

    id: int
    album_id: int
    album_name: str
    value: str


def _use_targets(conn: sqlite3.Connection, targets: Mapping[str, Sequence[int]]) -> None:
    """Refill temporary album targets and map their record IDs to file keys in SQL.

    Args:
        conn: A library connection.
        targets: Referenced public IDs mapped to current result record IDs.
    """
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS smart_target_picture ("
        "public_id TEXT NOT NULL, picture_id INTEGER NOT NULL,"
        " PRIMARY KEY (public_id, picture_id))"
    )
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS smart_target_file ("
        "public_id TEXT NOT NULL, identity_key TEXT NOT NULL,"
        " PRIMARY KEY (public_id, identity_key))"
    )
    conn.execute("DELETE FROM temp.smart_target_picture")
    conn.execute("DELETE FROM temp.smart_target_file")
    conn.executemany(
        "INSERT OR IGNORE INTO temp.smart_target_picture (public_id, picture_id) VALUES (?, ?)",
        (
            (public_id, picture_id)
            for public_id, picture_ids in targets.items()
            for picture_id in picture_ids
        ),
    )
    conn.execute(
        "INSERT OR IGNORE INTO temp.smart_target_file (public_id, identity_key)"
        " SELECT target.public_id, picture.identity_key"
        " FROM temp.smart_target_picture AS target"
        " JOIN picture ON picture.id = target.picture_id"
    )


def _order_clause(sort: Sort) -> str:
    """Build a fixed-identifier ORDER BY clause with missing values last.

    Args:
        sort: Valid non-random sort definition.

    Returns:
        SQL ordering by missingness, requested direction, then ascending path.
    """
    column = _SORT_COLUMNS[sort.field]
    direction = {"asc": "ASC", "desc": "DESC"}[sort.direction or ""]
    return (
        f"CASE WHEN {column} IS NULL OR {column} = '' THEN 1 ELSE 0 END,"
        f" {column} {direction}, picture.path_sort ASC"
    )


def _date_condition(condition: Condition, today: str) -> tuple[str, list[object]]:
    """Compile one date condition using date-only inclusive comparisons.

    Args:
        condition: Valid date condition.
        today: Device-local date in exact ``YYYY-MM-DD`` form.

    Returns:
        SQL over a fixed timestamp column and bound date strings.
    """
    column = _DATE_COLUMNS[condition.field]
    missing = f"({column} IS NULL OR {column} = '')"
    if condition.op == "empty":
        return missing, []
    if condition.op == "not_empty":
        return f"({column} IS NOT NULL AND {column} <> '')", []
    day = f"substr({column}, 1, 10)"
    if condition.op == "before":
        return f"{day} <= ?", [condition.value]
    if condition.op == "after":
        return f"{day} >= ?", [condition.value]
    today_date = date(*(int(part) for part in today.split("-")))
    first = today_date - timedelta(days=cast(int, condition.value) - 1)
    return f"({day} >= ? AND {day} <= ?)", [first.isoformat(), today]


def _string_condition(condition: Condition) -> tuple[str, list[object]]:
    """Compile one place or folder condition over its stored comparison column.

    Args:
        condition: Valid string condition.

    Returns:
        SQL over a fixed comparison column and bound values.
    """
    column = _TEXT_COLUMNS[condition.field]
    missing = f"({column} IS NULL OR {column} = '')"
    if condition.op == "empty":
        return missing, []
    if condition.op == "not_empty":
        return f"({column} IS NOT NULL AND {column} <> '')", []
    value = names.cmp_key(str(condition.value).strip())
    if condition.op == "eq":
        return f"{column} = ?", [value]
    if condition.op == "ne":
        return f"({missing} OR {column} <> ?)", [value]
    if condition.op == "contains":
        return f"instr({column}, ?) > 0", [value]
    if condition.op == "not_contains":
        return f"({missing} OR instr({column}, ?) = 0)", [value]
    return f"instr({column}, ?) = 1", [value]


def _compile_term(term: Term, today: str) -> tuple[str, list[object]]:
    """Compile one category term whose conditions are ANDed.

    Args:
        term: Expression-tree category term.
        today: Device-local date used by ``within_days``.

    Returns:
        Fully grouped SQL and bound parameters.

    Raises:
        NotImplementedError: The term's category is none of the six compiled here (media, date,
            place, folder, album, path); a query that passed validation never reaches this.
    """
    clauses: list[str] = []
    values: list[object] = []
    for condition in term.conditions:
        if term.category == "media":
            clause, additions = "candidate.media_type = ?", [condition.value]
        elif term.category == "date":
            clause, additions = _date_condition(condition, today)
        elif term.category in ("place", "folder"):
            clause, additions = _string_condition(condition)
        elif term.category == "album":
            membership = (
                "EXISTS (SELECT 1 FROM temp.smart_target_file AS target"
                " WHERE target.public_id = ?"
                " AND target.identity_key = candidate.identity_key)"
            )
            clause = membership if condition.op == "in" else f"NOT {membership}"
            additions = [condition.value]
        elif term.category == "path":
            if condition.op == "in":
                clause, additions = "candidate.parent_key = ?", [condition.value]
            else:
                prefix = str(condition.value) + "/"
                clause = "(candidate.identity_key >= ? AND candidate.identity_key < ?)"
                additions = [prefix, str(condition.value) + "0"]
        else:
            raise NotImplementedError("condition compilation")
        clauses.append(clause)
        values.extend(additions)
    return "(" + " AND ".join(clauses) + ")", values


def _compile_query(query: SmartQuery, today: str) -> tuple[str, list[object]]:
    """Compile a smart query's domain expression tree.

    Args:
        query: Valid smart query.
        today: Device-local date used by ``within_days``.

    Returns:
        SQL over the ``candidate`` alias and its bound parameters.

    """
    return _compile_expression(query.build_expr(), today)


def _compile_expression(expression: Expr, today: str) -> tuple[str, list[object]]:
    """Compile an expression tree with explicit grouping at every combination.

    Args:
        expression: Domain expression tree.
        today: Device-local date used by ``within_days``.

    Returns:
        Fully parenthesized SQL and parameters in expression order.
    """
    if isinstance(expression, All):
        return "1", []
    if isinstance(expression, Term):
        return _compile_term(expression, today)
    if isinstance(expression, Combine):
        left, left_values = _compile_expression(expression.left, today)
        right, right_values = _compile_expression(expression.right, today)
        operator = {"and": "AND", "or": "OR"}[expression.op]
        return f"({left} {operator} {right})", left_values + right_values
    raise AssertionError("unknown smart expression")


def _referenced_album(conn: sqlite3.Connection, public_id: object) -> int:
    """Resolve one condition's public user-album ID.

    Args:
        conn: A library connection.
        public_id: Public ID from an already validated condition.

    Returns:
        The album's internal ID.

    Raises:
        ValueError: The public ID is not an existing user album.
    """
    row = conn.execute(
        "SELECT id FROM album WHERE public_id = ? AND type IN ('standard', 'smart')",
        (public_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"no user album {public_id!r}")
    return int(row[0])


def _stored_conditions(
    conn: sqlite3.Connection, query: SmartQuery
) -> list[tuple[str, int, str, str, str | None, int | None, str]]:
    """Build condition rows, resolving album references before replacing stored data.

    Args:
        conn: A library connection.
        query: An already validated smart query.

    Returns:
        Rows without the generated condition ID.

    Raises:
        ValueError: An album condition does not name an existing user album.
    """
    rows: list[tuple[str, int, str, str, str | None, int | None, str]] = []
    for category in query.categories:
        for sequence, condition in enumerate(category.conditions):
            if category.category == "album":
                value = None
                reference = _referenced_album(conn, condition.value)
            else:
                value = json.dumps(condition.value, ensure_ascii=False)
                reference = None
            rows.append(
                (
                    category.category,
                    sequence,
                    condition.field,
                    condition.op,
                    value,
                    reference,
                    condition.join,
                )
            )
    return rows


def save_smart(conn: sqlite3.Connection, album_id: int, query: SmartQuery) -> None:
    """Replace a smart album's stored definition.

    The caller owns the transaction and has already validated ``query``.

    Args:
        conn: A library connection in a transaction.
        album_id: Internal ID of the existing smart album.
        query: Valid definition to store; with an ``in`` path condition, its limit is stored as
            none, because it is unused there.

    Raises:
        ValueError: An album condition does not name an existing user album.
    """
    query = query.without_path_in_limit()
    conditions = _stored_conditions(conn, query)
    conn.execute("DELETE FROM smart_album WHERE album_id = ?", (album_id,))
    conn.execute(
        "INSERT INTO smart_album (album_id, sort_field, sort_dir, limit_count) VALUES (?, ?, ?, ?)",
        (album_id, query.sort.field, query.sort.direction, query.limit),
    )
    conn.executemany(
        "INSERT INTO smart_category"
        " (album_id, category, position, joiner, open_parens, close_parens)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [
            (album_id, category.category, position, category.join, category.open, category.close)
            for position, category in enumerate(query.categories)
        ],
    )
    conn.executemany(
        "INSERT INTO smart_condition"
        " (album_id, category, seq, field, op, value, ref_album_id, joiner)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(album_id, *row) for row in conditions],
    )


def _loaded_conditions(
    conn: sqlite3.Connection, album_id: int, category: str
) -> tuple[Condition, ...] | None:
    """Load one category's ordered conditions, decoding stored scalar values.

    Args:
        conn: A library connection.
        album_id: Internal smart-album ID.
        category: Fixed category name.

    Returns:
        Conditions, or None when an album reference is damaged.
    """
    rows = conn.execute(
        "SELECT c.field, c.op, c.value, a.public_id, c.joiner"
        " FROM smart_condition AS c"
        " LEFT JOIN album AS a ON a.id = c.ref_album_id"
        " WHERE c.album_id = ? AND c.category = ? ORDER BY c.seq, c.id",
        (album_id, category),
    )
    conditions: list[Condition] = []
    for field, operator, stored, public_id, joiner in rows:
        if category == "album":
            value: object = str(public_id)
        else:
            try:
                value = json.loads(stored)
            except (json.JSONDecodeError, TypeError):
                return None
        conditions.append(Condition(str(field), str(operator), value, str(joiner)))
    return tuple(conditions)


def _loaded_categories(conn: sqlite3.Connection, album_id: int) -> tuple[Category, ...] | None:
    """Load the exact six fixed category rows and their conditions.

    Args:
        conn: A library connection.
        album_id: Internal smart-album ID.

    Returns:
        Categories, or None when their stored structure or values are damaged.
    """
    rows = conn.execute(
        "SELECT category, position, joiner, open_parens, close_parens"
        " FROM smart_category WHERE album_id = ? ORDER BY position",
        (album_id,),
    ).fetchall()
    stored_shape = tuple((row[0], int(row[1])) for row in rows)
    expected_shape = tuple((name, position) for position, name in enumerate(_CATEGORY_NAMES))
    if stored_shape != expected_shape:
        return None
    categories: list[Category] = []
    for category, _position, joiner, opened, closed in rows:
        conditions = _loaded_conditions(conn, album_id, str(category))
        if conditions is None:
            return None
        categories.append(
            Category(str(category), str(joiner), int(opened), int(closed), conditions)
        )
    return tuple(categories)


def load_smart(conn: sqlite3.Connection, album_id: int) -> SmartQuery | None:
    """Load a smart query, skipping absent or damaged definitions.

    Args:
        conn: A library connection.
        album_id: Internal smart-album ID.

    Returns:
        The valid query, or None when absent or damaged; with an ``in`` path condition, with
        no limit whatever is stored.
    """
    row = conn.execute(
        "SELECT sort_field, sort_dir, limit_count FROM smart_album WHERE album_id = ?",
        (album_id,),
    ).fetchone()
    if row is None:
        return None
    categories = _loaded_categories(conn, album_id)
    if categories is None:
        return None
    query = SmartQuery(categories, Sort(str(row[0]), row[1]), row[2])
    return None if query.validate() else query.without_path_in_limit()


def referencing_smart_albums(conn: sqlite3.Connection, ids: Collection[int]) -> list[int]:
    """List smart albums with conditions referring to any given album.

    Args:
        conn: A library connection.
        ids: Internal IDs of albums about to be deleted.

    Returns:
        Distinct referring smart-album IDs in ascending order.
    """
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS smart_reference_id (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM temp.smart_reference_id")
    conn.executemany(
        "INSERT OR IGNORE INTO temp.smart_reference_id (id) VALUES (?)",
        ((album_id,) for album_id in ids),
    )
    rows = conn.execute(
        "SELECT DISTINCT condition.album_id FROM smart_condition AS condition"
        " JOIN temp.smart_reference_id AS target ON target.id = condition.ref_album_id"
        " ORDER BY condition.album_id"
    )
    return [int(album_id) for (album_id,) in rows]


def path_conditions(conn: sqlite3.Connection) -> list[PathCondition]:
    """List every stored path condition that a clean may judge.

    Args:
        conn: A library connection.

    Returns:
        Conditions ordered by album comparison name, album ID, then condition sequence.
    """
    rows = conn.execute(
        "SELECT condition.id, condition.album_id, album.name, condition.value"
        " FROM smart_condition AS condition"
        " JOIN album ON album.id = condition.album_id"
        " WHERE condition.category = 'path' AND condition.field = 'items'"
        " ORDER BY album.name_key, album.id, condition.seq, condition.id"
    )
    conditions: list[PathCondition] = []
    for row_id, album_id, name, stored in rows:
        try:
            value = json.loads(stored)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(value, str):
            conditions.append(PathCondition(int(row_id), int(album_id), str(name), value))
    return conditions


def delete_path_conditions(
    conn: sqlite3.Connection, values: Collection[str]
) -> list[PathCondition]:
    """Delete path conditions with selected values and tidy their albums' parentheses.

    A temporary table keeps the operation below SQLite's 999-bound-parameter floor. The caller
    owns the transaction.

    Args:
        conn: A library connection in a transaction.
        values: Folder identity keys judged vanished by the clean.

    Returns:
        The deleted rows, in :func:`path_conditions` order.
    """
    selected = set(values)
    dropped = [condition for condition in path_conditions(conn) if condition.value in selected]
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS vanished_path_condition (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM temp.vanished_path_condition")
    conn.executemany(
        "INSERT OR IGNORE INTO temp.vanished_path_condition (id) VALUES (?)",
        ((condition.id,) for condition in dropped),
    )
    conn.execute(
        "DELETE FROM smart_condition WHERE id IN (SELECT id FROM temp.vanished_path_condition)"
    )
    for album_id in sorted({condition.album_id for condition in dropped}):
        cleanup_parens(conn, album_id)
    return dropped


def cleanup_parens(conn: sqlite3.Connection, album_id: int) -> None:
    """Repair stored parentheses after condition rows have disappeared.

    The caller owns the transaction.

    Args:
        conn: A library connection in a transaction.
        album_id: Internal smart-album ID to repair.
    """
    rows = conn.execute(
        "SELECT category.category, category.joiner, category.open_parens,"
        " category.close_parens, EXISTS ("
        "SELECT 1 FROM smart_condition AS condition"
        " WHERE condition.album_id = category.album_id"
        " AND condition.category = category.category)"
        " FROM smart_category AS category WHERE category.album_id = ?"
        " ORDER BY category.position",
        (album_id,),
    )
    marker = Condition("", "", None)
    categories = tuple(
        Category(str(name), str(joiner), int(opened), int(closed), (marker,) if present else ())
        for name, joiner, opened, closed, present in rows
    )
    cleaned = tidy_parens(categories)
    conn.executemany(
        "UPDATE smart_category SET open_parens = ?, close_parens = ?"
        " WHERE album_id = ? AND category = ?",
        ((category.open, category.close, album_id, category.category) for category in cleaned),
    )


def smart_ids(
    conn: sqlite3.Connection,
    roots: Collection[str],
    query: SmartQuery,
    targets: Mapping[str, Sequence[int]],
    *,
    today: str,
    rng: random.Random,
) -> list[int]:
    """List a smart query's representative picture IDs in album order.

    Args:
        conn: A library connection.
        roots: Current Source identity keys.
        query: Valid smart-album definition.
        targets: Resolved referenced albums; used by stage 3.
        today: Device-local date in ``YYYY-MM-DD`` form.
        rng: Random source for random ordering.

    Returns:
        Matching representative record IDs, without applying ``query.limit``; none, without a
        query over ``picture``, for a definition without date, place, folder, album or path
        conditions (T227).
    """
    if query.is_empty_definition():
        return []
    representative.use_roots(conn, roots)
    _use_targets(conn, targets)
    condition, values = _compile_query(query, today)
    order = "picture.id" if query.sort.field == "random" else _order_clause(query.sort)
    rows = conn.execute(
        f"SELECT id FROM picture WHERE {representative.visible(conn)}"
        " AND picture.identity_key IN (SELECT candidate.identity_key"
        f" FROM picture AS candidate WHERE {representative.owned(conn, 'candidate')}"
        f" AND {condition}) ORDER BY {order}",
        values,
    )
    ids = [int(picture_id) for (picture_id,) in rows]
    if query.sort.field == "random":
        rng.shuffle(ids)
    return ids


def smart_count(
    conn: sqlite3.Connection,
    roots: Collection[str],
    query: SmartQuery,
    targets: Mapping[str, Sequence[int]],
    *,
    today: str,
) -> int:
    """Count a smart query's matching files, capped by its definition limit.

    Args:
        conn: A library connection.
        roots: Current Source identity keys.
        query: Valid smart-album definition.
        targets: Resolved referenced albums; used by stage 3.
        today: Device-local date in ``YYYY-MM-DD`` form.

    Returns:
        Database result count, capped by ``query.limit`` when present; 0, without a query over
        ``picture``, for a definition without date, place, folder, album or path conditions (T227).
    """
    if query.is_empty_definition():
        return 0
    representative.use_roots(conn, roots)
    _use_targets(conn, targets)
    condition, values = _compile_query(query, today)
    (total,) = conn.execute(
        f"SELECT count(*) FROM picture WHERE {representative.visible(conn)}"
        " AND picture.identity_key IN (SELECT candidate.identity_key"
        f" FROM picture AS candidate WHERE {representative.owned(conn, 'candidate')}"
        f" AND {condition})",
        values,
    ).fetchone()
    count = int(total)
    return min(count, query.limit) if query.limit is not None else count
