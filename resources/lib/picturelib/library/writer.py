"""The write job runner: one library write at a time, in request order (tasks T041).

PRD §7.1, research R3, R15, data-model §6.2. Every interpreter of the Kodi process (plugin,
scripts, service) runs its library writes through :func:`run_write_job`:

1. The job is queued in ``write_job`` with the current session ID.
2. Until it is the oldest waiting job and none runs, the "Waiting" window shows and the queue is
   checked again each second. Cancel (or Kodi shutting down) ends it ``cancelled``; it never runs.
   While waiting, a lock wait gives up after :data:`POLL_BUSY_TIMEOUT_SECONDS`, so another job's
   long write transaction (clean, import) cannot make the window lag; a taken lock counts as
   "not yet".
3. While the job runs, a timer writes its heartbeat to the home window property
   ``PictureLib.Job.<id>.Alive`` every :data:`HEARTBEAT_SECONDS`, never to the database. The beat
   is written before the job turns ``running`` too, so no other interpreter sees it silent.
4. The end status is committed first; only then does the heartbeat stop and its property go.
   A failure shows the FR-052 error; a success changes ``PictureLib.LibraryVersion``.
"""

from __future__ import annotations

import contextlib
import threading
import time
import traceback
from typing import Callable, NamedTuple, TypeVar

from ..kodi import log, monitor, session, ui
from ..storage import db, jobs

T = TypeVar("T")

POLL_SECONDS = 1.0
POLL_BUSY_TIMEOUT_SECONDS = 0.05
HEARTBEAT_SECONDS = 2.0
_TRY_AGAIN = 30008

# The heartbeat timer class; a module attribute so tests can run the timer by hand.
Timer = threading.Timer


class WriteJob(NamedTuple):
    """The running job, as its function sees it.

    Attributes:
        conn: The library connection the job writes through (5-second busy timeout).
        id: The job's ``write_job`` ID. A single-transaction job may call
            ``jobs.finish(conn, id, "succeeded")`` inside its own transaction, so its data and
            its end status commit together (research R3).
    """

    conn: db.Connection
    id: int


class _Heartbeat:
    """Writes a running job's heartbeat every :data:`HEARTBEAT_SECONDS`.

    The first beat is already written: :func:`_try_start` writes it just before the job starts.
    """

    def __init__(self, job_id: int) -> None:
        """Start the timer.

        Args:
            job_id: The running job.
        """
        self._job_id = job_id
        self._lock = threading.Lock()
        self._stopped = False
        with self._lock:
            self._timer = self._schedule()

    def _schedule(self) -> threading.Timer:
        """Start the timer for the next beat.

        Returns:
            The started timer.
        """
        timer = Timer(HEARTBEAT_SECONDS, self._beat)
        timer.start()
        return timer

    def _beat(self) -> None:
        """Write a beat and schedule the next one, unless stopped meanwhile (timer thread)."""
        with self._lock:
            if self._stopped:
                return
            session.write_heartbeat(self._job_id)
            self._timer = self._schedule()

    def stop(self) -> None:
        """Stop the timer, wait for its thread, then remove the beat property."""
        with self._lock:
            self._stopped = True
            timer = self._timer
        timer.cancel()
        timer.join()
        session.clear_heartbeat(self._job_id)


def run_write_job(
    kind: str, label_id: int, fn: Callable[[WriteJob], T], *, bump_version: bool = True
) -> T | None:
    """Run a write job after the jobs queued before it (see the module description).

    Args:
        kind: One of ``storage.jobs.KINDS``.
        label_id: The string ID of what the user sees for the job; also stored in the queue.
        fn: The job. It gets the running :class:`WriteJob`. An exception from it fails the job.
        bump_version: Whether a success changes ``PictureLib.LibraryVersion`` (skin widgets).

    Returns:
        What ``fn`` returned; ``None`` if the job was canceled while waiting or failed.
    """
    label = ui.tr(label_id)
    conn = db.open_library()
    try:
        job_id = _wait_for_turn(conn, kind, label, session.session_id())
        if job_id is None:
            return None
        result, error = _run(WriteJob(conn, job_id), fn)
    finally:
        conn.close()
    if error is not None:
        _report_failure(label, error)
        return None
    if bump_version:
        session.bump_library_version()
    return result


