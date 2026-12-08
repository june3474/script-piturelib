"""Tests for the write job queue (tasks T027, research R3, data-model §6.2, PRD §7.1, AC 11).

Each connection plays one Kodi interpreter (plugin, script or service) of the same process. The
heartbeat lives in the fake home window property ``PictureLib.Job.<id>.Alive``, read through an
``alive_at`` function like the one the ``kodi`` layer injects. Lock waits between threads are
ordered with a trace callback that reports when the waiting connection starts ``BEGIN IMMEDIATE``.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Callable, Iterator

import fakekodi
import pytest
import xbmcgui
from picturelib.storage import db, jobs

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
STAMP = "2023-11-14 22:13:20"
SESSION = "8a5c3c2e-1111-4d6e-9d1a-000000000001"
OLD_SESSION = "8a5c3c2e-0000-4d6e-9d1a-000000000000"

Connect = Callable[[], sqlite3.Connection]


@pytest.fixture
def library(tmp_path: Path, kodi: fakekodi.State) -> str:
    """Create a version 1 library with the fake clock at a known moment (UTC).

    Args:
        tmp_path: pytest's per-test directory.
        kodi: The fake Kodi state (its clock and timezone).

    Returns:
        The library file path.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)
    path = str(tmp_path / "MyPictures.db")
    db.open_at(path).close()
    return path


@pytest.fixture
def connect(library: str) -> Iterator[Connect]:
    """Give the test a way to open more connections to the library, closed after the test.

    Args:
        library: The library file path.

    Yields:
        A function that opens one connection as the addon does.
    """
    opened: list[sqlite3.Connection] = []

    def open_one() -> sqlite3.Connection:
        """Open a connection.

        Returns:
            The connection.
        """
        conn = db.connect(library)
        opened.append(conn)
        return conn

    yield open_one
    for conn in opened:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()


def _alive_at(job_id: int) -> float | None:
    """Read a job's last heartbeat from the home window, as the ``kodi`` layer does.

    Args:
        job_id: The job.

    Returns:
        The epoch seconds of the last beat, or ``None`` if there is none.
    """
    value = xbmcgui.Window(10000).getProperty(f"PictureLib.Job.{job_id}.Alive")
    return float(value) if value else None


def _beat(job_id: int, epoch: float) -> None:
    """Write a job's heartbeat to the home window, as the writer's timer does.

    Args:
        job_id: The job.
        epoch: The moment of the beat.
    """
    xbmcgui.Window(10000).setProperty(f"PictureLib.Job.{job_id}.Alive", str(epoch))


def _job(conn: sqlite3.Connection, job_id: int) -> tuple[object, ...]:
    """Read a job row.

    Args:
        conn: Any connection to the library.
        job_id: The job.

    Returns:
        ``(status, started_at, finished_at, error)``.
    """
    row: tuple[object, ...] = conn.execute(
        "SELECT status, started_at, finished_at, error FROM write_job WHERE id = ?", (job_id,)
    ).fetchone()
    return row


def _status(conn: sqlite3.Connection, job_id: int) -> object:
    """Read a job's status.

    Args:
        conn: Any connection to the library.
        job_id: The job.

    Returns:
        The status.
    """
    return _job(conn, job_id)[0]


def _running(conn: sqlite3.Connection, label: str = "사진 스캔") -> int:
    """Queue a job in the current session and start it.

    Args:
        conn: The connection of the job's interpreter.
        label: The job label.

    Returns:
        The job ID.
    """
    job_id = jobs.enqueue(conn, "scan", label, SESSION)
    assert jobs.try_acquire(conn, job_id, SESSION)
    return job_id


def _never_called(job_id: int) -> float | None:
    """Fail the test: the heartbeat must not be read here.

    Args:
        job_id: The job.

    Raises:
        AssertionError: Always.
    """
    raise AssertionError(f"heartbeat of job {job_id} was read")


