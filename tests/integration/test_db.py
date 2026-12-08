"""Tests for opening the library database (tasks T024, research R2, R16, data-model §7).

Every test works on real SQLite files in per-test directories. Concurrent opens use real threads
and connections; they are ordered with a trace callback that reports when a connection starts
``BEGIN IMMEDIATE``, so no test depends on timing.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import fakekodi
import pytest
from picturelib.storage import db, migrations

LATEST = 5  # the schema version this addon creates (data-model §2, §7)


def _user_version(path: Path) -> int:
    """Read a database file's schema version with a plain connection.

    Args:
        path: The database file.

    Returns:
        ``PRAGMA user_version``.
    """
    conn = sqlite3.connect(str(path))
    try:
        version: int = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    return version


def _make_library(path: Path) -> None:
    """Create a current library file the way the addon does, and close it.

    Args:
        path: The database file to create.
    """
    db.open_at(str(path)).close()


@pytest.fixture
def holder(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """Give the test a plain connection to ``MyPictures.db`` that it can use to hold the write lock.

    Args:
        tmp_path: pytest's per-test directory.

    Yields:
        An autocommit connection; rolled back and closed after the test.
    """
    conn = sqlite3.connect(str(tmp_path / "MyPictures.db"), isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    yield conn
    if conn.in_transaction:
        conn.execute("ROLLBACK")
    conn.close()


def _quick_lock_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make each write-lock attempt of the addon's connections give up after 1 ms, not 5 s.

    The fake clock does not move SQLite's own busy wait, so the 60-second tests shorten it.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    real_connect = db.connect

    def quick_connect(path: str) -> sqlite3.Connection:
        """Open as the addon does, then shorten the busy timeout.

        Args:
            path: The database file.

        Returns:
            The connection.
        """
        conn = real_connect(path)
        conn.execute("PRAGMA busy_timeout = 1")
        return conn

    monkeypatch.setattr(db, "connect", quick_connect)


def _report_second_thread(monkeypatch: pytest.MonkeyPatch, statement: str) -> threading.Event:
    """Signal when a statement has started on SQLite connections in two different threads.

    The trace is attached as ``sqlite3.connect`` returns, so it also sees what ``db.connect``
    runs before handing the connection over.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        statement: The SQL to watch for, upper case, such as ``"BEGIN IMMEDIATE"``.

    Returns:
        An event set once the statement has started in two different threads.
    """
    real_connect = sqlite3.connect
    threads: set[str] = set()
    both_started = threading.Event()

    def trace(sql: str) -> None:
        """Note the thread of each run of the watched statement.

        Args:
            sql: The SQL about to run.
        """
        if sql.strip().upper() == statement:
            threads.add(threading.current_thread().name)
            if len(threads) >= 2:
                both_started.set()

    def traced_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        """Open a connection with the trace attached.

        Args:
            *args: ``sqlite3.connect`` positional arguments.
            **kwargs: ``sqlite3.connect`` keyword arguments.

        Returns:
            The connection.
        """
        conn: sqlite3.Connection = real_connect(*args, **kwargs)
        conn.set_trace_callback(trace)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    return both_started


def _run_opens(path: Path, count: int) -> list[int]:
    """Open the library from several threads at once, as plugin, script and service do.

    Args:
        path: The database file.
        count: How many threads.

    Returns:
        The schema version each thread saw after its open returned.
    """
    versions: list[int] = []
    errors: list[BaseException] = []

    def open_once() -> None:
        """Open the library, note its version, close it."""
        try:
            conn = db.open_at(str(path))
            versions.append(conn.execute("PRAGMA user_version").fetchone()[0])
            conn.close()
        except BaseException as error:  # reported to the test thread below
            errors.append(error)

    threads = [threading.Thread(target=open_once, name=f"opener-{n}") for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    return versions


@pytest.mark.parametrize(
    ("pragma", "expected"),
    [("foreign_keys", 1), ("journal_mode", "wal"), ("busy_timeout", 5000)],
)
def test_connection_settings(tmp_path: Path, pragma: str, expected: object) -> None:
    """Every connection enforces foreign keys, uses WAL and waits 5 s for locks (research R2).

    Args:
        tmp_path: pytest's per-test directory.
        pragma: The PRAGMA to read.
        expected: Its required value.
    """
    conn = db.connect(str(tmp_path / "MyPictures.db"))
    try:
        assert conn.execute(f"PRAGMA {pragma}").fetchone()[0] == expected
    finally:
        conn.close()


@pytest.mark.parametrize("version", ["3.30.1", "3.4.0", "2.8.17"])
def test_sqlite_older_than_3_31_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    """Below 3.31 nothing is opened, so no file appears; versions compare as numbers, not text.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        version: The SQLite library version to pretend.
    """
    monkeypatch.setattr(sqlite3, "sqlite_version", version)
    path = tmp_path / "MyPictures.db"

    with pytest.raises(db.UnsupportedSqliteError):
        db.connect(str(path))

    assert not path.exists()


@pytest.mark.parametrize("version", ["3.31.0", "3.100.0"])
def test_sqlite_3_31_and_later_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    """3.31 itself and a later version with a three-digit minor both open.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        version: The SQLite library version to pretend.
    """
    monkeypatch.setattr(sqlite3, "sqlite_version", version)

    db.connect(str(tmp_path / "MyPictures.db")).close()

    assert (tmp_path / "MyPictures.db").is_file()


def test_open_library_uses_the_translated_addon_data_path(kodi: fakekodi.State) -> None:
    """``special://profile/addon_data/script.picturelib/MyPictures.db`` is translated and created.

    Args:
        kodi: The fake Kodi state.
    """
    expected = kodi.special["profile"] / "addon_data" / "script.picturelib" / "MyPictures.db"

    conn = db.open_library()
    try:
        assert conn.execute("PRAGMA database_list").fetchone()[2] == str(expected)
    finally:
        conn.close()
    assert _user_version(expected) == LATEST


def test_new_database_is_created_at_the_latest_version(tmp_path: Path) -> None:
    """A missing file becomes a library at the latest schema version (2).

    Args:
        tmp_path: pytest's per-test directory.
    """
    conn = db.open_at(str(tmp_path / "MyPictures.db"))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST
    finally:
        conn.close()


def test_new_database_is_not_backed_up(tmp_path: Path) -> None:
    """Creating a library from nothing skips the backup: there is nothing to keep (research R16).

    Args:
        tmp_path: pytest's per-test directory.
    """
    _make_library(tmp_path / "MyPictures.db")

    assert not (tmp_path / "backups").exists()


def test_newer_database_is_refused_and_left_byte_identical(tmp_path: Path) -> None:
    """A file from a newer addon (version 6) raises ``DowngradeError`` and is not touched.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "MyPictures.db"
    newer = sqlite3.connect(str(path))
    newer.execute("PRAGMA journal_mode=WAL")
    newer.execute("CREATE TABLE future (x)")
    newer.execute("PRAGMA user_version = 6")
    newer.commit()
    newer.close()
    before = path.read_bytes()

    with pytest.raises(db.DowngradeError):
        db.open_at(str(path))

    assert path.read_bytes() == before
    assert sorted(os.listdir(tmp_path)) == ["MyPictures.db"]


