"""Tests for backups and schema migrations (tasks T026, research R16, data-model §7, AC 12).

A future schema version 9 is simulated by replacing ``migrations.STEPS`` with the real steps (to
version 8) plus a test step, as a newer addon would ship them. The real step 1 → 2 is tested
with a library created by ``STEPS[0]`` alone, the real step 2 → 3 (T252) with one created by
``STEPS[0]`` and ``STEPS[1]``, the real step 3 → 4 (T260) with one created by ``STEPS[0]`` to
``STEPS[2]``, the real step 4 → 5 (T267) with one created by ``STEPS[0]`` to ``STEPS[3]``, the
real step 5 → 6 (T269) with one created by ``STEPS[0]`` to ``STEPS[4]``, the real step 6 → 7
(the ``rep_date`` sort) with one brought to version 6 by ``STEPS[0]`` to ``STEPS[5]``, the real
step 7 → 8 (T275) with one brought to version 7 by ``STEPS[0]`` to ``STEPS[6]``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import fakekodi
import pytest
from picturelib.storage import backup, db, migrations

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
ALBUM = "가족 여행"


@pytest.fixture
def library(tmp_path: Path, kodi: fakekodi.State) -> Path:
    """Create a current (version 8) library holding one standard album with a Korean name.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and timezone).

    Returns:
        The library file, closed.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    conn = db.open_at(str(path))
    conn.execute(
        "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
        " VALUES ('6f1c0a52-8d55-4b52-9a0e-0d4c4bb1c0de', 'standard', ?, ?, 'x', 'x')",
        (ALBUM, ALBUM),
    )
    conn.close()
    return path


def _read(path: Path, sql: str) -> list[tuple[object, ...]]:
    """Run one query on a database file with a plain connection.

    Args:
        path: The database file.
        sql: The query.

    Returns:
        All result rows.
    """
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _user_albums(path: Path) -> list[tuple[object, ...]]:
    """List the user album names in a database file.

    Args:
        path: The database file.

    Returns:
        ``(name,)`` per standard or smart album.
    """
    return _read(path, "SELECT name FROM album WHERE type <> 'system'")


def _v9_tables(path: Path) -> list[tuple[object, ...]]:
    """List the tables only the simulated version 9 creates.

    Args:
        path: The database file.

    Returns:
        ``("added_in_v9",)`` if the table exists, else nothing.
    """
    return _read(path, "SELECT name FROM sqlite_master WHERE name = 'added_in_v9'")


def _version(path: Path) -> object:
    """Read a database file's schema version.

    Args:
        path: The database file.

    Returns:
        ``PRAGMA user_version``.
    """
    return _read(path, "PRAGMA user_version")[0][0]


@pytest.mark.parametrize(
    ("tz", "name"),
    [
        ("UTC0", "MyPictures-20231114-221320-import.db"),
        ("KST-9", "MyPictures-20231115-071320-import.db"),
    ],
)
def test_backup_is_named_by_local_time_and_reason(
    library: Path, kodi: fakekodi.State, tz: str, name: str
) -> None:
    """The file is ``backups/MyPictures-<YYYYMMDD-HHMMSS>-<reason>.db`` in local time.

    Args:
        library: The library file.
        kodi: The fake Kodi state (its timezone).
        tz: The Kodi timezone.
        name: The expected file name.
    """
    kodi.set_timezone(tz)
    conn = db.connect(str(library))

    made = backup.backup(conn, "import")

    conn.close()
    assert made == str(library.parent / "backups" / name)
    assert (library.parent / "backups" / name).is_file()


def test_backup_holds_the_data(library: Path) -> None:
    """The backup is a complete copy: Korean text and the schema version come back unchanged.

    Args:
        library: The library file.
    """
    conn = db.connect(str(library))

    made = Path(backup.backup(conn, "import"))

    conn.close()
    assert _user_albums(made) == [(ALBUM,)]
    assert _version(made) == 8


def test_backup_keeps_the_three_newest(library: Path, kodi: fakekodi.State) -> None:
    """A fourth backup removes the oldest; files that are not backups are left alone.

    Args:
        library: The library file.
        kodi: The fake Kodi state (its clock).
    """
    folder = library.parent / "backups"
    folder.mkdir()
    (folder / "notes.txt").write_text("keep me", encoding="utf-8")
    conn = db.connect(str(library))

    for offset, reason in enumerate(["migrate", "import", "import", "migrate"]):
        kodi.set_time(EPOCH + offset)
        backup.backup(conn, reason)

    conn.close()
    assert sorted(p.name for p in folder.iterdir()) == [
        "MyPictures-20231114-221321-import.db",
        "MyPictures-20231114-221322-import.db",
        "MyPictures-20231114-221323-migrate.db",
        "notes.txt",
    ]


def test_backup_failure_is_reported(library: Path) -> None:
    """When the backup folder cannot be made, ``BackupError`` is raised.

    Args:
        library: The library file.
    """
    (library.parent / "backups").write_text("a file in the way", encoding="utf-8")
    conn = db.connect(str(library))

    with pytest.raises(backup.BackupError):
        backup.backup(conn, "import")

    conn.close()


def test_upgrade_backs_up_the_old_version_first(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opening a version 8 file under version 9 leaves a version 8 backup with the data (AC 12).

    Args:
        library: The library file.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def v9(conn: sqlite3.Connection) -> None:
        """Create a table and drop the user albums, so a late backup would show it.

        Args:
            conn: The connection holding the write lock.
        """
        conn.execute("CREATE TABLE added_in_v9 (x)")
        conn.execute("DELETE FROM album WHERE type <> 'system'")

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, v9])

    db.open_at(str(library)).close()

    (made,) = (library.parent / "backups").iterdir()
    assert made.name == "MyPictures-20231114-221320-migrate.db"
    assert (_version(made), _user_albums(made), _v9_tables(made)) == (8, [(ALBUM,)], [])
    assert (_version(library), _user_albums(library)) == (9, [])


