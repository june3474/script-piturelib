"""Tests for the write job runner ``run_write_job`` (tasks T040, PRD §7.1, research R3, R15).

Every test uses the real library file in the fake ``addon_data`` and real SQLite connections; a
second connection (``other``) plays another interpreter of the same Kodi process. Waiting goes
through the fake ``xbmc.Monitor``: each ``waitForAbort`` moves the fake clock by its timeout and
runs the next scripted action, so no test sleeps. The heartbeat timer is a recording fake
(``timers``), fired by hand, except in the test that checks the real timer thread ends.
"""

from __future__ import annotations

import collections
import sqlite3
import threading
import time
from typing import Callable, Iterator, Sequence

import fakekodi
import pytest
from fakekodi import ProgressUpdate
from picturelib.kodi import session
from picturelib.library import writer
from picturelib.storage import db, jobs

EPOCH = 1_700_000_000.0  # 2023-11-14 22:13:20 UTC
OLD_SESSION = "8a5c3c2e-0000-4d6e-9d1a-000000000000"
CLEAN = 30611  # "Clean library", used as the job label
WAITING_REASON = "Another library task is running. This task starts when it finishes."

Action = Callable[[], object]


class Waits:
    """Stands in for time passing in ``Monitor.waitForAbort``: the fake clock moves by the timeout.

    Attributes:
        timeouts: The timeout of every wait, in order.
    """

    def __init__(self) -> None:
        """Start with no waits and no scripted actions."""
        self.timeouts: list[float] = []
        self._actions: collections.deque[Action] = collections.deque()

    def then(self, *actions: Action) -> None:
        """Script what happens during the next waits, one action per wait.

        Args:
            *actions: Run in order, one at the end of each wait.
        """
        self._actions.extend(actions)

    def __call__(self, timeout: float) -> None:
        """Record a wait, move the clock, and run the next scripted action.

        Args:
            timeout: The timeout passed to ``waitForAbort``.
        """
        self.timeouts.append(timeout)
        fakekodi.state.set_time(time.time() + timeout)
        if self._actions:
            self._actions.popleft()()


class FakeTimer:
    """Records a heartbeat timer instead of starting a thread; ``fire`` runs it.

    Attributes:
        interval: The delay the timer was created with.
        started: Whether ``start`` was called.
        cancelled: Whether ``cancel`` was called.
        joined: Whether ``join`` was called.
    """

    def __init__(self, timers: Timers, interval: float, function: Action) -> None:
        """Record a new timer.

        Args:
            timers: The test's timer record.
            interval: The delay before ``function`` would run.
            function: What the timer runs.
        """
        self._timers = timers
        self._function = function
        self.interval = interval
        self.started = self.cancelled = self.joined = False

    def start(self) -> None:
        """Note the start."""
        self.started = True

    def cancel(self) -> None:
        """Note the cancel and run the test's observer."""
        self.cancelled = True
        if self._timers.on_cancel is not None:
            self._timers.on_cancel()

    def join(self, timeout: float | None = None) -> None:
        """Note the join.

        Args:
            timeout: Ignored.
        """
        self.joined = True

    def fire(self) -> None:
        """Run the timer's function, as the timer thread would when the interval ends."""
        self._function()


class Timers:
    """Every heartbeat timer the runner created in one test.

    Attributes:
        created: The timers, in creation order.
        on_cancel: Called when a timer is canceled, to observe the moment the heartbeat stops.
    """

    def __init__(self) -> None:
        """Start with no timers."""
        self.created: list[FakeTimer] = []
        self.on_cancel: Action | None = None

    def create(self, interval: float, function: Action) -> FakeTimer:
        """Create a timer, as ``threading.Timer(interval, function)``.

        Args:
            interval: The delay.
            function: What the timer runs.

        Returns:
            The recorded timer.
        """
        timer = FakeTimer(self, interval, function)
        self.created.append(timer)
        return timer


@pytest.fixture
def waits(kodi: fakekodi.State) -> Waits:
    """Freeze the clock at :data:`EPOCH` and make monitor waits move it.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The wait record, to script actions and read the timeouts.
    """
    kodi.set_time(EPOCH)
    recorder = Waits()
    kodi.on_wait = recorder
    return recorder


