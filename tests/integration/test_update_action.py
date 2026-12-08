"""Tests for the script action ``update`` (tasks T254, T256): the startup update, run on request.

``RunScript(script.picturelib,action=update)`` (from cron through ``kodi-send``) scans every
Picture Source, then cleans, exactly as the automatic update at Kodi start does, but whatever the
setting "Update library on startup" says. ``confirm=true`` or ``confirm=false`` overrides "Confirm
before deleting" for that run (T256). Every run goes through ``entry.run_default`` with the
script's ``sys.argv``. Expected values are hand-written literals or fixture paths.
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Callable

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import Source
from picturelib import entry
from picturelib.kodi import monitor
from picturelib.library.scan import scan
from picturelib.storage import db

SCRIPT = "/kodi/addons/script.picturelib/default.py"
UPDATE_ARGV = [SCRIPT, "action=update"]
STOPPED = "[script.picturelib] auto update: stopped, Kodi is shutting down"

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]


@pytest.fixture(autouse=True)
def _update_action(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test's script run as ``RunScript(script.picturelib,action=update)``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(sys, "argv", UPDATE_ARGV)


# --- helpers -------------------------------------------------------------------------------------


def _settings(kodi: fakekodi.State, autoupdate: bool, confirm: bool) -> None:
    """Set "Update library on startup" and "Confirm before deleting".

    Args:
        kodi: The fake Kodi state.
        autoupdate: The ``autoupdate`` setting.
        confirm: The ``autoupdate_confirm_delete`` setting.
    """
    kodi.settings["autoupdate"] = autoupdate
    kodi.settings["autoupdate_confirm_delete"] = confirm


def _gone_and_new(make_source: SourceBuilder, jpeg_bytes: JpegBuilder) -> Source:
    """Scan ``a.jpg`` and ``b.jpg``; then ``a.jpg`` is deleted and ``new.jpg`` appears.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The Source.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    scan([source.path])
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "new.jpg").write_bytes(jpeg_bytes())
    return source


def _forget_setup(kodi: fakekodi.State) -> None:
    """Forget the dialogs, progress windows, log lines and monitor of the test's setup scan.

    ``RunScript`` starts a new interpreter, which has no monitor yet; the setup scan created one
    in this interpreter, so it is dropped as ``tests/conftest.py`` drops it between tests.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.dialog_calls.clear()
    kodi.progress.clear()
    kodi.log.clear()
    monitor._shared = None


def _records() -> list[tuple[str, str]]:
    """List every record by owning Source.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    conn = db.open_library()
    try:
        rows = conn.execute("SELECT source_root, rel_path FROM picture ORDER BY 1, 2").fetchall()
    finally:
        conn.close()
    return [(str(row[0]), str(row[1])) for row in rows]


def _jobs() -> list[tuple[str, str]]:
    """List the write jobs.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    conn = db.open_library()
    try:
        rows = conn.execute("SELECT kind, status FROM write_job ORDER BY id").fetchall()
    finally:
        conn.close()
    return [(str(row[0]), str(row[1])) for row in rows]


def _notifications(kodi: fakekodi.State) -> list[tuple[object, object]]:
    """List the notifications shown.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(heading, message)`` per notification, in order.
    """
    return [
        (call.args["heading"], call.args["message"])
        for call in kodi.dialog_calls
        if call.method == "notification"
    ]


def _questions(kodi: fakekodi.State) -> list[dict[str, object]]:
    """List the arguments of every yes/no question asked.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The arguments per question, in order.
    """
    return [call.args for call in kodi.dialog_calls if call.method == "yesno"]


def _info_lines(kodi: fakekodi.State) -> list[str]:
    """List the info lines logged.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The lines, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGINFO]