def test_failed_backup_stops_the_upgrade(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the backup fails, no migration step runs and the file stays at version 8.

    Args:
        library: The library file.
        monkeypatch: pytest's monkeypatch fixture.
    """
    (library.parent / "backups").write_text("a file in the way", encoding="utf-8")
    runs: list[int] = []

    def v9(conn: sqlite3.Connection) -> None:
        """Record that the step ran.

        Args:
            conn: The connection holding the write lock.
        """
        runs.append(9)

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, v9])

    with pytest.raises(backup.BackupError):
        db.open_at(str(library))

    assert runs == []
    assert _version(library) == 8


def test_failing_migration_rolls_back(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A step that fails half-way leaves version 8, its tables and data; the backup stays.

    Args:
        library: The library file.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def broken_v9(conn: sqlite3.Connection) -> None:
        """Change the schema and data, then fail.

        Args:
            conn: The connection holding the write lock.

        Raises:
            RuntimeError: Always, after the changes.
        """
        conn.execute("CREATE TABLE added_in_v9 (x)")
        conn.execute("DELETE FROM album WHERE type <> 'system'")
        raise RuntimeError("v9 broke")

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, broken_v9])

    with pytest.raises(RuntimeError, match="v9 broke"):
        db.open_at(str(library))

    assert (_version(library), _user_albums(library), _v9_tables(library)) == (8, [(ALBUM,)], [])
    assert len(list((library.parent / "backups").iterdir())) == 1


@pytest.mark.parametrize(
    ("start", "target", "expected"),
    [(0, 3, [1, 2, 3]), (1, 3, [2, 3]), (0, 2, [1, 2]), (2, 2, [])],
)
def test_migrate_runs_the_steps_from_the_current_version_to_the_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start: int,
    target: int,
    expected: list[int],
) -> None:
    """Step N takes version N-1 to N; the steps run in order and the version ends at the target.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        start: The file's version before.
        target: The ``migrate`` target.
        expected: The steps that must run, in order.
    """
    runs: list[int] = []

    def step(number: int) -> migrations.Step:
        """Make a step that records its number.

        Args:
            number: The version the step produces.

        Returns:
            The step.
        """
        return lambda conn: runs.append(number)

    monkeypatch.setattr(migrations, "STEPS", [step(1), step(2), step(3)])
    conn = db.connect(str(tmp_path / "t.db"))
    conn.execute(f"PRAGMA user_version = {start}")

    with db.transaction(conn, immediate=True):
        migrations.migrate(conn, target)

    assert runs == expected
    assert conn.execute("PRAGMA user_version").fetchone() == (target,)
    conn.close()


def test_migrate_stays_inside_the_callers_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rolling back the caller's transaction undoes the steps and the version change.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(
        migrations,
        "STEPS",
        [
            lambda conn: conn.execute("CREATE TABLE one (x)"),
            lambda conn: conn.execute("CREATE TABLE two (x)"),
        ],
    )
    conn = db.connect(str(tmp_path / "t.db"))

    conn.execute("BEGIN IMMEDIATE")
    migrations.migrate(conn, 2)
    conn.execute("ROLLBACK")

    assert conn.execute("PRAGMA user_version").fetchone() == (0,)
    assert conn.execute("SELECT name FROM sqlite_master").fetchall() == []
    conn.close()


# --- Schema version 2: smart_condition.joiner (T234, data-model §7) ----------------------------

SMART = "8a1d2c3b-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
CATEGORIES = ("media", "date", "place", "folder", "album")


def _version_1_library_with_a_smart_album(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a version 1 library holding a smart album with two date conditions and a city one.

    Only ``STEPS[0]`` runs; the rows go in with the version 1 columns, as an older addon wrote.
    The real ``migrations.STEPS`` are restored before returning.

    Args:
        path: The database file to create.
        monkeypatch: pytest's monkeypatch fixture.
    """
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:1])
    conn = db.open_at(str(path))
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'smart', '서울 사진', '서울 사진', 'x', 'x')",
            (SMART,),
        )
        (album_id,) = conn.execute("SELECT id FROM album WHERE public_id = ?", (SMART,)).fetchone()
        conn.execute(
            "INSERT INTO smart_album (album_id, sort_field, sort_dir, limit_count)"
            " VALUES (?, 'path', 'asc', NULL)",
            (album_id,),
        )
        conn.executemany(
            "INSERT INTO smart_category"
            " (album_id, category, position, joiner, open_parens, close_parens)"
            " VALUES (?, ?, ?, 'and', 0, 0)",
            [(album_id, name, position) for position, name in enumerate(CATEGORIES)],
        )
        conn.executemany(
            "INSERT INTO smart_condition (album_id, category, seq, field, op, value)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (album_id, "date", 0, "taken", "after", '"2024-01-01"'),
                (album_id, "date", 1, "taken", "before", '"2024-12-31"'),
                (album_id, "place", 0, "city", "eq", '"서울"'),
            ],
        )
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)


def test_version_1_smart_conditions_migrate_to_version_2_with_and_joiners(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Upgrading keeps every condition row and gives each the ``and`` it always meant.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_1_library_with_a_smart_album(path, monkeypatch)
    assert _version(path) == 1

    db.open_at(str(path)).close()

    assert _version(path) == 8
    assert _read(
        path,
        "SELECT category, seq, field, op, value, joiner FROM smart_condition"
        " ORDER BY category, seq",
    ) == [
        ("date", 0, "taken", "after", '"2024-01-01"', "and"),
        ("date", 1, "taken", "before", '"2024-12-31"', "and"),
        ("place", 0, "city", "eq", '"서울"', "and"),
    ]


def test_migrated_condition_joiner_rejects_a_value_other_than_and_or(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The added column keeps the CHECK of a fresh database after an upgrade.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_1_library_with_a_smart_album(path, monkeypatch)
    conn = db.open_at(str(path))

    try:
        conn.execute("UPDATE smart_condition SET joiner = 'or' WHERE seq = 1")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE smart_condition SET joiner = 'xor' WHERE seq = 1")
    finally:
        conn.close()


def test_fresh_database_is_current_with_a_checked_condition_joiner(tmp_path: Path) -> None:
    """A new library runs every step: ``joiner`` defaults to ``and`` and refuses other values.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "MyPictures.db"
    conn = db.open_at(str(path))
    try:
        assert conn.execute("PRAGMA user_version").fetchone() == (8,)
        joiner = [
            row for row in conn.execute("PRAGMA table_info(smart_condition)") if row[1] == "joiner"
        ]
        assert [(row[2], row[3], row[4]) for row in joiner] == [("TEXT", 1, "'and'")]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO smart_condition (album_id, category, seq, field, op, joiner)"
                " VALUES (1, 'date', 0, 'taken', 'empty', 'xor')"
            )
    finally:
        conn.close()


# --- Schema version 3: picture.file_size (T252) --------------------------------------------------

PHOTO = "/m/P/2024/서울/IMG_1.jpg"


def _version_2_library_with_a_picture(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a version 2 library holding one picture record, written with the version 2 columns.

    Only ``STEPS[0]`` and ``STEPS[1]`` run, as the addon before T252 shipped them. The real
    ``migrations.STEPS`` are restored before returning.

    Args:
        path: The database file to create.
        monkeypatch: pytest's monkeypatch fixture.
    """
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:2])
    conn = db.open_at(str(path))
    _insert_picture(conn)
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)


def _insert_picture(conn: sqlite3.Connection) -> None:
    """Insert :data:`PHOTO` with the version 2 columns only, as the addon before T252 wrote it.

    Args:
        conn: A library connection, not in a transaction.
    """
    conn.execute(
        "INSERT INTO picture (identity_key, source_root, rel_path, parent_key, file_name,"
        " extension, media_type, added_at, file_mtime, folder1, folder1_cmp, last_folder,"
        " last_folder_cmp, path_sort, name_sort, location_state)"
        " VALUES (?, '/m/P', '2024/서울/IMG_1.jpg', '/m/P/2024/서울', 'IMG_1.jpg', '.jpg',"
        " 'image', '2024-01-01 00:00:00', '2024-05-03T11:58:21Z', 'P', 'p', '서울', '서울',"
        " 'k', 'n', 2)",
        (PHOTO,),
    )


def _columns(path: Path, table: str) -> list[str]:
    """List the column names of a table or view.

    Args:
        path: The database file.
        table: The table or view name (a literal of the test).

    Returns:
        The names, in order.
    """
    return [str(row[1]) for row in _read(path, f"PRAGMA table_info({table})")]


