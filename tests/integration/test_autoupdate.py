"""Tests for the automatic library update at Kodi start (tasks T125, FR-020, PRD §7.4.3).

Rules come from PRD §7.4.1, §7.4.3, §9.2 and research R3 item 6, R15:

- Off by default; off means nothing at all happens (no job, no dialog, no log line, the library
  is not even opened).
- On: every Picture Source is scanned (its own ``scan`` job, the exclusion rules applied, no scan
  notification), then the library is cleaned by the §7.4.1 rules in one ``auto_update`` job:
  plan, question (if "confirm before deleting" is on), deletion. One background progress dialog
  shows both parts, headed ``PictureLib: <part> — <stage>``; one notification reports the result.
- The records of a Source whose root lists nothing (maybe not mounted) are never deleted by it;
  a notice names those Sources at every start. A Source that cannot be opened is not judged.
- The question is the manual clean's question and summary, and it closes by itself; "No", the
  timeout (Kodi answers no) or a failing dialog delete nothing and store nothing.

Every expected value is a hand-written literal or a path of a fixture Source.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Callable, Tuple

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from picturelib.kodi import jsonrpc, session, ui
from picturelib.library import autoupdate, clean, writer
from picturelib.library.scan import scan
from picturelib.storage import db
from unit.test_strings import parse_po

# Registers "delete empty albums" with the deletion, as every entry point's imports do.
import picturelib.library.albums  # noqa: F401  # isort: skip

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
ADDED = "2023-11-14 22:13:20"
CONFIRM = "Clean the library? The original files are not changed.[CR]"
ALBUM_EDIT = 30614  # "Open album manager", only a label for a second writer
STOPPED = "[script.picturelib] auto update: stopped, Kodi is shutting down"

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]
Raw = Tuple[int, str, str]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment; progress then updates on percent changes only.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


@pytest.fixture
def bumps(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every ``PictureLib.LibraryVersion`` change; the real property still changes.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The new versions, in order.
    """
    versions: list[str] = []
    real = session.bump_library_version

    def recording() -> str:
        """Change the version and note it.

        Returns:
            The new version.
        """
        versions.append(real())
        return versions[-1]

    monkeypatch.setattr(session, "bump_library_version", recording)
    return versions


# --- helpers -------------------------------------------------------------------------------------


def _turn_on(kodi: fakekodi.State, confirm: bool = False) -> None:
    """Turn the automatic update on, and "confirm before deleting" on or off.

    Args:
        kodi: The fake Kodi state.
        confirm: The ``autoupdate_confirm_delete`` setting.
    """
    kodi.settings["autoupdate"] = True
    kodi.settings["autoupdate_confirm_delete"] = confirm


def _forget_setup(kodi: fakekodi.State) -> None:
    """Forget the dialogs, progress windows and log lines of the test's setup scans.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.dialog_calls.clear()
    kodi.progress.clear()
    kodi.log.clear()


def _define_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with picture Sources at these paths, in order.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths as written, such as ``"/m/pics/"``.
    """
    entries = "".join(
        f'<source><name>s{n}</name><path pathversion="1">{path}</path></source>'
        for n, path in enumerate(paths)
    )
    text = f"<sources><pictures>{entries}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def _photos(make_source: SourceBuilder, jpeg_bytes: JpegBuilder, name: str = "pics") -> Source:
    """Create and scan a Source holding ``a.jpg``, ``b.jpg`` and ``sub/c.jpg``.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        name: The Source (and folder) name.

    Returns:
        The Source, its three pictures registered.
    """
    tree = {"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes(), "sub/c.jpg": jpeg_bytes()}
    source = make_source(tree, name=name)
    scan([source.path])
    return source


def _nested(kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder) -> Source:
    """Create ``pics`` with ``pics/trip`` a Source of its own, nothing scanned yet.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The outer Source.
    """
    tree = {"trip/a.jpg": jpeg_bytes(), "d.jpg": jpeg_bytes()}
    source = make_source(tree, name="pics")
    _define_sources(kodi, source.path, f"{source.path}trip/")
    return source


def _empty(folder: Path) -> None:
    """Delete everything inside a folder, keeping the folder, as an unmounted mount point looks.

    Args:
        folder: The folder.
    """
    for entry in folder.iterdir():
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _records(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List every record by owning Source.

    Args:
        conn: A library connection.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    rows = conn.execute("SELECT source_root, rel_path FROM picture ORDER BY 1, 2").fetchall()
    return [(row[0], row[1]) for row in rows]


def _id(conn: sqlite3.Connection, source_root: str, rel_path: str) -> int:
    """Give the ID of a record.

    Args:
        conn: A library connection.
        source_root: Its owning Source root.
        rel_path: Its path below that root.

    Returns:
        The ID.
    """
    row = conn.execute(
        "SELECT id FROM picture WHERE source_root = ? AND rel_path = ?", (source_root, rel_path)
    )
    return int(row.fetchone()[0])


def _album(conn: sqlite3.Connection, name: str, *members: tuple[str, object]) -> int:
    """Create a standard album with members, as the album manager does.

    Args:
        conn: A library connection.
        name: The album name.
        *members: ``("picture_id", id)`` or ``("member_album_id", id)``, in position order.

    Returns:
        The album ID.
    """
    with db.transaction(conn):
        cursor = conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', ?, ?, ?, ?)",
            (str(uuid.uuid4()), name, name.casefold(), ADDED, ADDED),
        )
        album_id = int(cursor.lastrowid or 0)
        for position, (column, value) in enumerate(members, start=1):
            conn.execute(
                f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
                (album_id, position, value),
            )
    return album_id


def _user_albums(conn: sqlite3.Connection) -> list[str]:
    """List the user album names.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    rows = conn.execute("SELECT name FROM album WHERE type <> 'system' ORDER BY name")
    return [str(row[0]) for row in rows.fetchall()]


def _content(conn: sqlite3.Connection) -> list[str]:
    """Dump the library's pictures and albums, to compare them.

    The write job queue is left out, and what a scan saw of each folder's files (``folder_art``,
    T275): the scan of a stopped update records that too, before anything is deleted.

    Args:
        conn: A library connection.

    Returns:
        The statements that rebuild it, except those of ``write_job`` and ``folder_art``.
    """
    return [
        line for line in conn.iterdump() if "write_job" not in line and "folder_art" not in line
    ]


def _jobs(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    rows = conn.execute("SELECT kind, status FROM write_job ORDER BY id").fetchall()
    return [(row[0], row[1]) for row in rows]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _questions(kodi: fakekodi.State) -> list[str]:
    """List the messages of every yes/no question asked so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "yesno"]