def test_enqueue_stores_a_queued_job(connect: Connect) -> None:
    """A new job is queued with its kind, Korean label, session and request time.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()

    job_id = jobs.enqueue(conn, "scan", "사진 스캔: 가족", SESSION)

    row = (
        connect()
        .execute(
            "SELECT kind, label, session, status, requested_at, started_at, finished_at, error"
            " FROM write_job WHERE id = ?",
            (job_id,),
        )
        .fetchone()
    )
    assert row == ("scan", "사진 스캔: 가족", SESSION, "queued", STAMP, None, None, None)


@pytest.mark.parametrize("kind", ["migrate", "Scan", ""])
def test_enqueue_rejects_unknown_kinds(connect: Connect, kind: str) -> None:
    """Only the kinds of data-model §3 are queued; migrations never use the queue (R16).

    Args:
        connect: Opens connections to the library.
        kind: A kind that is not a write job.
    """
    conn = connect()

    with pytest.raises(ValueError):
        jobs.enqueue(conn, kind, "x", SESSION)

    assert conn.execute("SELECT count(*) FROM write_job").fetchone() == (0,)


def test_jobs_start_in_request_order(connect: Connect) -> None:
    """The later request cannot start before the earlier one; the earlier one starts.

    Args:
        connect: Opens connections to the library.
    """
    a, b = connect(), connect()
    first = jobs.enqueue(a, "scan", "first", SESSION)
    second = jobs.enqueue(b, "album_edit", "second", SESSION)

    assert jobs.try_acquire(b, second, SESSION) is False
    assert jobs.try_acquire(a, first, SESSION) is True

    assert _job(b, first) == ("running", STAMP, None, None)
    assert _status(a, second) == "queued"


def test_a_running_job_makes_the_next_wait(connect: Connect) -> None:
    """The oldest waiting job starts only after the running one has finished.

    Args:
        connect: Opens connections to the library.
    """
    a, b = connect(), connect()
    first = _running(a)
    second = jobs.enqueue(b, "remove", "second", SESSION)

    assert jobs.try_acquire(b, second, SESSION) is False
    assert jobs.finish(a, first, "succeeded") is True
    assert jobs.try_acquire(b, second, SESSION) is True


def test_the_oldest_waiting_job_goes_next(connect: Connect) -> None:
    """With two jobs waiting, the newer one cannot overtake the older one.

    Args:
        connect: Opens connections to the library.
    """
    a, b, c = connect(), connect(), connect()
    first = _running(a)
    second = jobs.enqueue(b, "clean", "second", SESSION)
    third = jobs.enqueue(c, "import", "third", SESSION)
    jobs.finish(a, first, "succeeded")

    assert jobs.try_acquire(c, third, SESSION) is False
    assert jobs.try_acquire(b, second, SESSION) is True


def test_jobs_of_another_session_do_not_block(connect: Connect) -> None:
    """Rows left by an earlier Kodi run (running or queued) do not hold up this session.

    Args:
        connect: Opens connections to the library.
    """
    a, b = connect(), connect()
    stale_running = jobs.enqueue(a, "scan", "old", OLD_SESSION)
    assert jobs.try_acquire(a, stale_running, OLD_SESSION)
    jobs.enqueue(a, "scan", "old waiting", OLD_SESSION)
    mine = jobs.enqueue(b, "scan", "mine", SESSION)

    assert jobs.try_acquire(b, mine, SESSION) is True


def test_job_of_another_session_is_not_started(connect: Connect) -> None:
    """A job is started only for the session it was queued in.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    job_id = jobs.enqueue(conn, "scan", "old", OLD_SESSION)

    assert jobs.try_acquire(conn, job_id, SESSION) is False
    assert _status(conn, job_id) == "queued"


def test_start_attempt_while_the_lock_is_taken_is_a_no(connect: Connect) -> None:
    """``try_acquire`` answers ``False`` instead of raising when the write lock is taken.

    Args:
        connect: Opens connections to the library.
    """
    holder, conn = connect(), connect()
    job_id = jobs.enqueue(conn, "scan", "x", SESSION)
    conn.execute("PRAGMA busy_timeout = 0")
    holder.execute("BEGIN IMMEDIATE")

    assert jobs.try_acquire(conn, job_id, SESSION) is False

    holder.execute("ROLLBACK")
    assert jobs.try_acquire(conn, job_id, SESSION) is True


