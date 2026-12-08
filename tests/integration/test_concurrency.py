"""End-to-end write queue scenarios with the real scan, album save and lookup (tasks T126).

PRD §7.1, spec AC 11, FR-003, FR-004, FR-005, research R3. The scan is the real ``library.scan``
over the files of a fake Source, in batches of 2 here. The album save is the real one the album
manager's Save runs (``StandardManagerWindow._save``), driven through the manager window with
scripted input. The lookup is the real ``default.py`` entry with a ``/v1/`` URL. The library is
the real SQLite file of the fake ``addon_data``.

Another interpreter's request runs from inside the scan: a hook in the fake ``xbmcvfs.File``
fires as the scan opens a chosen file to read it, so the scan is held between two batches with
its job ``running``. Where the scan must go on while the other request waits, the scan runs in
a thread held on an event, as ``test_writer.py`` does. Kodi stopping an interpreter is
``SystemExit`` raised in it, as in ``test_writer.py``; a Kodi restart is the home window
properties vanishing, the session ID among them. The heartbeat timer never fires: beats come only
from the runner itself. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Sequence, cast

import fakekodi
import pytest
import xbmcgui
import xbmcvfs
from fakekodi import ProgressUpdate, Source, WindowEvent
from picturelib import entry
from picturelib.domain.albums import Member, Picture
from picturelib.kodi import session
from picturelib.library import scan as scan_module
from picturelib.library import writer
from picturelib.library.scan import ScanResult, scan
from picturelib.storage import albums as album_repo
from picturelib.storage import db, pictures, readmodels
from picturelib.ui import common, standard_manager

from integration.library_builder import add, record

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
AT_EPOCH = "2023-11-14 22:13:20"
ONE_SECOND_LATER = "2023-11-14 22:13:21"
# The scanned Source's files, in listing order: batches (a, b), (c, d), (e, f), (g).
SCANNED = ["a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg", "f.jpg", "g.jpg"]
ALBUM_NAME = "가족 여행"  # "family trip"
BUSAN, SEOUL = "부산.jpg", "서울.jpg"  # 부 (U+BD80) lists before 서 (U+C11C)
XML_NAME = "script-picturelib-standard.xml"
XML = Path(__file__).resolve().parents[2] / "resources" / "skins" / "Default" / "1080i" / XML_NAME
FAKE_CONTROLS: dict[str, type[xbmcgui.Control]] = {
    "list": xbmcgui.ControlList,
    "button": xbmcgui.ControlButton,
    "radiobutton": xbmcgui.ControlRadioButton,
    "label": xbmcgui.ControlLabel,
    "fadelabel": xbmcgui.ControlFadeLabel,
    "image": xbmcgui.ControlImage,
}
SOURCE = common.STANDARD_SOURCE
# The Save button (control STANDARD_OK; it read OK before T225).
SAVE = fakekodi.click(common.STANDARD_OK)
CANCEL = fakekodi.click(common.STANDARD_CANCEL)
ADD = fakekodi.click(common.STANDARD_ADD)
NAME = fakekodi.click(common.STANDARD_NAME)
SPACE = fakekodi.press(xbmcgui.ACTION_PAUSE)
RECENT = "/v1/albums?id=system.recently-added&limit=20"


class _IdleTimer:
    """Stands in for the heartbeat timer (``writer.Timer``): it never fires."""

    def __init__(self, interval: float, function: Callable[[], None]) -> None:
        """Create the timer.

        Args:
            interval: Ignored.
            function: Ignored.
        """

    def start(self) -> None:
        """Do nothing."""

    def cancel(self) -> None:
        """Do nothing."""

    def join(self, timeout: float | None = None) -> None:
        """Do nothing.

        Args:
            timeout: Ignored.
        """


class _Album:
    """The album Source, registered before the scan, from which the user builds the album.

    Attributes:
        root: The Source root's identity key.
        seoul: The member ``서울.jpg``.
        busan: The member ``부산.jpg``.
    """

    def __init__(self, conn: sqlite3.Connection, make_source: Callable[..., Source]) -> None:
        """Create the Source ``album`` with two pictures and register them.

        Args:
            conn: A library connection.
            make_source: The Source builder.
        """
        self.root = str(make_source({BUSAN: b"x", SEOUL: b"x"}, name="album").local_dir)
        keys = [f"{self.root}/{SEOUL}", f"{self.root}/{BUSAN}"]
        ids = add(conn, *(record(key, self.root) for key in keys))
        self.seoul, self.busan = (Picture(ids[key], key) for key in keys)


@pytest.fixture(autouse=True)
def _scenario(kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch) -> None:
    """Freeze the clock in UTC, scan in batches of 2, idle the heartbeat timer, load the window.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    monkeypatch.setattr(writer, "Timer", _IdleTimer)
    root = ET.parse(XML).getroot()
    kodi.window_layouts[XML_NAME] = {
        int(control.get("id", "")): FAKE_CONTROLS.get(control.get("type", ""), xbmcgui.Control)
        for control in root.iter("control")
        if control.get("id")
    }
    kodi.window_default_controls[XML_NAME] = int(root.findtext("defaultcontrol", default="0"))


