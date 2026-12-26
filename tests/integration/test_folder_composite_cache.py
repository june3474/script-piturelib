"""A scan drops Kodi's cached picture of a folder whose image files changed (task T277).

Kodi keeps the picture it tiled for ``image://picturefolder@...`` in its texture cache and does not
look at the folder again, so ``/v2/`` would show the old four pictures for good. The scan removes
the cached picture of a folder whose recorded fingerprint changed (external-lookup §8.2).

The URL in the cache must be the very text ``/v2/`` emits. Where it matters it is therefore taken
from a real listing, made by invoking ``default.py`` as Kodi does; the others are literals.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from typing import Callable, cast
from urllib.parse import quote

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source, SourceEntry
from picturelib import entry
from picturelib.kodi import session
from picturelib.library import remove
from picturelib.library.scan import scan

LIBRARY_VERSION = "PictureLib.LibraryVersion"
SAJIN = "사진"  # "photo", NFC
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN)
FOUR = ("a.jpg", "b.jpg", "c.jpg", "d.jpg")
OTHER = "image://picturefolder@%2fsomewhere%2felse%2f/"
MTIME = 1_714_737_501  # 2024-05-03 11:58:21 UTC

SourceBuilder = Callable[..., Source]
Thumbs = Callable[[str], "dict[str, str]"]


@pytest.fixture
def thumbs(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Thumbs:
    """Give the test a function that opens a ``/v2/`` folder list in Kodi 21.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``thumbs(path)``: the ``thumb`` of the items in the folder, by label.
    """
    kodi.info_labels["System.BuildVersion"] = "21.3 (21.3.0) Git:20251031-a1b2c3d4"

    def request(path: str) -> dict[str, str]:
        """List one folder.

        Args:
            path: The folder's identity key.

        Returns:
            The ``thumb`` by label.
        """
        query = "?path=" + quote(path, safe="")
        monkeypatch.setattr(sys, "argv", ["plugin://script.picturelib/v2/folders", "7", query])
        kodi.plugin_calls.clear()
        entry.run_default()
        added = [c.args["items"] for c in kodi.plugin_calls if c.function == "addDirectoryItems"]
        items = cast("list[list[tuple[str, xbmcgui.ListItem, bool]]]", added)
        return {item.getLabel(): item.getArt("thumb") for chunk in items for _, item, _ in chunk}

    return request


def _files(*folders: str) -> dict[str, bytes]:
    """Name four pictures in each folder, enough for Kodi to tile them.

    Args:
        *folders: The folders.

    Returns:
        The files for ``make_source``.
    """
    return {f"{folder}/{name}": b"x" for folder in folders for name in FOUR}


def _touch(source: Source, name: str) -> None:
    """Give a file another modification time.

    Args:
        source: The Source.
        name: The file's path below it.
    """
    os.utime(source.local_dir / name, (MTIME, MTIME))


def _add_file(source: Source) -> None:
    """Add a picture.

    Args:
        source: The Source.
    """
    (source.local_dir / SAJIN / "e.jpg").write_bytes(b"x")


def _delete_file(source: Source) -> None:
    """Delete a picture.

    Args:
        source: The Source.
    """
    (source.local_dir / SAJIN / "b.jpg").unlink()


def _change_file(source: Source) -> None:
    """Change a picture.

    Args:
        source: The Source.
    """
    _touch(source, f"{SAJIN}/c.jpg")


@pytest.mark.parametrize("change", [_add_file, _delete_file, _change_file])
def test_the_picture_v2_showed_is_removed_once_the_folders_files_changed(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    thumbs: Thumbs,
    change: Callable[[Source], None],
) -> None:
    """End to end: scan, list, let Kodi cache the picture, change the folder, scan again.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        thumbs: Opens a ``/v2/`` folder list.
        change: What happens to the folder's files.
    """
    source = make_source(_files(SAJIN, "still"))
    scan([source.path])
    shown = thumbs(str(source.local_dir))
    assert all(url.startswith("image://picturefolder@") for url in shown.values())
    kodi.textures.update({1: shown[SAJIN], 2: shown["still"], 3: OTHER})

    scan([source.path])
    assert set(kodi.textures) == {1, 2, 3}, "nothing changed yet"
    change(source)
    scan([source.path])

    assert kodi.textures == {2: shown["still"], 3: OTHER}


def test_smb_url_has_the_disk_notation_and_no_credentials(
    kodi: fakekodi.State, make_source: SourceBuilder, thumbs: Thumbs
) -> None:
    """An NFD folder on a share with a password: the listed URL is the one removed.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        thumbs: Opens a ``/v2/`` folder list.
    """
    source = make_source(_files(SAJIN_NFD), kind="smb", name="pics")
    scan([source.path])
    (url,) = thumbs("smb://nas/pics").values()
    assert url == (
        "image://picturefolder@smb%3a%2f%2fnas%2fpics%2f"
        "%e1%84%89%e1%85%a1%e1%84%8c%e1%85%b5%e1%86%ab%2f/"
    )
    kodi.textures[1] = url

    _touch(source, f"{SAJIN_NFD}/a.jpg")
    scan([source.path])

    assert kodi.textures == {}


def test_nested_sources_drop_the_picture_under_every_notation(
    kodi: fakekodi.State, make_source: SourceBuilder, thumbs: Thumbs
) -> None:
    """The host is spelled differently in two Sources: whichever gave the path, it is removed.

    ``/v2/`` takes the path from the record it shows, which is another one while a Source is locked.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        thumbs: Opens a ``/v2/`` folder list.
    """
    source = make_source(_files("trip/box"), kind="smb", name="pics")
    outer, inner = SourceEntry("P", (source.path,)), "smb://user:pw@NAS/pics/trip/"
    kodi.write_sources(outer, SourceEntry("T", (inner,)))
    scan([source.path])
    kodi.textures[1] = thumbs("smb://nas/pics/trip")["box"]
    kodi.write_sources(SourceEntry("T", (inner,)))
    kodi.textures[2] = thumbs("smb://nas/pics/trip")["box"]
    kodi.write_sources(outer, SourceEntry("T", (inner,)))
    assert kodi.textures == {
        1: "image://picturefolder@smb%3a%2f%2fnas%2fpics%2ftrip%2fbox%2f/",
        2: "image://picturefolder@smb%3a%2f%2fNAS%2fpics%2ftrip%2fbox%2f/",
    }

    _touch(source, "trip/box/a.jpg")
    scan([source.path])

    assert kodi.textures == {}


def test_records_of_a_source_no_longer_defined_are_passed_over(
    kodi: fakekodi.State, make_source: SourceBuilder, thumbs: Thumbs
) -> None:
    """A removed Source keeps its records until a clean, but has no path to build a URL from.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        thumbs: Opens a ``/v2/`` folder list.
    """
    source = make_source(_files("trip/box"), kind="smb", name="pics")
    outer = SourceEntry("P", (source.path,))
    kodi.write_sources(outer, SourceEntry("T", ("smb://user:pw@nas/pics/trip/",)))
    scan([source.path])
    kodi.write_sources(outer)
    kodi.textures[1] = thumbs("smb://nas/pics/trip")["box"]

    _touch(source, "trip/box/a.jpg")
    result = scan([source.path])

    assert result is not None
    assert kodi.textures == {}


def test_adding_one_file_drops_its_folders_picture(
    kodi: fakekodi.State, make_source: SourceBuilder, thumbs: Thumbs
) -> None:
    """The context menu's "add" records the folder again, so it removes the cached picture as well.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        thumbs: Opens a ``/v2/`` folder list.
    """
    source = make_source(_files(SAJIN))
    scan([source.path])
    kodi.textures.update({1: thumbs(str(source.local_dir))[SAJIN], 2: OTHER})

    _add_file(source)
    remove.add_picture(f"{source.path}{SAJIN}/e.jpg")

    assert kodi.textures == {2: OTHER}


def _requested(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every JSON-RPC request from now on.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The requests, filled as they are made.
    """
    requests: list[str] = []
    real = xbmc.executeJSONRPC

    def execute(command: str) -> str:
        """Record and answer one request.

        Args:
            command: The request.

        Returns:
            The fake's answer.
        """
        requests.append(command)
        return real(command)

    monkeypatch.setattr(xbmc, "executeJSONRPC", execute)
    return requests