def test_version_2_library_migrates_to_version_3_keeping_its_records_without_a_size(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record stays with every value; ``file_size`` is added empty, in table and view.

    Opening runs the later steps too, so the file ends at version 8.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_2_library_with_a_picture(path, monkeypatch)
    assert _version(path) == 2

    db.open_at(str(path)).close()

    assert _version(path) == 8
    assert "file_size" in _columns(path, "picture")
    assert _read(
        path, "SELECT identity_key, rel_path, file_mtime, location_state, file_size FROM picture"
    ) == [(PHOTO, "2024/서울/IMG_1.jpg", "2024-05-03T11:58:21Z", 2, None)]
    assert _read(path, "SELECT identity_key, file_size FROM picture_view") == [(PHOTO, None)]


def test_version_2_library_is_backed_up_at_version_2_before_the_file_size_step(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``migrate`` backup holds the version 2 file: its record, no ``file_size`` column.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_2_library_with_a_picture(path, monkeypatch)

    db.open_at(str(path)).close()

    (made,) = (tmp_path / "backups").iterdir()
    assert made.name == "MyPictures-20231114-221320-migrate.db"
    assert _version(made) == 2
    assert "file_size" not in _columns(made, "picture")
    assert _read(made, "SELECT identity_key FROM picture") == [(PHOTO,)]


def test_fresh_database_is_current_with_file_size_last_in_the_picture_view(
    tmp_path: Path,
) -> None:
    """A new library runs every step: version 8, ``file_size`` a nullable INTEGER, in the view.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "MyPictures.db"

    db.open_at(str(path)).close()

    assert _version(path) == 8
    file_size = [row for row in _read(path, "PRAGMA table_info(picture)") if row[1] == "file_size"]
    assert [(row[2], row[3], row[4]) for row in file_size] == [("INTEGER", 0, None)]
    assert _columns(path, "picture_view")[-1] == "file_size"


@pytest.mark.parametrize("migrated", [False, True], ids=["fresh", "migrated"])
def test_file_size_accepts_a_byte_count_and_refuses_a_negative_one(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, migrated: bool
) -> None:
    """Fresh or migrated, ``file_size`` takes 0 and sizes past 4 GiB, never a negative value.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
        migrated: Whether the library comes from version 2 or is created new.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    if migrated:
        _version_2_library_with_a_picture(path, monkeypatch)
    conn = db.open_at(str(path))
    try:
        if not migrated:
            _insert_picture(conn)
        conn.execute("UPDATE picture SET file_size = 0")
        conn.execute("UPDATE picture SET file_size = 4294967296")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE picture SET file_size = -1")
        assert conn.execute("SELECT file_size FROM picture_view").fetchall() == [(4294967296,)]
    finally:
        conn.close()


# --- Schema version 4: the path category (T260, data-model §7) ----------------------------------

STANDARD = "6f1c0a52-8d55-4b52-9a0e-0d4c4bb1c0de"
TRIP = "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40"
FAMILY = "123e4567-e89b-12d3-a456-426614174000"

# What the version 3 smart albums hold, by public ID: (sort_field, sort_dir, limit_count), the
# category rows (category, position, joiner, open, close) and the condition rows (id, category,
# seq, field, op, value, referenced public ID, joiner). TRIP uses every category, an ``or`` join,
# brackets and a reference to the standard album; FAMILY refers to TRIP.
V3_SMART: dict[str, tuple[tuple[object, ...], list[tuple[object, ...]], list[tuple[object, ...]]]]
V3_SMART = {
    TRIP: (
        ("random", None, 50),
        [
            ("media", 0, "and", 0, 0),
            ("date", 1, "and", 1, 0),
            ("place", 2, "or", 0, 1),
            ("folder", 3, "and", 1, 0),
            ("album", 4, "or", 0, 1),
        ],
        [
            (11, "media", 0, "media_type", "is", '"video"', None, "and"),
            (12, "date", 0, "taken", "after", '"2024-01-01"', None, "and"),
            (13, "date", 1, "added", "within_days", "30", None, "or"),
            (14, "place", 0, "city", "eq", '"서울"', None, "and"),
            (15, "folder", 0, "last_folder", "starts_with", '"旅行"', None, "and"),
            (16, "folder", 1, "folder2", "empty", None, None, "or"),
            (17, "album", 0, "album", "not_in", None, STANDARD, "and"),
        ],
    ),
    FAMILY: (
        ("path", "desc", None),
        [
            ("media", 0, "and", 0, 0),
            ("date", 1, "and", 0, 0),
            ("place", 2, "and", 0, 0),
            ("folder", 3, "and", 0, 0),
            ("album", 4, "and", 0, 0),
        ],
        [(21, "album", 0, "album", "in", None, TRIP, "and")],
    ),
}


def _album_ids(conn: sqlite3.Connection) -> dict[str, int]:
    """Map the user albums' public IDs to their internal IDs.

    Args:
        conn: A connection.

    Returns:
        Public ID to ID.
    """
    rows = conn.execute("SELECT public_id, id FROM album WHERE type <> 'system'")
    return {str(public_id): int(album_id) for public_id, album_id in rows}


def _version_3_library_with_smart_albums(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a version 3 library holding :data:`V3_SMART` and the standard album it refers to.

    Only ``STEPS[0]`` to ``STEPS[2]`` run, as the addon before T260 shipped them; the rows go in
    with SQL, as it wrote them. The real ``migrations.STEPS`` are restored before returning.

    Args:
        path: The database file to create.
        monkeypatch: pytest's monkeypatch fixture.
    """
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:3])
    conn = db.open_at(str(path))
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', ?, ?, 'x', 'x')",
            (STANDARD, ALBUM, ALBUM),
        )
        for number, public_id in enumerate(V3_SMART):
            conn.execute(
                "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
                " VALUES (?, 'smart', ?, ?, 'x', 'x')",
                (public_id, f"smart {number}", f"smart {number}"),
            )
        ids = _album_ids(conn)
        for public_id, (order, categories, conditions) in V3_SMART.items():
            album_id = ids[public_id]
            conn.execute(
                "INSERT INTO smart_album (album_id, sort_field, sort_dir, limit_count)"
                " VALUES (?, ?, ?, ?)",
                (album_id, *order),
            )
            conn.executemany(
                "INSERT INTO smart_category"
                " (album_id, category, position, joiner, open_parens, close_parens)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [(album_id, *row) for row in categories],
            )
            conn.executemany(
                "INSERT INTO smart_condition"
                " (id, album_id, category, seq, field, op, value, ref_album_id, joiner)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (cid, album_id, cat, seq, field, op, value, ids.get(str(ref)), joiner)
                    for cid, cat, seq, field, op, value, ref, joiner in conditions
                ],
            )
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)


def _smart_rows(path: Path) -> dict[str, tuple[object, ...]]:
    """Read every smart album's stored definition, keyed by public ID.

    Args:
        path: The database file.

    Returns:
        ``(order, category rows, condition rows)`` per smart album, in the shape of
        :data:`V3_SMART`, references as public IDs.
    """
    conn = sqlite3.connect(str(path))
    try:
        result: dict[str, tuple[object, ...]] = {}
        for public_id, album_id in _album_ids(conn).items():
            order = conn.execute(
                "SELECT sort_field, sort_dir, limit_count FROM smart_album WHERE album_id = ?",
                (album_id,),
            ).fetchone()
            if order is None:
                continue
            categories = conn.execute(
                "SELECT category, position, joiner, open_parens, close_parens"
                " FROM smart_category WHERE album_id = ? ORDER BY position",
                (album_id,),
            ).fetchall()
            conditions = conn.execute(
                "SELECT c.id, c.category, c.seq, c.field, c.op, c.value, a.public_id, c.joiner"
                " FROM smart_condition AS c LEFT JOIN album AS a ON a.id = c.ref_album_id"
                " WHERE c.album_id = ? ORDER BY c.id",
                (album_id,),
            ).fetchall()
            result[public_id] = (order, categories, conditions)
        return result
    finally:
        conn.close()


def test_version_3_smart_albums_migrate_to_version_4_unchanged_with_an_empty_path_category(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every category and condition row stays as it was; each album gets ``path`` at 5, empty.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_3_library_with_smart_albums(path, monkeypatch)
    assert _version(path) == 3

    db.open_at(str(path)).close()

    assert _version(path) == 8
    assert _smart_rows(path) == {
        public_id: (order, [*categories, ("path", 5, "and", 0, 0)], conditions)
        for public_id, (order, categories, conditions) in V3_SMART.items()
    }


def test_version_4_migration_leaves_no_foreign_key_violation_and_no_stray_table(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``foreign_key_check`` is clean and only the tables of a fresh library are left.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_3_library_with_smart_albums(path, monkeypatch)

    db.open_at(str(path)).close()

    assert _read(path, "PRAGMA foreign_key_check") == []
    assert _read(path, "PRAGMA integrity_check") == [("ok",)]
    assert sorted(_read(path, "SELECT name FROM sqlite_master WHERE type = 'table'")) == sorted(
        [
            ("picture",),
            ("album",),
            ("album_member",),
            ("smart_album",),
            ("smart_category",),
            ("smart_condition",),
            ("exclusion_path",),
            ("folder_art",),  # version 8
            ("write_job",),
        ]
    )


def _schema(path: Path) -> list[tuple[object, ...]]:
    """Read a database's schema, whitespace-normalised, in name order.

    Args:
        path: The database file.

    Returns:
        ``(type, name, table, sql)`` per schema object, ``sql`` with each whitespace run as one
        space; autoindexes have no SQL.
    """
    rows = _read(path, "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")
    return [
        (kind, name, table, None if sql is None else " ".join(str(sql).split()))
        for kind, name, table, sql in rows
    ]


def test_fresh_and_migrated_version_4_libraries_have_the_same_schema(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new library and one migrated from version 3 (holding data) have one schema.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    migrated = tmp_path / "migrated" / "MyPictures.db"
    migrated.parent.mkdir()
    _version_3_library_with_smart_albums(migrated, monkeypatch)
    db.open_at(str(migrated)).close()
    fresh = tmp_path / "fresh" / "MyPictures.db"
    fresh.parent.mkdir()

    db.open_at(str(fresh)).close()

    assert _version(fresh) == _version(migrated) == 8
    assert _schema(fresh) == _schema(migrated)


def test_version_3_library_is_backed_up_at_version_3_before_the_path_step(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``migrate`` backup holds the version 3 definitions, without a path category.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_3_library_with_smart_albums(path, monkeypatch)

    db.open_at(str(path)).close()

    (made,) = (tmp_path / "backups").iterdir()
    assert made.name == "MyPictures-20231114-221320-migrate.db"
    assert _version(made) == 3
    assert _smart_rows(made) == V3_SMART


def test_migrated_library_cascades_album_deletions_through_the_rebuilt_tables(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The foreign keys survive the rebuild: album deletions cascade into the smart tables.

    Deleting a referenced album removes its condition; deleting a smart album removes its
    categories and conditions.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_3_library_with_smart_albums(path, monkeypatch)
    conn = db.open_at(str(path))
    try:
        ids = _album_ids(conn)
        conn.execute("DELETE FROM album WHERE public_id = ?", (STANDARD,))
        assert conn.execute(
            "SELECT id FROM smart_condition WHERE album_id = ? ORDER BY id", (ids[TRIP],)
        ).fetchall() == [(11,), (12,), (13,), (14,), (15,), (16,)]

        conn.execute("DELETE FROM album WHERE public_id = ?", (TRIP,))

        assert conn.execute("SELECT DISTINCT album_id FROM smart_category").fetchall() == [
            (ids[FAMILY],)
        ]
        assert conn.execute("SELECT count(*) FROM smart_condition").fetchone() == (0,)
    finally:
        conn.close()


@pytest.mark.parametrize("migrated", [False, True], ids=["fresh", "migrated"])
@pytest.mark.parametrize(
    ("category", "position", "accepted"),
    [
        pytest.param("path", 5, True, id="path-at-5"),
        pytest.param("path", 4, False, id="path-at-4"),
        pytest.param("album", 5, False, id="album-at-5"),
        pytest.param("paths", 5, False, id="unknown-category"),
    ],
)
def test_version_4_category_check_takes_path_at_position_5_only(
    tmp_path: Path,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    migrated: bool,
    category: str,
    position: int,
    accepted: bool,
) -> None:
    """Fresh or migrated, ``smart_category`` takes ``path`` at 5 and keeps the other positions.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
        migrated: Whether the library comes from version 3 or is created new.
        category: The category of the inserted row.
        position: Its position.
        accepted: Whether the row goes in.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_3_library_with_smart_albums(path, monkeypatch)
    if not migrated:
        path = tmp_path / "fresh.db"
    conn = db.open_at(str(path))
    try:
        conn.execute(
            "INSERT INTO album (id, public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (900, 'a1b2c3d4-0000-4000-8000-000000000900', 'smart', 'n', 'n', 'x', 'x')"
        )
        conn.execute("INSERT INTO smart_album (album_id) VALUES (900)")
        insert = (
            "INSERT INTO smart_category (album_id, category, position, joiner)"
            " VALUES (900, ?, ?, 'and')"
        )
        if accepted:
            conn.execute(insert, (category, position))
            conn.execute(
                "INSERT INTO smart_condition (album_id, category, seq, field, op, value)"
                " VALUES (900, ?, 0, 'items', 'under', '\"/사진\"')",
                (category,),
            )
        else:
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(insert, (category, position))
    finally:
        conn.close()


# --- Schema version 5: album_member indexes for deletions (T267) -------------------------------

TRIP_FOLDER = "/m/P/2024/서울"


def _version_4_library_with_members(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a version 4 library: a standard album holding a picture member and a folder member.

    Only ``STEPS[0]`` to ``STEPS[3]`` run, as the addon before T267 shipped them. The real
    ``migrations.STEPS`` are restored before returning.

    Args:
        path: The database file to create.
        monkeypatch: pytest's monkeypatch fixture.
    """
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:4])
    conn = db.open_at(str(path))
    _insert_picture(conn)
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', ?, ?, 'x', 'x')",
            (STANDARD, ALBUM, ALBUM),
        )
        conn.execute(
            "INSERT INTO album_member (album_id, position, picture_id)"
            " SELECT a.id, 1, p.id FROM album AS a, picture AS p WHERE a.public_id = ?",
            (STANDARD,),
        )
        conn.execute(
            "INSERT INTO album_member (album_id, position, folder_path)"
            " SELECT id, 2, ? FROM album WHERE public_id = ?",
            (TRIP_FOLDER, STANDARD),
        )
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)


def _member_index_columns(path: Path) -> list[tuple[str, ...]]:
    """List the column tuples of the ``album_member`` indexes that are not its constraints'.

    Args:
        path: The database file.

    Returns:
        The indexed columns of each index made with ``CREATE INDEX``, sorted.
    """
    conn = sqlite3.connect(str(path))
    try:
        names = [row[1] for row in conn.execute("PRAGMA index_list(album_member)") if row[3] == "c"]
        return sorted(
            tuple(str(row[2]) for row in conn.execute(f"PRAGMA index_info({name})"))
            for name in names
        )
    finally:
        conn.close()


def _members(path: Path) -> list[tuple[object, ...]]:
    """List the album members with their album's public ID and their picture's key.

    Args:
        path: The database file.

    Returns:
        ``(public ID, position, picture key, folder path)`` by position.
    """
    return _read(
        path,
        "SELECT a.public_id, m.position, p.identity_key, m.folder_path FROM album_member AS m"
        " JOIN album AS a ON a.id = m.album_id LEFT JOIN picture AS p ON p.id = m.picture_id"
        " ORDER BY m.position",
    )


def test_version_4_library_migrates_to_version_5_keeping_its_members_with_their_indexes(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Upgrading keeps every member and indexes ``picture_id`` and ``folder_path`` on their own.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup name).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_4_library_with_members(path, monkeypatch)
    assert (_version(path), _member_index_columns(path)) == (4, [])

    db.open_at(str(path)).close()

    assert _version(path) == 8
    assert _members(path) == [
        (STANDARD, 1, PHOTO, None),
        (STANDARD, 2, None, TRIP_FOLDER),
    ]
    assert _member_index_columns(path) == [("folder_path",), ("picture_id",)]


# --- Schema version 6: rep_date stored by triggers (T269, data-model §7) -----------------------

# The version 5 records, written with the version 5 columns: (file name, taken_at, file_mtime) and
# the rep_date version 6 gives them in KST (UTC+9), all added 2024-01-01 00:00:00. Version 5 gave
# each COALESCE(taken_at, added_at): 2024-01-01, 2020-07-01 and 1980-01-01.
V5_DATED = [
    ("a.jpg", None, "2015-06-01T03:00:00Z", "2015-06-01 12:00:00"),
    ("b.jpg", "2020-07-01 10:00:00", "2015-06-01T03:00:00Z", "2020-07-01 10:00:00"),
    ("c.jpg", "1980-01-01 00:00:00", None, "2024-01-01 00:00:00"),
]


def _version_5_library_with_dated_pictures(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a version 5 library holding :data:`V5_DATED` and a standard album with a.jpg.

    Only ``STEPS[0]`` to ``STEPS[4]`` run, as the addon before T269 shipped them; the rows go in
    with SQL, as it wrote them. The real ``migrations.STEPS`` are restored before returning.

    Args:
        path: The database file to create.
        monkeypatch: pytest's monkeypatch fixture.
    """
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:5])
    conn = db.open_at(str(path))
    with db.transaction(conn):
        conn.executemany(
            "INSERT INTO picture (identity_key, source_root, rel_path, parent_key, file_name,"
            " extension, media_type, added_at, file_mtime, taken_at, last_folder,"
            " last_folder_cmp, path_sort, name_sort, location_state)"
            " VALUES (?, '/m/P', ?, '/m/P', ?, '.jpg', 'image', '2024-01-01 00:00:00', ?, ?,"
            " 'P', 'p', ?, ?, 2)",
            [
                (f"/m/P/{name}", name, name, mtime, taken, name, name)
                for name, taken, mtime, _ in V5_DATED
            ],
        )
        conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', ?, ?, 'x', 'x')",
            (STANDARD, ALBUM, ALBUM),
        )
        conn.execute(
            "INSERT INTO album_member (album_id, position, picture_id)"
            " SELECT a.id, 1, p.id FROM album AS a, picture AS p"
            " WHERE a.public_id = ? AND p.file_name = 'a.jpg'",
            (STANDARD,),
        )
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)


