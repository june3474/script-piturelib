"""Schema version 1: tables, indexes, triggers, views and the system albums (data-model §3, §4).

Later versions are steps on top of it: version 2 adds ``smart_condition.joiner``, version 3
``picture.file_size``, version 4 the ``path`` category of ``smart_category``, version 5 the
``album_member`` indexes for deletions, version 6 the stored ``picture.rep_date`` its triggers
fill, version 7 the ``rep_date`` sort of ``smart_album``, version 8 the ``folder_art`` table
(data-model §7). The version 1
``rep_date`` below is a generated column; version 6 rebuilds ``picture`` with a stored
``rep_date`` in its place.

Only SQLite 3.31 features are used (research R2): no ``STRICT``, ``RETURNING`` or JSON operators.
Statements run one by one through ``execute``: ``executescript`` would commit the caller's
transaction first.
"""

from __future__ import annotations

import sqlite3

from ..domain import times

# PRD §7.6, in the order of its table. Public IDs never change meaning and are never reused.
SYSTEM_ALBUMS: tuple[str, ...] = (
    "system.all-pictures",
    "system.all-videos",
    "system.all-media",
    "system.recently-added",
    "system.random",
)
SYSTEM_DEF_VERSION = 1

_FOLDER_COLUMNS = ", ".join(f"folder{n} TEXT, folder{n}_cmp TEXT" for n in range(1, 6))