def _write_damaged(path: Path, kind: str) -> bytes:
    """Write a library file SQLite cannot use.

    Args:
        path: The file to write.
        kind: ``"not-a-database"`` for Korean and Japanese text (SQLITE_NOTADB); ``"malformed"``
            for a real database whose pages after the 100-byte header are garbage
            (SQLITE_CORRUPT).

    Returns:
        The bytes written.
    """
    if kind == "not-a-database":
        content = "사진 라이브러리가 아닙니다。データベースではありません\n".encode() * 64
    else:
        good = sqlite3.connect(str(path))
        good.execute("CREATE TABLE t (x)")
        good.commit()
        good.close()
        real = path.read_bytes()
        content = real[:100] + b"\xff" * (len(real) - 100)
    path.write_bytes(content)
    return content


DAMAGED_KINDS = ["not-a-database", "malformed"]


@pytest.mark.parametrize("kind", DAMAGED_KINDS)
def test_sqlite_reports_a_damaged_file_as_exactly_database_error(tmp_path: Path, kind: str) -> None:
    """The premise of ``DamagedLibraryError``: CPython raises ``DatabaseError`` itself, no subclass.

    Python 3.8 has no ``sqlite_errorcode``, so ``db`` tells SQLITE_NOTADB and SQLITE_CORRUPT from
    the other errors by the exception's exact type.

    Args:
        tmp_path: pytest's per-test directory.
        kind: Which damage, see :func:`_write_damaged`.
    """
    path = tmp_path / "MyPictures.db"
    _write_damaged(path, kind)
    conn = sqlite3.connect(str(path))
    try:
        with pytest.raises(sqlite3.DatabaseError) as raised:
            conn.execute("PRAGMA journal_mode = WAL")
    finally:
        conn.close()

    assert type(raised.value) is sqlite3.DatabaseError


