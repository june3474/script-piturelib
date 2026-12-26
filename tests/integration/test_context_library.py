"""Tests for the "PictureLib..." context menu (tasks T051, T062, PRD §7.3.2).

Kodi starts ``context_library.py`` with the item the menu was opened on in ``sys.listitem``
(``CContextItemAddonInvoker``, research R20); the tests set it with ``monkeypatch``. The script
looks the item up and offers only what fits it:

- an unregistered picture: "Add to PictureLib"
- a registered picture: "Remove from PictureLib"
- a Source or a folder: "Scan recursively" and "Remove from PictureLib"
- a multipath Source (``multipath://`` + each path URL-encoded, each followed by ``/``, as
  ``CMultiPathDirectory::ConstructMultiPath`` builds it): the same two, acting on its parts that
  lie in a Picture Source, in one job (T195)
- a path in no Picture Source: a notice, nothing else

Every write is a write job (``run_write_job``). A choice that changed records ends with exactly
one ``Container.Refresh``, after the job; anything else refreshes nothing. Every expected value is
a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import sys
import unicodedata
import uuid
from pathlib import Path
from typing import Callable

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from picturelib import entry
from picturelib.library.scan import scan
from picturelib.storage import db

ADD, REMOVE, SCAN = "Add to PictureLib", "Remove from PictureLib", "Scan recursively"
# Kodi's answers to the removal confirmation by button slot (T191): yes = "Remove", no = "Remove,
# never add again", custom = "Cancel" (Estuary's left-to-right order); -1 is Back.
CANCELLED, NEVER_ADD, REMOVE_ONLY, CANCEL = -1, 0, 1, 2
SAJIN_NFC = "사진"  # "사진" (photo)
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN_NFC)
ADDED = "2023-11-14 22:13:20"

JpegBuilder = Callable[..., bytes]
Focus = Callable[[str], None]


@pytest.fixture
def focus(monkeypatch: pytest.MonkeyPatch) -> Focus:
    """Give the test a way to open the menu on an item, as Kodi sets ``sys.listitem``.

    Args:
        monkeypatch: pytest's monkeypatch fixture (removes ``sys.listitem`` afterwards).

    Returns:
        Sets ``sys.listitem`` to an item with the given path.
    """

    def open_on(path: str) -> None:
        """Put the item Kodi hands the script into ``sys.listitem``.

        Args:
            path: The item's path, as the Pictures window has it.
        """
        monkeypatch.setattr(sys, "listitem", xbmcgui.ListItem(path=path), raising=False)

    return open_on


def _choices(kodi: fakekodi.State) -> list[object]:
    """List the entries of every ``select`` dialog shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The entry lists, in order.
    """
    return [call.args["list"] for call in kodi.dialog_calls if call.method == "select"]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _keys(conn: sqlite3.Connection) -> list[str]:
    """List the registered identity keys.

    Args:
        conn: A library connection.

    Returns:
        The keys, sorted.
    """
    return [str(key) for (key,) in conn.execute("SELECT identity_key FROM picture ORDER BY 1")]


def _new_jobs(conn: sqlite3.Connection, after: int) -> list[tuple[object, object]]:
    """List the write jobs requested after a known job ID.

    Args:
        conn: A library connection.
        after: The last job ID before the action.

    Returns:
        ``(kind, status)`` per newer job, in request order.
    """
    rows = conn.execute("SELECT kind, status FROM write_job WHERE id > ? ORDER BY id", (after,))
    return [(row[0], row[1]) for row in rows.fetchall()]


def _last_job_id(conn: sqlite3.Connection) -> int:
    """Give the newest write job ID.

    Args:
        conn: A library connection.

    Returns:
        The ID; ``0`` without jobs.
    """
    return int(conn.execute("SELECT coalesce(max(id), 0) FROM write_job").fetchone()[0])


def _photos(make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, **kind: str) -> Source:
    """Create a Source with ``trip/a.jpg``, ``trip/b.jpg`` and ``home/d.jpg``, and scan it.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        **kind: ``kind="smb"`` for an SMB Source with credentials in its path.

    Returns:
        The Source.
    """
    tree = {"trip/a.jpg": jpeg_bytes(), "trip/b.jpg": jpeg_bytes(), "home/d.jpg": jpeg_bytes()}
    source = make_source(tree, **kind)
    scan([source.path])
    return source


# --- what the menu offers -------------------------------------------------------------------


@pytest.mark.parametrize("name", ["new.jpg", "NEW.JPG", "clip.mp4"])
def test_unregistered_picture_offers_only_add(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    name: str,
) -> None:
    """A picture or video clip that is not registered offers "Add to PictureLib" alone.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        name: The file name.
    """
    source = make_source({name: jpeg_bytes()})
    focus(f"{source.path}{name}")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[ADD]]
    assert kodi.dialog_calls[0].args["heading"] == "PictureLib"


def test_registered_picture_offers_only_remove(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """A registered picture offers "Remove from PictureLib" alone.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[REMOVE]]


