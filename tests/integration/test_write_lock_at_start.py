"""Write transactions that read before they write hold the write lock from their start (T242).

PRD §7.1, research R3. Another interpreter of the Kodi process queues its write job whenever it
gets the write lock (``writer._try_enqueue``: ``BEGIN IMMEDIATE``, a 50 ms lock wait while
waiting for its turn). Were a transaction that reads first deferred, that queuing could commit
between the transaction's first read and its first write; the first write would then fail at once
("database is locked", a stale snapshot) and the user would see the job fail. Held from the start,
the transaction makes the other interpreter's attempt wait and give up; its next attempt, once the
transaction ends, queues the job.

The other interpreter acts from a trace callback on the operation's connection: right before the
first write of each transaction to a library table. Writes to temporary tables and to
``write_job`` (the job runner's own queue rows) do not count. Every expected value is a
hand-written literal.
"""

from __future__ import annotations

import sqlite3
from typing import Iterator

import fakekodi
import pytest
from picturelib.domain.albums import Picture
from picturelib.library import albums, clean, deletion, remove, writer
from picturelib.library.deletion import Album, DeletionPlan
from picturelib.storage import db, jobs

from integration.library_builder import add_records, record, smart_query

WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")
OTHER_LABEL = "다른 작업"  # "another job"
OTHER_SESSION = "other-session"
ROOT = "/m/P"
FIRST, SECOND = f"{ROOT}/가족/1.jpg", f"{ROOT}/가족/2.jpg"  # "family"
FAMILY, FAMILY_TRIP = "가족", "가족 여행"  # "family", "family trip"
SUMMER, SUMMER_HOLIDAY = "夏", "夏休み"  # "summer", "summer holiday"
REMOVE = 1  # The Remove button of the remove confirmation (``yesnocustom``).


def _written_table(sql: str) -> str | None:
    """Tell which table a statement writes, if it writes one.

    Args:
        sql: The statement, as the trace callback gives it.

    Returns:
        The table name in upper case (``TEMP.`` kept), or ``None`` for a statement that does not
        write a table.
    """
    words = sql.upper().replace("(", " (").split()
    if not words or words[0] not in WRITES:
        return None
    if words[1] == "OR":  # INSERT OR IGNORE INTO, INSERT OR REPLACE INTO
        words = words[:1] + words[3:]
    return words[1] if words[0] == "UPDATE" else words[2]


class OtherInterpreter:
    """Another interpreter queuing a job as its write job runner does while waiting its turn."""

    def __init__(self) -> None:
        """Open its own library connection, with the runner's 50 ms lock wait."""
        self.conn = db.open_library()
        db.set_busy_timeout(self.conn, writer.POLL_BUSY_TIMEOUT_SECONDS)
        self.tries: list[str] = []
        self._armed = False

    def queue(self) -> str:
        """Try once to queue a ``scan`` job, as ``writer._try_enqueue`` does.

        Returns:
            ``"queued"`` if the job is queued; ``"busy"`` if the write lock stayed taken.
        """
        try:
            with db.transaction(self.conn, immediate=True):
                jobs.enqueue(self.conn, "scan", OTHER_LABEL, OTHER_SESSION)
        except db.DatabaseBusyError:
            return "busy"
        return "queued"

    def watch(self, sql: str) -> None:
        """Try to queue right before the first library write of each watched transaction.

        A trace callback for the operation's connection.

        Args:
            sql: The statement about to run.
        """
        if sql.lstrip().upper().startswith("BEGIN"):
            self._armed = True
            return
        table = _written_table(sql)
        if not self._armed or table is None or table.startswith("TEMP.") or table == "WRITE_JOB":
            return
        self._armed = False
        self.tries.append(self.queue())


@pytest.fixture
def other() -> Iterator[OtherInterpreter]:
    """Give the test another interpreter, its connection opened before the test watches any.

    Yields:
        The other interpreter; its connection is closed after the test.
    """
    interpreter = OtherInterpreter()
    yield interpreter
    interpreter.conn.close()