def _migrated_v5_library(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Create :func:`_version_5_library_with_dated_pictures` and open it once in KST.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The migrated library file, closed.
    """
    kodi.set_timezone("KST-9")
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_5_library_with_dated_pictures(path, monkeypatch)
    db.open_at(str(path)).close()
    return path


def test_version_5_records_get_the_version_6_representative_date(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Upgrading fills every record's ``rep_date`` by the new rule, in the zone of the upgrade.

    Catches: records left with the version 5 value or with none (``NULL``), the file time used
    in UTC.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = _migrated_v5_library(tmp_path, kodi, monkeypatch)

    assert _version(path) == 8
    assert _read(path, "SELECT file_name, rep_date FROM picture ORDER BY file_name") == [
        (name, rep_date) for name, _, _, rep_date in V5_DATED
    ]


def test_version_6_picture_view_shows_the_stored_representative_date(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``picture_view`` reads the new column, keeping its columns with ``file_size`` last.

    Catches: a view showing a date other than the stored one (the version 5 value 2024-01-01
    for a.jpg), a column lost or moved when the view is made again on the rebuilt table.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = _migrated_v5_library(tmp_path, kodi, monkeypatch)

    assert _read(path, "SELECT rep_date FROM picture_view WHERE file_name = 'a.jpg'") == [
        ("2015-06-01 12:00:00",)
    ]
    assert _columns(path, "picture_view") == [
        "id",
        "identity_key",
        "source_root",
        "rel_path",
        "parent_key",
        "file_name",
        "extension",
        "media_type",
        "added_at",
        "file_mtime",
        "folder1",
        "folder2",
        "folder3",
        "folder4",
        "folder5",
        "last_folder",
        "taken_at",
        "rep_date",
        "orientation",
        "width",
        "height",
        "latitude",
        "longitude",
        "country",
        "city",
        "file_size",
    ]


def test_version_6_index_by_media_type_and_date_covers_the_stored_column(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``picture_media_type_rep_date`` indexes ``(media_type, rep_date)``, the new column.

    Catches: the index not made again on the rebuilt table, so the year lists and the date
    order would scan the table.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = _migrated_v5_library(tmp_path, kodi, monkeypatch)

    index = _read(path, "PRAGMA index_info(picture_media_type_rep_date)")
    assert [row[2] for row in index] == ["media_type", "rep_date"]


def test_version_6_migration_keeps_album_members_and_foreign_keys(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rebuild of the picture table keeps its member and breaks no key.

    Catches: ``picture`` dropped while ``album_member`` still holds its rows (the drop deletes
    every picture member by the cascade) and the rows not put back.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = _migrated_v5_library(tmp_path, kodi, monkeypatch)

    assert _members(path) == [(STANDARD, 1, "/m/P/a.jpg", None)]
    assert _read(path, "PRAGMA foreign_key_check") == []
    assert _read(path, "PRAGMA integrity_check") == [("ok",)]


def test_fresh_and_migrated_version_6_libraries_have_the_same_schema(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new library and one migrated from version 5 (holding data) have one schema.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    migrated = _migrated_v5_library(tmp_path, kodi, monkeypatch)
    fresh = tmp_path / "fresh" / "MyPictures.db"
    fresh.parent.mkdir()

    db.open_at(str(fresh)).close()

    assert _version(fresh) == _version(migrated) == 8
    assert _schema(fresh) == _schema(migrated)


def test_version_5_library_is_backed_up_at_version_5_before_the_date_step(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``migrate`` backup holds the version 5 file, with the version 5 date of a.jpg.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    _migrated_v5_library(tmp_path, kodi, monkeypatch)

    (made,) = (tmp_path / "backups").iterdir()
    assert _version(made) == 5
    assert _read(made, "SELECT rep_date FROM picture WHERE file_name = 'a.jpg'") == [
        ("2024-01-01 00:00:00",)
    ]


# The version 6 picture columns in table order: the version 5 ones with ``rep_date`` stored where
# the generated column stood, ``file_size`` (version 3) last.
PICTURE_COLUMNS_V6 = [
    "id",
    "identity_key",
    "source_root",
    "rel_path",
    "parent_key",
    "file_name",
    "extension",
    "media_type",
    "added_at",
    "file_mtime",
    "folder1",
    "folder1_cmp",
    "folder2",
    "folder2_cmp",
    "folder3",
    "folder3_cmp",
    "folder4",
    "folder4_cmp",
    "folder5",
    "folder5_cmp",
    "last_folder",
    "last_folder_cmp",
    "path_sort",
    "name_sort",
    "taken_at",
    "rep_date",
    "orientation",
    "width",
    "height",
    "latitude",
    "longitude",
    "country",
    "city",
    "country_cmp",
    "city_cmp",
    "location_state",
    "file_size",
]


@pytest.mark.parametrize("migrated", [False, True], ids=["fresh", "migrated"])
def test_version_6_picture_has_one_stored_rep_date_where_the_generated_one_was(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, migrated: bool
) -> None:
    """Fresh or migrated, ``picture`` holds a plain nullable ``rep_date`` and no other date column.

    Catches: the generated column kept (renamed or not) beside the stored one, the stored column
    added at the end instead of in its place, a ``NOT NULL`` the insert trigger cannot satisfy.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
        migrated: Whether the library comes from version 5 or is created new.
    """
    path = tmp_path / "fresh.db"
    if migrated:
        path = _migrated_v5_library(tmp_path, kodi, monkeypatch)
    else:
        db.open_at(str(path)).close()

    columns = _read(path, "PRAGMA table_xinfo(picture)")

    assert [row[1] for row in columns] == PICTURE_COLUMNS_V6
    # (type, notnull, default, pk, hidden): hidden 0 is a stored column, 2 or 3 a generated one.
    assert [row[2:] for row in columns if row[1] == "rep_date"] == [("TEXT", 0, None, 0, 0)]


# The version 5 library the picture rebuild must keep: four pictures, the second deleted after it
# became a member (ids 1, 3, 4 and an album_member rowid gap); a standard album with a poster and
# a member of each kind; a second standard album, without a poster, holding one picture; a third,
# empty, whose poster is another picture (two posters, so each must go back to its own album).
GONE = "gone.jpg"


def _version_5_library_with_albums(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create the version 5 library described above, written with SQL as version 5 wrote it.

    Only ``STEPS[0]`` to ``STEPS[4]`` run. The real ``migrations.STEPS`` are restored before
    returning.

    Args:
        path: The database file to create.
        monkeypatch: pytest's monkeypatch fixture.
    """
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:5])
    conn = db.open_at(str(path))
    with db.transaction(conn):
        conn.executemany(
            "INSERT INTO picture (identity_key, source_root, rel_path, parent_key, file_name,"
            " extension, media_type, added_at, file_mtime, taken_at, last_folder,"
            " last_folder_cmp, path_sort, name_sort, location_state)"
            " VALUES (?, '/m/P', ?, '/m/P', ?, '.jpg', 'image', '2024-01-01 00:00:00', ?, ?,"
            " 'P', 'p', ?, ?, 2)",
            [
                (f"/m/P/{name}", name, name, mtime, taken, name, name)
                for name, taken, mtime in [
                    ("a.jpg", None, "2015-06-01T03:00:00Z"),
                    (GONE, None, None),
                    ("b.jpg", "2020-07-01 10:00:00", None),
                    ("c.jpg", None, None),
                ]
            ],
        )
        conn.execute(
            "UPDATE picture SET folder1 = '사진', folder1_cmp = '사진', orientation = 6,"
            " width = 4000, height = 3000, latitude = 37.5665, longitude = 126.978,"
            " country = '대한민국', city = '서울', country_cmp = '대한민국', city_cmp = '서울',"
            " location_state = 1, file_size = 4294967296 WHERE file_name = 'b.jpg'"
        )
        conn.executemany(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at,"
            " poster_picture_id) VALUES (?, 'standard', ?, ?, 'x', 'x',"
            " (SELECT id FROM picture WHERE file_name = ?))",
            [
                (STANDARD, ALBUM, ALBUM, "c.jpg"),
                (FAMILY, "家族", "家族", None),
                (TRIP, "旅行", "旅行", "a.jpg"),
            ],
        )
        ids = _album_ids(conn)
        conn.executemany(
            "INSERT INTO album_member (album_id, position, picture_id, folder_path,"
            " member_album_id) VALUES (?, ?, (SELECT id FROM picture WHERE file_name = ?), ?, ?)",
            [
                (ids[STANDARD], 1, "c.jpg", None, None),
                (ids[STANDARD], 2, GONE, None, None),
                (ids[STANDARD], 3, "a.jpg", None, None),
                (ids[STANDARD], 4, None, TRIP_FOLDER, None),
                (ids[STANDARD], 5, None, None, ids[FAMILY]),
                (ids[FAMILY], 1, "b.jpg", None, None),
            ],
        )
        conn.execute("DELETE FROM picture WHERE file_name = ?", (GONE,))
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)