def _shown_text(kodi: fakekodi.State) -> list[str]:
    """Collect every text shown in dialogs and progress windows, and every log line.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The texts.
    """
    shown = [str(arg) for call in kodi.dialog_calls for arg in call.args.values()]
    shown += [record.heading for record in kodi.progress]
    shown += [u.heading + "\n" + u.message for record in kodi.progress for u in record.updates]
    return shown + [message for message, _ in kodi.log]


def _empty_notice(*sources: Path) -> str:
    """Write the expected empty-root notice.

    Args:
        *sources: The empty Sources' folders, in ``sources.xml`` order.

    Returns:
        The English text of #30415 naming them.
    """
    names = ", ".join(str(source) for source in sources)
    return f"Picture source ({names}) is empty. See the log."


def _observe_question(monkeypatch: pytest.MonkeyPatch, observe: Callable[[], None]) -> None:
    """Run a function while the yes/no question is open, then answer as scripted.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        observe: What to do while the question is open.
    """
    real = xbmcgui.Dialog.yesno

    def observing(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
        """Observe, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        observe()
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", observing)


def _record_background_updates(monkeypatch: pytest.MonkeyPatch) -> list[Raw]:
    """Record every background dialog update as Kodi gets it, the bar value unchanged.

    The fake keeps the previous bar for ``-1``, as Kodi does; this records what was passed.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        ``(percent, heading, message)`` per update, in order.
    """
    updates: list[Raw] = []
    real = xbmcgui.DialogProgressBG.update

    def recording(
        self: xbmcgui.DialogProgressBG, percent: int = 0, heading: str = "", message: str = ""
    ) -> None:
        """Note the update, then show it.

        Args:
            self: The dialog.
            percent: The percentage.
            heading: The title.
            message: The text.
        """
        updates.append((percent, heading, message))
        real(self, percent, heading, message)

    monkeypatch.setattr(xbmcgui.DialogProgressBG, "update", recording)
    return updates


# --- the setting --------------------------------------------------------------------------------


def test_setting_off_does_nothing_at_all(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Off (the default): no library access, no listing, no dialog, no job, no log line.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "new.jpg").write_bytes(jpeg_bytes())
    before = (_content(library_db), _jobs(library_db))
    _forget_setup(kodi)
    calls: list[str] = []
    real_open, real_rpc = db.open_library, xbmc.executeJSONRPC

    def noting_open() -> sqlite3.Connection:
        """Note that the library is opened, then open it.

        Returns:
            The connection.
        """
        calls.append("open_library")
        return real_open()

    def noting_rpc(request: str) -> str:
        """Note a JSON-RPC call, then answer it.

        Args:
            request: The JSON request.

        Returns:
            The JSON answer.
        """
        calls.append(request)
        return real_rpc(request)

    monkeypatch.setattr(db, "open_library", noting_open)
    monkeypatch.setattr(xbmc, "executeJSONRPC", noting_rpc)

    outcome = autoupdate.run()

    assert outcome is None
    assert calls == []
    assert (kodi.dialog_calls, kodi.progress, kodi.log) == ([], [], [])
    assert (_content(library_db), _jobs(library_db)) == before


# --- scan and deletion (PRD §7.4.1, §7.4.3) ------------------------------------------------------


def test_every_source_is_scanned_with_the_exclusion_rules(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Both Sources' new files are added; ``folder.jpg`` (the default file glob) stays out.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    pics = make_source({"a.jpg": jpeg_bytes(), "folder.jpg": jpeg_bytes()}, name="pics")
    more = make_source({"m.jpg": jpeg_bytes()}, name="more")
    _turn_on(kodi)

    autoupdate.run()

    assert _records(library_db) == [(str(more.local_dir), "m.jpg"), (str(pics.local_dir), "a.jpg")]
    assert _notifications(kodi) == ["Automatic update done: added 2 files"]


def test_record_of_a_file_deleted_from_disk_is_deleted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``a.jpg`` is gone from disk: its record goes; the result counts one deleted record.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi)
    _forget_setup(kodi)

    deleted = autoupdate.run()

    root = str(source.local_dir)
    assert deleted == 1
    assert _records(library_db) == [(root, "b.jpg"), (root, "sub/c.jpg")]
    assert _notifications(kodi) == ["Automatic update done: deleted 1 records"]


def test_records_matching_the_exclusion_patterns_are_deleted_without_asking(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """With the confirmation off, matches go like other targets and are counted in the result.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    kodi.settings["exclude_file_globs"] = "a.jpg"
    kodi.settings["exclude_path_globs"] = "sub"
    _turn_on(kodi)
    _forget_setup(kodi)

    deleted = autoupdate.run()

    assert deleted == 2
    assert _records(library_db) == [(str(source.local_dir), "b.jpg")]
    assert _questions(kodi) == []
    assert _notifications(kodi) == ["Automatic update done: deleted 2 records"]


def test_unanswered_question_keeps_the_records_matching_the_patterns(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The question has the manual clean's pattern line; its timeout (a no) deletes nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _photos(make_source, jpeg_bytes)
    kodi.settings["exclude_file_globs"] = "a.jpg"
    _turn_on(kodi, confirm=True)
    kodi.script_dialog("yesno", False)

    deleted = autoupdate.run()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 1 records[CR]Of these, only because of exclusion patterns: 1 records"
    ]
    assert (deleted, len(_records(library_db))) == (0, 3)


def test_only_matching_records_below_an_empty_root_are_deleted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The unmounted-drive protection keeps ``usb``'s records, except the one a pattern matches.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _, usb = _near_and_empty_usb(make_source, jpeg_bytes)
    kodi.settings["exclude_path_globs"] = "sub"
    _turn_on(kodi)

    autoupdate.run()

    assert [rel for root, rel in _records(library_db) if root == str(usb)] == ["a.jpg", "b.jpg"]


def test_removed_inner_source_loses_its_records_and_the_outer_records_stay(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``pics/trip`` is no longer a Source: only its record of ``a.jpg`` goes (PRD §7.4.1).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested(kodi, make_source, jpeg_bytes)
    scan([source.path])
    _define_sources(kodi, source.path)
    _turn_on(kodi)

    deleted = autoupdate.run()

    root = str(source.local_dir)
    assert deleted == 1
    assert _records(library_db) == [(root, "d.jpg"), (root, "trip/a.jpg")]


def test_scanning_the_outer_source_gives_the_inner_source_its_records(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Nested Sources scanned together: ``trip/a.jpg`` gets a record under both, counted once.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested(kodi, make_source, jpeg_bytes)
    _turn_on(kodi)

    autoupdate.run()

    root = str(source.local_dir)
    assert _records(library_db) == [
        (root, "d.jpg"),
        (root, "trip/a.jpg"),
        (f"{root}/trip", "a.jpg"),
    ]
    assert _notifications(kodi) == ["Automatic update done: added 2 files"]


def test_without_any_source_the_records_of_removed_sources_are_still_deleted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Every Source was removed from Kodi: nothing to scan, but its records are orphaned and go.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _photos(make_source, jpeg_bytes)
    scanned = _jobs(library_db)
    _define_sources(kodi)
    _turn_on(kodi)
    _forget_setup(kodi)

    deleted = autoupdate.run()

    assert deleted == 3
    assert _records(library_db) == []
    assert _jobs(library_db) == [*scanned, ("auto_update", "succeeded")]
    assert _notifications(kodi) == ["Automatic update done: deleted 3 records"]


def test_a_deleted_file_changes_the_library_version_with_the_scan_and_with_the_clean(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder, bumps: list[str]
) -> None:
    """The scan sees that the folder's files changed (its art, T275); the clean deletes the record.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi)
    bumps.clear()

    autoupdate.run()

    assert len(bumps) == 2
    assert session.get_home_property("PictureLib.LibraryVersion") == bumps[1]


# --- empty roots (PRD §7.4.1, research R15 addendum note 8) -------------------------------------


def _near_and_empty_usb(make_source: SourceBuilder, jpeg_bytes: JpegBuilder) -> tuple[Path, Path]:
    """Scan ``pics`` and ``usb``; then ``pics/a.jpg`` is gone and ``usb`` lists nothing.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The folders of ``pics`` and ``usb``.
    """
    near = _photos(make_source, jpeg_bytes)
    usb = _photos(make_source, jpeg_bytes, name="usb")
    (near.local_dir / "a.jpg").unlink()
    _empty(usb.local_dir)
    return near.local_dir, usb.local_dir


def test_empty_root_records_stay_while_other_invalid_records_go(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``usb`` lists nothing (not mounted): its three records stay; ``pics/a.jpg`` goes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near, usb = _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi)
    _forget_setup(kodi)

    deleted = autoupdate.run()

    assert deleted == 1
    assert _records(library_db) == [
        (str(near), "b.jpg"),
        (str(near), "sub/c.jpg"),
        (str(usb), "a.jpg"),
        (str(usb), "b.jpg"),
        (str(usb), "sub/c.jpg"),
    ]
    assert _notifications(kodi) == [
        "Automatic update done: deleted 1 records",
        _empty_notice(usb),
    ]


def test_empty_root_notice_shows_at_every_start(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Two starts with ``usb`` still empty: the notice shows twice and the records still stay.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _, usb = _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi)
    _forget_setup(kodi)

    autoupdate.run()
    autoupdate.run()

    assert [n for n in _notifications(kodi) if n == _empty_notice(usb)] == [_empty_notice(usb)] * 2
    assert len([root for root, _ in _records(library_db) if root == str(usb)]) == 3


def test_question_has_no_empty_root_warning(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The summary counts only what is deleted: one record, no warning line about ``usb``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi, confirm=True)
    kodi.script_dialog("yesno", False)

    autoupdate.run()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records"]


def test_only_an_empty_root_asks_no_question(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """With confirmation on and nothing but an empty root, nothing is asked or deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    usb = _photos(make_source, jpeg_bytes, name="usb")
    _empty(usb.local_dir)
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)

    deleted = autoupdate.run()

    assert deleted == 0
    assert _questions(kodi) == []
    assert len(_records(library_db)) == 3
    assert _notifications(kodi) == [
        "Automatic update done: No changes",
        _empty_notice(usb.local_dir),
    ]


def test_result_shows_for_eight_seconds_and_the_empty_root_notice_for_fifteen(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The result gets 8 s (Kodi's default of 5 s was too short); the longer notice gets 15 s.

    The notice scrolls on Estuary's one line (user, 2026-11-27 for the notice; 2026-11-28 for both
    times).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _, usb = _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi)
    _forget_setup(kodi)

    autoupdate.run()

    shown = [
        (c.args["message"], c.args["time"]) for c in kodi.dialog_calls if c.method == "notification"
    ]
    assert shown == [
        ("Automatic update done: deleted 1 records", 8000),
        (_empty_notice(usb), 15000),
    ]


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning lines logged so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The lines, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


def test_log_explains_each_empty_root_in_two_warning_lines(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Two empty Sources: two lines each, in Source order, naming the "Clean library" action.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    usb = _photos(make_source, jpeg_bytes, name="usb")
    card = _photos(make_source, jpeg_bytes, name="card")
    _empty(usb.local_dir)
    _empty(card.local_dir)
    _turn_on(kodi)
    _forget_setup(kodi)

    autoupdate.run()

    advice = (
        "[script.picturelib] To delete the records under this source, check the mount or"
        ' network connection, then run "Clean library" in the PictureLib settings.'
    )
    assert _warnings(kodi) == [
        f"[script.picturelib] Picture source ({usb.local_dir}) is empty, but the cause may be a"
        " temporary mount or network error, so the records under it were not deleted.",
        advice,
        f"[script.picturelib] Picture source ({card.local_dir}) is empty, but the cause may be a"
        " temporary mount or network error, so the records under it were not deleted.",
        advice,
    ]
    assert _notifications(kodi)[1:] == [_empty_notice(usb.local_dir, card.local_dir)]


def test_empty_root_with_inline_credentials_is_named_without_them(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An empty SMB Source with ``user:pw@`` is named by its identity key in the notice and log.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    nas = make_source({"a.jpg": jpeg_bytes()}, kind="smb", credentials="inline")
    scan([nas.path])
    _empty(nas.local_dir)
    _turn_on(kodi)
    _forget_setup(kodi)

    autoupdate.run()

    assert _notifications(kodi)[1:] == ["Picture source (smb://nas/pics1) is empty. See the log."]
    assert _warnings(kodi)[0] == (
        "[script.picturelib] Picture source (smb://nas/pics1) is empty, but the cause may be a"
        " temporary mount or network error, so the records under it were not deleted."
    )
    assert [text for text in _shown_text(kodi) if "user:pw" in text] == []


def test_empty_root_notice_and_log_lines_in_korean(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With Kodi in Korean the result, the notice and both log lines are Korean (user's texts).

    The fakes show only English, so ``ui.tr`` reads the Korean ``msgstr`` here; the action is
    the Korean label of the settings button #30611.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    usb = _photos(make_source, jpeg_bytes, name="usb")
    _empty(usb.local_dir)
    _turn_on(kodi)
    _forget_setup(kodi)
    path = fakekodi.REPO_ROOT / "resources/language/resource.language.ko_kr/strings.po"
    korean = {i: msgstr for i, (_, msgstr) in parse_po(path.read_text(encoding="utf-8")).items()}
    monkeypatch.setattr(ui, "tr", korean.__getitem__)

    autoupdate.run()

    assert _notifications(kodi) == [
        "자동 업데이트 완료: 변경 없음",
        f"사진 소스({usb.local_dir})가 비어 있습니다. 로그를 확인하세요.",
    ]
    assert _warnings(kodi) == [
        f"[script.picturelib] 사진 소스({usb.local_dir})가 비어 있으나, 그 원인이 일시적인"
        " 마운트 또는 네트워크 오류일 수 있어 그 아래 있는 레코드를 삭제하지 않았습니다.",
        "[script.picturelib] 해당 소스 아래의 레코드를 삭제하려면 마운트나 네트워크 연결 확인 후,"
        ' PictureLib 설정 화면에서 "라이브러리 정리"를 실행하세요.',
    ]


# --- unreachable Sources (PRD §7.4.1) -----------------------------------------------------------


def test_unreachable_source_is_not_judged_and_its_root_counts_as_failed(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``far`` cannot be opened: even its deleted file keeps its record; no extra notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    far = _photos(make_source, jpeg_bytes, name="far")
    (near.local_dir / "a.jpg").unlink()
    (far.local_dir / "a.jpg").unlink()
    kodi.disconnect(far.path)
    _turn_on(kodi)
    _forget_setup(kodi)

    deleted = autoupdate.run()

    assert deleted == 1
    assert [rel for root, rel in _records(library_db) if root == str(far.local_dir)] == [
        "a.jpg",
        "b.jpg",
        "sub/c.jpg",
    ]
    assert _notifications(kodi) == ["Automatic update done: failed 1 items, deleted 1 records"]


def test_question_names_the_unreachable_source_as_the_manual_clean_does(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A question asked for other records names the Source it could not check.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    far = _photos(make_source, jpeg_bytes, name="far")
    (near.local_dir / "a.jpg").unlink()
    kodi.disconnect(far.path)
    _turn_on(kodi, confirm=True)
    kodi.script_dialog("yesno", False)

    autoupdate.run()

    assert _questions(kodi) == [
        CONFIRM + f"To remove: 1 records[CR]Files not checked, cannot be reached: {far.local_dir}"
    ]


# --- the question (PRD §7.4.2, §7.4.3, research R3 item 6) --------------------------------------


def _cascade(conn: sqlite3.Connection, root: str) -> None:
    """Make Trip hold only ``a.jpg`` and Parent hold only Trip; Home holds ``b.jpg``.

    Args:
        conn: A library connection.
        root: The Source root holding the pictures.
    """
    trip = _album(conn, "Trip", ("picture_id", _id(conn, root, "a.jpg")))
    _album(conn, "Parent", ("member_album_id", trip))
    _album(conn, "Home", ("picture_id", _id(conn, root, "b.jpg")))


def test_question_is_the_manual_cleans_with_the_albums_deleted_with_them(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """With "Delete empty albums" on, Trip and Parent empty and are named; "Yes" deletes them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    _cascade(library_db, str(source.local_dir))
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["delete_empty_albums"] = True
    _turn_on(kodi, confirm=True)
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 1 records[CR]Albums to be deleted: Parent, Trip"
    ]
    assert _user_albums(library_db) == ["Home"]


def test_question_names_the_albums_losing_members(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Trip holds ``a.jpg`` (gone) and ``b.jpg``: it loses a member and is named.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    a_id, b_id = _id(library_db, root, "a.jpg"), _id(library_db, root, "b.jpg")
    _album(library_db, "Trip", ("picture_id", a_id), ("picture_id", b_id))
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    kodi.script_dialog("yesno", False)

    autoupdate.run()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records[CR]Albums losing members: Trip"]


def test_question_closes_by_itself_and_its_timeout_deletes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Nobody may be watching at Kodi start: the question closes itself, and Kodi then answers no.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    before = _content(library_db)
    kodi.script_dialog("yesno", False)

    deleted = autoupdate.run()

    (call,) = [c for c in kodi.dialog_calls if c.method == "yesno"]
    assert isinstance(call.args["autoclose"], int)
    assert call.args["autoclose"] > 0
    assert deleted == 0
    assert _content(library_db) == before
    assert _notifications(kodi) == ["Automatic update done: No changes"]


def test_declined_question_stores_nothing_and_is_asked_again_at_the_next_start(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Answered "No" twice: the same question both times and the library as it was.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    before = _content(library_db)
    kodi.script_dialog("yesno", False)
    kodi.script_dialog("yesno", False)

    autoupdate.run()
    autoupdate.run()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records"] * 2
    assert _content(library_db) == before


def test_accepted_question_deletes(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Answered "Yes": the record is deleted and the result counts it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", True)

    deleted = autoupdate.run()

    root = str(source.local_dir)
    assert deleted == 1
    assert _records(library_db) == [(root, "b.jpg"), (root, "sub/c.jpg")]
    assert _notifications(kodi) == ["Automatic update done: deleted 1 records"]


def test_failing_question_deletes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A question that cannot be shown fails the job: nothing is deleted, no result is claimed.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    before = _content(library_db)

    def failing(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
        """Fail as a dialog Kodi cannot open would.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("dialog cannot be shown")

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", failing)

    deleted = autoupdate.run()

    assert deleted is None
    assert _content(library_db) == before
    assert _jobs(library_db)[-1] == ("auto_update", "failed")
    assert _notifications(kodi) == []


def test_confirmation_off_deletes_without_asking(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """With "Confirm before deleting" off there is no question; the record goes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=False)

    deleted = autoupdate.run()

    assert deleted == 1
    assert _questions(kodi) == []
    assert len(_records(library_db)) == 2


def test_records_are_untouched_while_the_question_is_open(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing is deleted before the answer.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    seen: list[int] = []
    _observe_question(monkeypatch, lambda: seen.append(len(_records(library_db))))
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert seen == [3]
    assert len(_records(library_db)) == 2


# --- write jobs (research R3 item 6) ------------------------------------------------------------


def test_scan_job_then_one_auto_update_job_holding_the_question(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scan is its own job; plan, question and deletion run in one ``auto_update`` job.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    scanned = _jobs(library_db)
    _turn_on(kodi, confirm=True)
    seen: list[list[tuple[object, object]]] = []
    _observe_question(monkeypatch, lambda: seen.append(_jobs(library_db)))
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert seen == [[*scanned, ("scan", "succeeded"), ("auto_update", "running")]]
    assert _jobs(library_db) == [*scanned, ("scan", "succeeded"), ("auto_update", "succeeded")]


def test_another_write_waits_while_the_question_is_open(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write requested while the question is open is queued and does not run.

    The user cancels its "Waiting" window, so the test needs no second thread.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    ran: list[str] = []

    def second_writer() -> None:
        """Ask for another write job and cancel its "Waiting" window."""
        kodi.cancel_progress_when = lambda updates: True
        writer.run_write_job("album_edit", ALBUM_EDIT, lambda job: ran.append("album_edit"))
        kodi.cancel_progress_when = None

    _observe_question(monkeypatch, second_writer)
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert ran == []
    assert [record.heading for record in kodi.progress][-1] == "Waiting"
    assert _jobs(library_db)[-2:] == [("auto_update", "succeeded"), ("album_edit", "cancelled")]


# --- stopping early --------------------------------------------------------------------------


def test_failed_scan_stops_the_update_before_the_clean(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scan job fails (its error is shown by the job runner): no clean, no result notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    scanned = _jobs(library_db)
    _turn_on(kodi)
    _forget_setup(kodi)

    def broken(access_path: str) -> list[jsonrpc.DirEntry]:
        """Fail as a broken JSON-RPC answer would.

        Args:
            access_path: The folder.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("JSON-RPC answered garbage")

    monkeypatch.setattr(jsonrpc, "get_directory", broken)

    deleted = autoupdate.run()

    assert deleted is None
    assert _jobs(library_db) == [*scanned, ("scan", "failed")]
    assert len(_records(library_db)) == 3
    assert _notifications(kodi) == []


def test_kodi_shutting_down_after_the_scan_stops_before_the_clean(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Kodi is quitting: the scan has run, the clean does not start, nothing is notified.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    scanned = _jobs(library_db)
    _turn_on(kodi)
    _forget_setup(kodi)
    kodi.abort_requested = True

    deleted = autoupdate.run()

    assert deleted is None
    assert _jobs(library_db) == [*scanned, ("scan", "succeeded")]
    assert len(_records(library_db)) == 3
    assert _notifications(kodi) == []


def _abort_at_update(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, shown: str) -> None:
    """Send Kodi's abort signal (``raise_abort``) once the background dialog shows a text.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        shown: The ``heading — message`` of the update after which Kodi starts shutting down.
    """
    real = xbmcgui.DialogProgressBG.update

    def aborting(
        self: xbmcgui.DialogProgressBG, percent: int = 0, heading: str = "", message: str = ""
    ) -> None:
        """Show the update, then start shutting down if it is the one.

        Args:
            self: The dialog.
            percent: The percentage.
            heading: The title.
            message: The text.
        """
        real(self, percent, heading, message)
        if f"{heading} — {message}" == shown:
            kodi.raise_abort()

    monkeypatch.setattr(xbmcgui.DialogProgressBG, "update", aborting)


def _info_lines(kodi: fakekodi.State) -> list[str]:
    """List the info lines logged so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The lines, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGINFO]


def test_kodi_shutting_down_during_the_validity_check_ends_the_update(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kodi's abort after the first of two folders: nothing deleted, no question, no notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "sub" / "c.jpg").unlink()
    _turn_on(kodi, confirm=False)
    _forget_setup(kodi)
    before = _content(library_db)
    _abort_at_update(monkeypatch, kodi, "PictureLib: 2/2 Clean — Checking validity — 1 / 2 folders")

    deleted = autoupdate.run()

    assert deleted is None
    assert _content(library_db) == before
    assert (_questions(kodi), _notifications(kodi)) == ([], [])
    assert _info_lines(kodi)[-1] == STOPPED


@pytest.mark.parametrize("shutting_down", [False, True])
def test_yes_given_while_kodi_shuts_down_stops_the_update_without_deleting(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    shutting_down: bool,
) -> None:
    """Kodi closing the question returns "yes" unasked (Tier 2): no deletion, no notice.

    The same "yes" without the shutdown deletes, so the guard is not an "always no".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        shutting_down: Whether Kodi starts shutting down while the question is open.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    before = _content(library_db)
    if shutting_down:
        _observe_question(monkeypatch, kodi.raise_abort)
    kodi.script_dialog("yesno", True)

    deleted = autoupdate.run()

    if shutting_down:
        assert (deleted, _content(library_db), _notifications(kodi)) == (None, before, [])
        assert _info_lines(kodi)[-1] == STOPPED
    else:
        assert (deleted, len(_records(library_db))) == (1, 2)
        assert _notifications(kodi) == ["Automatic update done: deleted 1 records"]


@pytest.mark.parametrize("confirm", [True, False])
def test_kodi_shutting_down_after_the_validity_check_asks_and_deletes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    confirm: bool,
) -> None:
    """Kodi's abort as the last folder is checked: the update stops before asking or deleting.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        confirm: The "Confirm before deleting" setting.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=confirm)
    _forget_setup(kodi)
    before = _content(library_db)
    _abort_at_update(monkeypatch, kodi, "PictureLib: 2/2 Clean — Checking validity — 2 / 2 folders")

    deleted = autoupdate.run()

    assert (deleted, _content(library_db)) == (None, before)
    assert (_questions(kodi), _notifications(kodi)) == ([], [])
    assert _info_lines(kodi)[-1] == STOPPED


def test_kodi_shutting_down_during_the_deletion_shows_no_notice_but_logs(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deletion runs to its end, but neither notice shows: Kodi may not serve it any more.

    The empty-root warnings and the end are still logged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _, usb = _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi, confirm=False)
    _forget_setup(kodi)
    _abort_at_update(monkeypatch, kodi, "PictureLib: 2/2 Clean — Deleting — 0 / 1 records")

    deleted = autoupdate.run()

    assert (deleted, len(_records(library_db))) == (1, 5)
    assert _notifications(kodi) == []
    assert _warnings(kodi)[0] == (
        f"[script.picturelib] Picture source ({usb}) is empty, but the cause may be a temporary"
        " mount or network error, so the records under it were not deleted."
    )
    assert _info_lines(kodi)[-1] == "[script.picturelib] auto update: end"


# --- progress (research R15, PRD §9.2) ----------------------------------------------------------


def test_one_background_dialog_shows_both_parts_and_their_stages_in_order(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan stages, then clean stages, each headed with its part; no modal dialog at all.

    One folder holds ``a.jpg`` and the gone ``b.jpg``. Checking folders has no total (``-1``);
    every other stage counts to 100.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, name="pics")
    scan([source.path])
    (source.local_dir / "b.jpg").unlink()
    _turn_on(kodi)
    _forget_setup(kodi)
    updates = _record_background_updates(monkeypatch)

    autoupdate.run()

    assert updates == [
        (-1, "PictureLib: 1/2 Scan — Checking folders", "0 files"),
        (0, "PictureLib: 1/2 Scan — Processing", "0 / 1 files"),
        (100, "PictureLib: 1/2 Scan — Processing", "1 / 1 files"),
        (0, "PictureLib: 2/2 Clean — Checking validity", "0 / 1 folders"),
        (100, "PictureLib: 2/2 Clean — Checking validity", "1 / 1 folders"),
        (0, "PictureLib: 2/2 Clean — Deleting", "0 / 1 records"),
        (100, "PictureLib: 2/2 Clean — Deleting", "1 / 1 records"),
    ]
    assert [(record.kind, record.closed) for record in kodi.progress] == [("background", True)]


def test_background_dialog_stays_open_while_the_question_is_asked(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The question is asked with the one background dialog still open; it closes at the end.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    open_while_asked: list[list[str]] = []
    _observe_question(
        monkeypatch,
        lambda: open_while_asked.append([r.kind for r in kodi.progress if not r.closed]),
    )
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert open_while_asked == [["background"]]
    assert [(record.kind, record.closed) for record in kodi.progress] == [("background", True)]


def test_no_text_shows_a_percent_number(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The skin draws the percent; no heading, message, question or notice carries ``NN%``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    texts = [text for text in _shown_text(kodi) if not text.startswith("[script.picturelib]")]
    assert len(texts) > 10
    assert [text for text in texts if re.search(r"\d\s*%", text)] == []


def test_manual_scan_and_clean_dialogs_show_no_part_after_an_update(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The part labels belong to the update's dialog: a later manual scan and clean look as before.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    _turn_on(kodi)
    autoupdate.run()
    (source.local_dir / "b.jpg").unlink()
    _forget_setup(kodi)
    kodi.script_dialog("yesno", True)

    scan([source.path])
    clean.clean_library()

    firsts = [(r.kind, r.updates[0].heading, r.updates[0].message) for r in kodi.progress]
    assert firsts == [
        ("modal", "PictureLib", "Checking folders\n0 files"),
        ("modal", "PictureLib", "Checking validity\n0 / 2 folders"),
        ("background", "PictureLib: Deleting", "0 / 1 records"),
    ]


# --- logging and credentials (constitution III) -------------------------------------------------


def test_log_tells_the_runs_steps_and_counts(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """For Tier 2, ``kodi.log`` says what the update found, asked, was answered and deleted.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _near_and_empty_usb(make_source, jpeg_bytes)
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert [m for m, level in kodi.log if level == xbmc.LOGINFO] == [
        "[script.picturelib] auto update: start, 2 sources",
        "[script.picturelib] auto update: scan added 0 files, updated 0 files,"
        " excluded 0 files, failed 0 items",
        "[script.picturelib] auto update: clean found 1 invalid, 0 orphaned and 0 excluded records,"
        " 1 empty-root and 0 unreachable sources",
        "[script.picturelib] auto update: asked before deleting 1 records, answer yes",
        "[script.picturelib] auto update: deleted 1 records",
        "[script.picturelib] auto update: end",
    ]


def test_inline_credentials_are_used_but_never_shown_or_logged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """An SMB Source with ``user:pw@`` in its path is scanned and cleaned through it, unseen.

    Its share opens only with the credentials, so the new file is found only through the
    Source's access path; no dialog, progress text, notification or log line shows them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    nas = make_source(
        {"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, kind="smb", credentials="inline"
    )
    scan([nas.path])
    (nas.local_dir / "a.jpg").unlink()
    (nas.local_dir / "new.jpg").write_bytes(jpeg_bytes())
    _turn_on(kodi, confirm=True)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", True)

    autoupdate.run()

    assert _records(library_db) == [("smb://nas/pics1", "b.jpg"), ("smb://nas/pics1", "new.jpg")]
    assert _notifications(kodi) == ["Automatic update done: added 1 files, deleted 1 records"]
    assert [text for text in _shown_text(kodi) if "user:pw" in text] == []