def test_picture_with_a_record_under_one_of_its_sources_offers_only_remove(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """Any record makes a picture registered (PRD §7.3.2), even if a nested Source lacks one.

    ``trip`` became a Source after the scan, so only the outer Source has a record.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    (kodi.special["profile"] / "sources.xml").write_text(
        "<sources><pictures>"
        f"<source><name>outer</name><path>{source.path}</path></source>"
        f"<source><name>trip</name><path>{source.path}trip/</path></source>"
        "</pictures></sources>",
        encoding="utf-8",
    )
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[REMOVE]]


@pytest.mark.parametrize("below", ["", "trip/", "never/scanned/"], ids=["source", "folder", "new"])
def test_source_or_folder_offers_scan_and_remove(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    below: str,
) -> None:
    """A Source root, a registered folder and an unscanned folder offer scan and remove.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        below: The folder below the Source root, with a trailing ``/`` as Kodi lists folders.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "never" / "scanned").mkdir(parents=True)
    focus(f"{source.path}{below}")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[SCAN, REMOVE]]


def test_folder_named_like_a_picture_offers_scan_and_remove(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """Kodi lists folders with a trailing ``/``; a folder called ``holiday.jpg`` is a folder.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"holiday.jpg/a.jpg": jpeg_bytes()})
    focus(f"{source.path}holiday.jpg/")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[SCAN, REMOVE]]


@pytest.mark.parametrize("path", ["/elsewhere/a.jpg", "/elsewhere/", "plugin://plugin.image.x/"])
def test_path_in_no_source_says_so_and_offers_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    path: str,
) -> None:
    """Outside every Picture Source: one notice, no menu, no write job.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        path: The item's path.
    """
    make_source({"a.jpg": jpeg_bytes()})
    focus(path)
    name = path.rstrip("/").rsplit("/", 1)[-1]

    entry.run_context_library()

    assert _notifications(kodi) == [f"Not in a picture source: {name}"]
    assert _choices(kodi) == []
    assert _last_job_id(library_db) == 0


def test_without_an_item_the_script_does_nothing(kodi: fakekodi.State) -> None:
    """Started without ``sys.listitem`` (not from a context menu), it shows nothing.

    Args:
        kodi: The fake Kodi state.
    """
    assert not hasattr(sys, "listitem")

    entry.run_context_library()

    assert kodi.dialog_calls == []


def test_library_that_cannot_be_opened_is_reported_before_the_menu(
    kodi: fakekodi.State, focus: Focus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library is opened (created, migrated) first; if it cannot be, its notice shows alone.

    Args:
        kodi: The fake Kodi state.
        focus: Opens the menu on an item.
        monkeypatch: pytest's monkeypatch fixture.
    """

    def busy() -> sqlite3.Connection:
        """Fail as a library held by another writer does.

        Raises:
            db.DatabaseBusyError: Always.
        """
        raise db.DatabaseBusyError("database is locked")

    monkeypatch.setattr(db, "open_library", busy)
    focus("/elsewhere/a.jpg")

    entry.run_context_library()

    assert _notifications(kodi) == ["Library is in use. Try again later."]
    assert _choices(kodi) == []


# --- what each choice does --------------------------------------------------------------------


def test_add_registers_the_picture_in_an_add_job(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Choosing "Add to PictureLib" registers that one file, through an ``add`` job.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({f"{SAJIN_NFD}.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    focus(f"{source.path}{SAJIN_NFD}.jpg")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _keys(library_db) == [f"{source.local_dir}/{SAJIN_NFC}.jpg"]
    assert _new_jobs(library_db, 0) == [("add", "succeeded")]


def test_scan_scans_only_the_chosen_folder_in_a_scan_job(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Choosing "Scan recursively" on a folder registers what is below it, and nothing beside it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source(
        {"trip/a.jpg": jpeg_bytes(), "trip/x/b.jpg": jpeg_bytes(), "c.jpg": jpeg_bytes()}
    )
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    root = source.local_dir
    assert _keys(library_db) == [f"{root}/trip/a.jpg", f"{root}/trip/x/b.jpg"]
    assert _new_jobs(library_db, 0) == [("scan", "succeeded")]


def test_remove_of_a_picture_asks_with_its_summary_and_removes_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Choosing "Remove from PictureLib" asks once, with the summary, then removes in one job.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    before = _last_job_id(library_db)
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", 0)
    kodi.script_dialog("yesnocustom", REMOVE_ONLY)

    entry.run_context_library()

    root = source.local_dir
    assert _keys(library_db) == [f"{root}/home/d.jpg", f"{root}/trip/b.jpg"]
    (confirmation,) = [c.args for c in kodi.dialog_calls if c.method == "yesnocustom"]
    assert confirmation["message"] == (
        "Remove from PictureLib? The original files are not changed.[CR]To remove: 1 records"
    )
    assert _new_jobs(library_db, before) == [("remove", "succeeded")]


def test_remove_confirmation_shows_cancel_last_and_focuses_it(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """Estuary's slots yes, no, custom read [Remove][Remove, never add again][Cancel] (T191).

    The focus starts on Cancel, Kodi's custom button (control 12), so a stray OK removes nothing.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", 0)
    kodi.script_dialog("yesnocustom", CANCEL)

    entry.run_context_library()

    (confirmation,) = [c.args for c in kodi.dialog_calls if c.method == "yesnocustom"]
    shown = [confirmation[k] for k in ("yeslabel", "nolabel", "customlabel", "defaultbutton")]
    assert shown == ["Remove", "Remove, never add again", "Cancel", 12]


def test_remove_of_a_folder_offers_never_add_and_records_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """The confirmation's middle button on screen, "Remove, never add again", excludes the folder.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", 1)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    entry.run_context_library()

    (confirmation,) = [c.args for c in kodi.dialog_calls if c.method == "yesnocustom"]
    assert confirmation["nolabel"] == "Remove, never add again"
    rows = library_db.execute("SELECT identity_key, kind FROM exclusion_path").fetchall()
    assert rows == [(f"{source.local_dir}/trip", "folder")]
    assert _keys(library_db) == [f"{source.local_dir}/home/d.jpg"]


def test_registered_picture_reached_through_doubled_separators_offers_only_remove(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """The lookup uses the clean key, so a ``//`` path of a registered picture is registered (T226).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}/trip//a.jpg")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[REMOVE]]


@pytest.mark.parametrize("kind", ["local", "smb"])
def test_never_add_on_a_folder_reached_through_doubled_separators_excludes_its_clean_key(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    kind: str,
) -> None:
    """Remove and "never add again" on ``…//trip//`` act on ``…/trip``: its records and key (T226).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        kind: The Source kind.
    """
    source = _photos(make_source, jpeg_bytes, kind=kind)
    root = "smb://nas/pics1" if kind == "smb" else str(source.local_dir)
    focus(f"{source.path}/trip//")
    kodi.script_dialog("select", 1)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    entry.run_context_library()

    rows = library_db.execute("SELECT identity_key, kind FROM exclusion_path").fetchall()
    assert rows == [(f"{root}/trip", "folder")]
    assert _keys(library_db) == [f"{root}/home/d.jpg"]


def test_summary_names_the_shrinking_standard_album_and_building_it_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """The summary counts records and names the album losing members; declining keeps the DB.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    with db.transaction(library_db):
        library_db.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', '여행', '여행', ?, ?)",
            (str(uuid.uuid4()), ADDED, ADDED),
        )
        library_db.execute(
            "INSERT INTO album_member (album_id, position, picture_id)"
            " SELECT max(album.id), 1, picture.id FROM album, picture"
            " WHERE picture.identity_key LIKE '%/trip/a.jpg'"
        )
    before = [line for line in library_db.iterdump() if "write_job" not in line]
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", 1)
    kodi.script_dialog("yesnocustom", CANCEL)

    entry.run_context_library()

    (confirmation,) = [c.args for c in kodi.dialog_calls if c.method == "yesnocustom"]
    assert confirmation["message"] == (
        "Remove from PictureLib? The original files are not changed.[CR]"
        "To remove: 2 records[CR]Albums losing members: 여행"
    )
    assert confirmation["autoclose"] == 0
    assert [line for line in library_db.iterdump() if "write_job" not in line] == before


def test_no_dialog_shows_the_credentials_of_an_smb_source(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """Constitution III: the item path has ``user:pw@``; no menu, summary or notice shows it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes, kind="smb")
    assert "user:pw@" in source.path
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", 1)
    kodi.script_dialog("yesnocustom", REMOVE_ONLY)

    entry.run_context_library()

    assert [c.method for c in kodi.dialog_calls][-3:] == ["select", "yesnocustom", "notification"]
    assert all("user:pw" not in str(call.args) for call in kodi.dialog_calls)
    assert all("user:pw" not in line for line, _ in kodi.log)


def test_cancelling_the_menu_writes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Back in the menu: no job is queued and nothing else is shown.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    before, shown = _last_job_id(library_db), len(kodi.dialog_calls)
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _new_jobs(library_db, before) == []
    assert [c.method for c in kodi.dialog_calls[shown:]] == ["select"]


# --- refreshing the open list after a change (research 2026-11-18) ----------------------------


def _refreshes(kodi: fakekodi.State) -> list[str]:
    """List the ``Container.Refresh`` builtins run so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        One entry per refresh, in order.
    """
    return [command for command in kodi.builtins if command == "Container.Refresh"]


def _keys_at_each_builtin(
    monkeypatch: pytest.MonkeyPatch, conn: sqlite3.Connection
) -> list[tuple[str, list[str]]]:
    """Record the registered keys at the moment each builtin runs.

    The fake ``xbmc.executebuiltin`` still records the call; this only adds a snapshot of the
    library, so a test can tell whether a refresh came after the write job committed.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        conn: A library connection to read with.

    Returns:
        A list that fills with ``(command, keys)`` per builtin, in call order.
    """
    seen: list[tuple[str, list[str]]] = []
    real = xbmc.executebuiltin

    def spy(function: str, wait: bool = False) -> None:
        """Snapshot the library, then run the fake builtin.

        Args:
            function: The builtin.
            wait: Whether Kodi would wait for it.
        """
        seen.append((function, _keys(conn)))
        real(function, wait)

    monkeypatch.setattr(xbmc, "executebuiltin", spy)
    return seen


def test_confirmed_remove_refreshes_the_open_list_once_after_the_record_is_gone(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kodi keeps showing a removed picture until the window re-reads its list (Tier 2 bug).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    seen = _keys_at_each_builtin(monkeypatch, library_db)
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", 0)
    kodi.script_dialog("yesnocustom", REMOVE_ONLY)

    entry.run_context_library()

    root = source.local_dir
    assert seen == [("Container.Refresh", [f"{root}/home/d.jpg", f"{root}/trip/b.jpg"])]


@pytest.mark.parametrize("answer", [CANCEL, CANCELLED], ids=["cancel", "back"])
def test_declined_remove_does_not_refresh(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    answer: int,
) -> None:
    """Nothing was removed, so the open list stays as it is.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        answer: The confirmation's result: "Cancel", or Back.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", 0)
    kodi.script_dialog("yesnocustom", answer)

    entry.run_context_library()

    assert _refreshes(kodi) == []


def test_add_refreshes_the_open_list_once_after_the_picture_is_registered(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A picture added from the menu shows in the open list without leaving the window.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({f"{SAJIN_NFD}.jpg": jpeg_bytes()})
    seen = _keys_at_each_builtin(monkeypatch, library_db)
    focus(f"{source.path}{SAJIN_NFD}.jpg")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert seen == [("Container.Refresh", [f"{source.local_dir}/{SAJIN_NFC}.jpg"])]


def test_add_of_an_excluded_picture_does_not_refresh(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """The path pattern ``raw`` keeps the picture out, so nothing changed and nothing reloads.

    The folder's files were seen before, so its row does not change either (T275).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    kodi.settings["exclude_path_globs"] = "raw"
    source = make_source({"raw/a.jpg": jpeg_bytes()})
    scan([source.path])
    kodi.dialog_calls.clear()
    focus(f"{source.path}raw/a.jpg")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _notifications(kodi) == ["Excluded from scanning, not added: a.jpg"]
    assert _refreshes(kodi) == []


def test_scan_that_registers_a_new_file_refreshes_once_after_it_is_registered(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file copied into a scanned folder shows in the open list after "Scan recursively".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "trip" / "c.jpg").write_bytes(jpeg_bytes())
    seen = _keys_at_each_builtin(monkeypatch, library_db)
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    root = source.local_dir
    keys = [f"{root}/home/d.jpg", f"{root}/trip/a.jpg", f"{root}/trip/b.jpg", f"{root}/trip/c.jpg"]
    assert seen == [("Container.Refresh", keys)]


def test_scan_of_an_unchanged_folder_does_not_refresh(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """A rescan that finds nothing new commits no batch, so the open list stays.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}trip/")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _refreshes(kodi) == []


def test_cancelled_menu_does_not_refresh(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """Back in the menu leaves the open list alone.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = _photos(make_source, jpeg_bytes)
    focus(f"{source.path}trip/a.jpg")
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _refreshes(kodi) == []


def test_path_in_no_source_does_not_refresh(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """Outside every Picture Source only the notice shows; the open list stays.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    make_source({"a.jpg": jpeg_bytes()})
    focus("/elsewhere/a.jpg")

    entry.run_context_library()

    assert _refreshes(kodi) == []


def test_without_an_item_the_script_does_not_refresh(kodi: fakekodi.State) -> None:
    """Started without ``sys.listitem``, it leaves whatever window is open alone.

    Args:
        kodi: The fake Kodi state.
    """
    entry.run_context_library()

    assert kodi.builtins == []


# --- a multipath Source item (T195, Tier 2 R6, 2026-11-24) -----------------------------------

DONE_3 = "Added 3 files"
DONE_5 = "Added 5 files"


def _kodi_encode(path: str) -> str:
    """Percent-encode a path as Kodi's ``CURL::Encode`` does for each part of a multipath.

    ASCII letters and digits and ``-._!()`` stay; every other UTF-8 byte becomes ``%xx``.

    Args:
        path: The path.

    Returns:
        The encoded path.
    """
    return "".join(
        char
        if char.isascii() and (char.isalnum() or char in "-._!()")
        else "".join(f"%{byte:02x}" for byte in char.encode("utf-8"))
        for char in path
    )


def _multipath(*parts: str) -> str:
    """Build a multipath as ``CMultiPathDirectory::ConstructMultiPath`` does.

    Args:
        *parts: The paths, each with its trailing ``/``.

    Returns:
        ``multipath://`` followed by each path encoded and a ``/``.
    """
    return "multipath://" + "".join(f"{_kodi_encode(part)}/" for part in parts)


def _write_sources(kodi: fakekodi.State, *sources: tuple[str, str]) -> None:
    """Write ``special://profile/sources.xml`` with the given picture Sources only.

    Args:
        kodi: The fake Kodi state.
        *sources: ``(name, path)`` per Source.
    """
    body = "".join(
        f"<source><name>{name}</name><path>{path}</path></source>" for name, path in sources
    )
    (kodi.special["profile"] / "sources.xml").write_text(
        f"<sources><pictures>{body}</pictures></sources>", encoding="utf-8"
    )


def _folder(base: Path, name: str, files: list[str], jpeg_bytes: JpegBuilder) -> str:
    """Create a folder of pictures.

    Args:
        base: The directory to create it in.
        name: The folder name, as it is on disk.
        files: The picture file names.
        jpeg_bytes: The JPEG builder.

    Returns:
        The folder's path with a trailing ``/``, as Kodi writes a Source path.
    """
    folder = base / name
    folder.mkdir(parents=True)
    for file in files:
        (folder / file).write_bytes(jpeg_bytes())
    return f"{folder}/"


def _records(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """List the records as ``(identity_key, source_root)``.

    Args:
        conn: A library connection.

    Returns:
        The records, sorted.
    """
    rows = conn.execute("SELECT identity_key, source_root FROM picture ORDER BY 1, 2")
    return [(str(key), str(root)) for key, root in rows]


def _exclusions(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """List the exclusion paths as ``(identity_key, kind)``.

    Args:
        conn: A library connection.

    Returns:
        The exclusion paths, sorted.
    """
    rows = conn.execute("SELECT identity_key, kind FROM exclusion_path ORDER BY 1")
    return [(str(key), str(kind)) for key, kind in rows]


def test_multipath_helper_builds_the_path_kodi_logged() -> None:
    """The helper gives the item path kodi.log showed for the Source ``mp`` (Tier 2 R6)."""
    parts = ("/home/user/picturelib-perf/tier2/mp-a/", "/home/user/picturelib-perf/tier2/mp-b/")

    assert _multipath(*parts) == (
        "multipath://%2fhome%2fuser%2fpicturelib-perf%2ftier2%2fmp-a%2f/"
        "%2fhome%2fuser%2fpicturelib-perf%2ftier2%2fmp-b%2f/"
    )


def test_scan_of_a_multipath_source_registers_every_part_under_its_own_root(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """The bug: "Scan recursively" on a multipath Source said "Not in a picture source".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    base = kodi.root / "mp"
    a = _folder(base, "mp-a", ["1.jpg", "2.jpg", "3.jpg"], jpeg_bytes)
    b = _folder(base, "mp-b", ["4.jpg", "5.jpg"], jpeg_bytes)
    _write_sources(kodi, ("mp", _multipath(a, b)))
    focus(_multipath(a, b))
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _records(library_db) == [
        (f"{base}/mp-a/1.jpg", f"{base}/mp-a"),
        (f"{base}/mp-a/2.jpg", f"{base}/mp-a"),
        (f"{base}/mp-a/3.jpg", f"{base}/mp-a"),
        (f"{base}/mp-b/4.jpg", f"{base}/mp-b"),
        (f"{base}/mp-b/5.jpg", f"{base}/mp-b"),
    ]
    assert _notifications(kodi) == [DONE_5]
    assert _new_jobs(library_db, 0) == [("scan", "succeeded")]


def test_multipath_source_offers_scan_and_remove(
    kodi: fakekodi.State, jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """A multipath Source is a folder-like item, never a picture file.

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    a = _folder(kodi.root / "mp", "mp-a", ["1.jpg"], jpeg_bytes)
    b = _folder(kodi.root / "mp", "mp-b", ["2.jpg"], jpeg_bytes)
    _write_sources(kodi, ("mp", _multipath(a, b)))
    focus(_multipath(a, b))
    kodi.script_dialog("select", CANCELLED)

    entry.run_context_library()

    assert _choices(kodi) == [[SCAN, REMOVE]]


def test_remove_of_a_multipath_source_asks_once_and_never_add_excludes_every_part(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """One job, one confirmation for the whole selection; "never add again" excludes each part.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    base = kodi.root / "mp"
    a = _folder(base, "mp-a", ["1.jpg", "2.jpg", "3.jpg"], jpeg_bytes)
    b = _folder(base, "mp-b", ["4.jpg", "5.jpg"], jpeg_bytes)
    _write_sources(kodi, ("mp", _multipath(a, b)))
    scan([a, b])
    before = _last_job_id(library_db)
    focus(_multipath(a, b))
    kodi.script_dialog("select", 1)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    entry.run_context_library()

    confirmations = [c.args["message"] for c in kodi.dialog_calls if c.method == "yesnocustom"]
    assert confirmations == [
        "Remove from PictureLib? The original files are not changed.[CR]To remove: 5 records"
    ]
    assert _keys(library_db) == []
    assert _exclusions(library_db) == [(f"{base}/mp-a", "folder"), (f"{base}/mp-b", "folder")]
    assert _new_jobs(library_db, before) == [("remove", "succeeded")]


def _outside(kind: str, base: Path, jpeg_bytes: JpegBuilder) -> str:
    """Give a multipath part that lies in no Picture Source.

    Args:
        kind: ``local`` for a real folder with a picture, ``virtual`` for a plugin path.
        base: The directory for a local folder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The part, with a trailing ``/``.
    """
    if kind == "local":
        return _folder(base, "elsewhere", ["9.jpg"], jpeg_bytes)
    return "plugin://plugin.image.x/"


@pytest.mark.parametrize("kind", ["local", "virtual"])
def test_scan_of_a_multipath_leaves_out_parts_in_no_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    kind: str,
) -> None:
    """Only the parts inside a Picture Source are scanned; the others are not even tried.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        kind: The kind of the part in no Source.
    """
    base = kodi.root / "mp"
    a = _folder(base, "mp-a", ["1.jpg", "2.jpg", "3.jpg"], jpeg_bytes)
    _write_sources(kodi, ("a", a))
    focus(_multipath(a, _outside(kind, base, jpeg_bytes)))
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _keys(library_db) == [f"{base}/mp-a/1.jpg", f"{base}/mp-a/2.jpg", f"{base}/mp-a/3.jpg"]
    assert _notifications(kodi) == [DONE_3]


@pytest.mark.parametrize("kind", ["local", "virtual"])
def test_remove_of_a_multipath_leaves_out_parts_in_no_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    kind: str,
) -> None:
    """The "never add again" answer excludes only the parts inside a Picture Source.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        kind: The kind of the part in no Source.
    """
    base = kodi.root / "mp"
    a = _folder(base, "mp-a", ["1.jpg"], jpeg_bytes)
    _write_sources(kodi, ("a", a))
    scan([a])
    focus(_multipath(a, _outside(kind, base, jpeg_bytes)))
    kodi.script_dialog("select", 1)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    entry.run_context_library()

    assert _exclusions(library_db) == [(f"{base}/mp-a", "folder")]
    assert _keys(library_db) == []


@pytest.mark.parametrize(
    ("parts", "name"),
    [
        (["/elsewhere/x/", "/elsewhere/y/"], "x"),
        (["plugin://plugin.image.x/", "upnp://device/"], "plugin.image.x"),
    ],
    ids=["local", "virtual"],
)
def test_multipath_with_no_part_in_a_source_says_so_and_runs_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    focus: Focus,
    parts: list[str],
    name: str,
) -> None:
    """No part inside a Picture Source: the notice names the first part; no menu, no job.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
        parts: The multipath's parts.
        name: The name the notice shows.
    """
    _write_sources(kodi, ("a", _folder(kodi.root / "mp", "mp-a", ["1.jpg"], jpeg_bytes)))
    focus(_multipath(*parts))

    entry.run_context_library()

    assert _notifications(kodi) == [f"Not in a picture source: {name}"]
    assert _choices(kodi) == []
    assert _last_job_id(library_db) == 0


def test_multipath_parts_with_spaces_and_hangul_are_decoded(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """``%20`` is a space and ``%xx`` bytes are UTF-8; an NFD Hangul folder gets an NFC key.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    base = kodi.root / "mp"
    a = _folder(base, "My Photos", ["a.jpg"], jpeg_bytes)
    b = _folder(base, f"{SAJIN_NFD} 2023", ["b.jpg"], jpeg_bytes)
    _write_sources(kodi, ("mp", _multipath(a, b)))
    focus(_multipath(a, b))
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _records(library_db) == [
        (f"{base}/My Photos/a.jpg", f"{base}/My Photos"),
        (f"{base}/{SAJIN_NFC} 2023/b.jpg", f"{base}/{SAJIN_NFC} 2023"),
    ]


def test_special_part_of_a_multipath_is_translated(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder, focus: Focus
) -> None:
    """A ``special://`` part is the folder it stands for.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    home = kodi.special["home"]
    _folder(home, "mp-c", ["c.jpg"], jpeg_bytes)
    a = _folder(kodi.root / "mp", "mp-a", ["1.jpg"], jpeg_bytes)
    _write_sources(kodi, ("mp", _multipath("special://home/mp-c/", a)))
    focus(_multipath("special://home/mp-c/", a))
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _records(library_db) == [
        (f"{home}/mp-c/c.jpg", f"{home}/mp-c"),
        (f"{kodi.root}/mp/mp-a/1.jpg", f"{kodi.root}/mp/mp-a"),
    ]


def test_folder_whose_name_looks_like_a_multipath_is_not_split(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    focus: Focus,
) -> None:
    """Only a path starting with ``multipath://`` is split and decoded; this folder is literal.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        focus: Opens the menu on an item.
    """
    source = make_source({"multipath+x%2fy/a.jpg": jpeg_bytes()})
    focus(f"{source.path}multipath+x%2fy/")
    kodi.script_dialog("select", 0)

    entry.run_context_library()

    assert _keys(library_db) == [f"{source.local_dir}/multipath+x%2fy/a.jpg"]