@pytest.fixture
def watched_jobs(
    monkeypatch: pytest.MonkeyPatch, other: OtherInterpreter, library_db: sqlite3.Connection
) -> None:
    """Let the other interpreter watch every library connection opened from now on.

    Write jobs open their own connection (``writer.run_write_job``).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        other: The other interpreter, whose own connection stays unwatched.
        library_db: The test's connection, opened before and so unwatched: the test arranges
            and checks the library through it.
    """
    real = db.open_library

    def watched() -> sqlite3.Connection:
        """Open a library connection that the other interpreter watches.

        Returns:
            The connection.
        """
        conn = real()
        conn.set_trace_callback(other.watch)
        return conn

    monkeypatch.setattr(db, "open_library", watched)


def _family(conn: sqlite3.Connection) -> tuple[str, list[int]]:
    """Add two pictures and the standard album ``가족`` holding the first.

    Args:
        conn: A library connection.

    Returns:
        The album's public ID, and the IDs of the two records.
    """
    ids = add_records(conn, record(FIRST), record(SECOND))
    saved = albums.save_standard(conn, None, FAMILY, None, [Picture(ids[0], FIRST)])
    return saved.public_id, ids


def _summer(conn: sqlite3.Connection) -> str:
    """Add a picture and the smart album ``夏`` holding every file.

    Args:
        conn: A library connection.

    Returns:
        The album's public ID.
    """
    add_records(conn, record(FIRST))
    return albums.save_smart(conn, None, SUMMER, None, smart_query()).public_id


