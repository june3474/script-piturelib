"""The write job queue in the ``write_job`` table (research R3, data-model §6.2, PRD §7.1).

Write jobs run one at a time across every interpreter of the Kodi process, in request order.
Liveness of a running or waiting job is a heartbeat in the home window property
``PictureLib.Job.<id>.Alive``, not in the database: :func:`reap` receives a reader for it from the
caller, so this module does not depend on the ``kodi`` layer.

Rows of another Kodi session (an earlier run of Kodi) are dead: they never hold up this session,
and :func:`reap` marks them ``discarded``. In this session, :func:`reap` marks a running job
``failed`` when its heartbeat is missing or over :data:`STALE_SECONDS` old, and a waiting job
``discarded`` when its heartbeat (or, before its first beat, its ``requested_at``) is over
:data:`STALE_SECONDS` old: its interpreter died without cancelling it.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Optional

from ..domain import times
from ..domain.redact import redact
from . import db

KINDS = (
    "scan",
    "add",
    "remove",
    "clean",
    "auto_update",
    "album_edit",
    "album_delete",
    "import",
    "exclusion_edit",
)
STALE_SECONDS = 30
KEEP_ENDED = 100

AliveAt = Callable[[int], Optional[float]]


def enqueue(conn: sqlite3.Connection, kind: str, label: str, session: str) -> int:
    """Add a job to the end of the queue.

    Args:
        conn: A connection to the library.
        kind: One of :data:`KINDS`.
        label: What the user sees for the job (already localized).
        session: The current Kodi session ID.

    Returns:
        The job ID; IDs grow in request order.

    Raises:
        ValueError: If ``kind`` is not a write job kind.
    """
    if kind not in KINDS:
        raise ValueError(f"not a write job kind: {kind!r}")
    cursor = conn.execute(
        "INSERT INTO write_job (kind, label, session, status, requested_at)"
        " VALUES (?, ?, ?, 'queued', ?)",
        (kind, label, session, times.now_local()),
    )
    return int(cursor.lastrowid or 0)


def try_acquire(conn: sqlite3.Connection, job_id: int, session: str) -> bool:
    """Start the job if it is the oldest waiting job of its session and none is running.

    The check and the change run under ``BEGIN IMMEDIATE``, so two interpreters cannot both start.

    Args:
        conn: A connection to the library, not in a transaction.
        job_id: The waiting job.
        session: The current Kodi session ID.

    Returns:
        Whether the job is now ``running``. ``False`` also when the write lock is taken.
    """
    try:
        with db.transaction(conn, immediate=True):
            is_next = conn.execute(
                "SELECT (SELECT min(id) FROM write_job WHERE status = 'queued' AND session = ?) = ?"
                " AND NOT EXISTS"
                " (SELECT 1 FROM write_job WHERE status = 'running' AND session = ?)",
                (session, job_id, session),
            ).fetchone()[0]
            if not is_next:
                return False
            conn.execute(
                "UPDATE write_job SET status = 'running', started_at = ? WHERE id = ?",
                (times.now_local(), job_id),
            )
    except db.DatabaseBusyError:
        return False
    return True


def finish(conn: sqlite3.Connection, job_id: int, status: str, error: str | None = None) -> bool:
    """End a running job, then keep only the newest :data:`KEEP_ENDED` ended jobs.

    Opens no transaction of its own: a single-transaction job calls it inside its own transaction,
    so its result and ``succeeded`` commit together (research R3).

    Args:
        conn: A connection to the library.
        job_id: The running job.
        status: ``"succeeded"`` or ``"failed"``.
        error: The failure reason; credentials in it are redacted before it is stored.

    Returns:
        Whether the job was running and is now ended.

    Raises:
        ValueError: If ``status`` is not an end result.
    """
    if status not in ("succeeded", "failed"):
        raise ValueError(f"not an end result: {status!r}")
    cursor = conn.execute(
        "UPDATE write_job SET status = ?, finished_at = ?, error = ?"
        " WHERE id = ? AND status = 'running'",
        (status, times.now_local(), None if error is None else redact(error), job_id),
    )
    prune(conn, KEEP_ENDED)
    return cursor.rowcount == 1


def cancel(conn: sqlite3.Connection, job_id: int) -> bool:
    """Cancel a waiting job.

    Args:
        conn: A connection to the library.
        job_id: The job.

    Returns:
        Whether the job was waiting and is now ``cancelled``; a started job is not cancelled.
    """
    cursor = conn.execute(
        "UPDATE write_job SET status = 'cancelled', finished_at = ?"
        " WHERE id = ? AND status = 'queued'",
        (times.now_local(), job_id),
    )
    return cursor.rowcount == 1


def reap(conn: sqlite3.Connection, session: str, now: float, alive_at: AliveAt) -> None:
    """Clear dead jobs: silent running jobs fail; other sessions' and silent waiting jobs go.

    "Go" is ``discarded``; "silent" is defined in the module description.

    Heartbeats are read only after the write lock is held: a job that kept beating, or ended,
    while this call waited for the lock is not failed (specs-review H-02).

    Args:
        conn: A connection to the library, not in a transaction.
        session: The current Kodi session ID.
        now: The current time, epoch seconds.
        alive_at: Gives a job's last heartbeat (epoch seconds), or ``None`` if it has none.
    """
    ended = times.format_local(now)
    try:
        with db.transaction(conn, immediate=True):
            conn.execute(
                "UPDATE write_job SET status = 'discarded', finished_at = ?"
                " WHERE status IN ('queued', 'running') AND session <> ?",
                (ended, session),
            )
            _fail_silent_running(conn, session, now, ended, alive_at)
            _discard_silent_waiting(conn, session, now, ended, alive_at)
    except db.DatabaseBusyError:
        return


def _fail_silent_running(
    conn: sqlite3.Connection, session: str, now: float, ended: str, alive_at: AliveAt
) -> None:
    """Mark the session's running jobs ``failed`` if they have no fresh heartbeat.

    Args:
        conn: A connection to the library, in :func:`reap`'s transaction.
        session: The current Kodi session ID.
        now: The current time, epoch seconds.
        ended: ``now`` as stored local time.
        alive_at: Gives a job's last heartbeat, or ``None`` if it has none.
    """
    running = conn.execute(
        "SELECT id FROM write_job WHERE status = 'running' AND session = ?", (session,)
    ).fetchall()
    for (job_id,) in running:
        if _is_stale(alive_at(job_id), now):
            conn.execute(
                "UPDATE write_job SET status = 'failed', finished_at = ? WHERE id = ?",
                (ended, job_id),
            )


def _discard_silent_waiting(
    conn: sqlite3.Connection, session: str, now: float, ended: str, alive_at: AliveAt
) -> None:
    """Mark the session's waiting jobs ``discarded`` if their waiter went silent.

    A waiter beats on every poll. Before its first beat, the request time stands in for it, so a
    job queued a moment ago is not discarded.

    Args:
        conn: A connection to the library, in :func:`reap`'s transaction.
        session: The current Kodi session ID.
        now: The current time, epoch seconds.
        ended: ``now`` as stored local time.
        alive_at: Gives a job's last heartbeat, or ``None`` if it has none.
    """
    waiting = conn.execute(
        "SELECT id, requested_at FROM write_job WHERE status = 'queued' AND session = ?",
        (session,),
    ).fetchall()
    for job_id, requested_at in waiting:
        last_beat = alive_at(job_id)
        if last_beat is None:
            last_beat = times.parse_local(requested_at)
        if _is_stale(last_beat, now):
            conn.execute(
                "UPDATE write_job SET status = 'discarded', finished_at = ? WHERE id = ?",
                (ended, job_id),
            )


def _is_stale(last_beat: float | None, now: float) -> bool:
    """Tell whether a running job has stopped beating.

    Args:
        last_beat: The last heartbeat, or ``None`` if there is none.
        now: The current time.

    Returns:
        Whether there is no heartbeat, or the last is more than :data:`STALE_SECONDS` old.
    """
    return last_beat is None or now - last_beat > STALE_SECONDS


def prune(conn: sqlite3.Connection, keep: int) -> None:
    """Delete ended jobs but the newest ``keep`` (by request order); waiting and running stay.

    Args:
        conn: A connection to the library.
        keep: How many ended jobs to keep.
    """
    conn.execute(
        "DELETE FROM write_job WHERE status NOT IN ('queued', 'running') AND id NOT IN"
        " (SELECT id FROM write_job WHERE status NOT IN ('queued', 'running')"
        " ORDER BY id DESC LIMIT ?)",
        (keep,),
    )


def position_in_queue(conn: sqlite3.Connection, job_id: int) -> int:
    """Count the jobs of the same session ahead of a job: the running one and older waiting ones.

    Args:
        conn: A connection to the library.
        job_id: The job.

    Returns:
        How many jobs run before it; 0 when it is next.
    """
    count: int = conn.execute(
        "SELECT count(*) FROM write_job AS ahead JOIN write_job AS job ON job.id = ?"
        " WHERE ahead.session = job.session AND ahead.id < job.id"
        " AND ahead.status IN ('queued', 'running')",
        (job_id,),
    ).fetchone()[0]
    return count