def _warning_lines(kodi: fakekodi.State) -> list[str]:
    """List the warning lines logged.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The lines, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


# --- the update, whatever the setting -----------------------------------------------------------


def test_with_the_setting_off_the_new_files_of_every_source_are_registered(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Setting off: both Sources are scanned (a CJK path included) and the result shows.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    pics = make_source({"a.jpg": jpeg_bytes(), "여행/새 사진.jpg": jpeg_bytes()}, name="pics")
    more = make_source({"m.jpg": jpeg_bytes()}, name="more")
    _settings(kodi, autoupdate=False, confirm=True)

    entry.run_default()

    assert _records() == [
        (str(more.local_dir), "m.jpg"),
        (str(pics.local_dir), "a.jpg"),
        (str(pics.local_dir), "여행/새 사진.jpg"),
    ]
    assert _notifications(kodi) == [("PictureLib", "Automatic update done: added 3 files")]


def test_with_the_setting_on_it_updates_once_as_well(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Setting on: the action updates the same way, one scan and one clean job.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    _settings(kodi, autoupdate=True, confirm=False)

    entry.run_default()

    assert _records() == [(str(source.local_dir), "a.jpg")]
    assert _jobs() == [("scan", "succeeded"), ("auto_update", "succeeded")]
    assert _notifications(kodi) == [("PictureLib", "Automatic update done: added 1 files")]


def test_question_closes_itself_after_60_s_and_no_deletes_nothing_but_keeps_the_additions(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Confirm on: the question closes itself after 60 s; "no" (also the timeout) keeps ``a.jpg``.

    Kodi answers no when the question closes itself, so both reach the update as ``False``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=True)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", False)

    entry.run_default()

    root = str(source.local_dir)
    assert [question["autoclose"] for question in _questions(kodi)] == [60000]
    assert _records() == [(root, "a.jpg"), (root, "b.jpg"), (root, "new.jpg")]
    assert _notifications(kodi) == [("PictureLib", "Automatic update done: added 1 files")]


def test_with_confirmation_off_invalid_records_are_deleted_without_asking(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Confirm off: ``a.jpg``'s record goes with no question; ``new.jpg`` is added.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=False)
    _forget_setup(kodi)

    entry.run_default()

    root = str(source.local_dir)
    assert _questions(kodi) == []
    assert _records() == [(root, "b.jpg"), (root, "new.jpg")]
    assert _notifications(kodi) == [
        ("PictureLib", "Automatic update done: added 1 files, deleted 1 records")
    ]


def test_without_any_source_only_the_clean_runs(kodi: fakekodi.State) -> None:
    """No Picture Source: no scan job, one clean job, and the result says nothing changed.

    Args:
        kodi: The fake Kodi state.
    """
    _settings(kodi, autoupdate=False, confirm=True)

    entry.run_default()

    assert _jobs() == [("auto_update", "succeeded")]
    assert _notifications(kodi) == [("PictureLib", "Automatic update done: No changes")]


def test_library_busy_during_the_update_gets_its_notice(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The library opens at the start but is busy when the update's job opens it: its notice.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    _settings(kodi, autoupdate=False, confirm=True)
    real_open = db.open_library
    opened: list[int] = []

    def busy_after_the_first_open() -> sqlite3.Connection:
        """Open the first time; find the library busy afterwards.

        Returns:
            The connection, the first time.

        Raises:
            DatabaseBusyError: From the second call on.
        """
        opened.append(1)
        if len(opened) > 1:
            raise db.DatabaseBusyError("database is locked")
        return real_open()

    monkeypatch.setattr(db, "open_library", busy_after_the_first_open)

    entry.run_default()

    assert len(opened) > 1
    assert _notifications(kodi) == [("PictureLib", "Library is in use. Try again later.")]


# --- confirm=true|false overrides "Confirm before deleting" for one run (T256) ------------------

# Values that are neither word: the setting decides. ``confirm`` alone and ``confirm=`` reach the
# action as the empty value.
UNKNOWN_CONFIRM_ARGS = [
    ("confirm=no", "no"),
    ("confirm=0", "0"),
    ("confirm=yes", "yes"),
    ("confirm=", ""),
    ("confirm", ""),
    ("confirm=아니요", "아니요"),
]


@pytest.mark.parametrize("arg", ["confirm=false", "confirm=False", "confirm=FALSE"])
def test_confirm_false_deletes_without_asking_although_the_setting_asks(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
) -> None:
    """``confirm=false`` in any letter case: ``a.jpg``'s record goes with no question.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=True)
    _forget_setup(kodi)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    root = str(source.local_dir)
    assert _questions(kodi) == []
    assert _records() == [(root, "b.jpg"), (root, "new.jpg")]


@pytest.mark.parametrize("arg", ["confirm=true", "confirm=True", "confirm=TRUE"])
def test_confirm_true_asks_although_the_setting_does_not_and_no_keeps_the_records(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
) -> None:
    """``confirm=true`` in any letter case: the 60 s question is asked; "no" keeps ``a.jpg``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=False)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", False)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    root = str(source.local_dir)
    assert [question["autoclose"] for question in _questions(kodi)] == [60000]
    assert _records() == [(root, "a.jpg"), (root, "b.jpg"), (root, "new.jpg")]


@pytest.mark.parametrize(("arg", "setting"), [("confirm=false", True), ("confirm=true", False)])
def test_the_confirm_argument_never_writes_the_setting(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
    setting: bool,
) -> None:
    """The override is for one run: "Confirm before deleting" keeps its value.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
        setting: The ``autoupdate_confirm_delete`` setting before the run.
    """
    _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=setting)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", False)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    assert kodi.settings["autoupdate_confirm_delete"] is setting


@pytest.mark.parametrize("arg", ["confirm=true", "confirm=FALSE"])
def test_a_confirm_word_logs_no_warning(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
) -> None:
    """``true`` and ``false`` are understood, so nothing is logged at warning level.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
    """
    _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=False)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", False)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    assert _warning_lines(kodi) == []


@pytest.mark.parametrize(("arg", "value"), UNKNOWN_CONFIRM_ARGS)
def test_an_unknown_confirm_value_with_the_setting_on_asks(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
    value: str,
) -> None:
    """Neither word, setting on: the setting decides, so the question is asked; "no" keeps all.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
        value: Its value (unused here).
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=True)
    _forget_setup(kodi)
    kodi.script_dialog("yesno", False)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    root = str(source.local_dir)
    assert [question["autoclose"] for question in _questions(kodi)] == [60000]
    assert _records() == [(root, "a.jpg"), (root, "b.jpg"), (root, "new.jpg")]