def _user_albums(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """List the user albums.

    Args:
        conn: A library connection.

    Returns:
        ``(type, name)`` per user album, by name.
    """
    query = "SELECT type, name FROM album WHERE type != 'system' ORDER BY name"
    return [(str(kind), str(name)) for kind, name in conn.execute(query)]


def _keys(conn: sqlite3.Connection) -> list[str]:
    """List the identity keys of the records.

    Args:
        conn: A library connection.

    Returns:
        The keys, sorted.
    """
    return [str(key) for (key,) in conn.execute("SELECT identity_key FROM picture ORDER BY 1")]


def _jobs(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status, session ID)`` per job, in request order.
    """
    rows = conn.execute("SELECT kind, status, session FROM write_job ORDER BY id")
    return [(str(kind), str(status), str(session)) for kind, status, session in rows]


def _error_dialogs(kodi: fakekodi.State) -> list[object]:
    """List the messages of the OK dialogs shown, where a failed job shows its error.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [call.args.get("message") for call in kodi.dialog_calls if call.method == "ok"]


def _assert_other_job_waited_then_queues(other: OtherInterpreter, tries: int) -> None:
    """Check that the other interpreter was turned away inside each transaction, then queues.

    Args:
        other: The other interpreter.
        tries: The watched transactions, each tried once.
    """
    assert other.tries == ["busy"] * tries
    assert other.queue() == "queued"


# --- the album service, called inside a write job ----------------------------------------------


def test_standard_album_save_lets_a_job_queued_meanwhile_wait(
    library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """Renaming a standard album succeeds although another interpreter tries to queue a job.

    Catches: ``save_standard`` taking the write lock only at its first write.

    Args:
        library_db: A library connection.
        other: The other interpreter.
    """
    public_id, ids = _family(library_db)
    library_db.set_trace_callback(other.watch)

    albums.save_standard(
        library_db, public_id, FAMILY_TRIP, None, [Picture(ids[0], FIRST), Picture(ids[1], SECOND)]
    )

    assert _user_albums(library_db) == [("standard", FAMILY_TRIP)]
    _assert_other_job_waited_then_queues(other, 1)
    assert _jobs(library_db) == [("scan", "queued", OTHER_SESSION)]


def test_smart_album_save_lets_a_job_queued_meanwhile_wait(
    library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """Renaming a smart album succeeds although another interpreter tries to queue a job.

    Catches: ``save_smart`` taking the write lock only at its first write.

    Args:
        library_db: A library connection.
        other: The other interpreter.
    """
    public_id = _summer(library_db)
    library_db.set_trace_callback(other.watch)

    albums.save_smart(library_db, public_id, SUMMER_HOLIDAY, None, smart_query())

    assert _user_albums(library_db) == [("smart", SUMMER_HOLIDAY)]
    _assert_other_job_waited_then_queues(other, 1)


def test_album_deletion_lets_a_job_queued_meanwhile_wait(
    library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """Deleting an album succeeds although another interpreter tries to queue a job.

    Catches: ``delete_albums`` taking the write lock only at its first write.

    Args:
        library_db: A library connection.
        other: The other interpreter.
    """
    public_id, _ = _family(library_db)
    library_db.set_trace_callback(other.watch)

    albums.delete_albums(library_db, [public_id])

    assert _user_albums(library_db) == []
    _assert_other_job_waited_then_queues(other, 1)


def test_album_deletion_preview_lets_a_job_queued_meanwhile_wait(
    library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """The dry run of an album deletion succeeds and changes nothing, the job waiting.

    Catches: ``plan_album_deletion`` taking the write lock only at its first write.

    Args:
        library_db: A library connection.
        other: The other interpreter.
    """
    public_id, _ = _family(library_db)
    library_db.set_trace_callback(other.watch)

    planned = albums.plan_album_deletion(library_db, [public_id])

    assert planned == albums.AlbumDeletionPlan([], [])
    assert _user_albums(library_db) == [("standard", FAMILY)]
    _assert_other_job_waited_then_queues(other, 1)


def test_record_deletion_preview_lets_a_job_queued_meanwhile_wait(
    library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """The dry run of a record deletion (remove, clean) succeeds and changes nothing.

    Catches: ``deletion.plan_deletion`` taking the write lock only at its first write.

    Args:
        library_db: A library connection.
        other: The other interpreter.
    """
    _, ids = _family(library_db)
    (album_id,) = library_db.execute("SELECT id FROM album WHERE name = ?", (FAMILY,)).fetchone()
    library_db.set_trace_callback(other.watch)

    planned = deletion.plan_deletion(library_db, [ids[0]])

    assert planned == DeletionPlan(1, [Album(album_id, FAMILY)], [])
    assert _keys(library_db) == [FIRST, SECOND]
    _assert_other_job_waited_then_queues(other, 1)


# --- write job entry points ----------------------------------------------------------------------


@pytest.mark.usefixtures("watched_jobs")
def test_removing_a_picture_lets_a_job_queued_meanwhile_wait(
    kodi: fakekodi.State, library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """The ``remove`` job removes the picture, no error shows, and the other job queues after.

    Two watched transactions: the summary's dry run, then the deletion.

    Catches: the deletion transaction of ``library.remove`` (or its dry run) taking the write lock
    only at its first write.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        other: The other interpreter.
    """
    add_records(library_db, record(FIRST), record(SECOND))
    kodi.script_dialog("yesnocustom", REMOVE)

    removed = remove.remove_paths([FIRST])

    assert _error_dialogs(kodi) == []
    assert removed == 1
    assert _keys(library_db) == [SECOND]
    _assert_other_job_waited_then_queues(other, 2)
    assert [job[:2] for job in _jobs(library_db)] == [("remove", "succeeded"), ("scan", "queued")]


@pytest.mark.usefixtures("watched_jobs")
def test_cleaning_the_library_lets_a_job_queued_meanwhile_wait(
    kodi: fakekodi.State, library_db: sqlite3.Connection, other: OtherInterpreter
) -> None:
    """The ``clean`` job deletes the records of a Source gone from Kodi, no error shows.

    Two watched transactions: the summary's dry run, then the deletion (``apply_clean``, which
    the automatic update runs too).

    Catches: ``clean.apply_clean`` (or the dry run) taking the write lock only at its first write.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        other: The other interpreter.
    """
    add_records(library_db, record(FIRST), record(SECOND))
    (kodi.special["profile"] / "sources.xml").write_text(
        "<sources><pictures></pictures></sources>", encoding="utf-8"
    )
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert _error_dialogs(kodi) == []
    assert deleted == 2
    assert _keys(library_db) == []
    _assert_other_job_waited_then_queues(other, 2)
    assert [job[:2] for job in _jobs(library_db)] == [("clean", "succeeded"), ("scan", "queued")]
