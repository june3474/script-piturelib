"""Tests for the quicker start of a recursive slideshow of network Sources (decided 2026-12-04).

Measured on a real Kodi 21.3: listing all 27 folders of 2,080 network pictures took 18 s before
the slideshow started. A list without a cap now trusts some rows of network Sources without
listing their folders. Rules, taken in play order:

- a row of a network Source is put in unlisted only once 100 rows are confirmed to play
  (checked, accessible, in the final list; excluded videos do not count), its Source has
  answered in this call (a folder of it listed, or for SMB a file of it found), its own folder
  has not been listed, and, with videos included, it may not be a video it would hold back: for
  SMB (decided 2026-12-04) a video is never trusted but asked per file, and the pictures beside
  it are trusted; for other network Sources (NFS here) a folder holding a video of the list is
  listed. The Source must still be defined and its root not found unreachable;
- rows of local Sources are always checked;
- with videos excluded, a trusted video is counted as left out without a check;
- a capped list (a smart album's limit) is checked in full, as before.

SMB rows are checked per file with ``xbmcvfs.exists`` before their folder is listed
(``library.validity``), so the tests of the listing machinery use an NFS export and the SMB tests
read the ``exists`` calls. The lists come from ``playlist.build_folder`` and
``playlist.build_album`` over a scanned library of fake Sources; the folders listed are read from
the ``Files.GetDirectory`` requests. Every expected value is a literal or a range of fixture file
names.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable, Sequence

import fakekodi
import pytest
import xbmc
import xbmcvfs
from fakekodi import Source
from picturelib.library.scan import scan
from picturelib.slideshow import playlist

from integration.library_builder import smart_album, smart_query

JpegBuilder = Callable[..., bytes]
Mp4Builder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]

SHARE = "smb://nas/share"  # identity key of the SMB Source named "share"
SHARE_ACCESS = "smb://user:pw@nas/share"  # its access root, credentials inline
EXPORT = "nfs://nas/share"  # identity key and access root of the NFS Source named "share"
SAJIN = "사진"  # "photo": a Hangul folder name
PERF_FILES = "[script.picturelib] PERF validity.files "


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the folder of every ``Files.GetDirectory`` request; the fake still answers them.

    The setup's scan lists folders too: tests clear the list just before the call under test.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The requested ``directory`` values, in call order.
    """
    directories: list[str] = []
    answer = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Note the requested folder, then let the fake answer.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        directories.append(json.loads(jsonrpccommand)["params"]["directory"])
        return answer(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return directories


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the path of every ``xbmcvfs.exists`` call on a Source; the fake still answers them.

    Calls on ``special://`` paths (the add-on looking for ``sources.xml``) are not recorded.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The asked paths, in call order.
    """
    asked_paths: list[str] = []
    answer = xbmcvfs.exists

    def recording(path: str) -> bool:
        """Note the asked path, then let the fake answer.

        Args:
            path: The path asked about.

        Returns:
            The fake's answer.
        """
        if not path.startswith("special://"):
            asked_paths.append(path)
        return answer(path)

    monkeypatch.setattr(xbmcvfs, "exists", recording)
    return asked_paths


def _images(folder: str, count: int) -> list[str]:
    """Name ``count`` images of one folder, in natural path order.

    Args:
        folder: The folder below the Source.
        count: How many.

    Returns:
        ``<folder>/p000.jpg``, ``<folder>/p001.jpg``, ...
    """
    return [f"{folder}/p{index:03d}.jpg" for index in range(count)]


def _scanned(make_source: SourceBuilder, tree: dict[str, bytes], **kind: str) -> Source:
    """Create a Source and scan it.

    Args:
        make_source: The Source builder.
        tree: Relative path to content.
        **kind: ``kind`` and ``name`` for ``make_source``.

    Returns:
        The Source.
    """
    source = make_source(tree, **kind)
    scan([source.path])
    return source


def _share(make_source: SourceBuilder, tree: dict[str, bytes]) -> Source:
    """Create and scan the SMB Source ``share`` (inline credentials).

    Args:
        make_source: The Source builder.
        tree: Relative path to content.

    Returns:
        The Source.
    """
    return _scanned(make_source, tree, kind="smb", name="share")


def _export(make_source: SourceBuilder, tree: dict[str, bytes]) -> Source:
    """Create and scan the NFS Source ``share`` (an export of server ``nas``).

    Args:
        make_source: The Source builder.
        tree: Relative path to content.

    Returns:
        The Source.
    """
    return _scanned(make_source, tree, kind="nfs", name="share")


def _on_share(names: Sequence[str]) -> list[str]:
    """Give the access paths of files of the SMB Source ``share``, as ``exists`` is asked.

    Args:
        names: Paths below the share.

    Returns:
        Each path below the share's access root, credentials inline.
    """
    return [f"{SHARE_ACCESS}/{name}" for name in names]


def _rel_paths(conn: sqlite3.Connection, ids: Sequence[int]) -> list[str]:
    """Turn picture IDs into their paths below their Source, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The ``rel_path`` of each.
    """
    by_id = dict(conn.execute("SELECT id, rel_path FROM picture").fetchall())
    return [by_id[picture_id] for picture_id in ids]


def _folder(conn: sqlite3.Connection, key: str, exclude_videos: bool = False) -> playlist.Playlist:
    """Build the slideshow list of a Source root, the only current Source.

    Args:
        conn: A library connection.
        key: The root's identity key.
        exclude_videos: Whether to leave out video clips.

    Returns:
        The list.
    """
    return playlist.build_folder(conn, [key], [key], exclude_videos)


# --- trusting network rows -------------------------------------------------------------------


def test_network_rows_after_100_confirmed_pictures_are_put_in_unlisted(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """The 101st and later rows of a reachable export go in without their folders being listed.

    Breaks if every folder is still listed, if trusting starts after 101 rows instead of 100, or
    if trusted rows are left out of the list.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {**{name: jpeg for name in first}, "b/1.jpg": jpeg, f"{SAJIN}/2.jpg": jpeg}
    _export(make_source, tree)

    listed.clear()

    played = _folder(library_db, EXPORT)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg", f"{SAJIN}/2.jpg"]
    assert played.videos_left_out == 0
    assert listed == [f"{EXPORT}/a/"]


def test_smb_rows_after_100_confirmed_pictures_are_put_in_unasked(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """A share's first 100 files are asked one by one; the later ones go in unasked, unlisted.

    Breaks if SMB rows after 100 are still asked, or if a folder of the share is listed.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    _share(make_source, {**{name: jpeg for name in first}, "b/1.jpg": jpeg, f"{SAJIN}/2.jpg": jpeg})
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg", f"{SAJIN}/2.jpg"]
    assert asked == _on_share(first)
    assert listed == []


def test_missing_network_file_after_100_stays_in_the_list(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """A trusted picture gone from the share stays: Kodi skips a missing picture by itself.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    share = _share(make_source, {**{name: jpeg for name in first}, "b/1.jpg": jpeg})
    (share.local_dir / "b" / "1.jpg").unlink()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg"]


def test_missing_local_file_after_100_is_left_out(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """Rows of a local Source are always checked, however many rows were confirmed before.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {**{name: jpeg for name in first}, "b/1.jpg": jpeg, "c/2.jpg": jpeg}
    local = _scanned(make_source, tree, name="local")
    (local.local_dir / "b" / "1.jpg").unlink()
    root = str(local.local_dir)

    listed.clear()

    played = _folder(library_db, root)

    assert _rel_paths(library_db, played.ids) == first + ["c/2.jpg"]
    assert listed == [f"{root}/a/", f"{root}/b/", f"{root}/c/"]


def test_fewer_than_100_confirmed_pictures_check_every_folder(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """99 confirmed, then a missing file that does not count: the next folder is listed too.

    Breaks if trusting starts before 100, or if a row left out counts as confirmed.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 99)
    tree = {**{name: jpeg for name in first}, "b/1.jpg": jpeg, "c/2.jpg": jpeg, "d/3.jpg": jpeg}
    export = _export(make_source, tree)
    (export.local_dir / "b" / "1.jpg").unlink()

    listed.clear()

    played = _folder(library_db, EXPORT)

    assert _rel_paths(library_db, played.ids) == first + ["c/2.jpg", "d/3.jpg"]
    assert listed == [f"{EXPORT}/a/", f"{EXPORT}/b/", f"{EXPORT}/c/"]


def test_fewer_than_100_confirmed_smb_pictures_ask_every_file(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """99 found, then a missing file (its folder listed, not counted): ``c/2.jpg`` is asked too.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 99)
    tree = {**{name: jpeg for name in first}, "b/1.jpg": jpeg, "c/2.jpg": jpeg, "d/3.jpg": jpeg}
    share = _share(make_source, tree)
    (share.local_dir / "b" / "1.jpg").unlink()
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == first + ["c/2.jpg", "d/3.jpg"]
    assert asked == _on_share(first + ["b/1.jpg", "c/2.jpg"])
    assert listed == [f"{SHARE_ACCESS}/b/"]


def test_rows_of_a_folder_already_listed_are_judged_by_its_listing(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """``a/z.jpg`` plays after ``a/sub``: ``a`` was listed, so the missing ``z`` is left out.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {**{name: jpeg for name in first}, "a/sub/x.jpg": jpeg, "a/z.jpg": jpeg}
    export = _export(make_source, tree)
    (export.local_dir / "a" / "z.jpg").unlink()

    listed.clear()

    played = _folder(library_db, EXPORT)

    assert _rel_paths(library_db, played.ids) == first + ["a/sub/x.jpg"]
    assert listed == [f"{EXPORT}/a/"]


def test_smb_rows_of_a_folder_listed_after_a_missing_file_are_judged_by_the_listing(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """``a/p000.jpg`` is missing, so ``a`` is listed: after 100, ``a/z.jpg`` is not trusted.

    The listing judges ``a``'s rows without asking them; ``b/y.jpg`` is trusted.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    names = _images("a", 101)
    share = _share(
        make_source, {**{name: jpeg for name in names}, "a/z.jpg": jpeg, "b/y.jpg": jpeg}
    )
    (share.local_dir / "a" / "p000.jpg").unlink()
    (share.local_dir / "a" / "z.jpg").unlink()
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == names[1:] + ["b/y.jpg"]
    assert asked == _on_share(["a/p000.jpg"])
    assert listed == [f"{SHARE_ACCESS}/a/"]


def test_network_source_off_after_100_local_rows_is_dropped_not_trusted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """Local rows confirm 100, but the share is off: its rows are left out after two listings.

    Breaks if a network Source with no successful listing is trusted, or if the dead root does
    not stop the listing of its other folders.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    local = _scanned(make_source, {name: jpeg for name in first}, name="local")
    share = _share(make_source, {"b/1.jpg": jpeg, "c/2.jpg": jpeg})
    kodi.disconnect(share.path)
    root = str(local.local_dir)

    listed.clear()

    played = playlist.build_folder(library_db, [root, SHARE], [root, SHARE], False)

    assert _rel_paths(library_db, played.ids) == first
    assert listed == [f"{root}/a/", f"{SHARE_ACCESS}/b/", f"{SHARE_ACCESS}/"]


def test_first_folder_of_a_network_source_is_listed_before_its_rows_are_trusted(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """After 100 local rows, the export's first folder is listed; its later folders are trusted.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    local = _scanned(make_source, {name: jpeg for name in first}, name="local")
    export = _export(make_source, {"b/1.jpg": jpeg, "c/2.jpg": jpeg})
    (export.local_dir / "c" / "2.jpg").unlink()
    root = str(local.local_dir)

    listed.clear()

    played = playlist.build_folder(library_db, [root, EXPORT], [root, EXPORT], False)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg", "c/2.jpg"]
    assert listed == [f"{root}/a/", f"{EXPORT}/b/"]


def test_first_file_of_an_smb_source_is_asked_before_its_rows_are_trusted(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """After 100 local rows, the share's first file is asked; found, the share has answered.

    ``c/2.jpg``, gone from the share, is then trusted. Breaks if a found file does not count as
    the share answering, or if a share that has not answered is trusted.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    local = _scanned(make_source, {name: jpeg for name in first}, name="local")
    share = _share(make_source, {"b/1.jpg": jpeg, "c/2.jpg": jpeg})
    (share.local_dir / "c" / "2.jpg").unlink()
    root = str(local.local_dir)
    listed.clear()
    asked.clear()

    played = playlist.build_folder(library_db, [root, SHARE], [root, SHARE], False)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg", "c/2.jpg"]
    assert asked == _on_share(["b/1.jpg"])
    assert listed == [f"{root}/a/"]


def test_root_listed_after_a_deleted_folder_counts_as_the_source_answering(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """The share's first folder is gone but its root lists: the share's later rows are trusted.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    local = _scanned(make_source, {name: jpeg for name in first}, name="local")
    share = _share(make_source, {"b/1.jpg": jpeg, "c/2.jpg": jpeg})
    (share.local_dir / "b" / "1.jpg").unlink()
    (share.local_dir / "b").rmdir()
    root = str(local.local_dir)
    listed.clear()

    played = playlist.build_folder(library_db, [root, SHARE], [root, SHARE], False)

    assert _rel_paths(library_db, played.ids) == first + ["c/2.jpg"]
    assert listed == [f"{root}/a/", f"{SHARE_ACCESS}/b/", f"{SHARE_ACCESS}/"]


def test_share_that_goes_off_during_the_check_is_not_trusted_afterwards(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``a`` lists, then the server goes off: the clip folder and root fail, ``c`` is dropped.

    Breaks if a Source that answered once stays trusted after its root was found unreachable.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {name: jpeg for name in first}
    tree.update({"b/v.mp4": mp4_bytes(1), "c/2.jpg": jpeg})
    export = _export(make_source, tree)
    answer = xbmc.executeJSONRPC

    def server_off_after_first(jsonrpccommand: str) -> str:
        """Answer the request, then switch the export's server off.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        response = answer(jsonrpccommand)
        kodi.disconnect(export.path)
        return response

    monkeypatch.setattr(xbmc, "executeJSONRPC", server_off_after_first)

    played = _folder(library_db, EXPORT)

    assert _rel_paths(library_db, played.ids) == first


def test_smb_share_that_goes_off_after_100_found_files_is_not_trusted_afterwards(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    monkeypatch: pytest.MonkeyPatch,
    listed: list[str],
) -> None:
    """100 files found, then the server goes off: the clip and ``c/2.jpg`` are left out.

    The clip is not found, so its folder is listed and fails, then the root fails: the share is
    off, and ``c/2.jpg`` is not trusted. Breaks if an SMB Source that answered stays trusted
    after its root was found unreachable, or if an SMB clip is trusted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        monkeypatch: pytest's monkeypatch fixture.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {name: jpeg for name in first}
    tree.update({"b/v.mp4": mp4_bytes(1), "c/2.jpg": jpeg})
    share = _share(make_source, tree)
    answer = xbmcvfs.exists
    found: list[str] = []

    def server_off_after_100(path: str) -> bool:
        """Answer the call, then switch the share's server off once 100 share files were found.

        Args:
            path: The path asked about.

        Returns:
            The fake's answer.
        """
        exists = answer(path)
        if exists and path.startswith("smb://"):
            found.append(path)
        if len(found) == 100:
            kodi.disconnect(share.path)
        return exists

    monkeypatch.setattr(xbmcvfs, "exists", server_off_after_100)
    listed.clear()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == first
    assert listed == [f"{SHARE_ACCESS}/b/", f"{SHARE_ACCESS}/"]


def test_rows_of_a_source_no_longer_defined_are_not_trusted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """A share removed from ``sources.xml`` after 100 confirmed rows: its rows are left out.

    The removed share's rows follow the kept share's and are never asked or listed, although its
    server is on.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    share = _share(make_source, {**{name: jpeg for name in first}, "b/1.jpg": jpeg})
    _scanned(make_source, {"c/2.jpg": jpeg}, kind="smb", name="other")
    (kodi.special["profile"] / "sources.xml").write_text(
        f"<sources><pictures><source><name>share</name><path>{share.path}</path></source>"
        "</pictures></sources>",
        encoding="utf-8",
    )
    listed.clear()

    asked.clear()

    played = playlist.build_folder(
        library_db, [SHARE, "smb://nas/other"], [SHARE, "smb://nas/other"], False
    )

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg"]
    assert asked == _on_share(first)
    assert listed == []


# --- video clips -----------------------------------------------------------------------------


def test_included_nfs_video_folders_are_listed_and_a_missing_video_left_out(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    listed: list[str],
) -> None:
    """With videos playing, every export folder holding a clip is listed and its rows judged by it.

    ``b`` has a missing image and a missing clip, ``d`` a present clip; ``c`` has no clip and is
    trusted. A clip that cannot be read would make Kodi show "playback failed" again and again.
    Breaks if the SMB rule (clips asked per file, pictures beside them trusted) reaches NFS.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        listed: The folders listed through ``Files.GetDirectory``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {name: jpeg for name in first}
    tree.update({"b/1.jpg": jpeg, "b/2.jpg": jpeg, "b/v.mp4": mp4_bytes(1), "c/3.jpg": jpeg})
    tree.update({"d/4.jpg": jpeg, "d/w.mp4": mp4_bytes(2)})
    export = _export(make_source, tree)
    (export.local_dir / "b" / "2.jpg").unlink()
    (export.local_dir / "b" / "v.mp4").unlink()

    listed.clear()

    played = _folder(library_db, EXPORT)

    assert _rel_paths(library_db, played.ids) == first + [
        "b/1.jpg",
        "c/3.jpg",
        "d/4.jpg",
        "d/w.mp4",
    ]
    assert played.videos_left_out == 0
    assert listed == [f"{EXPORT}/a/", f"{EXPORT}/b/", f"{EXPORT}/d/"]


def test_included_smb_videos_are_asked_per_file_and_pictures_beside_them_trusted(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    listed: list[str],
    asked: list[str],
) -> None:
    """After 100, each clip is asked; the pictures of the clips' folders go in unasked, unlisted.

    ``b/2.jpg`` is gone from the share but trusted. Breaks if an SMB clip is trusted, if a
    folder holding a clip is listed, or if the pictures beside a clip are checked.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {name: jpeg for name in first}
    tree.update(
        {"b/1.jpg": jpeg, "b/2.jpg": jpeg, "b/v.mp4": mp4_bytes(1), "c/w.mp4": mp4_bytes(2)}
    )
    share = _share(make_source, tree)
    (share.local_dir / "b" / "2.jpg").unlink()
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE)

    want = ["b/1.jpg", "b/2.jpg", "b/v.mp4", "c/w.mp4"]
    assert _rel_paths(library_db, played.ids) == first + want
    assert played.videos_left_out == 0
    assert asked == _on_share(first + ["b/v.mp4", "c/w.mp4"])
    assert listed == []


def test_missing_smb_video_is_left_out_and_its_folder_listing_judges_the_rest(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    listed: list[str],
    asked: list[str],
) -> None:
    """``b/v.mp4`` is gone: ``b`` is listed, the clip left out, ``b/w.mp4`` judged unasked.

    Breaks if a missing SMB clip reaches the list (Kodi would retry it behind a "playback
    failed" dialog), or if a clip of a listed folder is still asked.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {name: jpeg for name in first}
    tree.update({"b/1.jpg": jpeg, "b/v.mp4": mp4_bytes(1), "b/w.mp4": mp4_bytes(2)})
    share = _share(make_source, tree)
    (share.local_dir / "b" / "v.mp4").unlink()
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg", "b/w.mp4"]
    assert asked == _on_share(first + ["b/v.mp4"])
    assert listed == [f"{SHARE_ACCESS}/b/"]


def test_excluded_videos_are_counted_without_listing_their_folders(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    listed: list[str],
    asked: list[str],
) -> None:
    """With videos left out, a trusted clip is counted unchecked, even one gone from the share.

    Neither clip is asked nor its folder listed.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    tree = {name: jpeg for name in first}
    tree.update({"b/1.jpg": jpeg, "b/v.mp4": mp4_bytes(1), "c/w.mp4": mp4_bytes(2)})
    share = _share(make_source, tree)
    (share.local_dir / "c" / "w.mp4").unlink()
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE, exclude_videos=True)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg"]
    assert played.videos_left_out == 2
    assert asked == _on_share(first)
    assert listed == []


@pytest.fixture
def clip_among_99(
    make_source: SourceBuilder, jpeg_bytes: JpegBuilder, mp4_bytes: Mp4Builder
) -> list[str]:
    """Scan the share with 99 images and a clip in ``a``, then ``b/1.jpg`` and ``c/2.jpg``.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.

    Returns:
        The 99 image names of ``a``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 99)
    tree = {name: jpeg for name in first}
    tree.update({"a/v.mp4": mp4_bytes(1), "b/1.jpg": jpeg, "c/2.jpg": jpeg})
    _share(make_source, tree)
    return first


def test_excluded_videos_do_not_count_toward_the_100(
    library_db: sqlite3.Connection, clip_among_99: list[str], listed: list[str], asked: list[str]
) -> None:
    """99 images and a clip left out confirm 99: ``b/1.jpg`` is asked, ``c/2.jpg`` trusted.

    Args:
        library_db: A library connection.
        clip_among_99: The 99 image names of ``a``.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE, exclude_videos=True)

    assert _rel_paths(library_db, played.ids) == clip_among_99 + ["b/1.jpg", "c/2.jpg"]
    assert played.videos_left_out == 1
    assert asked == _on_share(clip_among_99 + ["a/v.mp4", "b/1.jpg"])
    assert listed == []


def test_included_videos_count_toward_the_100(
    library_db: sqlite3.Connection, clip_among_99: list[str], listed: list[str], asked: list[str]
) -> None:
    """99 images and a clip that plays confirm 100: ``b`` and ``c`` are trusted.

    Args:
        library_db: A library connection.
        clip_among_99: The 99 image names of ``a``.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    listed.clear()
    asked.clear()

    played = _folder(library_db, SHARE)

    assert _rel_paths(library_db, played.ids) == clip_among_99 + ["a/v.mp4", "b/1.jpg", "c/2.jpg"]
    assert asked == _on_share(clip_among_99 + ["a/v.mp4"])
    assert listed == []


# --- lists kept as before --------------------------------------------------------------------


def test_capped_list_is_checked_in_full(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """A smart album with a limit checks every row, so its limit counts real pictures.

    The share's files are asked one by one, past 100; only the missing one lists its folder.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    share = _share(
        make_source, {**{name: jpeg for name in first}, "b/1.jpg": jpeg, "c/2.jpg": jpeg}
    )
    (share.local_dir / "b" / "1.jpg").unlink()
    public_id = smart_album(library_db, "Capped", smart_query(limit=500))
    listed.clear()
    asked.clear()

    played = playlist.build_album(library_db, [SHARE], public_id, False)

    assert _rel_paths(library_db, played.ids) == first + ["c/2.jpg"]
    assert asked == _on_share(first + ["b/1.jpg", "c/2.jpg"])
    assert listed == [f"{SHARE_ACCESS}/b/"]


def test_standard_album_without_a_cap_trusts_network_rows(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    listed: list[str],
    asked: list[str],
) -> None:
    """A system album has no cap: its network rows after 100 are trusted like a folder's.

    Every picture has the same date taken, so the album plays them in path order (newest first
    would otherwise follow the files' modification seconds).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The folders listed through ``Files.GetDirectory``.
        asked: The paths asked through ``xbmcvfs.exists``.
    """
    jpeg = jpeg_bytes(taken="2024:05:03 11:58:21")
    first = _images("a", 100)
    share = _share(make_source, {**{name: jpeg for name in first}, "b/1.jpg": jpeg})
    (share.local_dir / "b" / "1.jpg").unlink()
    listed.clear()
    asked.clear()

    played = playlist.build_album(library_db, [SHARE], "system.all-pictures", False)

    assert _rel_paths(library_db, played.ids) == first + ["b/1.jpg"]
    assert asked == _on_share(first)
    assert listed == []


def test_slideshow_logs_its_per_file_checks_in_one_line(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """An uncapped list asks 100 share files at 4 ms each: one ``validity.files`` line, 400 ms.

    The trusted rows after 100 are not asked, so they are not counted. The clock is frozen near
    zero: summed over 100 calls, readings near 1.7e9 s lose a few microseconds to rounding.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    first = _images("a", 100)
    _share(make_source, {**{name: jpeg for name in first}, "b/1.jpg": jpeg})
    kodi.set_time(1_000.0)
    kodi.exists_seconds = 0.004

    _folder(library_db, SHARE)

    lines = [message for message, _ in kodi.log if message.startswith(PERF_FILES)]
    assert lines == [f"{PERF_FILES}files=100 found=100 ms=400.000"]