def _picture_rows(path: Path) -> list[tuple[object, ...]]:
    """Read every picture's columns other than ``rep_date``, by ID.

    Args:
        path: The database file.

    Returns:
        One row per picture, in the order of :data:`PICTURE_COLUMNS_V6` without ``rep_date``.
    """
    columns = ", ".join(name for name in PICTURE_COLUMNS_V6 if name != "rep_date")
    return _read(path, f"SELECT {columns} FROM picture ORDER BY id")


def _member_rows(path: Path) -> list[tuple[object, ...]]:
    """Read every ``album_member`` row with its rowid, by rowid.

    Args:
        path: The database file.

    Returns:
        ``(rowid, album_id, position, picture_id, folder_path, member_album_id)`` per row.
    """
    return _read(
        path,
        "SELECT rowid, album_id, position, picture_id, folder_path, member_album_id"
        " FROM album_member ORDER BY rowid",
    )


def _rebuilt_v5_library(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, dict[str, list[tuple[object, ...]]]]:
    """Create :func:`_version_5_library_with_albums`, read it, and open it once in KST.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The migrated library file, closed, and what the version 5 file held: ``"pictures"``
        (:func:`_picture_rows`), ``"members"`` (:func:`_member_rows`), ``"posters"`` (``(id,
        poster_picture_id)`` per album) and ``"schema"`` (:func:`_schema`).
    """
    kodi.set_timezone("KST-9")
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_5_library_with_albums(path, monkeypatch)
    before = {
        "pictures": _picture_rows(path),
        "members": _member_rows(path),
        "posters": _read(path, "SELECT id, poster_picture_id FROM album ORDER BY id"),
        "schema": _schema(path),
    }
    assert _version(path) == 5
    db.open_at(str(path)).close()
    return path, before