def _wait_for_turn(conn: db.Connection, kind: str, label: str, session_id: str) -> int | None:
    """Queue the job and wait, in the "Waiting" window if needed, until it is running.

    Args:
        conn: The runner's connection.
        kind: The job kind.
        label: The localized job label.
        session_id: The current session.

    Returns:
        The running job's ID, or ``None`` if the user canceled or Kodi is shutting down.
    """
    db.set_busy_timeout(conn, POLL_BUSY_TIMEOUT_SECONDS)
    try:
        job_id: int | None = None
        with contextlib.ExitStack() as stack:
            window: ui.Waiting | None = None
            while True:
                if job_id is None:
                    job_id = _try_enqueue(conn, kind, label, session_id)
                if job_id is not None and _try_start(conn, job_id, session_id):
                    return job_id
                if window is None:
                    window = stack.enter_context(ui.waiting())
                if window.cancelled() or monitor.wait(POLL_SECONDS):
                    break
        if job_id is not None:
            _cancel(conn, job_id)
        return None
    finally:
        db.set_busy_timeout(conn, db.BUSY_TIMEOUT_SECONDS)


def _try_enqueue(conn: db.Connection, kind: str, label: str, session_id: str) -> int | None:
    """Queue the job unless another connection holds the write lock.

    Args:
        conn: The runner's connection.
        kind: The job kind.
        label: The localized job label.
        session_id: The current session.

    Returns:
        The new job's ID, or ``None`` if the lock is taken.
    """
    try:
        with db.transaction(conn, immediate=True):
            return jobs.enqueue(conn, kind, label, session_id)
    except db.DatabaseBusyError:
        return None


def _try_start(conn: db.Connection, job_id: int, session_id: str) -> bool:
    """Clear dead jobs, then start the job if it is next.

    The beat is written first: once the job is ``running``, other interpreters must find it.

    Args:
        conn: The runner's connection.
        job_id: The queued job.
        session_id: The current session.

    Returns:
        Whether the job is now running; ``False`` also when the lock is taken.
    """
    session.write_heartbeat(job_id)
    jobs.reap(conn, session_id, time.time(), session.heartbeat_at)
    return jobs.try_acquire(conn, job_id, session_id)


def _cancel(conn: db.Connection, job_id: int) -> None:
    """Mark a queued job ``cancelled``, waiting each second for a taken lock to free.

    Until it is marked, the job would hold up every later job of the session. Gives up only when
    Kodi shuts down: the next session discards the row.

    Args:
        conn: The runner's connection.
        job_id: The queued job.
    """
    while True:
        try:
            with db.transaction(conn, immediate=True):
                jobs.cancel(conn, job_id)
            break
        except db.DatabaseBusyError:
            if monitor.wait(POLL_SECONDS):
                break
    session.clear_heartbeat(job_id)


def _run(job: WriteJob, fn: Callable[[WriteJob], T]) -> tuple[T | None, Exception | None]:
    """Run the job with its heartbeat, commit its end status, then stop the heartbeat.

    Args:
        job: The running job.
        fn: The job function.

    Returns:
        ``fn``'s result and ``None``, or ``None`` and the exception it raised.
    """
    heartbeat = _Heartbeat(job.id)
    try:
        try:
            result = fn(job)
        except Exception as error:
            jobs.finish(job.conn, job.id, "failed", _reason(error))
            return None, error
        jobs.finish(job.conn, job.id, "succeeded")
        return result, None
    finally:
        heartbeat.stop()


def _reason(error: Exception) -> str:
    """Describe why a job failed.

    Args:
        error: The exception.

    Returns:
        Its message, or its type name if it has none.
    """
    return str(error) or type(error).__name__


def _report_failure(label: str, error: Exception) -> None:
    """Log a failed job with its traceback and show the FR-052 error.

    Args:
        label: The localized job label.
        error: The exception.
    """
    trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    log.error(f"write job {label!r} failed:\n{trace}")
    ui.error_with_action(label, _reason(error), _TRY_AGAIN)
