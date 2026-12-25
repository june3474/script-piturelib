"""The recursive slideshow treats restricted Sources as not there (T246, decision 2026-12-04).

A folder or album slideshow never plays a file at or below a restricted root (a Source that does
not allow sharing, or has a ``<lockmode>`` and is locked now), and never asks Kodi about one. A
folder slideshow started inside a restricted Source ends like any empty list ("nothing to play"),
not with the "not in a Picture Source" notice. The ``/internal/slideshow`` route reads the lock
state again: a Source locked between building the list and Kodi reading it is skipped.

Driven through ``entry.run_context_slideshow`` and ``lookup.router.route`` against the fake Kodi;
records are written with ``library_builder``. Each test names the break it catches.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Callable, NamedTuple, cast

import fakekodi
import pytest
import xbmc
import xbmcgui
import xbmcvfs
from fakekodi import SourceEntry
from picturelib import entry
from picturelib.domain.smart import Condition, Sort
from picturelib.lookup import router
from picturelib.slideshow import playlist

from integration.library_builder import add_records, record, smart_album, smart_query

BASE = "plugin://script.picturelib"
HANDLE = 7
BUILTIN = re.compile(r"SlideShow\(plugin://script\.picturelib/internal/slideshow\?token=(\w+)\)")
NOTHING_TO_PLAY = "There is nothing to play in the slideshow."
TAKEN_2020 = "2020-05-01 10:00:00"
TAKEN_2021 = "2021-05-01 10:00:00"

Focus = Callable[[str], None]


@pytest.fixture
def focus(monkeypatch: pytest.MonkeyPatch) -> Focus:
    """Give the test a way to open the context menu on a folder item.

    Args:
        monkeypatch: pytest's monkeypatch fixture (removes ``sys.listitem`` afterwards).

    Returns:
        Sets ``sys.listitem`` to an item with the given path.
    """

    def open_on(path: str) -> None:
        """Put the item Kodi hands the script into ``sys.listitem``.

        Args:
            path: The item's path, as the window has it.
        """
        monkeypatch.setattr(sys, "listitem", xbmcgui.ListItem(path=path), raising=False)

    return open_on


@pytest.fixture
def focus_album(monkeypatch: pytest.MonkeyPatch) -> Focus:
    """Give the test a way to open the context menu on an album item of the plug-in list.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        Sets ``sys.listitem`` to the album item of a public ID.
    """

    def open_on(public_id: str) -> None:
        """Put an album item into ``sys.listitem``.

        Args:
            public_id: The album's public ID.
        """
        item = xbmcgui.ListItem(path=f"{BASE}/v1/albums?id={public_id}")
        item.setProperty("picturelib.kind", "album")
        item.setProperty("picturelib.public_id", public_id)
        monkeypatch.setattr(sys, "listitem", item, raising=False)

    return open_on


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every path Kodi is asked about: ``xbmcvfs.exists`` and ``Files.GetDirectory``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The paths, credentials stripped, in call order; filled as calls are made.
    """
    paths: list[str] = []
    exists, execute = xbmcvfs.exists, xbmc.executeJSONRPC

    def recording_exists(path: str) -> bool:
        """Record the path, then answer as the fake does.

        Args:
            path: The path asked.

        Returns:
            The fake's answer.
        """
        paths.append(fakekodi.strip_credentials(path))
        return exists(path)

    def recording_execute(jsonrpccommand: str) -> str:
        """Record the folder of a ``Files.GetDirectory``, then answer as the fake does.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        params = json.loads(jsonrpccommand).get("params", {})
        if "directory" in params:
            paths.append(fakekodi.strip_credentials(params["directory"]))
        return execute(jsonrpccommand)

    monkeypatch.setattr(xbmcvfs, "exists", recording_exists)
    monkeypatch.setattr(xbmc, "executeJSONRPC", recording_execute)
    return paths


def _start(kodi: fakekodi.State) -> None:
    """Run the slideshow menu script on the focused item, with no dialog shown before.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.dialog_calls.clear()
    entry.run_context_slideshow()