def test_version_6_rebuild_keeps_every_picture_with_its_id_and_values(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each record keeps its ID (gaps included) and every column but ``rep_date``.

    Catches: the copy without ``id`` (the records renumbered 1, 2, 3), a column copied into the
    wrong place or dropped, a record lost.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, before = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)

    assert _read(path, "SELECT id, file_name FROM picture ORDER BY id") == [
        (1, "a.jpg"),
        (3, "b.jpg"),
        (4, "c.jpg"),
    ]
    assert _picture_rows(path) == before["pictures"]
    assert _read(path, "SELECT rep_date FROM picture ORDER BY id") == [
        ("2015-06-01 12:00:00",),
        ("2020-07-01 10:00:00",),
        ("2024-01-01 00:00:00",),
    ]


def test_version_6_rebuild_keeps_album_members_row_for_row(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every member of each kind comes back with its rowid, album, position and target.

    Catches: the members not put back after ``album_member`` is dropped, members pointing at
    renumbered pictures, a member kind lost.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, before = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)

    assert _member_rows(path) == before["members"]
    assert _read(
        path,
        "SELECT a.public_id, m.position, p.file_name, m.folder_path, b.public_id"
        " FROM album_member AS m JOIN album AS a ON a.id = m.album_id"
        " LEFT JOIN picture AS p ON p.id = m.picture_id"
        " LEFT JOIN album AS b ON b.id = m.member_album_id ORDER BY a.public_id, m.position",
    ) == [
        (FAMILY, 1, "b.jpg", None, None),
        (STANDARD, 1, "c.jpg", None, None),
        (STANDARD, 3, "a.jpg", None, None),
        (STANDARD, 4, None, TRIP_FOLDER, None),
        (STANDARD, 5, None, None, FAMILY),
    ]