def test_sqlite_reports_a_locked_database_as_a_subclass_of_database_error(
    tmp_path: Path, holder: sqlite3.Connection
) -> None:
    """The other half of the premise: a locked database is ``OperationalError``, a subclass.

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection to the same file, holding the write lock.
    """
    holder.execute("BEGIN IMMEDIATE")
    conn = sqlite3.connect(str(tmp_path / "MyPictures.db"), timeout=0, isolation_level=None)
    try:
        with pytest.raises(sqlite3.DatabaseError) as raised:
            conn.execute("BEGIN IMMEDIATE")
    finally:
        conn.close()

    assert type(raised.value) is sqlite3.OperationalError


@pytest.mark.parametrize("kind", DAMAGED_KINDS)
def test_damaged_file_is_refused_as_damaged_and_left_byte_identical(
    tmp_path: Path, kind: str
) -> None:
    """A file SQLite cannot read raises ``DamagedLibraryError``; nothing is written beside it.

    Args:
        tmp_path: pytest's per-test directory.
        kind: Which damage, see :func:`_write_damaged`.
    """
    path = tmp_path / "MyPictures.db"
    before = _write_damaged(path, kind)

    with pytest.raises(db.DamagedLibraryError):
        db.open_at(str(path))

    assert path.read_bytes() == before
    assert sorted(os.listdir(tmp_path)) == ["MyPictures.db"]


def test_open_error_of_a_database_error_subclass_propagates_unchanged(tmp_path: Path) -> None:
    """A path SQLite cannot open (a folder) keeps its ``OperationalError``; it is not "damaged".

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "MyPictures.db").mkdir()

    with pytest.raises(sqlite3.DatabaseError) as raised:
        db.open_at(str(tmp_path / "MyPictures.db"))

    assert type(raised.value) is sqlite3.OperationalError


def test_current_database_opens_without_the_write_lock(
    tmp_path: Path, holder: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An up-to-date library opens while another connection holds the write lock.

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection to the same file.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _make_library(tmp_path / "MyPictures.db")
    _quick_lock_attempts(monkeypatch)

    def no_waiting(seconds: float) -> None:
        """Fail the test: an up-to-date open has no reason to wait.

        Args:
            seconds: The requested delay.
        """
        raise AssertionError(f"waited {seconds} s for the write lock")

    monkeypatch.setattr(time, "sleep", no_waiting)
    holder.execute("BEGIN IMMEDIATE")

    conn = db.open_at(str(tmp_path / "MyPictures.db"))
    conn.close()


def test_gives_up_as_busy_after_60_seconds(
    tmp_path: Path,
    holder: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the write lock stays taken, opening a new library retries each second, then fails.

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection to the same file, holding the write lock throughout.
        kodi: The fake Kodi state (its clock).
        monkeypatch: pytest's monkeypatch fixture.
    """
    _quick_lock_attempts(monkeypatch)
    kodi.set_time(1000.0)
    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        """Move the fake clock instead of sleeping.

        Args:
            seconds: The requested delay.
        """
        sleeps.append(seconds)
        kodi.set_time(time.time() + seconds)

    monkeypatch.setattr(time, "sleep", fake_sleep)
    holder.execute("BEGIN IMMEDIATE")

    with pytest.raises(db.DatabaseBusyError):
        db.open_at(str(tmp_path / "MyPictures.db"))

    assert 60 <= time.time() - 1000.0 <= 61
    assert set(sleeps) == {1}
    holder.execute("ROLLBACK")
    assert _user_version(tmp_path / "MyPictures.db") == 0