# --- helpers ---------------------------------------------------------------------------------


def _scanned_source(make_source: Callable[..., Source], jpeg: bytes) -> Source:
    """Create the Source ``new`` that the scan registers: the seven files of :data:`SCANNED`.

    Args:
        make_source: The Source builder.
        jpeg: The content of every file.

    Returns:
        The Source.
    """
    return make_source({name: jpeg for name in SCANNED}, name="new")


def _on_opening(monkeypatch: pytest.MonkeyPatch, name: str, action: Callable[[], object]) -> None:
    """Run an action once, as the scan opens a file of that name to read it.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        name: The file name.
        action: What happens then, before the file opens.
    """
    pending = [action]

    class Hooked(xbmcvfs.File):
        """The fake file, which runs the action before the named file opens."""

        def __init__(self, filepath: str, mode: str | None = None) -> None:
            """Run the action if this is the file, then open it.

            Args:
                filepath: The file path.
                mode: The open mode.
            """
            if pending and filepath.endswith("/" + name):
                pending.pop()()
            super().__init__(filepath, mode)

    monkeypatch.setattr(xbmcvfs, "File", Hooked)


def _kodi_stops() -> None:
    """Stop the interpreter, as Kodi does when it stops a script.

    Raises:
        SystemExit: Always.
    """
    raise SystemExit


def _kodi_stops_waiting(timeout: float) -> None:
    """Stop the interpreter during a monitor wait, as Kodi does when it stops a script.

    Args:
        timeout: The wait's timeout.

    Raises:
        SystemExit: Always.
    """
    raise SystemExit