_TABLES = (
    f"""
    CREATE TABLE picture (
        id INTEGER PRIMARY KEY,
        identity_key TEXT NOT NULL,
        source_root TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        parent_key TEXT NOT NULL,
        file_name TEXT NOT NULL,
        extension TEXT NOT NULL,
        media_type TEXT NOT NULL CHECK (media_type IN ('image', 'video')),
        added_at TEXT NOT NULL,
        file_mtime TEXT,
        {_FOLDER_COLUMNS},
        last_folder TEXT NOT NULL,
        last_folder_cmp TEXT NOT NULL,
        path_sort TEXT NOT NULL,
        name_sort TEXT NOT NULL,
        taken_at TEXT,
        rep_date TEXT GENERATED ALWAYS AS (COALESCE(taken_at, added_at)) VIRTUAL,
        orientation INTEGER CHECK (orientation BETWEEN 1 AND 8),
        width INTEGER CHECK (width > 0),
        height INTEGER CHECK (height > 0),
        latitude REAL CHECK (latitude BETWEEN -90 AND 90),
        longitude REAL CHECK (longitude BETWEEN -180 AND 180),
        country TEXT,
        city TEXT,
        country_cmp TEXT,
        city_cmp TEXT,
        location_state INTEGER NOT NULL CHECK (location_state IN (0, 1, 2)),
        UNIQUE (source_root, identity_key)
    )
    """,
    """
    CREATE TABLE album (
        id INTEGER PRIMARY KEY,
        public_id TEXT NOT NULL UNIQUE,
        type TEXT NOT NULL CHECK (type IN ('system', 'standard', 'smart')),
        name TEXT,
        name_key TEXT,
        created_at TEXT NOT NULL,
        modified_at TEXT NOT NULL,
        poster_picture_id INTEGER REFERENCES picture (id) ON DELETE SET NULL,
        system_def_version INTEGER,
        CHECK ((type = 'system') = (name IS NULL)),
        CHECK ((name IS NULL) = (name_key IS NULL)),
        CHECK (type <> 'system' OR system_def_version IS NOT NULL)
    )
    """,
    """
    CREATE TABLE album_member (
        album_id INTEGER NOT NULL REFERENCES album (id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        picture_id INTEGER REFERENCES picture (id) ON DELETE CASCADE,
        folder_path TEXT,
        member_album_id INTEGER REFERENCES album (id) ON DELETE CASCADE,
        PRIMARY KEY (album_id, position),
        UNIQUE (album_id, picture_id),
        UNIQUE (album_id, folder_path),
        UNIQUE (album_id, member_album_id),
        CHECK (
            (picture_id IS NOT NULL) + (folder_path IS NOT NULL) + (member_album_id IS NOT NULL)
            = 1
        )
    )
    """,
    """
    CREATE TABLE smart_album (
        album_id INTEGER PRIMARY KEY REFERENCES album (id) ON DELETE CASCADE,
        sort_field TEXT NOT NULL DEFAULT 'taken_at'
            CHECK (sort_field IN ('file_name', 'path', 'added_at', 'taken_at', 'random')),
        sort_dir TEXT DEFAULT 'asc' CHECK (
            CASE WHEN sort_field = 'random' THEN sort_dir IS NULL
            ELSE sort_dir IS NOT NULL AND sort_dir IN ('asc', 'desc') END
        ),
        limit_count INTEGER CHECK (limit_count BETWEEN 1 AND 10000)
    )
    """,
    """
    CREATE TABLE smart_category (
        album_id INTEGER NOT NULL REFERENCES smart_album (album_id) ON DELETE CASCADE,
        category TEXT NOT NULL
            CHECK (category IN ('media', 'date', 'place', 'folder', 'album')),
        position INTEGER NOT NULL CHECK (
            position = CASE category
                WHEN 'media' THEN 0 WHEN 'date' THEN 1 WHEN 'place' THEN 2
                WHEN 'folder' THEN 3 WHEN 'album' THEN 4 END
        ),
        joiner TEXT NOT NULL CHECK (joiner IN ('and', 'or')),
        open_parens INTEGER NOT NULL DEFAULT 0 CHECK (open_parens BETWEEN 0 AND 4),
        close_parens INTEGER NOT NULL DEFAULT 0 CHECK (close_parens BETWEEN 0 AND 4),
        PRIMARY KEY (album_id, category)
    )
    """,
    """
    CREATE TABLE smart_condition (
        id INTEGER PRIMARY KEY,
        album_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        seq INTEGER NOT NULL,
        field TEXT NOT NULL,
        op TEXT NOT NULL,
        value TEXT,
        ref_album_id INTEGER REFERENCES album (id) ON DELETE CASCADE,
        FOREIGN KEY (album_id, category)
            REFERENCES smart_category (album_id, category) ON DELETE CASCADE,
        CHECK ((category = 'album') = (ref_album_id IS NOT NULL))
    )
    """,
    """
    CREATE TABLE exclusion_path (
        identity_key TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('file', 'folder')),
        added_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE write_job (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        label TEXT NOT NULL,
        session TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'discarded')
        ),
        requested_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        error TEXT
    )
    """,
)

_PICTURE_INDEXES = (
    ("identity_key",),
    ("source_root",),
    ("parent_key",),
    ("path_sort",),
    ("media_type", "rep_date"),
    ("added_at",),
    ("taken_at",),
    ("folder1_cmp",),
    ("folder2_cmp",),
    ("folder3_cmp",),
    ("folder4_cmp",),
    ("folder5_cmp",),
    ("last_folder_cmp",),
    ("country_cmp", "city_cmp"),
)

_INDEXES = tuple(
    f"CREATE INDEX picture_{'_'.join(columns)} ON picture ({', '.join(columns)})"
    for columns in _PICTURE_INDEXES
) + (
    "CREATE UNIQUE INDEX album_name_key ON album (name_key) WHERE name_key IS NOT NULL",
    "CREATE INDEX write_job_status_id ON write_job (status, id)",
)


def _trigger(name: str, table: str, event: str, when: str, message: str) -> str:
    """Build a trigger that refuses a row change.

    Args:
        name: The trigger name.
        table: The table it guards.
        event: ``INSERT`` or ``UPDATE OF <columns>``.
        when: The condition, over ``NEW``, under which the change is refused.
        message: The error message.

    Returns:
        The ``CREATE TRIGGER`` statement.
    """
    return (
        f"CREATE TRIGGER {name} BEFORE {event} ON {table} WHEN {when}"
        f" BEGIN SELECT RAISE(ABORT, '{message}'); END"
    )