@pytest.mark.parametrize(("arg", "value"), UNKNOWN_CONFIRM_ARGS)
def test_an_unknown_confirm_value_with_the_setting_off_deletes_without_asking(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
    value: str,
) -> None:
    """Neither word, setting off: the setting decides, so ``a.jpg``'s record goes unasked.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
        value: Its value (unused here).
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=False)
    _forget_setup(kodi)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    root = str(source.local_dir)
    assert _questions(kodi) == []
    assert _records() == [(root, "b.jpg"), (root, "new.jpg")]


@pytest.mark.parametrize(("arg", "value"), UNKNOWN_CONFIRM_ARGS)
def test_an_unknown_confirm_value_is_named_in_one_warning(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    arg: str,
    value: str,
) -> None:
    """One warning quotes the value (empty as ``''``, a CJK value intact) for a cron user's typo.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        arg: The ``confirm`` argument.
        value: Its value, which the warning must quote.
    """
    _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=False)
    _forget_setup(kodi)
    monkeypatch.setattr(sys, "argv", [*UPDATE_ARGV, arg])

    entry.run_default()

    warnings = _warning_lines(kodi)
    assert len(warnings) == 1
    assert f"confirm='{value}'" in warnings[0]


# --- Kodi shutting down (kodi/monitor.py) -------------------------------------------------------


def _abort_at_first_scan_update(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> None:
    """Send Kodi's abort signal (``raise_abort``) as the background dialog first shows the scan.

    That is the scan's first stage at 0, shown before the scan checks for a shutdown.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    real = xbmcgui.DialogProgressBG.update
    sent: list[str] = []

    def aborting(
        self: xbmcgui.DialogProgressBG, percent: int = 0, heading: str = "", message: str = ""
    ) -> None:
        """Show the update, then start shutting down if it is the scan's first.

        Args:
            self: The dialog.
            percent: The percentage.
            heading: The title.
            message: The text.
        """
        real(self, percent, heading, message)
        if heading.startswith("PictureLib: 1/2 Scan") and not sent:
            sent.append(heading)
            kodi.raise_abort()

    monkeypatch.setattr(xbmcgui.DialogProgressBG, "update", aborting)


def _abort_on_opening(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, name: str) -> None:
    """Send Kodi's abort signal (``raise_abort``) as the scan opens a file of that name.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        name: The file name.
    """

    class Hooked(xbmcvfs.File):
        """The fake file, which raises the abort before the named file opens."""

        def __init__(self, filepath: str, mode: str | None = None) -> None:
            """Raise the abort if this is the file, then open it.

            Args:
                filepath: The file path.
                mode: The open mode.
            """
            if filepath.endswith("/" + name):
                kodi.raise_abort()
            super().__init__(filepath, mode)

    monkeypatch.setattr(xbmcvfs, "File", Hooked)


@pytest.mark.parametrize("moment", ["scan dialog first shows", "scan opens a file"])
def test_kodi_shutting_down_during_the_scan_stops_without_deleting_or_notifying(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    moment: str,
) -> None:
    """Kodi's abort, sent only to the monitors alive then, reaches the action's update.

    Kodi 21.3 signals only the monitors that exist at that moment (``kodi/monitor.py``); the
    update must have one before the scan starts, or it would not see the abort and would go on to
    delete ``a.jpg``'s record (confirm is off) and notify.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        moment: When Kodi starts shutting down.
    """
    source = _gone_and_new(make_source, jpeg_bytes)
    _settings(kodi, autoupdate=False, confirm=False)
    _forget_setup(kodi)
    if moment == "scan dialog first shows":
        _abort_at_first_scan_update(monkeypatch, kodi)
    else:
        _abort_on_opening(monkeypatch, kodi, "new.jpg")

    entry.run_default()

    assert (str(source.local_dir), "a.jpg") in _records()
    assert (_questions(kodi), _notifications(kodi)) == ([], [])
    assert _info_lines(kodi)[-1] == STOPPED
