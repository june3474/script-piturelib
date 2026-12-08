"""Tests for the settings actions Export and Import (tasks T134, export-format.md §1, §3, §4).

The actions run as Kodi runs them from the settings: the user picks a folder or a file in Kodi's
browser (scripted dialogs of the fake), the add-on works against the library in the fake
``addon_data`` and Sources of the fake file system, and every dialog it shows is read back from
the fake. Every expected text is a hand-written literal of the approved English wording.

Rules (export-format §1, §3, §4, PRD §7.13, research R15, R16, tasks T134, T137):

- Export: folder browser, then the modal progress dialog; after it closes, one OK dialog with
  the records and albums written and, only if any, the damaged albums left out. No notification.
  Cancel shows nothing and leaves no file. A write error is the FR-052 failure, credentials
  hidden, and is logged. The export is not a write job.
- Import: file browser with the mask ``.json``; the file is checked in the modal progress
  dialog. A rejected file gets the message of its kind. Then one ``import`` write job: the preview
  in the modal progress dialog, which closes before the yes/no question (default no, never closed
  by itself); on yes the merge. After the job, one OK dialog with the result, and the library
  version changes once if anything was merged. Decline and cancel show nothing. A failed backup
  fails the job and shows its message; an unreadable ``sources.xml`` is a failure, never a
  traceback.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, Sequence, Tuple

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from picturelib.domain.albums import Picture
from picturelib.kodi import session, ui, vfs
from picturelib.library import writer
from picturelib.storage import albums as album_repo
from picturelib.storage import db, readmodels
from picturelib.transfer import importer
from picturelib.transfer.importer import ImportPlan, ImportReport
from picturelib.ui import transfer
from unit.test_strings import parse_po

from integration import library_builder
from integration.library_builder import record

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
EXPORT_FILE = "picturelib-export-20231114-221320.json"

DialogSummary = Tuple[str, object, object]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment; progress then updates on percent changes only.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


# --- helpers -------------------------------------------------------------------------------------


def _dialogs(kodi: fakekodi.State) -> list[DialogSummary]:
    """Summarize every dialog shown, in order.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(method, heading, message)`` per ``Dialog`` call; a browser has no message.
    """
    return [
        (call.method, call.args.get("heading"), call.args.get("message"))
        for call in kodi.dialog_calls
    ]


def _files(folder: Path) -> list[str]:
    """List every entry of a folder, hidden ones included.

    Args:
        folder: The folder.

    Returns:
        The names, sorted.
    """
    return sorted(os.listdir(folder))


def _job_rows(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    return [tuple(row) for row in conn.execute("SELECT kind, status FROM write_job ORDER BY id")]


def _progress_closed_at(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, method: str
) -> list[bool]:
    """Note, at each call of a ``Dialog`` method, whether every progress dialog was closed.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        method: The method, such as ``"ok"``.

    Returns:
        One entry per call, in order; the method still runs as the fake does.
    """
    closed: list[bool] = []
    real: Callable[..., object] = getattr(xbmcgui.Dialog, method)

    def noting(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> object:
        """Note whether the progress dialogs are closed, then run the real method.

        Args:
            self: The dialog.
            *args: Its arguments.
            **kwargs: Its keyword arguments.

        Returns:
            What the fake returns.
        """
        closed.append(all(shown.closed for shown in kodi.progress))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(xbmcgui.Dialog, method, noting)
    return closed


# --- export (export-format §1) -------------------------------------------------------------------


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    """Give the test an empty export folder with a Korean name.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The folder.
    """
    folder = tmp_path / "내보내기"
    folder.mkdir()
    return folder


def test_export_writes_to_the_picked_folder_and_shows_the_counts_in_one_ok_dialog(
    kodi: fakekodi.State, library_db: sqlite3.Connection, dest: Path
) -> None:
    """The folder comes from the folder browser; the result is one OK dialog, no notification.

    Catches: another browser kind or heading, a result shown as a notification, counts of files
    instead of records, a damaged-albums line shown with none damaged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(
        library_db, record("/m/P/a.jpg"), record("/m/P/a.jpg", "/m"), record("/m/P/가족.jpg")
    )
    library_builder.user_album(library_db, "가족 여행")
    kodi.script_dialog("browse", f"{dest}/")

    transfer.run_export()

    assert _dialogs(kodi) == [
        ("browse", "Folder to export to", None),
        ("ok", "PictureLib", "Exported 3 record(s), 1 album(s)."),
    ]
    assert kodi.dialog_calls[0].args["type"] == 0
    assert _files(dest) == [EXPORT_FILE]
    written = json.loads((dest / EXPORT_FILE).read_text(encoding="utf-8"))
    assert [entry["key"] for entry in written["pictures"]] == [
        "/m/P/a.jpg",
        "/m/P/a.jpg",
        "/m/P/가족.jpg",
    ]
    assert [album["name"] for album in written["albums"]] == ["가족 여행"]