def test_cancelling_a_waiting_job(connect: Connect) -> None:
    """A queued job becomes ``cancelled`` with its end time, and the next job can start.

    Args:
        connect: Opens connections to the library.
    """
    a, b = connect(), connect()
    first = jobs.enqueue(a, "scan", "first", SESSION)
    second = jobs.enqueue(b, "scan", "second", SESSION)

    assert jobs.cancel(a, first) is True

    assert _job(b, first) == ("cancelled", None, STAMP, None)
    assert jobs.try_acquire(b, second, SESSION) is True


def test_a_running_job_cannot_be_cancelled(connect: Connect) -> None:
    """Cancel applies to waiting jobs only; a started job keeps running.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    job_id = _running(conn)

    assert jobs.cancel(conn, job_id) is False
    assert _status(conn, job_id) == "running"


def test_position_counts_the_jobs_ahead(connect: Connect) -> None:
    """The running job and older waiting jobs of the session are ahead; others are not.

    Args:
        connect: Opens connections to the library.
    """
    a, b, c = connect(), connect(), connect()
    jobs.enqueue(a, "scan", "old", OLD_SESSION)
    first = _running(a)
    second = jobs.enqueue(b, "scan", "second", SESSION)
    third = jobs.enqueue(c, "scan", "third", SESSION)

    assert (jobs.position_in_queue(b, second), jobs.position_in_queue(c, third)) == (1, 2)

    jobs.finish(a, first, "succeeded")

    assert (jobs.position_in_queue(b, second), jobs.position_in_queue(c, third)) == (0, 1)


@pytest.mark.parametrize(
    ("beat", "now", "status"),
    [
        (EPOCH, EPOCH + 30, "running"),
        (EPOCH, EPOCH + 31, "failed"),
        (None, EPOCH + 1, "failed"),
    ],
)
def test_job_without_a_heartbeat_for_over_30_seconds_fails(
    connect: Connect, beat: float | None, now: float, status: str
) -> None:
    """At 30 s since the last beat the job is alive; past 30 s, or with no beat, it failed.

    Args:
        connect: Opens connections to the library.
        beat: The last heartbeat, or ``None`` for no property.
        now: The checker's clock.
        status: The job's status after the check.
    """
    worker, checker = connect(), connect()
    job_id = _running(worker)
    if beat is not None:
        _beat(job_id, beat)

    jobs.reap(checker, SESSION, now, _alive_at)

    assert _status(checker, job_id) == status


def test_failed_job_is_ended_at_the_checkers_time_and_lets_the_next_start(
    connect: Connect,
) -> None:
    """The stale job's end time is the checker's ``now``; then the waiting job can start.

    Args:
        connect: Opens connections to the library.
    """
    worker, checker = connect(), connect()
    stale = _running(worker)
    waiting = jobs.enqueue(checker, "scan", "next", SESSION)
    _beat(waiting, EPOCH + 31)  # the waiter beats before each check, as the runner does

    jobs.reap(checker, SESSION, EPOCH + 31, _alive_at)

    status, started, finished, _ = _job(checker, stale)
    assert (status, started, finished) == ("failed", STAMP, "2023-11-14 22:13:51")
    assert jobs.try_acquire(checker, waiting, SESSION) is True


def test_jobs_of_another_session_are_discarded(connect: Connect) -> None:
    """Running and queued jobs of an earlier Kodi run become ``discarded``; this run's stay.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    old_running = jobs.enqueue(conn, "scan", "old", OLD_SESSION)
    assert jobs.try_acquire(conn, old_running, OLD_SESSION)
    _beat(old_running, EPOCH + 100)
    old_waiting = jobs.enqueue(conn, "scan", "old waiting", OLD_SESSION)
    mine = jobs.enqueue(conn, "scan", "mine", SESSION)
    _beat(mine, EPOCH + 100)  # the waiter beats before each check, as the runner does

    jobs.reap(conn, SESSION, EPOCH + 100, _alive_at)

    assert _job(conn, old_running)[0::2] == ("discarded", "2023-11-14 22:15:00")
    assert _job(conn, old_waiting)[0::2] == ("discarded", "2023-11-14 22:15:00")
    assert _status(conn, mine) == "queued"


