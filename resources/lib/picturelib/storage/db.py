"""Connections to the library database (research R2, R16, data-model §2, §7).

Every connection is in autocommit mode (``isolation_level=None``); transactions are explicit,
through :func:`transaction`.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from typing import Iterator

from ..kodi import vfs
from . import backup, migrations

MIN_SQLITE = (3, 31, 0)
BUSY_TIMEOUT_SECONDS = 5.0
LOCK_WAIT_SECONDS = 60
LOCK_RETRY_SECONDS = 1
LIBRARY_PATH = "special://profile/addon_data/script.picturelib/MyPictures.db"

# For annotations outside storage/, which must not import sqlite3 (plan.md layer rules).
Connection = sqlite3.Connection


class LibraryConnection(sqlite3.Connection):
    """A connection :func:`connect` opens; it remembers whether it hides restricted roots.

    Attributes:
        hides_roots: Whether ``representative.hide_below`` hid a root on it (T246): only then
            do the lists' conditions probe the hidden ranges.
        below_hidden: The Source roots, as the library spells them, that ``hide_below`` found
            strictly below a hidden folder (T251).
    """

    hides_roots = False
    below_hidden: tuple[str, ...] = ()


class UnsupportedSqliteError(Exception):
    """The SQLite library is older than the 3.31 floor (research R2)."""


class DatabaseBusyError(Exception):
    """The write lock could not be had: another writer holds it ("DB in use")."""


class DowngradeError(Exception):
    """The file has a newer schema than this addon knows; it is not opened (PRD §7.1)."""


class DamagedLibraryError(Exception):
    """SQLite finds the file damaged or not a database; it is not opened and left as it is."""


def connect(path: str) -> sqlite3.Connection:
    """Open a connection with the library settings: foreign keys, WAL, 5-second busy timeout.

    Args:
        path: The database file; created if missing.

    Returns:
        The connection, in autocommit mode.

    Raises:
        UnsupportedSqliteError: If ``sqlite3.sqlite_version`` is below 3.31. No file is opened.
    """
    version = tuple(int(part) for part in sqlite3.sqlite_version.split("."))
    if version < MIN_SQLITE:
        raise UnsupportedSqliteError(f"SQLite {sqlite3.sqlite_version} is older than 3.31")
    conn = sqlite3.connect(
        path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None, factory=LibraryConnection
    )
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
    except BaseException:
        conn.close()
        raise
    return conn


def set_busy_timeout(conn: sqlite3.Connection, seconds: float) -> None:
    """Change how long the connection waits for a lock held by another connection.

    Args:
        conn: The connection.
        seconds: The longest wait; ``0`` reports a taken lock at once.
    """
    conn.execute(f"PRAGMA busy_timeout = {int(seconds * 1000)}")


def _is_busy(error: sqlite3.OperationalError) -> bool:
    """Tell whether an error means the database lock is held by another connection.

    Python 3.8 has no ``sqlite_errorcode``, so the SQLite message is checked.

    Args:
        error: The error raised by SQLite.

    Returns:
        Whether it is ``SQLITE_BUSY`` ("database is locked").
    """
    return "database is locked" in str(error)


def _begin(conn: sqlite3.Connection, immediate: bool) -> None:
    """Start a transaction.

    Args:
        conn: The connection.
        immediate: Take the write lock now (``BEGIN IMMEDIATE``) instead of at the first write.

    Raises:
        DatabaseBusyError: If the write lock stayed taken for the whole busy timeout.
    """
    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    except sqlite3.OperationalError as error:
        if _is_busy(error):
            raise DatabaseBusyError(str(error)) from error
        raise


def open_library() -> sqlite3.Connection:
    """Open the library in the addon's ``addon_data`` folder (see :func:`open_at`).

    Returns:
        The open connection.
    """
    path = vfs.translate(LIBRARY_PATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return open_at(path)


def open_at(path: str) -> sqlite3.Connection:
    """Open the library file, creating or migrating it to the newest schema version.

    Follows the bootstrap of research R16, so concurrent openers (plugin, script, service) create
    or migrate the file once; the others wait for the write lock and then find it current. It
    does not use the ``write_job`` queue.

    1. Read ``user_version``. Current: done. Newer: refuse.
    2. Older: take the write lock (``BEGIN IMMEDIATE``), retrying each second for up to 60 s.
    3. Read ``user_version`` again; another opener may have finished meanwhile.
    4. Still older and not empty: back up through a separate reading connection.
    5. Migrate in the same transaction and commit.

    Args:
        path: The database file.

    Returns:
        The open connection.

    Raises:
        UnsupportedSqliteError: If SQLite is older than 3.31.
        DowngradeError: If the file's version is newer than this addon's; the file is unchanged.
        DatabaseBusyError: If the write lock stayed taken for 60 s.
        BackupError: If the backup before a migration failed; nothing was migrated.
        DamagedLibraryError: If SQLite finds the file damaged or not a database; it is left as it
            is, neither deleted nor overwritten.
    """
    try:
        conn = connect(path)
        try:
            _bring_up_to_date(conn, path)
        except BaseException:
            conn.close()
            raise
    except sqlite3.DatabaseError as error:
        # Python 3.8 has no sqlite_errorcode. CPython raises DatabaseError itself only for
        # SQLITE_CORRUPT and SQLITE_NOTADB; a subclass (OperationalError: locked, cannot open)
        # means something else and propagates unchanged.
        if type(error) is not sqlite3.DatabaseError:
            raise
        raise DamagedLibraryError(str(error)) from error
    return conn


def _bring_up_to_date(conn: sqlite3.Connection, path: str) -> None:
    """Create or migrate the open file to the newest version (steps of :func:`open_at`).

    Args:
        conn: The connection, not in a transaction.
        path: The database file, for the backup's reading connection.
    """
    latest = len(migrations.STEPS)
    if _checked_version(conn, latest) == latest:
        return
    _wait_for_write_lock(conn)
    try:
        current = _checked_version(conn, latest)
        if 0 < current < latest:
            _backup_before_migration(path)
        migrations.migrate(conn, latest)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _checked_version(conn: sqlite3.Connection, latest: int) -> int:
    """Read the schema version and refuse a newer one.

    Args:
        conn: The connection.
        latest: The newest version this addon knows.

    Returns:
        The file's version, at most ``latest``.

    Raises:
        DowngradeError: If the version is newer than ``latest``.
    """
    version = migrations.user_version(conn)
    if version > latest:
        raise DowngradeError(f"library schema {version} is newer than {latest}")
    return version


def _wait_for_write_lock(conn: sqlite3.Connection) -> None:
    """Begin an immediate transaction, retrying each second for up to 60 s (clock: ``time.time``).

    Args:
        conn: The connection, not in a transaction.

    Raises:
        DatabaseBusyError: If the lock was still taken after 60 s.
    """
    deadline = time.time() + LOCK_WAIT_SECONDS
    while True:
        try:
            _begin(conn, immediate=True)
            return
        except DatabaseBusyError:
            if time.time() >= deadline:
                raise
        time.sleep(LOCK_RETRY_SECONDS)


def _backup_before_migration(path: str) -> None:
    """Back up the file through a separate reading connection (research R16).

    Args:
        path: The database file.
    """
    reader = connect(path)
    try:
        backup.backup(reader, "migrate")
    finally:
        reader.close()


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    """Run a block in one transaction: commit when it ends, roll back if it raises.

    Args:
        conn: An autocommit connection from :func:`connect`, not in a transaction.
        immediate: Take the write lock at the start (``BEGIN IMMEDIATE``).

    Yields:
        The same connection.

    Raises:
        DatabaseBusyError: If ``immediate`` and the write lock could not be had.
    """
    _begin(conn, immediate)
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