def test_export_with_damaged_albums_adds_the_line_that_counts_them(
    kodi: fakekodi.State, library_db: sqlite3.Connection, dest: Path
) -> None:
    """A damaged album left out adds "Excluded L damaged album(s)." on its own line.

    Catches: the line missing, the count of the written albums shown in it, another separator.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(library_db, record("/m/P/a.jpg"))
    library_builder.user_album(library_db, "가족 여행")
    library_builder.user_album(library_db, "정의 없음 1", "smart")  # no definition: damaged
    library_builder.user_album(library_db, "정의 없음 2", "smart")
    kodi.script_dialog("browse", f"{dest}/")

    transfer.run_export()

    assert _dialogs(kodi)[1:] == [
        (
            "ok",
            "PictureLib",
            "Exported 1 record(s), 1 album(s).[CR]Excluded 2 damaged album(s).",
        )
    ]


def test_export_result_dialog_opens_after_the_progress_dialog_closed(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    dest: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The OK dialog is not shown over the progress dialog.

    Catches: the result shown inside the progress dialog's block.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    closed = _progress_closed_at(kodi, monkeypatch, "ok")
    kodi.script_dialog("browse", f"{dest}/")

    transfer.run_export()

    assert len(kodi.progress) == 1
    assert closed == [True]


def test_export_progress_counts_pictures_and_albums_written_without_a_percent_in_the_text(
    kodi: fakekodi.State, library_db: sqlite3.Connection, dest: Path
) -> None:
    """One modal "Writing" stage: records written (pictures + albums) of all; no ``NN%`` text.

    Catches: a background dialog, a total without the albums, a percent written in the text.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(library_db, record("/m/P/a.jpg"), record("/m/P/b.jpg"))
    library_builder.user_album(library_db, "가족 여행")
    kodi.script_dialog("browse", f"{dest}/")

    transfer.run_export()

    (shown,) = kodi.progress
    assert shown.kind == "modal"
    assert [(update.percent, update.message) for update in shown.updates] == [
        (0, "Writing\n0 / 3"),
        (33, "Writing\n1 / 3"),
        (66, "Writing\n2 / 3"),
        (100, "Writing\n3 / 3"),
    ]
    assert shown.closed


def test_cancelled_folder_browser_exports_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection, dest: Path
) -> None:
    """Back in the folder browser ends the action: no progress, no dialog, no file.

    Catches: exporting to Kodi's empty answer (the current folder), a message after cancel.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
    """
    kodi.script_dialog("browse", "")

    transfer.run_export()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse"]
    assert kodi.progress == []
    assert _files(dest) == []


def test_cancel_during_the_export_shows_nothing_and_leaves_no_file(
    kodi: fakekodi.State, library_db: sqlite3.Connection, dest: Path
) -> None:
    """Cancel in the progress dialog: no result dialog, no notification, nothing in the folder.

    Catches: a result dialog with zero counts after cancel, a partial file left.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
    """
    library_builder.add_records(library_db, record("/m/P/a.jpg"), record("/m/P/b.jpg"))
    kodi.cancel_progress_when = lambda updates: len(updates) >= 2
    kodi.script_dialog("browse", f"{dest}/")

    transfer.run_export()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse"]
    assert kodi.progress[0].closed
    assert _files(dest) == []