@pytest.mark.parametrize(
    ("beat", "now", "status"),
    [
        (EPOCH, EPOCH + 30, "queued"),
        (EPOCH, EPOCH + 31, "discarded"),
        (EPOCH + 90, EPOCH + 100, "queued"),  # beating: its old request time does not matter
    ],
)
def test_waiting_job_without_a_heartbeat_for_over_30_seconds_is_discarded(
    connect: Connect, beat: float, now: float, status: str
) -> None:
    """A waiter beats on every poll; one silent for over 30 s died without cancelling its job.

    Args:
        connect: Opens connections to the library.
        beat: The waiter's last heartbeat.
        now: The checker's clock.
        status: The waiting job's status after the check.
    """
    waiter, checker = connect(), connect()
    job_id = jobs.enqueue(waiter, "scan", "사진 스캔", SESSION)
    _beat(job_id, beat)

    jobs.reap(checker, SESSION, now, _alive_at)

    assert _status(checker, job_id) == status


def test_discarded_waiting_job_is_ended_at_the_checkers_time_and_lets_the_next_start(
    connect: Connect,
) -> None:
    """The dead waiter's end time is the checker's ``now``; it never started.

    Then the newer waiting job, which it held up, can start.

    Args:
        connect: Opens connections to the library.
    """
    dead, checker = connect(), connect()
    silent = jobs.enqueue(dead, "scan", "죽은 작업", SESSION)
    _beat(silent, EPOCH)
    waiting = jobs.enqueue(checker, "scan", "next", SESSION)
    _beat(waiting, EPOCH + 31)

    jobs.reap(checker, SESSION, EPOCH + 31, _alive_at)

    assert _job(checker, silent) == ("discarded", None, "2023-11-14 22:13:51", None)
    assert _status(checker, waiting) == "queued"
    assert jobs.try_acquire(checker, waiting, SESSION) is True


@pytest.mark.parametrize(
    ("requested", "now", "status"),
    [
        (EPOCH, EPOCH + 1, "queued"),
        (EPOCH, EPOCH + 30, "queued"),
        (EPOCH, EPOCH + 31, "discarded"),
    ],
)
def test_waiting_job_that_never_beat_is_judged_by_its_request_time(
    kodi: fakekodi.State, connect: Connect, requested: float, now: float, status: str
) -> None:
    """Before its first beat a waiter is alive for 30 s from its request (``requested_at``).

    Another interpreter's check between the queueing commit and the first beat must not discard
    the new job.

    Args:
        kodi: The fake Kodi state (its clock stamps ``requested_at``).
        connect: Opens connections to the library.
        requested: When the job was queued.
        now: The checker's clock.
        status: The waiting job's status after the check.
    """
    waiter, checker = connect(), connect()
    kodi.set_time(requested)
    job_id = jobs.enqueue(waiter, "scan", "사진 스캔", SESSION)

    jobs.reap(checker, SESSION, now, _alive_at)

    assert _status(checker, job_id) == status


def test_waiting_job_never_beat_is_judged_in_kodi_timezone(
    kodi: fakekodi.State, connect: Connect
) -> None:
    """``requested_at`` is local time; in New York (UTC-5) a 1-second-old request is not 5 h old.

    Args:
        kodi: The fake Kodi state.
        connect: Opens connections to the library.
    """
    kodi.set_timezone("EST5")
    waiter, checker = connect(), connect()
    job_id = jobs.enqueue(waiter, "scan", "사진 스캔", SESSION)

    jobs.reap(checker, SESSION, EPOCH + 1, _alive_at)

    assert _status(checker, job_id) == "queued"


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled"])
def test_check_leaves_ended_jobs_of_this_session_alone(connect: Connect, status: str) -> None:
    """Only waiting and running jobs are judged; an ended job without a heartbeat keeps its end.

    Args:
        connect: Opens connections to the library.
        status: How the job ended.
    """
    conn = connect()
    job_id = jobs.enqueue(conn, "scan", "끝난 작업", SESSION)
    if status == "cancelled":
        jobs.cancel(conn, job_id)
    else:
        assert jobs.try_acquire(conn, job_id, SESSION)
        jobs.finish(conn, job_id, status)

    jobs.reap(conn, SESSION, EPOCH + 1000, _alive_at)

    assert _job(conn, job_id) == (status, None if status == "cancelled" else STAMP, STAMP, None)