_MEMBER_HOLDER = "(SELECT type FROM album WHERE id = NEW.album_id) IS NOT 'standard'"
_MEMBER_ALBUM = (
    "NEW.member_album_id IS NOT NULL AND (NEW.member_album_id = NEW.album_id"
    " OR (SELECT type FROM album WHERE id = NEW.member_album_id) NOT IN ('standard', 'smart'))"
)
_SMART_HOLDER = "(SELECT type FROM album WHERE id = NEW.album_id) IS NOT 'smart'"

_TRIGGERS = (
    _trigger(
        "album_member_holder_insert",
        "album_member",
        "INSERT",
        _MEMBER_HOLDER,
        "members belong to standard albums",
    ),
    _trigger(
        "album_member_holder_update",
        "album_member",
        "UPDATE OF album_id",
        _MEMBER_HOLDER,
        "members belong to standard albums",
    ),
    _trigger(
        "album_member_album_insert",
        "album_member",
        "INSERT",
        _MEMBER_ALBUM,
        "a member album is another standard or smart album",
    ),
    _trigger(
        "album_member_album_update",
        "album_member",
        "UPDATE OF album_id, member_album_id",
        _MEMBER_ALBUM,
        "a member album is another standard or smart album",
    ),
    _trigger(
        "smart_album_holder_insert",
        "smart_album",
        "INSERT",
        _SMART_HOLDER,
        "smart definitions belong to smart albums",
    ),
    _trigger(
        "smart_album_holder_update",
        "smart_album",
        "UPDATE OF album_id",
        _SMART_HOLDER,
        "smart definitions belong to smart albums",
    ),
)

_PICTURE_VIEW_COLUMNS = (
    "id, identity_key, source_root, rel_path, parent_key, file_name, extension, media_type,"
    f" added_at, file_mtime, {', '.join(f'folder{n}' for n in range(1, 6))}, last_folder,"
    " taken_at, rep_date, orientation, width, height, latitude, longitude, country, city"
)
_VIEWS = (f"CREATE VIEW picture_view AS SELECT {_PICTURE_VIEW_COLUMNS} FROM picture",)


def create_v1(conn: sqlite3.Connection) -> None:
    """Create schema version 1 in an empty database and add the system albums.

    Migration step 0 → 1: runs inside the caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    for statement in _TABLES + _INDEXES + _TRIGGERS + _VIEWS:
        conn.execute(statement)
    now = times.now_local()
    conn.executemany(
        "INSERT INTO album (public_id, type, created_at, modified_at, system_def_version)"
        " VALUES (?, 'system', ?, ?, ?)",
        [(public_id, now, now, SYSTEM_DEF_VERSION) for public_id in SYSTEM_ALBUMS],
    )


def add_condition_joiner(conn: sqlite3.Connection) -> None:
    """Add ``smart_condition.joiner``, the per-condition AND/OR (data-model §7, 2026-12-01).

    Migration step 1 → 2: existing conditions become ``and``, which they always meant. Runs inside
    the caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    conn.execute(
        "ALTER TABLE smart_condition ADD COLUMN"
        " joiner TEXT NOT NULL DEFAULT 'and' CHECK (joiner IN ('and', 'or'))"
    )


def add_file_size(conn: sqlite3.Connection) -> None:
    """Add ``picture.file_size``, the listed size in bytes, to the table and its view (T252).

    Migration step 2 → 3: existing records get ``NULL`` (unknown); the next scan fills it from the
    folder listing without reading the files. Runs inside the caller's transaction and does not
    commit.

    Args:
        conn: The connection holding the write lock.
    """
    conn.execute("ALTER TABLE picture ADD COLUMN file_size INTEGER CHECK (file_size >= 0)")
    conn.execute("DROP VIEW picture_view")
    conn.execute(
        f"CREATE VIEW picture_view AS SELECT {_PICTURE_VIEW_COLUMNS}, file_size FROM picture"
    )