def _played(kodi: fakekodi.State) -> list[int]:
    """Read the IDs of the one slideshow started, from the token file its builtin names.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The picture IDs, in play order.
    """
    (builtin,) = kodi.builtins
    match = BUILTIN.fullmatch(builtin)
    assert match is not None, builtin
    return playlist.read_token(match.group(1)) or []


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of the notifications shown.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


class Library(NamedTuple):
    """A locked SMB Source beside an open local one, and their records.

    Attributes:
        local: The local Source's folder.
        smb_path: The SMB Source path as ``sources.xml`` has it (inline credentials).
        smb_id: The SMB picture's record.
        local_id: The local picture's record.
    """

    local: Path
    smb_path: str
    smb_id: int
    local_id: int


def _smb_and_local(conn: sqlite3.Connection, kodi: fakekodi.State) -> Library:
    """Create a locked SMB Source and an open local one, a picture each (SMB newer).

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.

    Returns:
        The library.
    """
    smb = kodi.add_source({"s/s.jpg": b"x"}, kind="smb", name="Net", lockmode=True)
    local = kodi.add_source({"l.jpg": b"x"}, name="Local")
    smb_root = f"smb://{fakekodi.SMB_HOST}/Net"
    smb_id, local_id = add_records(
        conn,
        record(f"{smb_root}/s/s.jpg", smb_root, taken_at=TAKEN_2021),
        record(f"{local.local_dir}/l.jpg", str(local.local_dir), taken_at=TAKEN_2020),
    )
    return Library(local.local_dir, smb.path, smb_id, local_id)


def test_album_slideshow_leaves_out_a_locked_smb_file(
    library_db: sqlite3.Connection, kodi: fakekodi.State, focus_album: Focus
) -> None:
    """Breaks if the SMB check by ``xbmcvfs.exists``, which ignores locks, lets it play.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        focus_album: Opens the menu on an album item.
    """
    library = _smb_and_local(library_db, kodi)
    focus_album("system.all-pictures")

    _start(kodi)

    assert _played(kodi) == [library.local_id]


def test_path_in_album_slideshow_never_recurses_into_a_locked_source(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    focus_album: Focus,
    asked: list[str],
) -> None:
    """The special recursive ``in`` branch must not play or check its locked SMB picture.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        focus_album: Opens the menu on an album item.
        asked: The paths Kodi is asked about.
    """
    _smb_and_local(library_db, kodi)
    folder = f"smb://{fakekodi.SMB_HOST}/Net/s"
    query = smart_query({"path": [Condition("items", "in", folder)]})
    public_id = smart_album(library_db, "Immediate", query)
    focus_album(public_id)

    _start(kodi)

    assert (_notifications(kodi), kodi.builtins) == ([NOTHING_TO_PLAY], [])
    assert [path for path in asked if path.startswith("smb://")] == []


def test_folder_slideshow_inside_a_locked_source_has_nothing_to_play(
    library_db: sqlite3.Connection, kodi: fakekodi.State, focus: Focus
) -> None:
    """Breaks if it plays, or says the folder is in no Picture Source (that names nothing new).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        focus: Opens the menu on a folder item.
    """
    library = _smb_and_local(library_db, kodi)
    focus(f"{library.smb_path}s/")

    _start(kodi)

    assert (_notifications(kodi), kodi.builtins) == ([NOTHING_TO_PLAY], [])


def test_slideshow_never_asks_about_a_locked_file(
    library_db: sqlite3.Connection, kodi: fakekodi.State, focus_album: Focus, asked: list[str]
) -> None:
    """Breaks if a hidden file is checked or its folder listed while the list is built.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        focus_album: Opens the menu on an album item.
        asked: The paths Kodi is asked about.
    """
    _smb_and_local(library_db, kodi)
    focus_album("system.all-pictures")

    _start(kodi)

    assert [path for path in asked if path.startswith("smb://")] == []


