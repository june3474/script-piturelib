"""Tests for the entry-point dispatch in ``picturelib.entry`` (tasks T042).

``run_default`` serves two extension points with one file: Kodi starts the plugin source with
``sys.argv = [plugin URL, handle, "?query"]`` and the script (``RunScript``) with
``sys.argv = [script path, "key=value", ...]``. The library file is the real one in the fake
``addon_data``; the five "cannot open" errors are raised by the real code where the fake allows
it (newer schema, old SQLite, damaged file) and by a stand-in ``open_library`` otherwise.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Callable, Mapping, cast

import fakekodi
import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
from fakekodi import Source
from picturelib import entry
from picturelib.kodi import session, vfs
from picturelib.library.scan import scan
from picturelib.lookup import router
from picturelib.storage import backup, db
from picturelib.ui import common

PLUGIN_ARGV = ["plugin://script.picturelib/v1/albums", "7", "?id=system.random"]
SCRIPT = "/kodi/addons/script.picturelib/default.py"

OPEN_ERRORS = [
    (
        db.DowngradeError("library schema 2 is newer than 1"),
        "Library is from a newer PictureLib. Update the add-on.",
    ),
    (
        db.UnsupportedSqliteError("SQLite 3.22.0 is older than 3.31"),
        "Kodi's SQLite is older than 3.31. Update Kodi.",
    ),
    (db.DatabaseBusyError("database is locked"), "Library is in use. Try again later."),
    (
        backup.BackupError("backup failed: disk full"),
        "Library backup failed. Check free space and try again.",
    ),
    (
        db.DamagedLibraryError("file is not a database"),
        "Library database is damaged. Check the log.",
    ),
]
OPEN_ERROR_IDS = ["downgrade", "old-sqlite", "busy", "backup", "damaged"]
DAMAGED_NOTICE = ("PictureLib", "Library database is damaged. Check the log.")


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


def _directory_ends(kodi: fakekodi.State) -> list[tuple[object, object]]:
    """List how the plugin directory was ended.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(handle, succeeded)`` per ``endOfDirectory`` call.
    """
    return [
        (call.args["handle"], call.args["succeeded"])
        for call in kodi.plugin_calls
        if call.function == "endOfDirectory"
    ]


def _record_routes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the plugin router with a recorder.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The URLs routed, in order.
    """
    routed: list[str] = []
    monkeypatch.setattr(router, "route", routed.append)
    return routed


def _record_action(monkeypatch: pytest.MonkeyPatch, name: str) -> list[dict[str, str]]:
    """Register a recording script action.

    Args:
        monkeypatch: pytest's monkeypatch fixture (restores the action table).
        name: The action name.

    Returns:
        The arguments of each call, in order.
    """
    calls: list[dict[str, str]] = []

    def action(params: Mapping[str, str]) -> None:
        """Record a call.

        Args:
            params: The script arguments.
        """
        calls.append(dict(params))

    monkeypatch.setitem(entry.ACTIONS, name, action)
    return calls