def test_version_6_rebuild_restores_album_posters(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The album whose poster is a picture keeps it; the album without one stays without.

    Catches: the posters left ``NULL`` by the drop's ``ON DELETE SET NULL``, a poster put on the
    album that had none, one album's poster put on another.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, before = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)

    assert _read(path, "SELECT id, poster_picture_id FROM album ORDER BY id") == before["posters"]
    assert _read(
        path,
        "SELECT a.public_id, p.file_name FROM album AS a"
        " LEFT JOIN picture AS p ON p.id = a.poster_picture_id"
        " WHERE a.type <> 'system' ORDER BY a.public_id",
    ) == [(FAMILY, None), (TRIP, "a.jpg"), (STANDARD, "c.jpg")]


def test_version_6_rebuild_leaves_no_foreign_key_violation(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``foreign_key_check`` and ``integrity_check`` are clean after the rebuild.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, _ = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)

    assert _read(path, "PRAGMA foreign_key_check") == []
    assert _read(path, "PRAGMA integrity_check") == [("ok",)]


def test_version_6_rebuild_keeps_every_other_version_5_schema_object(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Of what step 5 → 6 touches, only the picture table changes and two triggers are new.

    The indexes of ``picture``, the ``album_member`` table with its indexes and triggers, and
    ``picture_view`` come back with the version 5 text; the expectation is the version 5 file,
    not a library made by the same steps.

    Catches: an index or trigger of either rebuilt table not made again, or made with other
    text; a working table (such as the new picture table under another name) left behind.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, before = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)
    after = _schema(path)

    # Opening runs step 6 → 7 too, which changes the sort check of ``smart_album``, and step 7 → 8,
    # which adds ``folder_art``.
    assert {row[1] for row in set(before["schema"]) - set(after)} == {"picture", "smart_album"}
    assert {row[1] for row in set(after) - set(before["schema"])} == {
        "picture",
        "smart_album",
        "picture_rep_date_insert",
        "picture_rep_date_update",
        "folder_art",
        "sqlite_autoindex_folder_art_1",
    }


def test_version_6_migration_leaves_no_temporary_table(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The connection that migrated holds no temporary table once it is handed back.

    Catches: the saved members or posters left in ``temp`` for the rest of the session.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    path = tmp_path / "MyPictures.db"
    _version_5_library_with_albums(path, monkeypatch)
    conn = db.open_at(str(path))
    try:
        assert conn.execute("SELECT name FROM temp.sqlite_master").fetchall() == []
    finally:
        conn.close()


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            "INSERT INTO album_member (album_id, position, folder_path)"
            " SELECT id, 1, '/m/P' FROM album WHERE public_id = 'system.all-pictures'",
            id="member-of-a-system-album",
        ),
        pytest.param(
            "INSERT INTO album_member (album_id, position, member_album_id)"
            f" SELECT id, 9, id FROM album WHERE public_id = '{STANDARD}'",
            id="album-containing-itself",
        ),
        pytest.param(
            "UPDATE album_member SET album_id ="
            " (SELECT id FROM album WHERE public_id = 'system.all-pictures')"
            " WHERE folder_path IS NOT NULL",
            id="member-moved-to-a-system-album",
        ),
    ],
)
def test_migrated_version_6_album_member_triggers_still_refuse(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, statement: str
) -> None:
    """The rebuilt ``album_member`` refuses what its version 5 triggers refused.

    Catches: the table made again without its triggers.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
        statement: The refused change (a literal of the test).
    """
    path, _ = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)
    conn = db.open_at(str(path))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement)
    finally:
        conn.close()


def test_migrated_version_6_picture_deletion_removes_its_members(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting a rebuilt picture cascades to its member rows; other members stay.

    Catches: ``album_member`` made again without its foreign key to the new table.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, _ = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)
    conn = db.open_at(str(path))
    try:
        conn.execute("DELETE FROM picture WHERE file_name = 'c.jpg'")
    finally:
        conn.close()

    assert _members(path) == [
        (FAMILY, 1, "/m/P/b.jpg", None),
        (STANDARD, 3, "/m/P/a.jpg", None),
        (STANDARD, 4, None, TRIP_FOLDER),
        (STANDARD, 5, None, None),
    ]