# Version 4 (T260): ``smart_category`` takes ``path`` at position 5; ``smart_condition`` is the
# version 2 table, rebuilt with it.
_SMART_CATEGORY_V4 = """
    CREATE TABLE smart_category (
        album_id INTEGER NOT NULL REFERENCES smart_album (album_id) ON DELETE CASCADE,
        category TEXT NOT NULL
            CHECK (category IN ('media', 'date', 'place', 'folder', 'album', 'path')),
        position INTEGER NOT NULL CHECK (
            position = CASE category
                WHEN 'media' THEN 0 WHEN 'date' THEN 1 WHEN 'place' THEN 2
                WHEN 'folder' THEN 3 WHEN 'album' THEN 4 WHEN 'path' THEN 5 END
        ),
        joiner TEXT NOT NULL CHECK (joiner IN ('and', 'or')),
        open_parens INTEGER NOT NULL DEFAULT 0 CHECK (open_parens BETWEEN 0 AND 4),
        close_parens INTEGER NOT NULL DEFAULT 0 CHECK (close_parens BETWEEN 0 AND 4),
        PRIMARY KEY (album_id, category)
    )
    """
_SMART_CONDITION_V4 = """
    CREATE TABLE smart_condition (
        id INTEGER PRIMARY KEY,
        album_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        seq INTEGER NOT NULL,
        field TEXT NOT NULL,
        op TEXT NOT NULL,
        value TEXT,
        ref_album_id INTEGER REFERENCES album (id) ON DELETE CASCADE,
        joiner TEXT NOT NULL DEFAULT 'and' CHECK (joiner IN ('and', 'or')),
        FOREIGN KEY (album_id, category)
            REFERENCES smart_category (album_id, category) ON DELETE CASCADE,
        CHECK ((category = 'album') = (ref_album_id IS NOT NULL))
    )
    """
_CATEGORY_COLUMNS = "album_id, category, position, joiner, open_parens, close_parens"
_CONDITION_COLUMNS = "id, album_id, category, seq, field, op, value, ref_album_id, joiner"


def add_path_category(conn: sqlite3.Connection) -> None:
    """Let ``smart_category`` hold the ``path`` category at position 5 (data-model §7, T260).

    Migration step 3 → 4. SQLite cannot change a CHECK, so both smart tables are rebuilt. The
    connection keeps its foreign keys on (the pragma cannot change inside the transaction): the
    rows are copied aside to temporary tables, the old child table is dropped before its parent
    so no drop deletes rows through a cascade, the tables are created anew under their own names
    and the rows copied back unchanged (condition IDs included). Each smart album gets an empty
    ``path`` category. Neither table has an index or trigger of its own to recreate. Runs inside
    the caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    conn.execute("CREATE TEMP TABLE category_v3 AS SELECT * FROM main.smart_category")
    conn.execute("CREATE TEMP TABLE condition_v3 AS SELECT * FROM main.smart_condition")
    conn.execute("DROP TABLE main.smart_condition")
    conn.execute("DROP TABLE main.smart_category")
    conn.execute(_SMART_CATEGORY_V4)
    conn.execute(_SMART_CONDITION_V4)
    conn.execute(
        f"INSERT INTO main.smart_category ({_CATEGORY_COLUMNS})"
        f" SELECT {_CATEGORY_COLUMNS} FROM temp.category_v3"
    )
    conn.execute(
        f"INSERT INTO main.smart_category ({_CATEGORY_COLUMNS})"
        " SELECT album_id, 'path', 5, 'and', 0, 0 FROM main.smart_album"
    )
    conn.execute(
        f"INSERT INTO main.smart_condition ({_CONDITION_COLUMNS})"
        f" SELECT {_CONDITION_COLUMNS} FROM temp.condition_v3"
    )
    conn.execute("DROP TABLE temp.condition_v3")
    conn.execute("DROP TABLE temp.category_v3")


def add_member_indexes(conn: sqlite3.Connection) -> None:
    """Index ``album_member`` by ``picture_id`` and by ``folder_path`` (T267).

    Migration step 4 → 5. Every earlier index of the table starts with ``album_id``, so each
    deleted record's ``ON DELETE CASCADE`` and each emptied folder member's lookup in
    ``pictures.delete_pictures`` scanned the whole table: deleting N records took N² work. Runs
    inside the caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    conn.execute("CREATE INDEX album_member_picture_id ON album_member (picture_id)")
    conn.execute("CREATE INDEX album_member_folder_path ON album_member (folder_path)")


