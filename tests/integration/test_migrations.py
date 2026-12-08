"""Tests for backups and schema migrations (tasks T026, research R16, data-model §7, AC 12).

A future schema version 6 is simulated by replacing ``migrations.STEPS`` with the real steps (to
version 5) plus a test step, as a newer addon would ship them. The real step 1 → 2 is tested
with a library created by ``STEPS[0]`` alone, the real step 2 → 3 (T252) with one created by
``STEPS[0]`` and ``STEPS[1]``, the real step 3 → 4 (T260) with one created by ``STEPS[0]`` to
``STEPS[2]``, the real step 4 → 5 (T267) with one created by ``STEPS[0]`` to ``STEPS[3]``.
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
    """Create a current (version 5) library holding one standard album with a Korean name.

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


def _v6_tables(path: Path) -> list[tuple[object, ...]]:
    """List the tables only the simulated version 6 creates.

    Args:
        path: The database file.

    Returns:
        ``("added_in_v6",)`` if the table exists, else nothing.
    """
    return _read(path, "SELECT name FROM sqlite_master WHERE name = 'added_in_v6'")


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
    assert _version(made) == 5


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
    """Opening a version 5 file under version 6 leaves a version 5 backup with the data (AC 12).

    Args:
        library: The library file.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def v6(conn: sqlite3.Connection) -> None:
        """Create a table and drop the user albums, so a late backup would show it.

        Args:
            conn: The connection holding the write lock.
        """
        conn.execute("CREATE TABLE added_in_v6 (x)")
        conn.execute("DELETE FROM album WHERE type <> 'system'")

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, v6])

    db.open_at(str(library)).close()

    (made,) = (library.parent / "backups").iterdir()
    assert made.name == "MyPictures-20231114-221320-migrate.db"
    assert (_version(made), _user_albums(made), _v6_tables(made)) == (5, [(ALBUM,)], [])
    assert (_version(library), _user_albums(library)) == (6, [])


def test_failed_backup_stops_the_upgrade(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the backup fails, no migration step runs and the file stays at version 5.

    Args:
        library: The library file.
        monkeypatch: pytest's monkeypatch fixture.
    """
    (library.parent / "backups").write_text("a file in the way", encoding="utf-8")
    runs: list[int] = []

    def v6(conn: sqlite3.Connection) -> None:
        """Record that the step ran.

        Args:
            conn: The connection holding the write lock.
        """
        runs.append(6)

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, v6])

    with pytest.raises(backup.BackupError):
        db.open_at(str(library))

    assert runs == []
    assert _version(library) == 5


def test_failing_migration_rolls_back(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A step that fails half-way leaves version 5, its tables and data; the backup stays.

    Args:
        library: The library file.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def broken_v6(conn: sqlite3.Connection) -> None:
        """Change the schema and data, then fail.

        Args:
            conn: The connection holding the write lock.

        Raises:
            RuntimeError: Always, after the changes.
        """
        conn.execute("CREATE TABLE added_in_v6 (x)")
        conn.execute("DELETE FROM album WHERE type <> 'system'")
        raise RuntimeError("v6 broke")

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, broken_v6])

    with pytest.raises(RuntimeError, match="v6 broke"):
        db.open_at(str(library))

    assert (_version(library), _user_albums(library), _v6_tables(library)) == (5, [(ALBUM,)], [])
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

    assert _version(path) == 5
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
        assert conn.execute("PRAGMA user_version").fetchone() == (5,)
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

    Opening runs the later steps too, so the file ends at version 5.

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

    assert _version(path) == 5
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
    """A new library runs every step: version 5, ``file_size`` a nullable INTEGER, in the view.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "MyPictures.db"

    db.open_at(str(path)).close()

    assert _version(path) == 5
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

    assert _version(path) == 5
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

    assert _version(fresh) == _version(migrated) == 5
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

    assert _version(path) == 5
    assert _members(path) == [
        (STANDARD, 1, PHOTO, None),
        (STANDARD, 2, None, TRIP_FOLDER),
    ]
    assert _member_index_columns(path) == [("folder_path",), ("picture_id",)]