@pytest.fixture
def timers(monkeypatch: pytest.MonkeyPatch) -> Timers:
    """Replace the heartbeat timer with recording fakes.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The timer record.
    """
    record = Timers()
    monkeypatch.setattr(writer, "Timer", record.create)
    return record


@pytest.fixture
def other(waits: Waits) -> Iterator[sqlite3.Connection]:
    """Open a second connection to the library, as another interpreter would.

    Args:
        waits: Freezes the clock first, so the library is created at a known time.

    Yields:
        The connection; rolled back if needed and closed after the test.
    """
    conn = db.open_library()
    yield conn
    if conn.in_transaction:
        conn.execute("ROLLBACK")
    conn.close()


def _start_other_job(conn: sqlite3.Connection, session_id: str, beat: bool = True) -> int:
    """Queue and start a job in another interpreter.

    Args:
        conn: That interpreter's connection.
        session_id: The session it runs in.
        beat: Whether it has written its heartbeat (at the current clock time).

    Returns:
        The running job's ID.
    """
    job_id = jobs.enqueue(conn, "scan", "Scan", session_id)
    assert jobs.try_acquire(conn, job_id, session_id)
    if beat:
        session.write_heartbeat(job_id)
    return job_id


def _finish_other_job(conn: sqlite3.Connection, job_id: int) -> None:
    """End another interpreter's job as its runner does.

    Args:
        conn: That interpreter's connection.
        job_id: The job.
    """
    jobs.finish(conn, job_id, "succeeded")
    session.clear_heartbeat(job_id)