def test_check_while_the_lock_is_taken_changes_nothing(connect: Connect) -> None:
    """When the write lock cannot be had, the check gives up without reading heartbeats.

    Args:
        connect: Opens connections to the library.
    """
    worker, holder, checker = connect(), connect(), connect()
    job_id = _running(worker)
    checker.execute("PRAGMA busy_timeout = 0")
    holder.execute("BEGIN IMMEDIATE")

    jobs.reap(checker, SESSION, EPOCH + 1000, _never_called)

    holder.execute("ROLLBACK")
    assert _status(checker, job_id) == "running"


def _reap_in_thread(
    library: str, now: float
) -> tuple[threading.Thread, threading.Event, list[BaseException]]:
    """Start a checker in another thread on its own connection.

    Args:
        library: The library file path.
        now: The checker's clock.

    Returns:
        The thread; an event set when the checker starts ``BEGIN IMMEDIATE``; a list that gets
        any exception the checker raised.
    """
    begun = threading.Event()
    errors: list[BaseException] = []

    def trace(statement: str) -> None:
        """Signal the start of the lock request.

        Args:
            statement: The SQL about to run.
        """
        if statement.strip().upper() == "BEGIN IMMEDIATE":
            begun.set()

    def check() -> None:
        """Run one check, then close the connection."""
        try:
            conn = db.connect(library)
            conn.set_trace_callback(trace)
            jobs.reap(conn, SESSION, now, _alive_at)
            conn.close()
        except BaseException as error:  # reported to the test thread
            errors.append(error)

    thread = threading.Thread(target=check)
    thread.start()
    return thread, begun, errors


def test_long_write_with_fresh_heartbeats_is_not_failed(library: str, connect: Connect) -> None:
    """A checker that waited behind a long write transaction reads the heartbeat after the wait.

    The heartbeat was stale when the checker asked for the lock, and refreshed while it waited
    (specs-review H-02).

    Args:
        library: The library file path.
        connect: Opens connections to the library.
    """
    worker = connect()
    job_id = _running(worker)
    _beat(job_id, EPOCH)
    worker.execute("BEGIN IMMEDIATE")
    worker.execute(
        "INSERT INTO exclusion_path (identity_key, kind, added_at) VALUES ('/x', 'file', ?)",
        (STAMP,),
    )

    thread, begun, errors = _reap_in_thread(library, EPOCH + 100)
    assert begun.wait(timeout=10)
    _beat(job_id, EPOCH + 99)
    worker.execute("COMMIT")
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert errors == []
    assert _status(worker, job_id) == "running"


def test_job_that_ends_while_the_checker_waits_is_not_failed(
    library: str, connect: Connect
) -> None:
    """A job that commits ``succeeded`` and clears its heartbeat while the checker waits stays so.

    Args:
        library: The library file path.
        connect: Opens connections to the library.
    """
    worker = connect()
    job_id = _running(worker)
    _beat(job_id, EPOCH)
    worker.execute("BEGIN IMMEDIATE")

    thread, begun, errors = _reap_in_thread(library, EPOCH + 100)
    assert begun.wait(timeout=10)
    jobs.finish(worker, job_id, "succeeded")
    worker.execute("COMMIT")
    xbmcgui.Window(10000).clearProperty(f"PictureLib.Job.{job_id}.Alive")
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert errors == []
    assert _status(worker, job_id) == "succeeded"


def test_single_transaction_job_commits_result_and_status_together(connect: Connect) -> None:
    """Called inside the job's transaction, ``finish`` is invisible until that commit.

    Args:
        connect: Opens connections to the library.
    """
    worker, reader = connect(), connect()
    job_id = _running(worker)

    with db.transaction(worker, immediate=True):
        worker.execute(
            "INSERT INTO exclusion_path (identity_key, kind, added_at) VALUES ('/x', 'file', ?)",
            (STAMP,),
        )
        jobs.finish(worker, job_id, "succeeded")
        assert _status(reader, job_id) == "running"

    assert _job(reader, job_id) == ("succeeded", STAMP, STAMP, None)
    assert reader.execute("SELECT count(*) FROM exclusion_path").fetchone() == (1,)