# Version 6 (T269): the representative date rule (PRD §7.2). A valid time is from 1990-01-01
# (EXIF came into common use; this drops epoch 0, the FAT default 1980-01-01 and unset camera
# clocks) and before added_at + 1 day (drops future times, allows a day of time zone difference).
_VALID_FROM = "1990-01-01 00:00:00"
# The shape kodi/jsonrpc.py ``_utc_text`` stores. When it cannot convert Kodi's text it stores
# that text, which is local time and must not be read as UTC.
_UTC_SHAPE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z"


def _valid(time: str, added: str) -> str:
    """Build the SQL expression that keeps a time when it is valid, else gives ``NULL`` (T269).

    The times are local ``YYYY-MM-DD HH:MM:SS`` text, so they compare as text.

    Args:
        time: The SQL expression of the time.
        added: The SQL expression of the row's ``added_at``.

    Returns:
        The expression.
    """
    return (
        f"CASE WHEN {time} >= '{_VALID_FROM}' AND {time} < datetime({added}, '+1 day')"
        f" THEN {time} END"
    )


def _rep_date_rule(row: str) -> str:
    """Build the SQL expression of the representative date over one picture row (T269).

    The valid ``taken_at``; without one, the earlier of the valid ``file_mtime`` in local time and
    ``added_at``. ``'localtime'`` is the C library's ``localtime``, the zone Kodi sets for the
    process (research R8 addendum). The scalar ``min`` is ``NULL`` when either argument is, so the
    file time falls back to ``added_at`` before it is compared. One builder serves the migration's
    copy of the records and both triggers, so they cannot disagree.

    Args:
        row: The prefix of the row's columns: ``"NEW."`` in a trigger, ``""`` in the copy's
            ``SELECT``.

    Returns:
        The expression.
    """
    added = f"{row}added_at"
    mtime = (
        f"CASE WHEN {row}file_mtime GLOB '{_UTC_SHAPE}'"
        f" THEN datetime({row}file_mtime, 'localtime') END"
    )
    taken = _valid(f"{row}taken_at", added)
    return f"COALESCE({taken}, min(COALESCE({_valid(mtime, added)}, {added}), {added}))"