def _restart_kodi(kodi: fakekodi.State) -> None:
    """Start a new Kodi session: every home window property, the session ID too, vanishes.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.window_properties.clear()


def _cancel_waiting(updates: Sequence[ProgressUpdate]) -> bool:
    """Cancel rule: the user cancels the "Waiting" window at once, never the scan's progress.

    Args:
        updates: The dialog's updates so far.

    Returns:
        Whether the dialog is the "Waiting" window.
    """
    return bool(updates) and updates[0].heading == "Waiting"


def _at(control_id: int, position: int) -> WindowEvent:
    """Make a window event: the user moves to a list position.

    Args:
        control_id: The list.
        position: The position.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the list at the position.

        Args:
            window: The open window.
        """
        window.setFocusId(control_id)
        cast(xbmcgui.ControlList, window.getControl(control_id)).selectItem(position)

    return event


def _open(position: int) -> WindowEvent:
    """Make a window event: the user presses OK on a source panel item.

    Args:
        position: The item's position.

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Focus the item and click it.

        Args:
            window: The open window.
        """
        _at(SOURCE, position)(window)
        window.onClick(SOURCE)

    return event


def _discard() -> WindowEvent:
    """Make a window event: Cancel, the user answering yes to "Discard your changes?".

    Returns:
        The event.
    """

    def event(window: xbmcgui.WindowXMLDialog) -> None:
        """Script yes, then click Cancel.

        Args:
            window: The open window.
        """
        fakekodi.state.script_dialog("yesno", True)
        CANCEL(window)

    return event


def _save_album(kodi: fakekodi.State, *after_save: WindowEvent) -> bool:
    """Build a new album in the manager and press Save: name it, add 서울.jpg then 부산.jpg.

    The top level lists the Sources ``album`` and ``new`` by name; ``album`` lists ``..``,
    ``부산.jpg``, ``서울.jpg``.

    Args:
        kodi: The fake Kodi state.
        *after_save: The user's input after Save, if the window stays open.

    Returns:
        Whether the manager saved the album.
    """
    kodi.script_dialog("input", ALBUM_NAME)
    pick = [_at(SOURCE, 2), SPACE, _at(SOURCE, 1), SPACE]
    kodi.script_window(NAME, _open(0), *pick, ADD, SAVE, *after_save)
    return standard_manager.edit_album(None)


def _albums(conn: sqlite3.Connection) -> list[tuple[str, list[Member]]]:
    """List the standard albums with their members.

    Args:
        conn: A library connection.

    Returns:
        Name and members (in the saved order) of each standard album.
    """
    return [
        (str(row.name), album_repo.members(conn, row.id))
        for row in readmodels.album_rows(conn)
        if row.type == "standard"
    ]


def _jobs(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """Read every write job.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    return conn.execute("SELECT kind, status FROM write_job ORDER BY id").fetchall()


def _registered(conn: sqlite3.Connection, source: Source) -> list[object]:
    """List the file names registered under a Source, a file once per record.

    Args:
        conn: A library connection.
        source: The Source.

    Returns:
        The names, sorted.
    """
    rows = conn.execute(
        "SELECT file_name FROM picture WHERE source_root = ? ORDER BY file_name",
        (str(source.local_dir),),
    )
    return [name for (name,) in rows]


def _write_lock_taken() -> bool:
    """Tell whether another connection holds the library's write lock right now.

    Returns:
        Whether ``BEGIN IMMEDIATE`` is refused at once.
    """
    probe = db.open_library()
    db.set_busy_timeout(probe, 0)
    try:
        with db.transaction(probe, immediate=True):
            return False
    except db.DatabaseBusyError:
        return True
    finally:
        probe.close()