def test_folder_slideshow_of_an_open_source_leaves_out_a_locked_nested_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State, focus: Focus, asked: list[str]
) -> None:
    """Breaks if the outer Source's records of the locked files are built into the list.

    Kodi refuses to list the locked folder, so the validity check alone would drop them, but
    only after asking; the list must not hold them in the first place.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        focus: Opens the menu on a folder item.
        asked: The paths Kodi is asked about.
    """
    outer = kodi.add_source({"a.jpg": b"x", "Trip/b.jpg": b"x"}, name="Photos")
    root = str(outer.local_dir)
    kodi.write_sources(
        SourceEntry("Photos", (outer.path,)),
        SourceEntry("Trip", (f"{root}/Trip/",), allowsharing="false"),
    )
    open_id, _, _ = add_records(
        library_db,
        record(f"{root}/a.jpg", root),
        record(f"{root}/Trip/b.jpg", root),
        record(f"{root}/Trip/b.jpg", f"{root}/Trip"),
    )
    focus(outer.path)

    _start(kodi)

    assert (_played(kodi), [p for p in asked if "/Trip" in p]) == ([open_id], [])


def test_path_in_album_slideshow_of_an_open_source_leaves_out_a_locked_nested_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State, focus_album: Focus, asked: list[str]
) -> None:
    """Breaks if the sorted recursive list holds the outer Source's records of locked files.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        focus_album: Opens the menu on an album item.
        asked: The paths Kodi is asked about.
    """
    outer = kodi.add_source({"a.jpg": b"x", "Trip/b.jpg": b"x", "Zoo/c.jpg": b"x"}, name="Photos")
    root = str(outer.local_dir)
    kodi.write_sources(
        SourceEntry("Photos", (outer.path,)),
        SourceEntry("Trip", (f"{root}/Trip/",), allowsharing="false"),
    )
    top_id, _, _, deep_id = add_records(
        library_db,
        record(f"{root}/a.jpg", root),
        record(f"{root}/Trip/b.jpg", root),
        record(f"{root}/Trip/b.jpg", f"{root}/Trip"),
        record(f"{root}/Zoo/c.jpg", root),
    )
    query = smart_query({"path": [Condition("items", "in", root)]}, Sort("file_name", "desc"))
    focus_album(smart_album(library_db, "Photos", query))

    _start(kodi)

    assert (_played(kodi), [p for p in asked if "/Trip" in p]) == ([deep_id, top_id], [])


# --- /internal/slideshow ---------------------------------------------------------------------


def _internal(kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, token: str) -> list[str]:
    """Invoke ``/internal/slideshow`` as Kodi's slideshow does and read the labels.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        token: The token.

    Returns:
        The item labels, in order.
    """
    url = f"{BASE}/internal/slideshow?token={token}"
    monkeypatch.setattr(sys, "argv", [f"{BASE}/internal/slideshow", str(HANDLE), f"?token={token}"])
    kodi.plugin_calls.clear()
    router.route(url)
    labels: list[str] = []
    for call in kodi.plugin_calls:
        if call.function == "addDirectoryItems":
            items = cast("list[tuple[str, xbmcgui.ListItem, bool]]", call.args["items"])
            labels += [item.getLabel() for _, item, _ in items]
    return labels


def test_internal_route_skips_a_source_locked_after_the_list_was_built(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if the route trusts the token: the lock can change before Kodi reads the list.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _smb_and_local(library_db, kodi)
    token = playlist.write_token([library.smb_id, library.local_id])

    assert _internal(kodi, monkeypatch, token) == ["0001 l.jpg"]


def test_internal_route_lists_a_source_unlocked_since(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Breaks if the route hides by ``<lockmode>`` alone.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    library = _smb_and_local(library_db, kodi)
    token = playlist.write_token([library.smb_id, library.local_id])
    kodi.unlocked_sources.add("Net")

    assert _internal(kodi, monkeypatch, token) == ["0001 s.jpg", "0002 l.jpg"]