def test_migrated_version_6_picture_deletion_clears_it_as_poster(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting a rebuilt picture sets the poster that names it to ``NULL``; the album stays.

    Catches: the album's poster key no longer acting on the new picture table.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and time zone).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path, _ = _rebuilt_v5_library(tmp_path, kodi, monkeypatch)
    conn = db.open_at(str(path))
    try:
        conn.execute("DELETE FROM picture WHERE file_name = 'c.jpg'")
    finally:
        conn.close()

    assert _read(path, f"SELECT poster_picture_id FROM album WHERE public_id = '{STANDARD}'") == [
        (None,)
    ]


# --- Schema version 7: sorting smart albums by the representative date --------------------------

SORTED = "0c9d8e7f-6a5b-4c3d-8e2f-1a0b9c8d7e6f"


def _version_6_library_with_smart_albums(
    path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Create a version 6 library: :data:`V3_SMART` brought to version 6, and :data:`SORTED`.

    SORTED holds a path condition, a descending sort by the time taken and a limit; its condition
    ID leaves a gap. Only ``STEPS[0]`` to ``STEPS[5]`` run. The real ``migrations.STEPS`` are
    restored before returning.

    Args:
        path: The database file to create.
        kodi: The fake Kodi state (its clock for the backup names).
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_time(EPOCH)
    _version_3_library_with_smart_albums(path, monkeypatch)
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:6])
    conn = db.open_at(str(path))
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'smart', '정렬', '정렬', 'x', 'x')",
            (SORTED,),
        )
        album_id = _album_ids(conn)[SORTED]
        conn.execute("INSERT INTO smart_album VALUES (?, 'taken_at', 'desc', 10000)", (album_id,))
        conn.execute(
            "INSERT INTO smart_category (album_id, category, position, joiner)"
            " VALUES (?, 'path', 5, 'or')",
            (album_id,),
        )
        conn.execute(
            "INSERT INTO smart_condition (id, album_id, category, seq, field, op, value)"
            " VALUES (99, ?, 'path', 0, 'items', 'under', '\"/m/P/旅行\"')",
            (album_id,),
        )
    conn.close()
    monkeypatch.setattr(migrations, "STEPS", real)
    # The next opening makes a backup of its own, named by the second.
    kodi.set_time(EPOCH + 1)


def test_version_6_smart_albums_migrate_to_version_7_row_for_row(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every album, category and condition row keeps its IDs, sort, direction and limit.

    Catches: categories or conditions deleted by the cascade of a dropped parent, conditions
    renumbered, a column copied into the wrong place.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup names).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = tmp_path / "MyPictures.db"
    _version_6_library_with_smart_albums(path, kodi, monkeypatch)
    albums = _read(path, "SELECT * FROM album ORDER BY id")
    assert _version(path) == 6

    db.open_at(str(path)).close()

    assert _version(path) == 8
    assert _read(path, "SELECT * FROM album ORDER BY id") == albums
    assert _smart_rows(path) == {
        **{
            public_id: (order, [*categories, ("path", 5, "and", 0, 0)], conditions)
            for public_id, (order, categories, conditions) in V3_SMART.items()
        },
        SORTED: (
            ("taken_at", "desc", 10000),
            [("path", 5, "or", 0, 0)],
            [(99, "path", 0, "items", "under", '"/m/P/旅行"', None, "and")],
        ),
    }


def test_version_7_migration_changes_only_the_smart_album_table(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child tables, triggers and everything else come back with the version 6 text.

    Catches: the holder triggers of ``smart_album`` lost with the dropped table, a working table
    left in the file or in ``temp``, a foreign key left dangling.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup names).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = tmp_path / "MyPictures.db"
    _version_6_library_with_smart_albums(path, kodi, monkeypatch)
    before = _schema(path)
    # Only up to version 7: the later steps add objects of their own.
    monkeypatch.setattr(migrations, "STEPS", migrations.STEPS[:7])

    conn = db.open_at(str(path))
    left = conn.execute("SELECT name FROM temp.sqlite_master").fetchall()
    conn.close()

    changed = set(before) ^ set(_schema(path))
    assert {(kind, name) for kind, name, _, _ in changed} == {("table", "smart_album")}
    assert left == []
    assert _read(path, "PRAGMA foreign_key_check") == []
    assert _read(path, "PRAGMA integrity_check") == [("ok",)]


@pytest.mark.parametrize("migrated", [False, True], ids=["fresh", "migrated"])
def test_version_7_smart_album_takes_the_rep_date_sort_and_keeps_its_checks(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, migrated: bool
) -> None:
    """Fresh or migrated, ``rep_date`` is stored; unknown fields and bad directions are refused.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup names).
        monkeypatch: pytest's monkeypatch fixture.
        migrated: Whether the library comes from version 6 or is created new.
    """
    path = tmp_path / "MyPictures.db"
    if migrated:
        _version_6_library_with_smart_albums(path, kodi, monkeypatch)
    conn = db.open_at(str(path))
    try:
        conn.execute(
            "INSERT INTO album (id, public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (900, 'a1b2c3d4-0000-4000-8000-000000000900', 'smart', 'n', 'n', 'x', 'x')"
        )
        conn.execute("INSERT INTO smart_album (album_id) VALUES (900)")
        select = "SELECT sort_field, sort_dir, limit_count FROM smart_album WHERE album_id = 900"
        assert conn.execute(select).fetchone() == ("taken_at", "asc", None)

        conn.execute(
            "UPDATE smart_album SET sort_field = 'rep_date', sort_dir = 'desc' WHERE album_id = 900"
        )

        assert conn.execute(select).fetchone() == ("rep_date", "desc", None)
        for change in ("sort_field = 'size'", "sort_dir = NULL", "limit_count = 10001"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(f"UPDATE smart_album SET {change} WHERE album_id = 900")
    finally:
        conn.close()


# --- Schema version 8: the pictures a scan saw in each folder (T275) ------------------------------


def test_version_7_library_migrates_to_version_8_adding_only_an_empty_folder_art_table(
    tmp_path: Path, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every row stays as it was; ``folder_art`` is new and empty, for the next scan to fill.

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock for the backup names).
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = tmp_path / "MyPictures.db"
    _version_6_library_with_smart_albums(path, kodi, monkeypatch)
    real = list(migrations.STEPS)
    monkeypatch.setattr(migrations, "STEPS", real[:7])
    db.open_at(str(path)).close()
    monkeypatch.setattr(migrations, "STEPS", real)
    kodi.set_time(EPOCH + 2)
    assert _version(path) == 7
    before, albums, smart = _schema(path), _read(path, "SELECT * FROM album"), _smart_rows(path)

    db.open_at(str(path)).close()

    changed = set(before) ^ set(_schema(path))
    assert _version(path) == 8
    assert {table for _, _, table, _ in changed} == {"folder_art"}
    assert (_read(path, "SELECT * FROM album"), _smart_rows(path)) == (albums, smart)
    assert _read(path, "SELECT * FROM folder_art") == []


def test_folder_art_holds_one_row_per_folder_and_needs_the_images_text(tmp_path: Path) -> None:
    """``folder_jpg`` may be missing, ``images`` may not, and a folder has one row.

    Args:
        tmp_path: pytest's per-test directory.
    """
    conn = db.open_at(str(tmp_path / "MyPictures.db"))
    try:
        conn.execute("INSERT INTO folder_art VALUES ('/m/사진', NULL, 'a')")
        for values in ("('/m/사진', 'folder.jpg', 'b')", "('/m/other', NULL, NULL)"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(f"INSERT INTO folder_art VALUES {values}")
        assert conn.execute("SELECT * FROM folder_art").fetchall() == [("/m/사진", None, "a")]
    finally:
        conn.close()