def test_a_new_row_or_a_change_of_other_files_asks_the_cache_nothing(
    monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, make_source: SourceBuilder
) -> None:
    """The first scan of a library costs no request per folder, and Kodi tiles only image files.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        make_source: The Source builder.
    """
    source = make_source(_files(SAJIN))
    requests = _requested(monkeypatch)

    scan([source.path])
    (source.local_dir / SAJIN / "notes.txt").write_bytes(b"x")
    scan([source.path])

    assert requests, "the folders were listed"
    assert not [text for text in requests if "Textures." in text]


@pytest.mark.parametrize("method", ["Textures.GetTextures", "Textures.RemoveTexture"])
def test_a_refused_request_is_logged_and_does_not_fail_the_scan(
    kodi: fakekodi.State, make_source: SourceBuilder, thumbs: Thumbs, method: str
) -> None:
    """The rows and records are committed, the version changes, and no credentials are logged.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        thumbs: Opens a ``/v2/`` folder list.
        method: The method Kodi refuses.
    """
    source = make_source(_files("box", "crate"), kind="smb", name="pics")
    scan([source.path])
    shown = thumbs("smb://nas/pics")
    kodi.textures.update({1: shown["box"], 2: shown["crate"]})
    before = session.get_home_property(LIBRARY_VERSION)
    kodi.log.clear()
    kodi.jsonrpc_errors.add(method)

    _touch(source, "box/a.jpg")
    _touch(source, "crate/a.jpg")
    result = scan([source.path])

    assert result is not None
    assert (result.updated, result.failed) == (2, 0)
    assert session.get_home_property(LIBRARY_VERSION) != before
    warnings = [text for text, level in kodi.log if level == xbmc.LOGWARNING]
    assert len(warnings) == 2, "one per folder: a refused folder does not stop the next"
    assert all(method in text for text in warnings)
    assert not [text for text, _ in kodi.log if "user:pw" in text or "user%3apw" in text]