def test_export_write_failure_is_shown_and_logged_without_credentials(
    kodi: fakekodi.State, library_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """A folder that cannot be written: the approved FR-052 failure; the cause only in the log.

    The share opens with the credentials in the path, but the folder in it does not exist. The
    dialog says what failed and what to check (user's wording, 2026-12-03); the raw reason with
    the temporary file's name goes to the log only, credentials hidden.

    Catches: an unhandled ``OSError`` (a traceback in Kodi), a success dialog, the raw reason or
    "Try again." shown, a log line with ``user:pw``, a failure that is not logged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
    """
    share = tmp_path / "share"
    share.mkdir()
    kodi.add_smb_share("nas", "백업", share)
    kodi.script_dialog("browse", "smb://user:pw@nas/백업/없음/")

    transfer.run_export()

    (failure,) = [dialog for dialog in _dialogs(kodi) if dialog[0] == "ok"]
    _, heading, message = failure
    assert (heading, message) == (
        "Error",
        "Export failed: the file could not be written to the selected folder."
        " Check write permission and free space.",
    )
    errors = [line for line, level in kodi.log if level == xbmc.LOGERROR]
    assert len(errors) == 1
    assert "cannot write smb://<CRED>@nas/백업/없음/" in errors[0]
    assert "Traceback" in errors[0]
    assert not any("user:pw" in line for line, _ in kodi.log)
    assert list(share.iterdir()) == []


def test_export_is_not_a_write_job(
    kodi: fakekodi.State, library_db: sqlite3.Connection, dest: Path
) -> None:
    """The export only reads: it queues no write job, so it never waits for one.

    Catches: running the export through the write job queue.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        dest: The export folder.
    """
    kodi.script_dialog("browse", f"{dest}/")

    transfer.run_export()

    assert _job_rows(library_db) == []
    assert _files(dest) == [EXPORT_FILE]


# --- import (export-format §3, §4) ---------------------------------------------------------------

ID_A = "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40"
ID_B = "0b7d3c51-1e1f-4a8e-8d2a-9c4e5f6a7b8c"
CREATED = "2026-11-02 09:00:00"
IMPORT_QUESTION = "Import?"
# The bullets of the preview and the result (user decision 2026-12-03, AGENTS.md): level 2 is
# U+2713 CHECK MARK after 2 spaces, level 3 U+2022 BULLET after 4, each followed by a space. A
# line that continues a level-3 item after a break starts where the item's text does, behind the
# same bullet made invisible.
LEVEL_2 = "  \u2713 "
LEVEL_3 = "    \u2022 "
LEVEL_3_HIDDEN = "    [COLOR 00FFFFFF]\u2022 [/COLOR]"
HEADING = LEVEL_2 + "Import summary"
# The note on new empty albums, in its two lines (the break is the string's).
EMPTY_NOTE = [
    'If "Delete empty albums automatically" is on, they are deleted the next time pictures or'
    " albums are deleted",
    "(cleaning the library included).",
]
BACKUP_FAILED = "Nothing was imported: the backup could not be made."

JsonObject = Dict[str, Any]
SourceBuilder = Callable[..., Source]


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


def _picture(key: str, root: str, **fields: object) -> JsonObject:
    """Build a picture entry with its required fields, the relative path being the rest of the key.

    Args:
        key: The identity key.
        root: The owning Source root.
        **fields: Optional fields to set.

    Returns:
        The entry.
    """
    entry: JsonObject = {
        "key": key,
        "source_root": root,
        "rel_path": key[len(root) + 1 :],
        "media_type": "image",
        "added_at": "2026-11-01 10:00:00",
        "location_state": 2,
    }
    entry.update(fields)
    return entry


def _standard(public_id: str, name: str, members: Sequence[tuple[str, str]] = ()) -> JsonObject:
    """Build a standard album entry.

    Args:
        public_id: The public ID.
        name: The name.
        members: ``(kind, ref)`` per member, in order.

    Returns:
        The entry.
    """
    return {
        "public_id": public_id,
        "type": "standard",
        "name": name,
        "created_at": CREATED,
        "modified_at": CREATED,
        "members": [{"kind": kind, "ref": ref} for kind, ref in members],
    }


def _document(pictures: Sequence[JsonObject] = (), albums: Sequence[JsonObject] = ()) -> JsonObject:
    """Build a whole export file.

    Args:
        pictures: The picture entries.
        albums: The album entries.

    Returns:
        The file's top-level object.
    """
    return {
        "format": "picturelib-export",
        "format_version": 1,
        "pictures": list(pictures),
        "albums": list(albums),
    }


def _import_file(folder: Path, content: JsonObject | str) -> str:
    """Write the file to import, UTF-8, as the export writes it.

    Args:
        folder: The folder.
        content: The file's top-level object, or its raw text.

    Returns:
        Its path.
    """
    path = folder / "가져오기.json"
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")
    return str(path)


def _source(make_source: SourceBuilder, *files: str) -> str:
    """Create a Source holding files whose content is never read.

    Args:
        make_source: The Source builder.
        *files: The files, ``/``-separated below the root.

    Returns:
        The root's identity key.
    """
    return str(make_source({path: b"not read" for path in files}).local_dir)


def _keys(conn: sqlite3.Connection) -> list[str]:
    """List the keys of every record.

    Args:
        conn: A library connection.

    Returns:
        The identity keys, sorted.
    """
    return [str(row[0]) for row in conn.execute("SELECT identity_key FROM picture ORDER BY 1")]


def _album_names(conn: sqlite3.Connection) -> list[str]:
    """List the names of the user albums.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    rows = conn.execute("SELECT name FROM album WHERE type != 'system' ORDER BY name")
    return [str(row[0]) for row in rows]


def _content(conn: sqlite3.Connection) -> list[str]:
    """Dump the library without the write job queue, to compare its content.

    Args:
        conn: A library connection.

    Returns:
        The statements that rebuild it, except those of ``write_job``.
    """
    return [line for line in conn.iterdump() if "write_job" not in line]


def _backups(kodi: fakekodi.State) -> Path:
    """Give the folder the library's backups go to.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``addon_data/script.picturelib/backups``.
    """
    return kodi.special["profile"] / "addon_data" / "script.picturelib" / "backups"


def _report(**fields: object) -> ImportReport:
    """Build an import report: every count 0 and every list empty, unless given.

    Args:
        **fields: The fields to set.

    Returns:
        The report.
    """
    values: dict[str, object] = {name: 0 for name in ImportReport._fields}
    values.update(missing_roots=(), renamed=(), empty_albums=())
    values.update(fields)
    return ImportReport(**values)  # type: ignore[arg-type]


def test_import_picks_a_json_file_asks_with_the_preview_then_shows_the_result(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
) -> None:
    """File browser with ``.json``, the preview question, the merge, one OK dialog, no notice.

    Catches: a folder browser or no mask, the result as a notification, a merge without asking,
    no merge after yes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
    """
    root = _source(make_source, "2024/가족.jpg")
    key = f"{root}/2024/가족.jpg"
    document = _document([_picture(key, root)], [_standard(ID_A, "가족 여행", [("picture", key)])])
    kodi.script_dialog("browse", _import_file(tmp_path, document))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert _dialogs(kodi) == [
        ("browse", "File to import", None),
        (
            "yesno",
            "PictureLib",
            f"{HEADING}[CR]{LEVEL_3}Add: 1 record(s), 1 album(s)[CR][CR]Import?",
        ),
        ("ok", "PictureLib", f"{LEVEL_2}Imported 1 record(s), 1 album(s)."),
    ]
    browse = kodi.dialog_calls[0].args
    assert (browse["type"], browse["mask"]) == (1, ".json")
    assert _keys(library_db) == [key]
    assert _album_names(library_db) == ["가족 여행"]


def test_preview_question_never_closes_by_itself_and_focuses_no(
    kodi: fakekodi.State, library_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """The question waits for the user, "No" focused (export-format §4, as Clean asks).

    Catches: an autoclose (which would answer for the user), "Yes" as the default.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
    """
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", False)

    transfer.run_import()

    (question,) = [call.args for call in kodi.dialog_calls if call.method == "yesno"]
    assert (question["autoclose"], question["defaultbutton"]) == (0, xbmcgui.DLG_YESNO_NO_BTN)


def test_declined_import_changes_nothing_and_shows_nothing_more(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
    bumps: list[str],
) -> None:
    """Answering "No": no merge, no backup, no result dialog or notice, no version change.

    Catches: merging or backing up before the answer, a result shown after "No".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
        bumps: The library version changes.
    """
    root = _source(make_source, "a.jpg")
    before = _content(library_db)
    kodi.script_dialog(
        "browse", _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    )
    kodi.script_dialog("yesno", False)

    transfer.run_import()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse", "yesno"]
    assert _content(library_db) == before
    assert not _backups(kodi).exists()
    assert bumps == []


def test_merged_import_changes_the_library_version_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
    bumps: list[str],
) -> None:
    """An import that merged signals one library change; the property holds it.

    Catches: no change (widgets would not refresh), or two (the writer's and the action's).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
        bumps: The library version changes.
    """
    root = _source(make_source, "a.jpg")
    kodi.script_dialog(
        "browse", _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    )
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert len(bumps) == 1
    assert session.library_version() == bumps[0]


def test_import_that_merged_nothing_keeps_the_library_version_and_still_shows_the_result(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
    bumps: list[str],
) -> None:
    """Importing the same file again merges nothing: no version change, the OK dialog as ever.

    Catches: a version change after an import that wrote nothing (widgets would refresh for no
    reason), the result dialog dropped along with it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
        bumps: The library version changes.
    """
    root = _source(make_source, "a.jpg")
    path = _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    for _ in range(2):
        kodi.script_dialog("browse", path)
        kodi.script_dialog("yesno", True)
        transfer.run_import()

    assert len(bumps) == 1
    assert _dialogs(kodi)[-1] == (
        "ok",
        "PictureLib",
        f"{LEVEL_2}Imported 0 record(s), 0 album(s).[CR][CR]"
        f"{LEVEL_3}Skipped item(s) that already exist or cannot be imported"
        f" (1 record(s), 0 album(s)).[CR]{LEVEL_3_HIDDEN}Check the log.",
    )


def test_preview_question_is_asked_inside_the_running_import_job(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While the question is open the ``import`` job runs, so other writes wait (export-format §4).

    Catches: previewing and asking outside the write job queue.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    seen: list[list[tuple[object, object]]] = []
    real = xbmcgui.Dialog.yesno

    def noting(self: xbmcgui.Dialog, *args: Any, **kwargs: Any) -> bool:
        """Note the write jobs, then answer as scripted.

        Args:
            self: The dialog.
            *args: Its arguments.
            **kwargs: Its keyword arguments.

        Returns:
            The scripted answer.
        """
        seen.append(_job_rows(library_db))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", noting)
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert seen == [[("import", "running")]]
    assert _job_rows(library_db) == [("import", "succeeded")]


def test_preview_question_opens_after_the_progress_dialogs_closed(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The file check and the preview each show a modal progress dialog, closed before asking.

    Catches: the question shown over the preview's progress dialog.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    closed = _progress_closed_at(kodi, monkeypatch, "yesno")
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", False)

    transfer.run_import()

    assert [shown.kind for shown in kodi.progress] == ["modal", "modal"]
    assert closed == [True]


def test_import_result_dialog_opens_after_the_job_ended_and_its_progress_closed(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The result does not hold up other jobs: the job has ended when the OK dialog opens.

    Catches: the result shown inside the job, or over the merge's progress dialog.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    jobs_seen: list[list[tuple[object, object]]] = []
    closed = _progress_closed_at(kodi, monkeypatch, "ok")
    real = xbmcgui.Dialog.ok

    def noting(self: xbmcgui.Dialog, heading: str, message: str) -> bool:
        """Note the write jobs, then show the dialog as the fake does.

        Args:
            self: The dialog.
            heading: The title.
            message: The text.

        Returns:
            What the fake returns.
        """
        jobs_seen.append(_job_rows(library_db))
        return real(self, heading, message)

    monkeypatch.setattr(xbmcgui.Dialog, "ok", noting)
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert jobs_seen == [[("import", "succeeded")]]
    assert closed == [True]
    assert len(kodi.progress) == 3


def test_cancelled_file_browser_imports_nothing(
    kodi: fakekodi.State, library_db: sqlite3.Connection
) -> None:
    """Back in the file browser ends the action: no progress, no job, no dialog.

    Catches: reading Kodi's empty answer as a file.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
    """
    kodi.script_dialog("browse", "")

    transfer.run_import()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse"]
    assert kodi.progress == []
    assert _job_rows(library_db) == []


def test_cancel_while_checking_the_file_queues_no_job_and_shows_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
) -> None:
    """Cancel in the file check: no write job, no question, no message (research R15).

    Catches: starting the job with no plan, a message after cancel.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
    """
    root = _source(make_source, "a.jpg")
    kodi.cancel_progress_when = lambda updates: True
    kodi.script_dialog(
        "browse", _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    )

    transfer.run_import()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse"]
    assert _job_rows(library_db) == []
    assert _keys(library_db) == []


def test_cancel_in_the_preview_asks_nothing_and_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
    bumps: list[str],
) -> None:
    """Cancel in the preview's progress dialog: no question, no merge, no message.

    Catches: asking with no preview, merging after the cancel.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
        bumps: The library version changes.
    """
    root = _source(make_source, "a.jpg")
    before = _content(library_db)
    kodi.cancel_progress_when = lambda updates: len(kodi.progress) >= 2
    kodi.script_dialog(
        "browse", _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    )

    transfer.run_import()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse"]
    assert _content(library_db) == before
    assert bumps == []


def test_cancel_in_the_merge_shows_nothing_and_keeps_the_library_version(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
    bumps: list[str],
) -> None:
    """Cancel in the merge: rolled back, the job still succeeded, no result dialog, no change.

    Catches: a result dialog with zero counts, a version change for nothing merged, a cancel
    taken for a failure (an error dialog).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
        bumps: The library version changes.
    """
    root = _source(make_source, "a.jpg")
    before = _content(library_db)
    kodi.cancel_progress_when = lambda updates: len(kodi.progress) >= 3
    kodi.script_dialog(
        "browse", _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    )
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert [method for method, _, _ in _dialogs(kodi)] == ["browse", "yesno"]
    assert _content(library_db) == before
    assert _job_rows(library_db) == [("import", "succeeded")]
    assert bumps == []


@pytest.mark.parametrize(
    ("content", "shown"),
    [
        ("이것은 JSON이 아닙니다", "This is not a PictureLib export file, or it cannot be read."),
        (
            {**_document(), "format_version": 3},
            "This file was made by a newer version of PictureLib. Update the add-on and try again.",
        ),
        (
            _document([{"key": 1}]),
            "Nothing was imported: the file content does not match the format. Check the log.",
        ),
    ],
    ids=["not-an-export", "newer-version", "invalid"],
)
def test_rejected_file_shows_the_message_of_its_kind_and_queues_no_job(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    content: JsonObject | str,
    shown: str,
) -> None:
    """A file rejected before anything starts gets the approved message of its kind (§3).

    Catches: a message of another kind, a traceback, a failure dialog, a job queued anyway.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        content: The file.
        shown: The message.
    """
    kodi.script_dialog("browse", _import_file(tmp_path, content))

    transfer.run_import()

    assert _dialogs(kodi)[1:] == [("ok", "PictureLib", shown)]
    assert _job_rows(library_db) == []
    assert kodi.progress[0].closed


def test_failed_backup_fails_the_job_and_shows_its_message_with_the_reason_logged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
    bumps: list[str],
) -> None:
    """No backup, no import: the job fails, the approved message shows, the cause is logged.

    The backup folder's name is taken by a file, so it cannot be created.

    Catches: a merge without a backup, the job left ``succeeded``, the migration's backup notice
    or a bare FR-052 reason shown instead, the cause not logged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
        bumps: The library version changes.
    """
    root = _source(make_source, "a.jpg")
    _backups(kodi).write_text("not a folder", encoding="utf-8")
    kodi.script_dialog(
        "browse", _import_file(tmp_path, _document([_picture(f"{root}/a.jpg", root)]))
    )
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert _dialogs(kodi)[2:] == [("ok", "PictureLib", BACKUP_FAILED)]
    assert _job_rows(library_db) == [("import", "failed")]
    assert _keys(library_db) == []
    assert bumps == []
    errors = [line for line, level in kodi.log if level == xbmc.LOGERROR]
    assert any("backup failed: " in line for line in errors)


def test_unreadable_sources_file_is_shown_as_a_failure_and_logged(
    kodi: fakekodi.State, library_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """A broken ``sources.xml`` stops the import before its job: FR-052 failure, logged.

    Catches: an unhandled ``ParseError`` (a traceback in Kodi), a broken file taken for "no
    Sources" (every record would be skipped without a word), a job queued anyway.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
    """
    (kodi.special["profile"] / "sources.xml").write_text("<sources><pictures>", encoding="utf-8")
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))

    transfer.run_import()

    (failure,) = _dialogs(kodi)[1:]
    _, heading, message = failure
    assert heading == "Error"
    assert str(message).startswith("Import failed: ")
    assert str(message).endswith(". Try again.")
    assert any("ParseError" in line for line, level in kodi.log if level == xbmc.LOGERROR)
    assert _job_rows(library_db) == []


def _answer_preview(monkeypatch: pytest.MonkeyPatch, report: ImportReport) -> None:
    """Make the preview report a given result; the rest of the import is real.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        report: What the preview reports.
    """

    def previewing(
        conn: sqlite3.Connection, plan: ImportPlan, progress: ui.Progress
    ) -> ImportReport:
        """Report the given result.

        Args:
            conn: The job's connection.
            plan: The checked file.
            progress: The preview's progress.

        Returns:
            ``report``.
        """
        return report

    monkeypatch.setattr(importer, "preview", previewing)


SKIP = "Item(s) to skip"
RENAME = "Album(s) to rename"
LOSING = "album(s) losing member(s) or condition(s)"
PREVIEW_CASES = [
    ({}, []),
    ({"records_added": 2, "albums_added": 3}, []),
    ({"records_filled": 4}, ["Update: 4 record(s), 0 album(s)"]),
    ({"albums_changed": 5}, ["Update: 0 record(s), 5 album(s)"]),
    ({"records_unchanged": 6}, [f"{SKIP} (record(s): 6, album(s): 0): 6 already present"]),
    (
        {"records_no_source": 8},
        [f"{SKIP} (record(s): 8, album(s): 0): 8 without a picture source"],
    ),
    ({"records_inaccessible": 9}, [f"{SKIP} (record(s): 9, album(s): 0): 9 inaccessible"]),
    (
        {"records_unchanged": 1, "records_no_source": 2, "records_inaccessible": 4},
        [
            f"{SKIP} (record(s): 7, album(s): 0):"
            " 1 already present, 2 without a picture source, 4 inaccessible"
        ],
    ),
    (
        {"records_no_source": 2, "records_inaccessible": 3, "albums_system": 1},
        [f"{SKIP} (record(s): 5, album(s): 1): 2 without a picture source, 3 inaccessible"],
    ),
    (
        {"albums_unchanged": 1, "albums_smart_kept": 2, "albums_other_type": 3, "albums_system": 4},
        [f"{SKIP} (record(s): 0, album(s): 10)"],
    ),
    (
        {"renamed": (("여행", "여행 (2)"), ("가족", "가족 (2)"))},
        [f"{RENAME}: 2, {LOSING}: 0"],
    ),
    ({"albums_with_left_out": 3}, [f"{RENAME}: 0, {LOSING}: 3"]),
    (
        {"renamed": (("여행", "여행 (2)"),), "albums_with_left_out": 2},
        [f"{RENAME}: 1, {LOSING}: 2"],
    ),
    (
        {"missing_roots": ("/old/P", "smb://nas/사진")},
        ["Unregistered picture source(s): /old/P, smb://nas/사진"],
    ),
    (
        {
            "members_left_out": 3,
            "conditions_left_out": 4,
            "posters_left_out": 2,
            "empty_albums": ("빈 앨범",),
        },
        [],
    ),
]


@pytest.mark.parametrize(
    ("fields", "middle"),
    PREVIEW_CASES,
    ids=[
        "nothing",
        "added",
        "filled",
        "changed",
        "unchanged",
        "no-source",
        "inaccessible",
        "every-reason",
        "zero-reason-left-out",
        "albums-only",
        "renamed",
        "albums-losing",
        "renamed-and-losing",
        "missing-roots",
        "not-in-the-preview",
    ],
)
def test_preview_shows_the_first_and_last_lines_and_the_others_only_with_a_count(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fields: dict[str, object],
    middle: list[str],
) -> None:
    """The question's lines follow export-format §4 "확인 창", each count from its own field.

    The heading and line 1 (new records and albums) always, each line after the heading as a
    bullet; the others only if one of their numbers is above 0; then an empty line and "Import?".

    Catches: a line shown at 0 or missing above 0, a number from another field, a sum that
    leaves a part out, the Sources joined another way.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        fields: The preview's non-zero fields.
        middle: The lines expected between line 1 and the question.
    """
    report = _report(**fields)
    _answer_preview(monkeypatch, report)
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", False)

    transfer.run_import()

    first = f"Add: {report.records_added} record(s), {report.albums_added} album(s)"
    bulleted = [LEVEL_3 + line for line in [first, *middle]]
    (question,) = [message for method, _, message in _dialogs(kodi) if method == "yesno"]
    assert question == "[CR]".join([HEADING, *bulleted, "", IMPORT_QUESTION])


def test_korean_preview_is_laid_out_as_the_user_decided(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In Korean the question reads exactly as the user laid it out (2026-12-03).

    Kodi in Korean is stood in for by ``ui.tr`` returning the ``ko_kr`` ``msgstr``; every line
    shows.

    Catches: a bullet or heading mark changed, the indent lost, no empty line before the
    question, the Korean wording drifting from the user's.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = fakekodi.REPO_ROOT / "resources/language/resource.language.ko_kr/strings.po"
    korean = {i: msgstr for i, (_, msgstr) in parse_po(path.read_text(encoding="utf-8")).items()}
    report = _report(
        records_added=2,
        albums_added=1,
        records_filled=3,
        albums_changed=4,
        records_unchanged=1,
        records_no_source=2,
        records_inaccessible=4,
        albums_system=1,
        renamed=(("여행", "여행 (2)"),),
        albums_with_left_out=2,
        missing_roots=("/old/P", "smb://nas/사진"),
    )
    _answer_preview(monkeypatch, report)
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", False)
    monkeypatch.setattr(ui, "tr", korean.__getitem__)

    transfer.run_import()

    (question,) = [message for method, _, message in _dialogs(kodi) if method == "yesno"]
    assert str(question).split("[CR]") == [
        "  \u2713 가져오기 요약",
        "    \u2022 추가: 2 레코드, 1 앨범",
        "    \u2022 갱신: 3 레코드, 4 앨범",
        "    \u2022 건너뛰는 항목(레코드 7, 앨범 1): 이미 있음 1, 사진 소스 없음 2, 접근 불가 4",
        "    \u2022 이름이 바뀌는 앨범 1, 구성원·조건이 빠지는 앨범 2",
        "    \u2022 미등록 사진 소스: /old/P, smb://nas/사진",
        "",
        "가져올까요?",
    ]


def _answer_import(monkeypatch: pytest.MonkeyPatch, report: ImportReport | None) -> None:
    """Make the merge report a given result; the rest of the import is real.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        report: What the merge reports.
    """

    def merging(
        job: writer.WriteJob, plan: ImportPlan, progress: ui.Progress
    ) -> ImportReport | None:
        """Report the given result.

        Args:
            job: The running job.
            plan: The checked file.
            progress: The merge's progress.

        Returns:
            ``report``.
        """
        return report

    monkeypatch.setattr(importer, "apply_import", merging)


def _skipped(records: int, albums: int) -> list[str]:
    """Give the result's skip item: two lines, the second behind the invisible bullet.

    Args:
        records: K.
        albums: L.

    Returns:
        Its lines.
    """
    return [
        f"{LEVEL_3}Skipped item(s) that already exist or cannot be imported"
        f" ({records} record(s), {albums} album(s)).",
        f"{LEVEL_3_HIDDEN}Check the log.",
    ]


NOTE_LINES = [LEVEL_3_HIDDEN + line for line in EMPTY_NOTE]


@pytest.mark.parametrize(
    ("fields", "lines"),
    [
        ({}, [f"{LEVEL_2}Imported 0 record(s), 0 album(s)."]),
        (
            {"records_added": 1, "records_filled": 2, "albums_added": 3, "albums_changed": 4},
            [f"{LEVEL_2}Imported 3 record(s), 7 album(s)."],
        ),
        (
            {"records_unchanged": 1, "records_no_source": 2, "records_inaccessible": 4},
            [f"{LEVEL_2}Imported 0 record(s), 0 album(s).", "", *_skipped(7, 0)],
        ),
        (
            {"albums_system": 2},
            [f"{LEVEL_2}Imported 0 record(s), 0 album(s).", "", *_skipped(0, 2)],
        ),
        (
            {"empty_albums": ("가족 여행", "빈 앨범")},
            [
                f"{LEVEL_2}Imported 0 record(s), 0 album(s).",
                "",
                f"{LEVEL_3}Created 2 empty album(s): 가족 여행, 빈 앨범",
                *NOTE_LINES,
            ],
        ),
        (
            {"records_unchanged": 7, "empty_albums": ("빈 앨범",)},
            [
                f"{LEVEL_2}Imported 0 record(s), 0 album(s).",
                "",
                *_skipped(7, 0),
                f"{LEVEL_3}Created 1 empty album(s): 빈 앨범",
                *NOTE_LINES,
            ],
        ),
        (
            {"renamed": (("a", "a (2)"),), "members_left_out": 1, "missing_roots": ("/old/P",)},
            [f"{LEVEL_2}Imported 0 record(s), 0 album(s)."],
        ),
    ],
    ids=[
        "nothing",
        "imported",
        "records-skipped",
        "albums-skipped",
        "empty-albums",
        "skipped-and-empty",
        "preview-only",
    ],
)
def test_result_dialog_shows_the_first_line_and_the_others_only_when_they_apply(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fields: dict[str, object],
    lines: list[str],
) -> None:
    """The OK dialog's lines follow export-format §4 "결과": N, M always; K, L and E if any.

    Layout (user decision 2026-12-03): N, M at level 2; if a detail item follows, an empty line,
    then the skip and the empty-album items at level 3, the note continuing the latter. Every
    line after a break inside an item starts behind an invisible level-3 bullet.

    Catches: N without the filled records or M without the changed albums, the skip line at 0
    or missing above 0, the empty albums without their note, the preview's lines in the result,
    an empty line with nothing after it, a continued line with a visible bullet or none at all.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        fields: The import's non-zero fields.
        lines: The dialog's lines.
    """
    _answer_import(monkeypatch, _report(**fields))
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert _dialogs(kodi)[2:] == [("ok", "PictureLib", "[CR]".join(lines))]


@pytest.mark.parametrize(
    ("fields", "changes"),
    [
        ({"records_added": 1}, 1),
        ({"records_filled": 1}, 1),
        ({"albums_added": 1, "empty_albums": ("빈 앨범",)}, 1),
        ({"albums_changed": 1}, 1),
        ({}, 0),
        ({"records_unchanged": 1, "records_no_source": 2, "records_inaccessible": 4}, 0),
        ({"albums_unchanged": 1, "albums_smart_kept": 2, "albums_other_type": 3}, 0),
        ({"albums_system": 1, "members_left_out": 1, "posters_left_out": 1}, 0),
    ],
    ids=[
        "added",
        "filled",
        "album-added",
        "album-changed",
        "nothing",
        "records-skipped",
        "albums-skipped",
        "left-out",
    ],
)
def test_library_version_changes_once_only_if_the_import_merged_something(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bumps: list[str],
    fields: dict[str, object],
    changes: int,
) -> None:
    """Each kind of write changes the version once; skipped and left-out entries alone do not.

    Catches: a version change after an import that wrote nothing, none after one that only
    filled in records, added an album (an empty one too) or changed one.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        bumps: The library version changes.
        fields: The import's non-zero fields.
        changes: The version changes expected.
    """
    _answer_import(monkeypatch, _report(**fields))
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert len(bumps) == changes
    assert [method for method, _, _ in _dialogs(kodi)] == ["browse", "yesno", "ok"]


def test_korean_result_is_laid_out_as_the_user_decided(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In Korean the result dialog reads exactly as the user laid it out (2026-12-03).

    Kodi in Korean is stood in for by ``ui.tr`` returning the ``ko_kr`` ``msgstr``; every line
    shows.

    Catches: a bullet or its indent changed, the empty line missing, a continued line's bullet
    visible or gone (its text would not line up), a break moved, the Korean wording drifting
    from the user's.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = fakekodi.REPO_ROOT / "resources/language/resource.language.ko_kr/strings.po"
    korean = {i: msgstr for i, (_, msgstr) in parse_po(path.read_text(encoding="utf-8")).items()}
    report = _report(
        records_added=2,
        records_filled=1,
        albums_added=2,
        records_no_source=4,
        albums_system=1,
        empty_albums=("가족 여행", "빈 앨범"),
    )
    _answer_import(monkeypatch, report)
    kodi.script_dialog("browse", _import_file(tmp_path, _document()))
    kodi.script_dialog("yesno", True)
    monkeypatch.setattr(ui, "tr", korean.__getitem__)

    transfer.run_import()

    (result,) = [message for method, _, message in _dialogs(kodi) if method == "ok"]
    assert str(result).split("[CR]") == [
        "  \u2713 3 레코드, 2 앨범을 가져왔습니다.",
        "",
        "    \u2022 이미 있거나 가져올 수 없는 항목(4 레코드, 1 앨범)은 건너뛰었습니다.",
        "    [COLOR 00FFFFFF]\u2022 [/COLOR]로그를 확인하세요.",
        "    \u2022 빈 앨범 2개가 생성되었습니다: 가족 여행, 빈 앨범",
        '    [COLOR 00FFFFFF]\u2022 [/COLOR]"빈 앨범 자동 삭제"가 켜져 있으면 다음에 사진이나'
        " 앨범을 삭제할 때",
        "    [COLOR 00FFFFFF]\u2022 [/COLOR](라이브러리 정리 포함) 함께 지워집니다.",
    ]


def test_import_of_every_kind_of_entry_shows_every_line_of_the_preview_and_the_result(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    tmp_path: Path,
) -> None:
    """The real engine's preview and result fill every line, with the counts the merge made.

    The file has: a record to fill in (a), a new one (b), one already complete (c), one whose
    file is gone (d), one of a root that is no Source; the library's album to add a member to,
    a new album whose name is taken and whose only member resolves to nothing (so it is renamed,
    loses its member and is left empty), and a system album row.

    Catches: a report field shown in the wrong line, the preview's report taken for the
    result's (or the other way round).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        tmp_path: pytest's per-test directory.
    """
    root = _source(make_source, "a.jpg", "b.jpg", "c.jpg")
    library_builder.add_records(
        library_db, record(f"{root}/a.jpg", root), record(f"{root}/c.jpg", root, taken_at=CREATED)
    )
    with db.transaction(library_db):
        album_repo.create_imported(library_db, "standard", ID_A, "가족 여행", CREATED, CREATED)
    library_builder.user_album(library_db, "여행")
    pictures = [
        _picture(f"{root}/a.jpg", root, taken_at="2024-05-03 11:58:21"),
        _picture(f"{root}/b.jpg", root),
        _picture(f"{root}/c.jpg", root, taken_at="2024-05-03 11:58:21"),
        _picture(f"{root}/d.jpg", root),
        _picture("/old/P/x.jpg", "/old/P"),
    ]
    albums = [
        _standard(ID_A, "가족 여행", [("picture", f"{root}/b.jpg")]),
        _standard(ID_B, "여행", [("picture", "/old/P/x.jpg")]),
        {"public_id": "system.recent"},
    ]
    kodi.script_dialog("browse", _import_file(tmp_path, _document(pictures, albums)))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    assert _dialogs(kodi)[1:] == [
        (
            "yesno",
            "PictureLib",
            "  \u2713 Import summary"
            "[CR]    \u2022 Add: 1 record(s), 1 album(s)"
            "[CR]    \u2022 Update: 1 record(s), 1 album(s)"
            "[CR]    \u2022 Item(s) to skip (record(s): 3, album(s): 1):"
            " 1 already present, 1 without a picture source, 1 inaccessible"
            "[CR]    \u2022 Album(s) to rename: 1, album(s) losing member(s) or condition(s): 1"
            "[CR]    \u2022 Unregistered picture source(s): /old/P"
            "[CR][CR]Import?",
        ),
        (
            "ok",
            "PictureLib",
            "[CR]".join(
                [
                    f"{LEVEL_2}Imported 2 record(s), 2 album(s).",
                    "",
                    *_skipped(3, 1),
                    f"{LEVEL_3}Created 1 empty album(s): 여행 (2)",
                    *NOTE_LINES,
                ]
            ),
        ),
    ]


def test_exported_library_with_korean_names_is_restored_by_importing_it_into_an_empty_one(
    kodi: fakekodi.State, make_source: SourceBuilder, dest: Path
) -> None:
    """Export then import through the two actions: Korean names round-trip through UTF-8.

    The library file is deleted between the two, so the import starts from an empty library.

    Catches: a name or path changed on the way (mojibake, escaping, normalisation), members out
    of order.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        dest: The export folder.
    """
    root = _source(make_source, "2024/서울/가.jpg", "2024/서울/나.jpg")
    first, second = f"{root}/2024/서울/나.jpg", f"{root}/2024/서울/가.jpg"
    conn = db.open_library()
    try:
        ids = library_builder.add(conn, record(first, root), record(second, root))
        with db.transaction(conn):
            album_id = album_repo.create_imported(
                conn, "standard", ID_A, "가족 여행 🎉", CREATED, CREATED
            )
            album_repo.append_members(
                conn, album_id, [Picture(ids[first], first), Picture(ids[second], second)]
            )
    finally:
        conn.close()
    kodi.script_dialog("browse", f"{dest}/")
    transfer.run_export()
    library = Path(vfs.translate(db.LIBRARY_PATH))
    for leftover in library.parent.glob(library.name + "*"):
        leftover.unlink()
    kodi.script_dialog("browse", str(dest / EXPORT_FILE))
    kodi.script_dialog("yesno", True)

    transfer.run_import()

    conn = db.open_library()
    try:
        assert _keys(conn) == [second, first]
        assert _album_names(conn) == ["가족 여행 🎉"]
        album = readmodels.album_row(conn, ID_A)
        assert album is not None
        members = album_repo.members(conn, album.id)
    finally:
        conn.close()
    assert [m.identity_key for m in members if isinstance(m, Picture)] == [first, second]
    assert len(members) == 2
    assert _dialogs(kodi)[-1] == ("ok", "PictureLib", f"{LEVEL_2}Imported 2 record(s), 1 album(s).")