def _rows(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """Read every job.

    Args:
        conn: Any connection to the library.

    Returns:
        ``(kind, label, session, status, error)`` per job, in request order.
    """
    return conn.execute(
        "SELECT kind, label, session, status, error FROM write_job ORDER BY id"
    ).fetchall()


def _status(conn: sqlite3.Connection, job_id: int) -> object:
    """Read a job's status.

    Args:
        conn: Any connection to the library.
        job_id: The job.

    Returns:
        The status.
    """
    return conn.execute("SELECT status FROM write_job WHERE id = ?", (job_id,)).fetchone()[0]


def _last_job_id(conn: sqlite3.Connection) -> int:
    """Find the newest job.

    Args:
        conn: Any connection to the library.

    Returns:
        Its ID.
    """
    job_id: int = conn.execute("SELECT max(id) FROM write_job").fetchone()[0]
    return job_id


def _cancel_on_check(n: int) -> Callable[[Sequence[ProgressUpdate]], bool]:
    """Make a cancel rule: the user presses cancel just before the ``n``-th check.

    Args:
        n: The first ``iscanceled`` call that sees the cancel (1-based).

    Returns:
        The rule for ``fakekodi.state.cancel_progress_when``.
    """
    checks: list[int] = []

    def rule(updates: Sequence[ProgressUpdate]) -> bool:
        """Count the checks.

        Args:
            updates: The dialog's updates (unused).

        Returns:
            Whether this is the ``n``-th check or later.
        """
        checks.append(1)
        return len(checks) >= n

    return rule


def _add_album(conn: sqlite3.Connection, name: str) -> None:
    """Add a standard album with public ID ``u-1``.

    Args:
        conn: A connection to the library.
        name: The album name.
    """
    conn.execute(
        "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
        " VALUES ('u-1', 'standard', ?, ?, '2023-11-14 22:13:20', '2023-11-14 22:13:20')",
        (name, name),
    )


def _library_version() -> str:
    """Read ``PictureLib.LibraryVersion``.

    Returns:
        Its value.
    """
    return session.get_home_property("PictureLib.LibraryVersion")


# --- free queue -------------------------------------------------------------------------------


@pytest.mark.usefixtures("timers")
def test_free_queue_runs_job_at_once_without_waiting_window(
    kodi: fakekodi.State, waits: Waits
) -> None:
    """With nothing queued or running, the job runs at once and its result is returned.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
    """
    result = writer.run_write_job("clean", CLEAN, lambda job: "done")

    assert result == "done"
    assert kodi.progress == []
    assert waits.timeouts == []


@pytest.mark.usefixtures("timers")
def test_job_is_running_while_its_function_runs_and_succeeded_after(
    other: sqlite3.Connection,
) -> None:
    """The function runs while its row is ``running``; a normal return makes it ``succeeded``.

    Args:
        other: Another interpreter's connection.
    """
    seen: list[object] = []

    def job(running: writer.WriteJob) -> None:
        """Note the job's status as another interpreter sees it.

        Args:
            running: The running job.
        """
        seen.append(_status(other, running.id))

    writer.run_write_job("clean", CLEAN, job)

    assert seen == ["running"]
    assert _status(other, _last_job_id(other)) == "succeeded"


@pytest.mark.usefixtures("timers")
def test_job_row_records_kind_localized_label_and_session(other: sqlite3.Connection) -> None:
    """The queued row has the kind, the label from ``strings.po``, and the current session.

    Args:
        other: Another interpreter's connection.
    """
    writer.run_write_job("clean", CLEAN, lambda job: None)

    assert _rows(other) == [("clean", "Clean library", session.session_id(), "succeeded", None)]


@pytest.mark.usefixtures("timers")
def test_job_writes_through_the_connection_it_is_given(other: sqlite3.Connection) -> None:
    """The function's writes on ``job.conn`` reach the library.

    Args:
        other: Another interpreter's connection.
    """

    def job(running: writer.WriteJob) -> None:
        """Rename an album.

        Args:
            running: The running job.
        """
        _add_album(running.conn, "가족 여행")

    writer.run_write_job("album_edit", CLEAN, job)

    name = other.execute("SELECT name FROM album WHERE public_id = 'u-1'").fetchone()
    assert name == ("가족 여행",)


@pytest.mark.usefixtures("timers", "waits")
def test_job_writes_wait_for_a_briefly_taken_lock() -> None:
    """The job's connection waits for locks as usual; the short polling wait is undone.

    Another interpreter holds the write lock for 0.2 s (longer than the polling wait, far less
    than the 5-second library wait) just as the job writes.
    """
    held, released = threading.Event(), threading.Event()

    def hold_lock_briefly() -> None:
        """Take the write lock in another connection and free it after 0.2 s."""
        holder = db.open_library()
        holder.execute("BEGIN IMMEDIATE")
        held.set()
        time.sleep(0.2)
        holder.execute("ROLLBACK")
        holder.close()
        released.set()

    def job(running: writer.WriteJob) -> None:
        """Write while the other connection holds the lock.

        Args:
            running: The running job.
        """
        thread = threading.Thread(target=hold_lock_briefly)
        thread.start()
        assert held.wait(timeout=5)
        try:
            _add_album(running.conn, "가족 여행")
        finally:
            thread.join(timeout=5)

    writer.run_write_job("album_edit", CLEAN, job)

    assert released.is_set()
    conn = db.open_library()
    assert conn.execute("SELECT name FROM album WHERE public_id = 'u-1'").fetchone() == (
        "가족 여행",
    )
    conn.close()


# --- waiting ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("timers")
def test_queued_job_shows_waiting_window_and_checks_again_each_second(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """Behind a running job, the "Waiting" window shows and the queue is checked each second.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    first = _start_other_job(other, session.session_id())
    waits.then(lambda: None, lambda: None, lambda: _finish_other_job(other, first))
    seen: list[object] = []

    writer.run_write_job("clean", CLEAN, lambda job: seen.append(_status(other, first)))

    assert waits.timeouts == [1.0, 1.0, 1.0]
    assert seen == ["succeeded"]
    (window,) = kodi.progress
    assert window.heading == "Waiting"
    assert window.updates[-1].message == WAITING_REASON
    assert window.closed


@pytest.mark.usefixtures("timers")
def test_cancel_in_waiting_window_never_runs_job_and_cancels_it(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """Cancel while waiting: the function never runs and the job ends ``cancelled``.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    _start_other_job(other, session.session_id())
    kodi.cancel_progress_when = _cancel_on_check(1)
    ran: list[int] = []

    result = writer.run_write_job("clean", CLEAN, lambda job: ran.append(job.id))

    assert (result, ran) == (None, [])
    waiting = _last_job_id(other)
    assert _status(other, waiting) == "cancelled"
    assert session.heartbeat_at(waiting) is None
    assert [r.closed for r in kodi.progress] == [True]


@pytest.mark.usefixtures("timers")
def test_cancel_in_waiting_window_keeps_library_version(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """A canceled job changed nothing, so ``PictureLib.LibraryVersion`` stays.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    _start_other_job(other, session.session_id())
    session.set_home_property("PictureLib.LibraryVersion", "before")
    kodi.cancel_progress_when = _cancel_on_check(1)

    writer.run_write_job("clean", CLEAN, lambda job: None)

    assert _library_version() == "before"


@pytest.mark.usefixtures("timers")
def test_kodi_shutdown_while_waiting_cancels_job(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """When Kodi starts shutting down during the wait, the job is canceled and never runs.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    _start_other_job(other, session.session_id())
    waits.then(lambda: setattr(kodi, "abort_requested", True))
    ran: list[int] = []

    writer.run_write_job("clean", CLEAN, lambda job: ran.append(job.id))

    assert ran == []
    assert waits.timeouts == [1.0]
    assert _status(other, _last_job_id(other)) == "cancelled"


@pytest.mark.usefixtures("timers")
def test_cancel_takes_effect_at_once_while_another_job_holds_the_write_lock(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """A long write transaction elsewhere does not make the waiting loop or cancel lag.

    Each queue check gives up on a taken lock in milliseconds instead of the 5 s busy timeout.
    The window closes on the check that sees the cancel; the ``cancelled`` mark is written when
    the lock frees.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    _start_other_job(other, session.session_id())
    kodi.cancel_progress_when = _cancel_on_check(2)
    closed_at_release: list[bool] = []

    def release() -> None:
        """Note whether the window is closed, then end the long transaction."""
        closed_at_release.append(kodi.progress[0].closed)
        other.execute("ROLLBACK")

    waits.then(lambda: other.execute("BEGIN IMMEDIATE"), release)
    ran: list[int] = []
    started = time.monotonic()

    writer.run_write_job("clean", CLEAN, lambda job: ran.append(job.id))

    assert time.monotonic() - started < 1.0
    assert waits.timeouts == [1.0, 1.0]
    assert closed_at_release == [True]
    assert ran == []
    assert _status(other, _last_job_id(other)) == "cancelled"


@pytest.mark.usefixtures("timers")
def test_request_during_a_long_write_transaction_waits_and_then_runs(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """If the job cannot even be queued yet (lock taken), it waits in the window, then runs.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    other.execute("BEGIN IMMEDIATE")
    waits.then(lambda: other.execute("ROLLBACK"))
    started = time.monotonic()

    result = writer.run_write_job("clean", CLEAN, lambda job: "done")

    assert time.monotonic() - started < 1.0
    assert result == "done"
    assert waits.timeouts == [1.0]
    assert [r.heading for r in kodi.progress] == ["Waiting"]
    assert [row[3] for row in _rows(other)] == ["succeeded"]


@pytest.mark.usefixtures("timers")
def test_cancel_before_the_job_could_be_queued_leaves_no_job(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """Canceled while the lock kept it from being queued: nothing to mark, nothing more to wait.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    other.execute("BEGIN IMMEDIATE")
    kodi.cancel_progress_when = _cancel_on_check(1)
    waits.then(lambda: other.execute("ROLLBACK"))
    ran: list[int] = []

    result = writer.run_write_job("clean", CLEAN, lambda job: ran.append(job.id))

    assert (result, ran) == (None, [])
    assert waits.timeouts == []
    other.execute("ROLLBACK")
    assert _rows(other) == []


@pytest.mark.usefixtures("timers")
def test_kodi_shutdown_while_the_cancel_waits_for_the_lock_gives_up(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """If Kodi shuts down before the ``cancelled`` mark can be written, the runner stops trying.

    The row stays ``queued``; the next Kodi session discards it (research R3 step 4).

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: Another interpreter's connection.
    """
    _start_other_job(other, session.session_id())
    kodi.cancel_progress_when = _cancel_on_check(2)
    waits.then(
        lambda: other.execute("BEGIN IMMEDIATE"),
        lambda: setattr(kodi, "abort_requested", True),
    )
    ran: list[int] = []

    writer.run_write_job("clean", CLEAN, lambda job: ran.append(job.id))

    assert ran == []
    assert waits.timeouts == [1.0, 1.0]
    other.execute("ROLLBACK")
    waiting = _last_job_id(other)
    assert _status(other, waiting) == "queued"
    assert session.heartbeat_at(waiting) is None


@pytest.mark.parametrize(("age", "waited"), [(29.0, True), (31.0, False)])
@pytest.mark.usefixtures("timers")
def test_running_job_with_stale_heartbeat_is_failed_and_does_not_block(
    kodi: fakekodi.State, other: sqlite3.Connection, age: float, waited: bool
) -> None:
    """A running job whose heartbeat is over 30 s old is failed; a newer one makes the job wait.

    Args:
        kodi: The fake Kodi state.
        other: Another interpreter's connection.
        age: Seconds since the running job's last heartbeat.
        waited: Whether the new job had to wait.
    """
    first = _start_other_job(other, session.session_id())
    kodi.set_time(EPOCH + age)
    kodi.cancel_progress_when = _cancel_on_check(1)

    writer.run_write_job("clean", CLEAN, lambda job: None)

    assert bool(kodi.progress) is waited
    assert _status(other, first) == ("running" if waited else "failed")


@pytest.mark.usefixtures("timers")
def test_running_job_of_a_previous_kodi_session_does_not_block(
    kodi: fakekodi.State, other: sqlite3.Connection
) -> None:
    """A job left ``running`` by an earlier Kodi run is discarded; the new job runs at once.

    Args:
        kodi: The fake Kodi state.
        other: Another interpreter's connection.
    """
    first = _start_other_job(other, OLD_SESSION)

    result = writer.run_write_job("clean", CLEAN, lambda job: "done")

    assert result == "done"
    assert kodi.progress == []
    assert _status(other, first) == "discarded"


@pytest.mark.usefixtures("timers")
def test_waiting_job_whose_interpreter_died_stops_blocking_after_30_seconds(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection
) -> None:
    """A waiter that died without cancelling (its beats stop) is discarded; the new job runs.

    Without that, every later job of the Kodi session would wait until Kodi restarts. The cancel
    on the 60th check only ends the test if the job never gets its turn.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: The dead waiter's connection.
    """
    dead = jobs.enqueue(other, "scan", "죽은 대기 작업", session.session_id())
    session.write_heartbeat(dead)  # its last beat, now
    kodi.cancel_progress_when = _cancel_on_check(60)

    result = writer.run_write_job("clean", CLEAN, lambda job: "done")

    assert result == "done"
    assert waits.timeouts == [1.0] * 31
    assert _status(other, dead) == "discarded"
    assert _status(other, _last_job_id(other)) == "succeeded"


@pytest.mark.usefixtures("timers")
def test_waiting_job_that_died_before_its_first_beat_does_not_block(
    kodi: fakekodi.State, other: sqlite3.Connection
) -> None:
    """A waiting job queued over 30 s ago that never beat is discarded; the new job runs at once.

    Args:
        kodi: The fake Kodi state.
        other: The dead waiter's connection.
    """
    dead = jobs.enqueue(other, "scan", "죽은 대기 작업", session.session_id())
    kodi.set_time(EPOCH + 31)
    kodi.cancel_progress_when = _cancel_on_check(1)

    result = writer.run_write_job("clean", CLEAN, lambda job: "done")

    assert result == "done"
    assert kodi.progress == []
    assert _status(other, dead) == "discarded"


@pytest.mark.parametrize("ahead", ["queued", "running"])
@pytest.mark.usefixtures("timers")
def test_job_ahead_that_keeps_beating_blocks_for_as_long_as_it_takes(
    kodi: fakekodi.State, waits: Waits, other: sqlite3.Connection, ahead: str
) -> None:
    """A live older job, waiting or running, holds the new job back well past 30 s.

    Its interpreter beats every second while the new job waits; the user cancels after 39 s.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
        other: The older job's connection.
        ahead: The older job's status.
    """
    sid = session.session_id()
    if ahead == "running":
        first = _start_other_job(other, sid)
    else:
        first = jobs.enqueue(other, "scan", "먼저 온 작업", sid)
        session.write_heartbeat(first)
    waits.then(*[lambda: session.write_heartbeat(first)] * 39)
    kodi.cancel_progress_when = _cancel_on_check(40)
    ran: list[int] = []

    result = writer.run_write_job("clean", CLEAN, lambda job: ran.append(job.id))

    assert (result, ran) == (None, [])
    assert waits.timeouts == [1.0] * 39
    assert _status(other, first) == ahead
    assert _status(other, _last_job_id(other)) == "cancelled"


@pytest.mark.usefixtures("timers")
def test_second_request_in_the_same_process_runs_after_the_first(
    kodi: fakekodi.State, waits: Waits
) -> None:
    """Two interpreters (threads here) ask at once: the second job runs after the first ends.

    Args:
        kodi: The fake Kodi state.
        waits: The wait record.
    """
    order: list[str] = []
    first_started, release_first = threading.Event(), threading.Event()

    def first_job(job: writer.WriteJob) -> None:
        """Start, then hold the queue until released.

        Args:
            job: The running job.
        """
        order.append("first started")
        first_started.set()
        assert release_first.wait(timeout=5)
        order.append("first done")

    thread = threading.Thread(target=writer.run_write_job, args=("scan", CLEAN, first_job))
    thread.start()
    assert first_started.wait(timeout=5)

    def let_first_finish() -> None:
        """Release the first job and wait until its runner has returned."""
        release_first.set()
        thread.join(timeout=5)

    waits.then(let_first_finish)

    writer.run_write_job("clean", CLEAN, lambda job: order.append("second"))

    assert not thread.is_alive()
    assert order == ["first started", "first done", "second"]
    assert [r.heading for r in kodi.progress] == ["Waiting"]


# --- heartbeat --------------------------------------------------------------------------------


def test_reaper_checking_right_after_the_job_starts_does_not_fail_it(
    monkeypatch: pytest.MonkeyPatch, timers: Timers, other: sqlite3.Connection
) -> None:
    """The heartbeat exists before the job turns ``running``, so no reaper sees it silent.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        timers: The heartbeat timer record.
        other: Another interpreter's connection.
    """
    real_try_acquire = jobs.try_acquire
    seen: list[object] = []

    def try_acquire_then_reap(conn: sqlite3.Connection, job_id: int, session_id: str) -> bool:
        """Start the job, then let another interpreter look for dead jobs at once.

        Args:
            conn: The runner's connection.
            job_id: The job.
            session_id: The session.

        Returns:
            Whether the job started.
        """
        started = real_try_acquire(conn, job_id, session_id)
        if started:
            jobs.reap(other, session_id, time.time(), session.heartbeat_at)
            seen.append(_status(other, job_id))
        return started

    monkeypatch.setattr(jobs, "try_acquire", try_acquire_then_reap)

    writer.run_write_job("clean", CLEAN, lambda job: None)

    assert seen == ["running"]
    assert _status(other, _last_job_id(other)) == "succeeded"


def test_heartbeat_is_refreshed_every_two_seconds_while_running(
    kodi: fakekodi.State, timers: Timers, waits: Waits
) -> None:
    """While the job runs, a 2-second timer writes the clock time to its home property.

    Args:
        kodi: The fake Kodi state.
        timers: The heartbeat timer record.
        waits: Freezes the clock at :data:`EPOCH`.
    """
    beats: list[float | None] = []

    def job(running: writer.WriteJob) -> None:
        """Let two timer periods pass, noting the heartbeat each time.

        Args:
            running: The running job.
        """
        beats.append(session.heartbeat_at(running.id))
        for period in (1, 2):
            kodi.set_time(EPOCH + 2 * period)
            timers.created[-1].fire()
            beats.append(session.heartbeat_at(running.id))

    writer.run_write_job("clean", CLEAN, job)

    assert beats == [EPOCH, EPOCH + 2, EPOCH + 4]
    assert [(t.interval, t.started) for t in timers.created] == [(2.0, True)] * 3


@pytest.mark.parametrize(("fails", "status"), [(False, "succeeded"), (True, "failed")])
def test_heartbeat_stops_after_finish_commits_then_its_property_is_cleared(
    timers: Timers, other: sqlite3.Connection, fails: bool, status: str
) -> None:
    """The timer stops only once the end status is committed; then the property goes away.

    Args:
        timers: The heartbeat timer record.
        other: Another interpreter's connection.
        fails: Whether the job raises.
        status: The status it ends with.
    """
    at_stop: list[tuple[object, bool]] = []

    def observe() -> None:
        """Note what other interpreters see when the timer stops."""
        job_id = _last_job_id(other)
        at_stop.append((_status(other, job_id), session.heartbeat_at(job_id) is not None))

    timers.on_cancel = observe

    def job(running: writer.WriteJob) -> None:
        """Do nothing, or fail.

        Args:
            running: The running job.

        Raises:
            RuntimeError: If the test wants a failure.
        """
        if fails:
            raise RuntimeError("disk full")

    writer.run_write_job("clean", CLEAN, job)

    assert at_stop == [(status, True)]
    assert timers.created[-1].joined
    assert session.heartbeat_at(_last_job_id(other)) is None


def test_timer_firing_after_the_job_ended_writes_no_heartbeat(
    timers: Timers, other: sqlite3.Connection
) -> None:
    """A timer callback that was already due when the job ended does not bring the beat back.

    Args:
        timers: The heartbeat timer record.
        other: Another interpreter's connection.
    """
    writer.run_write_job("clean", CLEAN, lambda job: None)

    timers.created[-1].fire()

    assert session.heartbeat_at(_last_job_id(other)) is None
    assert len(timers.created) == 1


def test_heartbeat_is_cleared_when_kodi_stops_the_job(
    timers: Timers, other: sqlite3.Connection
) -> None:
    """If Kodi stops the script (``SystemExit``), the timer ends and the beat is removed.

    Then other interpreters see the job as dead at once instead of waiting 30 s.

    Args:
        timers: The heartbeat timer record.
        other: Another interpreter's connection.
    """

    def job(running: writer.WriteJob) -> None:
        """Be stopped by Kodi.

        Args:
            running: The running job.

        Raises:
            SystemExit: Always.
        """
        raise SystemExit

    with pytest.raises(SystemExit):
        writer.run_write_job("clean", CLEAN, job)

    assert [(t.cancelled, t.joined) for t in timers.created] == [(True, True)]
    assert session.heartbeat_at(_last_job_id(other)) is None


@pytest.mark.usefixtures("waits")
def test_real_heartbeat_timer_thread_is_gone_after_the_job(other: sqlite3.Connection) -> None:
    """With the real ``threading.Timer``, no timer thread is left once the runner returns.

    Args:
        other: Another interpreter's connection.
    """
    before = set(threading.enumerate())

    writer.run_write_job("clean", CLEAN, lambda job: None)

    assert set(threading.enumerate()) - before == set()
    assert session.heartbeat_at(_last_job_id(other)) is None


# --- failure ----------------------------------------------------------------------------------


def _fail(reason: str) -> Callable[[writer.WriteJob], None]:
    """Make a job function that raises.

    Args:
        reason: The exception message.

    Returns:
        The function.
    """

    def job(running: writer.WriteJob) -> None:
        """Fail.

        Args:
            running: The running job.

        Raises:
            OSError: Always.
        """
        raise OSError(reason)

    return job


@pytest.mark.usefixtures("timers")
def test_failing_job_is_failed_with_its_reason_in_korean_without_credentials(
    other: sqlite3.Connection,
) -> None:
    """An exception ends the job ``failed``; its reason is stored intact but credentials hidden.

    Args:
        other: Another interpreter's connection.
    """
    result = writer.run_write_job(
        "clean", CLEAN, _fail("smb://user:pw@nas/사진 폴더를 읽을 수 없음")
    )

    assert result is None
    assert _rows(other)[-1][3:] == ("failed", "smb://<CRED>@nas/사진 폴더를 읽을 수 없음")


@pytest.mark.usefixtures("timers")
def test_failing_job_shows_what_failed_why_and_what_to_do(
    kodi: fakekodi.State, other: sqlite3.Connection
) -> None:
    """The user sees the FR-052 error: the job, the reason (credentials hidden), and retry.

    Args:
        kodi: The fake Kodi state.
        other: Another interpreter's connection.
    """
    writer.run_write_job("clean", CLEAN, _fail("smb://user:pw@nas/사진 폴더를 읽을 수 없음"))

    (call,) = kodi.dialog_calls
    assert (call.method, call.args["heading"], call.args["message"]) == (
        "ok",
        "Error",
        "Clean library failed: smb://<CRED>@nas/사진 폴더를 읽을 수 없음. Try again.",
    )


@pytest.mark.usefixtures("timers")
def test_failure_without_a_message_names_the_error_type(
    kodi: fakekodi.State, other: sqlite3.Connection
) -> None:
    """An exception without text still gives the user and the job row a reason.

    Args:
        kodi: The fake Kodi state.
        other: Another interpreter's connection.
    """
    writer.run_write_job("clean", CLEAN, _fail(""))

    assert kodi.dialog_calls[0].args["message"] == "Clean library failed: OSError. Try again."
    assert _rows(other)[-1][3:] == ("failed", "OSError")


@pytest.mark.usefixtures("timers")
def test_failure_is_logged_with_its_traceback_without_credentials(
    kodi: fakekodi.State, other: sqlite3.Connection
) -> None:
    """The log gets the error and where it happened; credentials stay hidden.

    Args:
        kodi: The fake Kodi state.
        other: Another interpreter's connection.
    """
    writer.run_write_job("clean", CLEAN, _fail("smb://user:pw@nas/x"))

    text = "\n".join(message for message, _ in kodi.log)
    assert "Traceback" in text
    assert "OSError: smb://<CRED>@nas/x" in text
    assert "user:pw" not in text


@pytest.mark.usefixtures("timers")
def test_failing_job_keeps_library_version(other: sqlite3.Connection) -> None:
    """A failed job does not signal a library change.

    Args:
        other: Another interpreter's connection.
    """
    session.set_home_property("PictureLib.LibraryVersion", "before")

    writer.run_write_job("clean", CLEAN, _fail("disk full"))

    assert _library_version() == "before"


# --- library version --------------------------------------------------------------------------


@pytest.mark.usefixtures("timers", "waits")
def test_successful_job_changes_library_version() -> None:
    """A success sets ``PictureLib.LibraryVersion`` to a new value for skin widgets."""
    session.set_home_property("PictureLib.LibraryVersion", "before")

    writer.run_write_job("clean", CLEAN, lambda job: None)

    assert _library_version() not in ("", "before")


@pytest.mark.usefixtures("timers", "waits")
def test_job_without_version_bump_keeps_library_version() -> None:
    """``bump_version=False`` leaves ``PictureLib.LibraryVersion`` alone on success."""
    session.set_home_property("PictureLib.LibraryVersion", "before")

    writer.run_write_job("clean", CLEAN, lambda job: None, bump_version=False)

    assert _library_version() == "before"


@pytest.mark.usefixtures("timers")
def test_job_may_commit_its_end_status_in_its_own_transaction(other: sqlite3.Connection) -> None:
    """A single-transaction job can mark itself ``succeeded`` with its data (research R3).

    Args:
        other: Another interpreter's connection.
    """
    session.set_home_property("PictureLib.LibraryVersion", "before")

    def job(running: writer.WriteJob) -> str:
        """Change data and end the job in one transaction.

        Args:
            running: The running job.

        Returns:
            A result.
        """
        with db.transaction(running.conn):
            _add_album(running.conn, "Holiday")
            jobs.finish(running.conn, running.id, "succeeded")
        return "cleaned"

    result = writer.run_write_job("clean", CLEAN, job)

    assert result == "cleaned"
    assert [row[3] for row in _rows(other)] == ["succeeded"]
    assert other.execute("SELECT name FROM album WHERE public_id = 'u-1'").fetchone() == (
        "Holiday",
    )
    assert _library_version() != "before"