# Version 6 (T269): the picture table of version 5 (the version 1 columns, checks and UNIQUE,
# ``file_size`` of version 3 last) with ``rep_date`` a stored column in the place of the
# generated one. Written out here, not built from the version 1 text, so a later change to that
# text cannot change what this step makes. ``rep_date`` is nullable: a BEFORE trigger cannot set
# ``NEW`` in SQLite, so the AFTER INSERT trigger fills it with a second write.
_PICTURE_V6 = """
    CREATE TABLE picture_v6 (
        id INTEGER PRIMARY KEY,
        identity_key TEXT NOT NULL,
        source_root TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        parent_key TEXT NOT NULL,
        file_name TEXT NOT NULL,
        extension TEXT NOT NULL,
        media_type TEXT NOT NULL CHECK (media_type IN ('image', 'video')),
        added_at TEXT NOT NULL,
        file_mtime TEXT,
        folder1 TEXT, folder1_cmp TEXT, folder2 TEXT, folder2_cmp TEXT,
        folder3 TEXT, folder3_cmp TEXT, folder4 TEXT, folder4_cmp TEXT,
        folder5 TEXT, folder5_cmp TEXT,
        last_folder TEXT NOT NULL,
        last_folder_cmp TEXT NOT NULL,
        path_sort TEXT NOT NULL,
        name_sort TEXT NOT NULL,
        taken_at TEXT,
        rep_date TEXT,
        orientation INTEGER CHECK (orientation BETWEEN 1 AND 8),
        width INTEGER CHECK (width > 0),
        height INTEGER CHECK (height > 0),
        latitude REAL CHECK (latitude BETWEEN -90 AND 90),
        longitude REAL CHECK (longitude BETWEEN -180 AND 180),
        country TEXT,
        city TEXT,
        country_cmp TEXT,
        city_cmp TEXT,
        location_state INTEGER NOT NULL CHECK (location_state IN (0, 1, 2)),
        file_size INTEGER CHECK (file_size >= 0),
        UNIQUE (source_root, identity_key)
    )
    """
# The version 5 picture columns the rebuild copies as they are (all but ``rep_date``, which it
# computes), and the ``album_member`` columns it puts back.
_PICTURE_V5_COLUMNS = (
    "id, identity_key, source_root, rel_path, parent_key, file_name, extension, media_type,"
    " added_at, file_mtime, folder1, folder1_cmp, folder2, folder2_cmp, folder3, folder3_cmp,"
    " folder4, folder4_cmp, folder5, folder5_cmp, last_folder, last_folder_cmp, path_sort,"
    " name_sort, taken_at, orientation, width, height, latitude, longitude, country, city,"
    " country_cmp, city_cmp, location_state, file_size"
)
_MEMBER_COLUMNS = "album_id, position, picture_id, folder_path, member_album_id"


def _rebuilt_objects(conn: sqlite3.Connection) -> tuple[str, list[str]]:
    """Read the stored SQL of what the version 6 rebuild drops besides the picture table (T269).

    Re-running the stored text makes each object again exactly as the file had it, whatever
    version made it; the index on ``(media_type, rep_date)`` then lands on the stored column,
    which has the generated column's name.

    Args:
        conn: The connection holding the write lock.

    Returns:
        The ``album_member`` table's SQL, and the SQL of the indexes and triggers of ``picture``
        and ``album_member`` and of ``picture_view``, in the order they were made. Autoindexes
        (no SQL) come back with the UNIQUE constraints of their tables.
    """
    member_table: str = conn.execute(
        "SELECT sql FROM main.sqlite_master WHERE type = 'table' AND name = 'album_member'"
    ).fetchone()[0]
    rows = conn.execute(
        "SELECT sql FROM main.sqlite_master WHERE sql IS NOT NULL"
        " AND ((type IN ('index', 'trigger') AND tbl_name IN ('picture', 'album_member'))"
        " OR (type = 'view' AND name = 'picture_view')) ORDER BY rowid"
    )
    return member_table, [str(sql) for (sql,) in rows]