def _fail_open(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Make opening the library raise an error.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        error: The error ``open_library`` raises.
    """

    def open_library() -> sqlite3.Connection:
        """Fail to open.

        Raises:
            Exception: ``error``.
        """
        raise error

    monkeypatch.setattr(db, "open_library", open_library)


def _library_path() -> str:
    """Give the library file in the fake ``addon_data``.

    Returns:
        The local path.
    """
    return vfs.translate(db.LIBRARY_PATH)


# --- plugin ----------------------------------------------------------------------------------


def test_plugin_invocation_hands_the_full_url_to_the_router(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """A ``plugin://`` start goes to ``lookup.router`` with the path and the query.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", PLUGIN_ARGV)
    routed = _record_routes(monkeypatch)
    calls = _record_action(monkeypatch, "albums")

    entry.run_default()

    assert routed == ["plugin://script.picturelib/v1/albums?id=system.random"]
    assert calls == []
    assert _notifications(kodi) == []


def test_plugin_invocation_lists_the_routed_directory(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """The real router answers a contract path: an images listing that succeeded (tasks T077).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", PLUGIN_ARGV)

    entry.run_default()

    assert _directory_ends(kodi) == [(7, True)]
    assert [
        call.args["content"] for call in kodi.plugin_calls if call.function == "setContent"
    ] == ["images"]
    assert _notifications(kodi) == []


def test_plugin_path_of_an_unsupported_version_fails_without_a_notice(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """``/v2/`` is not served: the listing fails (external-lookup §3); nothing is shown.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", ["plugin://script.picturelib/v2/albums", "7", ""])

    entry.run_default()

    assert _directory_ends(kodi) == [(7, False)]
    assert _notifications(kodi) == []


def test_plugin_root_ends_the_listing_failed_then_opens_the_settings(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """Pictures > Add-ons > PictureLib opens the settings, after the directory has ended.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", ["plugin://script.picturelib/", "7", ""])
    ends_when_opened: list[list[tuple[object, object]]] = []
    open_settings = xbmcaddon.Addon.openSettings

    def opening(addon: xbmcaddon.Addon) -> None:
        """Note how the directory had been ended, then open the dialog.

        Args:
            addon: The addon.
        """
        ends_when_opened.append(_directory_ends(kodi))
        open_settings(addon)

    monkeypatch.setattr(xbmcaddon.Addon, "openSettings", opening)

    entry.run_default()

    assert ends_when_opened == [[(7, False)]]
    assert _directory_ends(kodi) == [(7, False)]
    assert kodi.settings_opened == 1
    assert _notifications(kodi) == []


def test_library_that_stops_opening_before_the_router_reads_it_is_reported_once(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """If the router's own open fails (a writer took the lock meanwhile), one notice, one end.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", PLUGIN_ARGV)
    real_open = db.open_library
    opened: list[int] = []

    def open_library() -> sqlite3.Connection:
        """Open the library the first time; find it busy after that.

        Returns:
            The connection.

        Raises:
            DatabaseBusyError: From the second call on.
        """
        opened.append(1)
        if len(opened) > 1:
            raise db.DatabaseBusyError("database is locked")
        return real_open()

    monkeypatch.setattr(db, "open_library", open_library)

    entry.run_default()

    assert len(opened) == 2
    assert _notifications(kodi) == [("PictureLib", "Library is in use. Try again later.")]
    assert _directory_ends(kodi) == [(7, False)]


# --- script ----------------------------------------------------------------------------------


def test_script_action_runs_its_function_with_the_arguments(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """``action=<name>`` runs that action from the table and gets every ``key=value`` argument.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=clean", "folder=사진/가족 여행"])
    routed = _record_routes(monkeypatch)
    clean = _record_action(monkeypatch, "clean")
    other = _record_action(monkeypatch, "albums")

    entry.run_default()

    assert clean == [{"action": "clean", "folder": "사진/가족 여행"}]
    assert (other, routed, kodi.plugin_calls) == ([], [], [])


def _album_window_closes_at_once(kodi: fakekodi.State) -> None:
    """Make the album list window openable; it is closed as soon as it shows.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.window_layouts["script-picturelib-albums.xml"] = {
        common.ALBUMS_LIST: xbmcgui.ControlList,
        common.ALBUMS_CLOSE: xbmcgui.ControlButton,
    }
    kodi.script_window(fakekodi.click(common.ALBUMS_CLOSE))


def test_script_without_arguments_opens_the_settings(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """Started without arguments (Add-ons > Picture add-ons), the script opens the settings.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    _album_window_closes_at_once(kodi)
    monkeypatch.setattr(sys, "argv", [SCRIPT])

    entry.run_default()

    assert kodi.windows == []
    assert kodi.settings_opened == 1
    assert _notifications(kodi) == []


def test_albums_action_opens_the_album_list_window(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """The settings button "Open album manager" (``action=albums``) opens the album list (T095).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    _album_window_closes_at_once(kodi)
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=albums"])

    entry.run_default()

    (window,) = kodi.windows
    shown = cast(xbmcgui.ControlList, window.getControl(common.ALBUMS_LIST))
    # System folded (5 system albums and 7 album nodes) and no user album: the two headings (T178).
    assert [shown.getListItem(i).getLabel() for i in range(shown.size())] == [
        "System (12)",
        "User (0)",
    ]
    assert _notifications(kodi) == []


def test_clean_action_cleans_the_library(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """The settings button "Clean library" (``action=clean``) deletes a gone file's record (T127).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    scan([source.path])
    (source.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", True)
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=clean"])

    entry.run_default()

    conn = db.open_library()
    try:
        remaining = [str(row[0]) for row in conn.execute("SELECT rel_path FROM picture")]
    finally:
        conn.close()
    assert remaining == ["b.jpg"]
    assert _notifications(kodi)[-1] == ("PictureLib", "Library cleaned: deleted 1 records")


def test_export_action_exports_the_library_to_the_picked_folder(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, tmp_path: Path
) -> None:
    """The settings button "Export" (``action=export``) writes the export file (T137).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        tmp_path: pytest's per-test directory.
    """
    kodi.script_dialog("browse", f"{tmp_path}/")
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=export"])

    entry.run_default()

    assert [path.name.startswith("picturelib-export-") for path in tmp_path.iterdir()] == [True]
    assert kodi.dialog_calls[-1].args["message"] == "Exported 0 record(s), 0 album(s)."


def test_import_action_imports_the_picked_file(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    tmp_path: Path,
) -> None:
    """The settings button "Import" (``action=import``) merges the picked file (T137).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
    """
    root = str(make_source({"a.jpg": b"not read"}).local_dir)
    document = {
        "format": "picturelib-export",
        "format_version": 1,
        "pictures": [
            {
                "key": f"{root}/a.jpg",
                "source_root": root,
                "rel_path": "a.jpg",
                "media_type": "image",
                "added_at": "2026-11-01 10:00:00",
                "location_state": 2,
            }
        ],
        "albums": [],
    }
    file = tmp_path / "가져오기.json"
    file.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    kodi.script_dialog("browse", str(file))
    kodi.script_dialog("yesno", True)
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=import"])

    entry.run_default()

    conn = db.open_library()
    try:
        keys = [str(row[0]) for row in conn.execute("SELECT identity_key FROM picture")]
    finally:
        conn.close()
    assert keys == [f"{root}/a.jpg"]
    assert kodi.dialog_calls[-1].args["message"] == "  \u2713 Imported 1 record(s), 0 album(s)."


def test_action_not_in_the_table_says_coming_soon(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """A settings button whose action a later story adds shows "Coming soon." and nothing else.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=no_such_action"])
    albums = _record_action(monkeypatch, "albums")

    entry.run_default()

    assert _notifications(kodi) == [("PictureLib", "Coming soon.")]
    assert (albums, kodi.plugin_calls) == ([], [])


def test_library_is_created_before_the_action_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first start creates the library file at the current schema before any action.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=probe"])
    versions: list[int] = []

    def probe(params: Mapping[str, str]) -> None:
        """Read the library's schema version as the action starts.

        Args:
            params: The script arguments.
        """
        conn = sqlite3.connect(_library_path())
        versions.append(conn.execute("PRAGMA user_version").fetchone()[0])
        conn.close()

    monkeypatch.setitem(entry.ACTIONS, "probe", probe)

    entry.run_default()

    assert versions == [5]


# --- the library cannot be opened ------------------------------------------------------------


@pytest.mark.parametrize(("error", "shown"), OPEN_ERRORS, ids=OPEN_ERROR_IDS)
def test_script_reports_unopenable_library_once_and_runs_no_action(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, error: Exception, shown: str
) -> None:
    """Each reason the library cannot open gets its own notice, once; the action does not run.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        error: The error opening raises.
        shown: The notice's text: what failed and what the user can do (FR-052).
    """
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=clean"])
    clean = _record_action(monkeypatch, "clean")
    _fail_open(monkeypatch, error)

    entry.run_default()

    assert _notifications(kodi) == [("PictureLib", shown)]
    assert clean == []
    assert kodi.plugin_calls == []


@pytest.mark.parametrize(("error", "shown"), OPEN_ERRORS, ids=OPEN_ERROR_IDS)
def test_plugin_reports_unopenable_library_once_and_fails_the_listing(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, error: Exception, shown: str
) -> None:
    """For the plugin, the notice shows once and the listing ends with ``succeeded=False``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        error: The error opening raises.
        shown: The notice's text: what failed and what the user can do (FR-052).
    """
    monkeypatch.setattr(sys, "argv", PLUGIN_ARGV)
    routed = _record_routes(monkeypatch)
    _fail_open(monkeypatch, error)

    entry.run_default()

    assert _notifications(kodi) == [("PictureLib", shown)]
    assert _directory_ends(kodi) == [(7, False)]
    assert routed == []


@pytest.mark.parametrize(("error", "shown"), OPEN_ERRORS, ids=OPEN_ERROR_IDS)
def test_plugin_root_with_an_unopenable_library_notifies_and_does_not_open_the_settings(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, error: Exception, shown: str
) -> None:
    """The plugin root tells why the library cannot be opened and ends; no settings dialog.

    External-lookup §1 exception (user decision 2026-12-08).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        error: The error opening raises.
        shown: The notice's text.
    """
    monkeypatch.setattr(sys, "argv", ["plugin://script.picturelib/", "7", ""])
    _fail_open(monkeypatch, error)

    entry.run_default()

    assert _notifications(kodi) == [("PictureLib", shown)]
    assert _directory_ends(kodi) == [(7, False)]
    assert kodi.settings_opened == 0


def test_newer_library_file_is_refused_with_its_notice(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """A library written by a newer PictureLib (higher schema) is not opened (PRD §7.1).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    db.open_library().close()
    conn = sqlite3.connect(_library_path())
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    monkeypatch.setattr(sys, "argv", [SCRIPT])

    entry.run_default()

    assert _notifications(kodi) == [
        ("PictureLib", "Library is from a newer PictureLib. Update the add-on.")
    ]
    assert kodi.settings_opened == 0


def test_old_sqlite_is_refused_with_its_notice(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """With SQLite older than 3.31 (research R2) the library is not opened.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.30.1")
    monkeypatch.setattr(sys, "argv", PLUGIN_ARGV)

    entry.run_default()

    assert _notifications(kodi) == [
        ("PictureLib", "Kodi's SQLite is older than 3.31. Update Kodi.")
    ]
    assert _directory_ends(kodi) == [(7, False)]


def _damage_library() -> bytes:
    """Put a file that is not a SQLite database where the library belongs.

    Returns:
        Its bytes: Korean and Japanese text, so a rewrite would show.
    """
    path = Path(_library_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "라이브러리가 아닙니다。データベースではありません\n".encode() * 64
    path.write_bytes(content)
    return content


def test_plugin_with_a_damaged_library_file_fails_the_listing_with_one_notice(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """A file SQLite cannot read: one notice, ``succeeded=False``, the file untouched (T266).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    before = _damage_library()
    monkeypatch.setattr(sys, "argv", PLUGIN_ARGV)

    entry.run_default()

    assert _notifications(kodi) == [DAMAGED_NOTICE]
    assert _directory_ends(kodi) == [(7, False)]
    library = Path(_library_path())
    assert library.read_bytes() == before
    assert sorted(path.name for path in library.parent.iterdir()) == ["MyPictures.db"]


def _start_service_updating(kodi: fakekodi.State, make_source: Callable[..., Source]) -> None:
    """Start the service with "Update library on startup" on and a Source; Kodi then shuts down.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    make_source({"a.jpg": b"not read"})
    kodi.settings["autoupdate"] = True
    kodi.on_wait = lambda timeout: setattr(kodi, "abort_requested", True)
    entry.run_service()


@pytest.mark.parametrize(
    "start",
    [
        pytest.param(lambda kodi, make_source: entry.run_default(), id="script"),
        pytest.param(lambda kodi, make_source: entry.run_context_library(), id="context-library"),
        pytest.param(
            lambda kodi, make_source: entry.run_context_slideshow(), id="context-slideshow"
        ),
        pytest.param(_start_service_updating, id="service-update"),
    ],
)
def test_every_entry_point_reports_a_damaged_library_file_once_and_leaves_it(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    start: Callable[[fakekodi.State, Callable[..., Source]], None],
) -> None:
    """Script, both context menus and the service's update each show the notice once (T266).

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        start: Runs the entry point.
    """
    before = _damage_library()
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=albums"])

    start(kodi, make_source)

    assert _notifications(kodi) == [DAMAGED_NOTICE]
    assert Path(_library_path()).read_bytes() == before


def test_action_that_cannot_open_the_library_is_reported(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """An action that opens the library itself (a write job) gets the same notice on failure.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """

    def clean(params: Mapping[str, str]) -> None:
        """Find the library busy.

        Args:
            params: The script arguments.

        Raises:
            DatabaseBusyError: Always.
        """
        raise db.DatabaseBusyError("database is locked")

    monkeypatch.setitem(entry.ACTIONS, "clean", clean)
    monkeypatch.setattr(sys, "argv", [SCRIPT, "action=clean"])

    entry.run_default()

    assert _notifications(kodi) == [("PictureLib", "Library is in use. Try again later.")]


def test_unopenable_library_is_logged_without_credentials(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State
) -> None:
    """The log says why the library did not open; credentials in the reason are hidden.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    monkeypatch.setattr(sys, "argv", [SCRIPT])
    _fail_open(monkeypatch, backup.BackupError("cannot write smb://user:pw@nas/백업"))

    entry.run_default()

    logged = "\n".join(message for message, _ in kodi.log)
    assert "cannot write smb://<CRED>@nas/백업" in logged
    shown = "\n".join(str(m) for _, m in _notifications(kodi))
    assert "user:pw" not in logged + shown


# --- service ---------------------------------------------------------------------------------


def test_service_sets_the_session_id_then_runs_until_kodi_shuts_down(
    kodi: fakekodi.State,
) -> None:
    """The service makes the session ID before its monitor loop and returns on shutdown.

    Args:
        kodi: The fake Kodi state.
    """
    seen: list[str] = []

    def shut_down(timeout: float) -> None:
        """Note the session ID while the service waits; then Kodi shuts down.

        Args:
            timeout: The wait's timeout.
        """
        seen.append(session.get_home_property("PictureLib.Session"))
        kodi.abort_requested = True

    kodi.on_wait = shut_down

    entry.run_service()

    (session_id,) = seen
    uuid.UUID(session_id)


def _library_files() -> list[str]:
    """List the registered files.

    Returns:
        The ``rel_path`` of every record, sorted.
    """
    conn = db.open_library()
    try:
        return [str(row[0]) for row in conn.execute("SELECT rel_path FROM picture ORDER BY 1")]
    finally:
        conn.close()


def _run_service_noting_the_first_wait(kodi: fakekodi.State) -> list[tuple[object, ...]]:
    """Run the service; at its first wait note the registered files and the progress dialogs.

    Kodi shuts down at that first wait.

    Args:
        kodi: The fake Kodi state.

    Returns:
        One ``(registered files, (kind, closed) per progress dialog)`` per wait reached.
    """
    seen: list[tuple[object, ...]] = []

    def at_wait(timeout: float) -> None:
        """Note the state, then shut down.

        Args:
            timeout: The wait's timeout.
        """
        dialogs = [(record.kind, record.closed) for record in kodi.progress]
        seen.append((_library_files(), dialogs))
        kodi.abort_requested = True

    kodi.on_wait = at_wait
    entry.run_service()
    return seen


def test_service_updates_the_library_after_the_menu_property_and_before_waiting(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """With "Update library on startup" on, the update runs between publishing and waiting.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.settings["autoupdate"] = True
    menu_when_shown: list[str] = []
    real_create = xbmcgui.DialogProgressBG.create

    def noting_create(self: xbmcgui.DialogProgressBG, heading: str, message: str = "") -> None:
        """Note the menu property as the update's dialog opens, then open it.

        Args:
            self: The dialog.
            heading: The title.
            message: The text.
        """
        menu_when_shown.append(session.get_home_property(session.MENU_SLIDESHOW))
        real_create(self, heading, message)

    monkeypatch.setattr(xbmcgui.DialogProgressBG, "create", noting_create)

    seen = _run_service_noting_the_first_wait(kodi)

    assert menu_when_shown == ["true"]
    assert seen == [(["a.jpg"], [("background", True)])]


def test_service_does_not_update_the_library_with_the_setting_off(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: Callable[..., bytes]
) -> None:
    """The setting is off by default: with a library, the service only waits.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    db.open_library().close()  # without a library the first start asks (T253)

    seen = _run_service_noting_the_first_wait(kodi)

    assert seen == [([], [])]
    assert kodi.dialog_calls == []


def _observe_question(monkeypatch: pytest.MonkeyPatch, observe: Callable[[], None]) -> None:
    """Run a function while the yes/no question is open, then answer as scripted.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        observe: What happens while the question is open.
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


def _errors(kodi: fakekodi.State) -> list[str]:
    """List the error lines logged.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The lines, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGERROR]


def test_service_asks_to_build_the_library_after_the_menu_property_and_before_waiting(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """Setting off, no library, a Source: the question comes before the first wait; yes scans.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes(), "trip/2024/b.jpg": jpeg_bytes()})
    waits: list[float] = []
    asked: list[tuple[str, int]] = []
    _observe_question(
        monkeypatch,
        lambda: asked.append((session.get_home_property(session.MENU_SLIDESHOW), len(waits))),
    )
    kodi.script_dialog("yesno", True)

    def at_wait(timeout: float) -> None:
        """Note the wait, then shut down.

        Args:
            timeout: The wait's timeout.
        """
        waits.append(timeout)
        kodi.abort_requested = True

    kodi.on_wait = at_wait

    entry.run_service()

    assert asked == [("true", 0)]
    assert len(waits) == 1
    assert _library_files() == ["a.jpg", "trip/2024/b.jpg"]
    assert _errors(kodi) == []


def test_service_with_the_setting_on_asks_nothing_and_updates_as_before(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: Callable[..., bytes]
) -> None:
    """Setting on, no library: no question; the automatic update builds the library.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.settings["autoupdate"] = True

    seen = _run_service_noting_the_first_wait(kodi)

    assert seen == [(["a.jpg"], [("background", True)])]
    assert [call.method for call in kodi.dialog_calls] == ["notification"]
    assert _errors(kodi) == []
    assert [m for m, _ in kodi.log if "first run" in m] == []


def test_service_logs_a_first_run_error_as_such_and_still_waits(kodi: fakekodi.State) -> None:
    """Setting off, no library, a broken ``sources.xml``: one first-run error, then the wait.

    Args:
        kodi: The fake Kodi state.
    """
    (kodi.special["profile"] / "sources.xml").write_text("<sources><pictures>", encoding="utf-8")

    seen = _run_service_noting_the_first_wait(kodi)

    assert seen == [([], [])]
    (logged,) = _errors(kodi)
    assert logged.startswith("[script.picturelib] first run failed: ParseError: ")


def test_service_reports_an_unopenable_library_on_the_first_run_and_still_waits(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """A busy library cannot be created on "no": its notice shows, as at the other entry points.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    _fail_open(monkeypatch, db.DatabaseBusyError("database is locked"))
    kodi.script_dialog("yesno", False)
    waits: list[float] = []

    def at_wait(timeout: float) -> None:
        """Note the wait, then shut down.

        Args:
            timeout: The wait's timeout.
        """
        waits.append(timeout)
        kodi.abort_requested = True

    kodi.on_wait = at_wait

    entry.run_service()

    assert len(waits) == 1
    assert _notifications(kodi) == [("PictureLib", "Library is in use. Try again later.")]


def test_service_logs_an_update_error_and_still_waits(kodi: fakekodi.State) -> None:
    """A broken ``sources.xml`` fails the update; the error is logged and the service waits.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.settings["autoupdate"] = True
    (kodi.special["profile"] / "sources.xml").write_text("<sources><pictures>", encoding="utf-8")

    seen = _run_service_noting_the_first_wait(kodi)

    assert seen == [([], [])]
    (logged,) = [m for m, level in kodi.log if level == xbmc.LOGERROR]
    assert logged.startswith("[script.picturelib] automatic update failed: ParseError: ")


def test_service_reports_an_unopenable_library_during_the_update_and_still_waits(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """A busy library stops the update with its notice, as at the other entry points.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.settings["autoupdate"] = True
    _fail_open(monkeypatch, db.DatabaseBusyError("database is locked"))
    waits: list[float] = []

    def at_wait(timeout: float) -> None:
        """Note the wait, then shut down.

        Args:
            timeout: The wait's timeout.
        """
        waits.append(timeout)
        kodi.abort_requested = True

    kodi.on_wait = at_wait

    entry.run_service()

    assert len(waits) == 1
    assert _notifications(kodi) == [("PictureLib", "Library is in use. Try again later.")]


def _bound_waits(kodi: fakekodi.State, limit: int = 3) -> list[float]:
    """Note every monitor wait, and fail the test at the wait after ``limit``.

    A wait on a monitor that never sees the abort would loop forever; this ends it.

    Args:
        kodi: The fake Kodi state.
        limit: How many waits are allowed.

    Returns:
        The timeouts of the waits, in order.
    """
    waits: list[float] = []

    def bounded(timeout: float) -> None:
        """Note the wait; fail once there are too many.

        Args:
            timeout: The wait's timeout.
        """
        waits.append(timeout)
        if len(waits) > limit:
            pytest.fail(f"still waiting after {limit} waits: the monitor missed Kodi's abort")

    kodi.on_wait = bounded
    return waits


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


def test_service_ends_when_kodi_shuts_down_during_the_update(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """Kodi's abort, sent while the update scans, ends the service's wait at once (Tier 2).

    Kodi 21.3 signals only the monitors alive at that moment, so the service must wait on one
    that already existed; one made afterwards waits forever and Kodi never exits.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    kodi.settings["autoupdate"] = True
    _abort_on_opening(monkeypatch, kodi, "a.jpg")
    waits = _bound_waits(kodi)

    entry.run_service()

    assert waits == [-1]


def test_service_ends_when_kodi_shuts_down_while_asking_to_build_the_library(
    monkeypatch: pytest.MonkeyPatch,
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: Callable[..., bytes],
) -> None:
    """Kodi's abort while the first-run question is open: no library, and the wait ends at once.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()})
    _observe_question(monkeypatch, kodi.raise_abort)
    kodi.script_dialog("yesno", True)
    waits = _bound_waits(kodi)

    entry.run_service()

    assert waits == [-1]
    assert not Path(_library_path()).exists()
    assert _errors(kodi) == []


def test_service_without_sources_creates_no_library_file_or_folder(kodi: fakekodi.State) -> None:
    """Setting off, no Source: the whole service start leaves no library file and no folder.

    So the next start, with a Source added, still finds no library and asks (T253).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.on_wait = lambda timeout: setattr(kodi, "abort_requested", True)

    entry.run_service()

    library = Path(_library_path())
    assert not library.exists()
    assert not library.parent.exists()
    assert kodi.dialog_calls == []