def test_single_transaction_job_rolls_back_result_and_status_together(connect: Connect) -> None:
    """If the job's transaction fails after ``finish``, neither the data nor the status stays.

    Args:
        connect: Opens connections to the library.
    """
    worker = connect()
    job_id = _running(worker)

    with pytest.raises(RuntimeError), db.transaction(worker, immediate=True):
        worker.execute(
            "INSERT INTO exclusion_path (identity_key, kind, added_at) VALUES ('/x', 'file', ?)",
            (STAMP,),
        )
        jobs.finish(worker, job_id, "succeeded")
        raise RuntimeError("interrupted before commit")

    assert _status(worker, job_id) == "running"
    assert worker.execute("SELECT count(*) FROM exclusion_path").fetchone() == (0,)


def test_finish_stores_the_error_without_credentials(connect: Connect) -> None:
    """A failure reason with a credential-bearing path is stored redacted (constitution III).

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    job_id = _running(conn)

    jobs.finish(conn, job_id, "failed", "열 수 없음: smb://user:pw@nas/pics/가족.jpg")

    assert _job(conn, job_id) == (
        "failed",
        STAMP,
        STAMP,
        "열 수 없음: smb://<CRED>@nas/pics/가족.jpg",
    )


@pytest.mark.parametrize("status", ["queued", "running", "cancelled", "discarded", "done"])
def test_finish_accepts_only_end_results(connect: Connect, status: str) -> None:
    """A job ends as ``succeeded`` or ``failed``; any other status is a programming error.

    Args:
        connect: Opens connections to the library.
        status: A status ``finish`` must refuse.
    """
    conn = connect()
    job_id = _running(conn)

    with pytest.raises(ValueError):
        jobs.finish(conn, job_id, status)

    assert _status(conn, job_id) == "running"


def test_finish_ignores_a_job_that_is_not_running(connect: Connect) -> None:
    """Only a running job can end; a waiting one is left as it is.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    job_id = jobs.enqueue(conn, "scan", "x", SESSION)

    assert jobs.finish(conn, job_id, "succeeded") is False
    assert _status(conn, job_id) == "queued"


def test_prune_keeps_the_newest_finished_jobs_and_all_active_ones(connect: Connect) -> None:
    """Of 101 ended jobs the oldest goes; the waiting job, older than all, stays.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    ids = [jobs.enqueue(conn, "scan", f"job {n}", SESSION) for n in range(102)]
    for job_id in ids[1:]:
        jobs.cancel(conn, job_id)

    jobs.prune(conn, 100)

    kept = [row[0] for row in conn.execute("SELECT id FROM write_job ORDER BY id").fetchall()]
    assert kept == [ids[0]] + ids[2:]


def test_finish_prunes_to_100_ended_jobs(connect: Connect) -> None:
    """Ending the 101st job removes the oldest ended one.

    Args:
        connect: Opens connections to the library.
    """
    conn = connect()
    ids = [jobs.enqueue(conn, "scan", f"job {n}", SESSION) for n in range(101)]
    for job_id in ids[:100]:
        jobs.cancel(conn, job_id)
    assert jobs.try_acquire(conn, ids[100], SESSION)

    jobs.finish(conn, ids[100], "succeeded")

    kept = [row[0] for row in conn.execute("SELECT id FROM write_job ORDER BY id").fetchall()]
    assert kept == ids[1:]


def test_reading_is_not_blocked_by_a_write(connect: Connect) -> None:
    """With WAL, another connection reads committed rows during an exclusive write.

    Args:
        connect: Opens connections to the library.
    """
    writer, reader = connect(), connect()
    job_id = jobs.enqueue(writer, "scan", "committed", SESSION)
    reader.execute("PRAGMA busy_timeout = 0")
    writer.execute("BEGIN EXCLUSIVE")
    writer.execute(
        "INSERT INTO write_job (kind, label, session, status, requested_at)"
        " VALUES ('scan', 'uncommitted', ?, 'queued', ?)",
        (SESSION, STAMP),
    )

    rows = reader.execute("SELECT id FROM write_job").fetchall()

    assert rows == [(job_id,)]