def store_rep_date(conn: sqlite3.Connection) -> None:
    """Make ``picture.rep_date`` a column the triggers fill by the version 6 rule (T269).

    Migration step 5 → 6. SQLite refuses ``datetime(..., 'localtime')`` in a generated column, so
    the value is stored when a record is written: on insert and on every update of ``taken_at``,
    ``file_mtime`` or ``added_at`` (a re-scan of a changed file, an import filling empty fields),
    in the zone of that moment, and kept when the zone changes later. Updates of other columns
    (size, path, place) keep it.

    SQLite 3.31 has no ``DROP COLUMN``, so ``picture`` is rebuilt as :data:`_PICTURE_V6`. The
    connection keeps its foreign keys on (the pragma cannot change inside the transaction), and
    dropping ``picture`` deletes its rows first: that would delete every picture member through
    ``album_member``'s cascade and clear every poster through ``album``'s ``SET NULL``. So, as in
    :func:`add_path_category`, the members (with their rowids) and the posters are copied aside
    to temporary tables and ``album_member``, the child, is dropped before ``picture``. The
    records go to the new table in one ``INSERT ... SELECT`` with their IDs, which the members
    and posters point to, and ``rep_date`` computed by the rule in the current zone (no file is
    read). The new table takes the name ``picture`` (no other table refers to its working name,
    so the rename rewrites nothing); ``album_member`` is made again from its stored SQL and gets
    its rows back, and the posters are put back. Then the indexes, triggers and view dropped on
    the way are made again from their stored SQL (each index is built once over the copied rows),
    and the two ``rep_date`` triggers are created last, after the copy, so it does not fire them
    for every record. Runs inside the caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    member_table, objects = _rebuilt_objects(conn)
    conn.execute(
        f"CREATE TEMP TABLE member_v5 AS SELECT rowid AS member_rowid, {_MEMBER_COLUMNS}"
        " FROM main.album_member"
    )
    conn.execute(
        "CREATE TEMP TABLE poster_v5 AS SELECT id, poster_picture_id FROM main.album"
        " WHERE poster_picture_id IS NOT NULL"
    )
    # The view names ``picture``: renaming a table into that name re-reads every view and fails
    # on one that names a missing table.
    conn.execute("DROP VIEW main.picture_view")
    conn.execute("DROP TABLE main.album_member")
    conn.execute(_PICTURE_V6)
    conn.execute(
        f"INSERT INTO main.picture_v6 ({_PICTURE_V5_COLUMNS}, rep_date)"
        f" SELECT {_PICTURE_V5_COLUMNS}, {_rep_date_rule('')} FROM main.picture"
    )
    # The drop deletes the records one by one (``album`` refers to the table and the foreign keys
    # are on): each delete updates every index of ``picture`` and looks for the record as a
    # poster in ``album``, which has no index on it. Dropping the indexes first (they come back
    # from their stored SQL) and indexing the posters for the drop only takes 100,000 records
    # from 17 s to 2.5 s (100 albums); the poster lookups alone grow with records × albums.
    picture_indexes = conn.execute(
        "SELECT name FROM main.sqlite_master"
        " WHERE type = 'index' AND tbl_name = 'picture' AND sql IS NOT NULL"
    ).fetchall()
    for (name,) in picture_indexes:
        conn.execute(f'DROP INDEX main."{name}"')
    conn.execute("CREATE INDEX main.album_poster_v5 ON album (poster_picture_id)")
    conn.execute("DROP TABLE main.picture")
    conn.execute("DROP INDEX main.album_poster_v5")
    conn.execute("ALTER TABLE main.picture_v6 RENAME TO picture")
    conn.execute(member_table)
    conn.execute(
        f"INSERT INTO main.album_member (rowid, {_MEMBER_COLUMNS})"
        f" SELECT member_rowid, {_MEMBER_COLUMNS} FROM temp.member_v5"
    )
    # SQLite 3.31 has no UPDATE ... FROM (3.33), hence the correlated subquery.
    conn.execute(
        "UPDATE main.album SET poster_picture_id ="
        " (SELECT poster_picture_id FROM temp.poster_v5 WHERE poster_v5.id = album.id)"
        " WHERE id IN (SELECT id FROM temp.poster_v5)"
    )
    for statement in objects:
        conn.execute(statement)
    for name, event in (
        ("picture_rep_date_insert", "INSERT"),
        ("picture_rep_date_update", "UPDATE OF taken_at, file_mtime, added_at"),
    ):
        conn.execute(
            f"CREATE TRIGGER {name} AFTER {event} ON picture BEGIN"
            f" UPDATE picture SET rep_date = {_rep_date_rule('NEW.')} WHERE id = NEW.id; END"
        )
    conn.execute("DROP TABLE temp.poster_v5")
    conn.execute("DROP TABLE temp.member_v5")


# Version 7: ``smart_album`` of version 1 with ``rep_date`` among its sort fields, so a smart album
# can be sorted by the representative date. Written out here, not built from the version 1 text,
# so a later change to that text cannot change what this step makes.
_SMART_ALBUM_V7 = """
    CREATE TABLE smart_album (
        album_id INTEGER PRIMARY KEY REFERENCES album (id) ON DELETE CASCADE,
        sort_field TEXT NOT NULL DEFAULT 'taken_at' CHECK (
            sort_field IN ('file_name', 'path', 'rep_date', 'added_at', 'taken_at', 'random')
        ),
        sort_dir TEXT DEFAULT 'asc' CHECK (
            CASE WHEN sort_field = 'random' THEN sort_dir IS NULL
            ELSE sort_dir IS NOT NULL AND sort_dir IN ('asc', 'desc') END
        ),
        limit_count INTEGER CHECK (limit_count BETWEEN 1 AND 10000)
    )
    """
_SMART_ALBUM_COLUMNS = "album_id, sort_field, sort_dir, limit_count"


def add_rep_date_sort(conn: sqlite3.Connection) -> None:
    """Let ``smart_album.sort_field`` hold ``rep_date``, the representative date (data-model §7).

    Migration step 6 → 7. SQLite cannot change a CHECK, so ``smart_album`` is rebuilt, and with it
    its child ``smart_category`` and grandchild ``smart_condition``: the connection keeps its
    foreign keys on (the pragma cannot change inside the transaction), so dropping
    ``smart_album`` alone would delete every category and condition through the cascades. As in
    :func:`add_path_category`, the rows are copied aside to temporary tables, the tables are
    dropped children first, created anew under their own names (the children with their version 4
    text, which is still current) and the rows copied back unchanged, parents first (condition
    IDs included). The triggers of ``smart_album`` go with the table and are made again from their
    stored SQL; the children have none, and no table has an index of its own. Runs inside the
    caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    triggers = conn.execute(
        "SELECT sql FROM main.sqlite_master WHERE type = 'trigger' AND tbl_name = 'smart_album'"
        " ORDER BY rowid"
    ).fetchall()
    # Parents first; the drops go through it backwards.
    tables = (
        ("smart_album", _SMART_ALBUM_V7, _SMART_ALBUM_COLUMNS),
        ("smart_category", _SMART_CATEGORY_V4, _CATEGORY_COLUMNS),
        ("smart_condition", _SMART_CONDITION_V4, _CONDITION_COLUMNS),
    )
    for name, _, columns in tables:
        conn.execute(f"CREATE TEMP TABLE {name}_v6 AS SELECT {columns} FROM main.{name}")
    for name, _, _ in reversed(tables):
        conn.execute(f"DROP TABLE main.{name}")
    for name, statement, columns in tables:
        conn.execute(statement)
        conn.execute(f"INSERT INTO main.{name} ({columns}) SELECT {columns} FROM temp.{name}_v6")
        conn.execute(f"DROP TABLE temp.{name}_v6")
    for (trigger,) in triggers:
        conn.execute(trigger)


def add_folder_art(conn: sqlite3.Connection) -> None:
    """Add ``folder_art``: what the last scan saw of the picture files of each folder (T275).

    Migration step 7 → 8. A folder's ``folder.jpg`` is left out of the library by the default file
    patterns, and a lookup must not read the file system, so the scan records it here for the
    folder art of ``/v2/`` (external-lookup §8.2), with a fingerprint of the folder's image files
    that tells when Kodi's cached picture of the folder is out of date (T277). The table starts
    empty and the next scan fills it. Runs inside the caller's transaction and does not commit.

    Args:
        conn: The connection holding the write lock.
    """
    conn.execute(
        "CREATE TABLE folder_art (folder_key TEXT PRIMARY KEY, folder_jpg TEXT,"
        " images TEXT NOT NULL)"
    )