def test_opens_when_the_write_lock_frees_at_59_seconds(
    tmp_path: Path,
    holder: sqlite3.Connection,
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lock released before the 60 seconds are up lets the open create the library.

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection to the same file, holding the write lock until second 59.
        kodi: The fake Kodi state (its clock).
        monkeypatch: pytest's monkeypatch fixture.
    """
    _quick_lock_attempts(monkeypatch)
    kodi.set_time(1000.0)

    def fake_sleep(seconds: float) -> None:
        """Move the fake clock; at second 59 the other connection lets go.

        Args:
            seconds: The requested delay.
        """
        kodi.set_time(time.time() + seconds)
        if time.time() >= 1059.0 and holder.in_transaction:
            holder.execute("ROLLBACK")

    monkeypatch.setattr(time, "sleep", fake_sleep)
    holder.execute("BEGIN IMMEDIATE")

    db.open_at(str(tmp_path / "MyPictures.db")).close()

    assert _user_version(tmp_path / "MyPictures.db") == LATEST


def test_version_is_checked_again_after_waiting_for_the_lock(
    tmp_path: Path, holder: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a newer addon upgrades the file while this one waits, this one refuses it.

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection playing the newer addon, holding the write lock.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _quick_lock_attempts(monkeypatch)

    def newer_addon_finishes(seconds: float) -> None:
        """While this open waits, the newer addon commits version 6.

        Args:
            seconds: The requested delay.
        """
        if holder.in_transaction:
            holder.execute("CREATE TABLE future (x)")
            holder.execute("PRAGMA user_version = 6")
            holder.execute("COMMIT")

    monkeypatch.setattr(time, "sleep", newer_addon_finishes)
    holder.execute("BEGIN IMMEDIATE")

    with pytest.raises(db.DowngradeError):
        db.open_at(str(tmp_path / "MyPictures.db"))

    tables = holder.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    assert tables == [("future",)]
    assert _user_version(tmp_path / "MyPictures.db") == 6


def test_concurrent_first_opens_create_the_library_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two opens of a missing file: one creates the library, the other waits and reads it.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    # A new file's switch to WAL reaches the disk with the first commit. Until then the second
    # opener already waits (in SQLite's busy handler) when it sets WAL, before BEGIN IMMEDIATE.
    two_waiting = _report_second_thread(monkeypatch, "PRAGMA JOURNAL_MODE = WAL")
    create_v1 = migrations.STEPS[0]
    runs: list[str] = []

    def slow_create_v1(conn: sqlite3.Connection) -> None:
        """Create version 1 only once the other opener is waiting for the lock.

        Args:
            conn: The connection holding the write lock.
        """
        runs.append(threading.current_thread().name)
        assert two_waiting.wait(timeout=10)
        create_v1(conn)

    monkeypatch.setattr(migrations, "STEPS", [slow_create_v1, *migrations.STEPS[1:]])

    versions = _run_opens(tmp_path / "MyPictures.db", 2)

    assert versions == [LATEST, LATEST]
    assert len(runs) == 1
    assert not (tmp_path / "backups").exists()


def test_concurrent_opens_of_an_old_database_migrate_and_back_up_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two opens of a version 5 file under a version 6 addon: one backup, one migration.

    The file has no ``write_job`` table: the bootstrap must not depend on the job queue.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = tmp_path / "MyPictures.db"
    _make_library(path)
    old = sqlite3.connect(str(path))
    old.execute("DROP TABLE write_job")
    old.commit()
    old.close()
    two_waiting = _report_second_thread(monkeypatch, "BEGIN IMMEDIATE")
    runs: list[str] = []

    def slow_v6(conn: sqlite3.Connection) -> None:
        """Migrate to version 6 only once the other opener is waiting for the lock.

        Args:
            conn: The connection holding the write lock.
        """
        runs.append(threading.current_thread().name)
        assert two_waiting.wait(timeout=10)
        conn.execute("CREATE TABLE added_in_v6 (x)")

    monkeypatch.setattr(migrations, "STEPS", [*migrations.STEPS, slow_v6])

    versions = _run_opens(path, 2)

    assert versions == [6, 6]
    assert len(runs) == 1
    backups = sorted((tmp_path / "backups").iterdir())
    assert len(backups) == 1
    assert _user_version(backups[0]) == 5


def test_transaction_commits_on_normal_exit(tmp_path: Path) -> None:
    """Changes made inside the block are visible to another connection afterwards.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = str(tmp_path / "t.db")
    conn = db.connect(path)
    conn.execute("CREATE TABLE t (x)")

    with db.transaction(conn):
        conn.execute("INSERT INTO t VALUES (?)", ("앨범",))

    other = db.connect(path)
    assert other.execute("SELECT x FROM t").fetchall() == [("앨범",)]
    other.close()
    conn.close()


def test_transaction_rolls_back_and_reraises_on_error(tmp_path: Path) -> None:
    """An exception in the block undoes its changes and reaches the caller.

    Args:
        tmp_path: pytest's per-test directory.
    """
    conn = db.connect(str(tmp_path / "t.db"))
    conn.execute("CREATE TABLE t (x)")

    with pytest.raises(KeyError), db.transaction(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        raise KeyError("stop")

    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 0
    assert not conn.in_transaction
    conn.close()


@pytest.mark.parametrize(("immediate", "other_can_write"), [(True, False), (False, True)])
def test_immediate_transaction_takes_the_write_lock_at_once(
    tmp_path: Path, immediate: bool, other_can_write: bool
) -> None:
    """``immediate=True`` holds the write lock from the start; a deferred one does not.

    Args:
        tmp_path: pytest's per-test directory.
        immediate: The ``transaction`` argument.
        other_can_write: Whether another connection can start writing inside the block.
    """
    path = str(tmp_path / "t.db")
    conn = db.connect(path)
    other = db.connect(path)
    other.execute("PRAGMA busy_timeout = 0")

    with db.transaction(conn, immediate=immediate):
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
            wrote = True
        except sqlite3.OperationalError:
            wrote = False

    assert wrote is other_can_write
    other.close()
    conn.close()


def test_transaction_reports_a_taken_write_lock_as_busy(
    tmp_path: Path, holder: sqlite3.Connection
) -> None:
    """When the lock cannot be had within the busy timeout, the error is ``DatabaseBusyError``.

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection to the same file, holding the write lock.
    """
    conn = db.connect(str(tmp_path / "MyPictures.db"))
    conn.execute("PRAGMA busy_timeout = 0")
    holder.execute("BEGIN IMMEDIATE")

    with pytest.raises(db.DatabaseBusyError), db.transaction(conn, immediate=True):
        pass  # pragma: no cover - the block is never entered

    assert not conn.in_transaction
    conn.close()


def test_transaction_passes_other_sqlite_errors_through(tmp_path: Path) -> None:
    """A failure to begin that is not a lock conflict keeps its own error.

    Args:
        tmp_path: pytest's per-test directory.
    """
    conn = db.connect(str(tmp_path / "t.db"))
    conn.execute("BEGIN")

    with pytest.raises(sqlite3.OperationalError) as caught, db.transaction(conn):
        pass  # pragma: no cover - the block is never entered

    assert not isinstance(caught.value, db.DatabaseBusyError)
    conn.execute("ROLLBACK")
    conn.close()


@pytest.mark.parametrize("seconds", [0.0, 0.05])
def test_short_busy_timeout_reports_a_taken_lock_at_once(
    tmp_path: Path, holder: sqlite3.Connection, seconds: float
) -> None:
    """With a short busy timeout, a taken write lock is reported in milliseconds, not 5 s.

    The write job runner polls the queue each second this way (tasks T041).

    Args:
        tmp_path: pytest's per-test directory.
        holder: A plain connection to the same file, holding the write lock.
        seconds: The busy timeout to set.
    """
    conn = db.connect(str(tmp_path / "MyPictures.db"))
    holder.execute("BEGIN IMMEDIATE")
    db.set_busy_timeout(conn, seconds)
    started = time.monotonic()

    with pytest.raises(db.DatabaseBusyError), db.transaction(conn, immediate=True):
        pass  # pragma: no cover - the block is never entered

    assert time.monotonic() - started < 1.0
    conn.close()


def test_busy_timeout_can_be_set_back_to_the_library_default(tmp_path: Path) -> None:
    """Setting :data:`db.BUSY_TIMEOUT_SECONDS` again restores the 5-second wait.

    Args:
        tmp_path: pytest's per-test directory.
    """
    conn = db.connect(str(tmp_path / "MyPictures.db"))
    db.set_busy_timeout(conn, 0.05)
    db.set_busy_timeout(conn, db.BUSY_TIMEOUT_SECONDS)

    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    conn.close()