def _look_up(kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, path: str) -> list[str]:
    """Request a ``/v1/`` URL through ``default.py`` as Kodi does and read the items' labels.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        path: The URL below ``plugin://script.picturelib``, with its query.

    Returns:
        The labels, sorted; the listing must have succeeded.
    """
    url, _, query = f"plugin://script.picturelib{path}".partition("?")
    monkeypatch.setattr(sys, "argv", [url, "9", "?" + query])
    kodi.plugin_calls.clear()
    entry.run_default()
    (end,) = [call.args for call in kodi.plugin_calls if call.function == "endOfDirectory"]
    assert end["succeeded"] is True
    added = [call for call in kodi.plugin_calls if call.function == "addDirectoryItems"]
    items = [cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"]) for call in added]
    return sorted(item.getLabel() for listed in items for _, item, _ in listed)


# --- B1: a save requested while a scan runs (AC 11, FR-003) -----------------------------------


def test_album_save_cancelled_while_a_scan_runs_saves_nothing_and_the_scan_completes(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Save during the scan shows "Waiting"; cancel there leaves no album and no waiting job.

    The save is requested as the scan opens ``c.jpg``, after its first batch was committed.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _Album(library_db, make_source)
    new = _scanned_source(make_source, jpeg_bytes())
    kodi.cancel_progress_when = _cancel_waiting
    saved: list[bool] = []
    _on_opening(monkeypatch, "c.jpg", lambda: saved.append(_save_album(kodi, _discard())))

    result = scan([new.path])

    assert saved == [False]
    assert [(r.heading, r.closed) for r in kodi.progress] == [
        ("PictureLib", True),
        ("Waiting", True),
    ]
    assert _albums(library_db) == []
    assert _jobs(library_db) == [("scan", "succeeded"), ("album_edit", "cancelled")]
    assert result == ScanResult(7, 0, 0, 0, [], [], False)
    assert _registered(library_db, new) == SCANNED


def test_album_save_waiting_for_a_scan_runs_after_it_with_the_members_in_order(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Save during the scan waits in "Waiting"; the save starts once the scan has ended.

    The scan runs in a thread, held as it opens ``c.jpg``. During the save's first wait it is
    let go and ends; the clock then moves by the wait's second, so the save starts a second
    after the scan ended.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    album = _Album(library_db, make_source)
    new = _scanned_source(make_source, jpeg_bytes())
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        """Say the scan is held, then hold it until it is let go (5 s at most)."""
        held.set()
        release.wait(timeout=5)

    _on_opening(monkeypatch, "c.jpg", hold)
    results: list[ScanResult | None] = []
    thread = threading.Thread(target=lambda: results.append(scan([new.path])))
    waits: list[float] = []

    def scan_ends_meanwhile(timeout: float) -> None:
        """Let the scan end during the first wait, then move the clock by the wait.

        Args:
            timeout: The wait's timeout.
        """
        assert not waits, "the save waited again after the scan had ended"
        waits.append(timeout)
        release.set()
        thread.join(timeout=5)
        kodi.advance(timeout)

    kodi.on_wait = scan_ends_meanwhile
    thread.start()
    try:
        assert held.wait(timeout=5)
        saved = _save_album(kodi)
    finally:
        release.set()
        thread.join(timeout=5)

    assert (saved, waits, results) == (True, [1.0], [ScanResult(7, 0, 0, 0, [], [], False)])
    assert [r.heading for r in kodi.progress] == ["PictureLib", "Waiting"]
    assert _albums(library_db) == [(ALBUM_NAME, [album.seoul, album.busan])]
    assert library_db.execute(
        "SELECT kind, status, started_at, finished_at FROM write_job ORDER BY id"
    ).fetchall() == [
        ("scan", "succeeded", AT_EPOCH, AT_EPOCH),
        ("album_edit", "succeeded", ONE_SECOND_LATER, ONE_SECOND_LATER),
    ]


# --- B2: a running job's interpreter stops (PRD §7.1) ------------------------------------------


def test_scan_stopped_in_this_session_is_failed_and_the_next_save_runs_at_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kodi stops the scan's interpreter; in the same session the next job fails it and runs.

    A save held up by the dead scan would show "Waiting", which the user cancels at once, then
    discards the edit: nothing would be saved. The discard is not needed when the save runs.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    album = _Album(library_db, make_source)
    new = _scanned_source(make_source, jpeg_bytes())
    _on_opening(monkeypatch, "f.jpg", _kodi_stops)
    with pytest.raises(SystemExit):
        scan([new.path])
    kodi.cancel_progress_when = _cancel_waiting
    shown = len(kodi.progress)

    saved = _save_album(kodi, _discard())

    assert (saved, kodi.progress[shown:]) == (True, [])
    assert _jobs(library_db) == [("scan", "failed"), ("album_edit", "succeeded")]
    assert _albums(library_db) == [(ALBUM_NAME, [album.seoul, album.busan])]


# --- B3: Kodi restarts in the middle of a scan (FR-004, FR-005) --------------------------------


def test_scan_stopped_mid_batch_keeps_the_committed_batches_in_a_consistent_library(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stopped while reading ``f.jpg``: batches (a, b) and (c, d) stay, ``e.jpg`` is not written.

    The job row stays ``running``: its interpreter could not end it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    new = _scanned_source(make_source, jpeg_bytes())
    _on_opening(monkeypatch, "f.jpg", _kodi_stops)

    with pytest.raises(SystemExit):
        scan([new.path])

    assert _registered(library_db, new) == ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]
    assert _jobs(library_db) == [("scan", "running")]
    assert library_db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert library_db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_next_session_discards_the_stopped_scan_and_a_rescan_adds_only_the_missing_files(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a Kodi restart the dead scan's row is ``discarded``; the rescan adds e, f and g.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    new = _scanned_source(make_source, jpeg_bytes())
    _on_opening(monkeypatch, "f.jpg", _kodi_stops)
    with pytest.raises(SystemExit):
        scan([new.path])
    dead_session = session.session_id()
    _restart_kodi(kodi)
    kodi.cancel_progress_when = _cancel_waiting

    result = scan([new.path])

    assert result == ScanResult(3, 0, 0, 0, [], [], False)
    assert _registered(library_db, new) == SCANNED
    rows = library_db.execute(
        "SELECT kind, session = ?, status FROM write_job ORDER BY id", (dead_session,)
    ).fetchall()
    assert rows == [("scan", 1, "discarded"), ("scan", 0, "succeeded")]


def test_save_waiting_when_kodi_stopped_never_runs_and_holds_up_no_job_of_the_next_session(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A save waiting behind the scan when Kodi stops is ``discarded`` and never starts.

    Kodi stops the waiting interpreter in its wait, and the scan's with it, before either
    could end its job. After the restart the user saves the album again: it runs at once. Held
    up, it would show "Waiting", which the user cancels, then discards the edit.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    album = _Album(library_db, make_source)
    new = _scanned_source(make_source, jpeg_bytes())
    kodi.on_wait = _kodi_stops_waiting
    _on_opening(monkeypatch, "c.jpg", lambda: _save_album(kodi))
    with pytest.raises(SystemExit):
        scan([new.path])
    assert _jobs(library_db) == [("scan", "running"), ("album_edit", "queued")]
    _restart_kodi(kodi)
    waits: list[float] = []
    kodi.on_wait = waits.append
    kodi.cancel_progress_when = _cancel_waiting
    shown = len(kodi.progress)

    saved = _save_album(kodi, _discard())

    assert (saved, waits, kodi.progress[shown:]) == (True, [], [])
    assert library_db.execute(
        "SELECT kind, status, started_at FROM write_job ORDER BY id"
    ).fetchall() == [
        ("scan", "discarded", AT_EPOCH),
        ("album_edit", "discarded", None),
        ("album_edit", "succeeded", AT_EPOCH),
    ]
    assert _albums(library_db) == [(ALBUM_NAME, [album.seoul, album.busan])]


# --- B4: reading during a write (PRD §7.1) -----------------------------------------------------


def test_external_lookup_answers_with_the_committed_batches_while_a_scan_holds_the_write_lock(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Right after the scan writes ``c.jpg`` in its 2nd batch, ``/v1/`` lists a and b at once.

    The lock really is held then (another ``BEGIN IMMEDIATE`` is refused); the lookup sees the
    committed batch only, not the batch being written.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    new = _scanned_source(make_source, jpeg_bytes())
    upsert = pictures.upsert_picture
    seen: list[tuple[bool, list[str]]] = []

    def write_then_look_up(conn: sqlite3.Connection, record: pictures.PictureRecord) -> None:
        """Write the record as the repository does; after ``c.jpg``, look the pictures up.

        Args:
            conn: The scan's connection.
            record: The record.
        """
        upsert(conn, record)
        if record.identity_key.endswith("/c.jpg"):
            seen.append((_write_lock_taken(), _look_up(kodi, monkeypatch, RECENT)))

    monkeypatch.setattr(pictures, "upsert_picture", write_then_look_up)

    result = scan([new.path])

    assert seen == [(True, ["a.jpg", "b.jpg"])]
    assert result == ScanResult(7, 0, 0, 0, [], [], False)
