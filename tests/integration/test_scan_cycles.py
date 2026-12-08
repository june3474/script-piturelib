"""Tests for folder cycles in the library scan (task T268), against the Kodi fakes.

Kodi lists a folder symlink (or a Windows junction) as an ordinary folder and has no cycle check,
so a link such as ``loop -> .`` made the scan register one picture 41 times (Linux stops a path
at 40 links) and two such links made the walk practically endless. The rules:

- A folder whose identity (device and inode numbers) equals that of one of its ancestors is a
  cycle: none of its entries is processed. The ancestors are the folders from the walk root (the
  Source root) down to its parent, also when the scan starts at a folder below the root.
- Only ancestors: a link to a sibling or to a folder elsewhere is followed as before.
- A local folder is identified by the operating system, a network one by ``xbmcvfs.Stat``;
  inode 0 is no identity and skips nothing.
- Each skipped folder logs one warning and is not a failure.

The links are real symlinks in the fake Kodi's file system. Every expected value is a literal.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable, Iterator

import fakekodi
import pytest
import xbmc
from fakekodi import Source
from picturelib.library.scan import ScanResult, scan

JpegBuilder = Callable[..., bytes]
_LISTING_LIMIT = 500  # far more than any test here needs; an endless walk reaches it


class _EndlessWalk(Exception):
    """The scan listed more folders than any test here needs."""


@pytest.fixture(autouse=True)
def listed(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Record every ``Files.GetDirectory`` folder and stop a walk that does not end.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Yields:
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

        Raises:
            _EndlessWalk: After :data:`_LISTING_LIMIT` listings.
        """
        request = json.loads(jsonrpccommand)
        if request["method"] == "Files.GetDirectory":
            directories.append(request["params"]["directory"])
            if len(directories) > _LISTING_LIMIT:
                raise _EndlessWalk(f"{len(directories)} folders listed")
        return answer(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    yield directories


def _link(source: Source, relative: str, target: str) -> None:
    """Create a symlink inside a Source's folder.

    Args:
        source: The Source.
        relative: The link's path below the Source root, ``/``-separated.
        target: What it points to, as written in the link (``.``, ``../..``, or absolute).
    """
    link = source.local_dir.joinpath(*relative.split("/"))
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)


def _rel_paths(conn: sqlite3.Connection) -> list[str]:
    """List the stored disk paths below the Source root.

    Args:
        conn: A library connection.

    Returns:
        Every record's ``rel_path``, sorted.
    """
    return [str(row[0]) for row in conn.execute("SELECT rel_path FROM picture ORDER BY rel_path")]


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning lines of the log.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages logged at ``LOGWARNING``, in order.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


@pytest.mark.parametrize("kind", ["local", "nfs", "smb"])
def test_a_link_to_its_own_folder_registers_the_picture_once(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    kind: str,
) -> None:
    """``고리 -> .`` is a cycle: the picture beside it gets one record, not 41.

    A network Source is identified through ``xbmcvfs.Stat``, a local one by the operating system.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        kind: The Source kind.
    """
    source = make_source({"사진.jpg": jpeg_bytes()}, kind=kind)
    _link(source, "고리", ".")

    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["사진.jpg"]


def test_two_links_to_their_own_folder_end_the_scan(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """With ``x -> .`` and ``y -> .`` the scan lists the root and each link once, then ends.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The listed folders.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    _link(source, "x", ".")
    _link(source, "y", ".")
    root = str(source.local_dir)

    result = scan([source.path])

    assert listed == [f"{root}/", f"{root}/x/", f"{root}/y/"]
    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["a.jpg"]


def test_a_link_to_the_root_from_deeper_down_is_not_walked(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """``2024/05/위로 -> ../..`` points at the Source root, an ancestor: it is skipped.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "2024/b.jpg": jpeg, "2024/05/c.jpg": jpeg})
    _link(source, "2024/05/위로", "../..")

    result = scan([source.path])

    assert result == ScanResult(3, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["2024/05/c.jpg", "2024/b.jpg", "a.jpg"]


def test_a_cycle_through_a_folder_outside_the_source_is_walked_once(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``밖 -> <outside>`` is followed; ``<outside>/back -> <root>`` leads back up and is skipped.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg})
    outside = kodi.root / "elsewhere"
    outside.mkdir()
    (outside / "e.jpg").write_bytes(jpeg)
    (outside / "back").symlink_to(source.local_dir)
    _link(source, "밖", str(outside))

    result = scan([source.path])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["a.jpg", "밖/e.jpg"]


def test_a_link_to_a_sibling_folder_is_still_scanned(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """``2023/또 -> ../2024`` is no cycle: the sibling's picture is found through it too.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"2023/a.jpg": jpeg, "2024/b.jpg": jpeg})
    _link(source, "2023/또", "../2024")

    result = scan([source.path])

    assert result == ScanResult(3, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["2023/a.jpg", "2023/또/b.jpg", "2024/b.jpg"]


def test_a_scan_below_the_root_skips_a_link_to_a_folder_above_its_target(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """Scanning ``2024`` counts the root as an ancestor: ``2024/05/위로 -> ../..`` is skipped.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "2024/b.jpg": jpeg, "2024/05/c.jpg": jpeg})
    _link(source, "2024/05/위로", "../..")

    result = scan([f"{source.local_dir}/2024"])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["2024/05/c.jpg", "2024/b.jpg"]


def test_folders_with_inode_zero_are_all_scanned(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Inode 0 (Kodi on Windows, through ``xbmcvfs.Stat``) is no identity: nothing is skipped.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "앨범/b.jpg": jpeg}, kind="smb")
    kodi.stat_ids[source.local_dir] = (3, 0)
    kodi.stat_ids[source.local_dir / "앨범"] = (3, 0)

    result = scan([source.path])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["a.jpg", "앨범/b.jpg"]


def test_equal_inode_numbers_on_different_devices_are_different_folders(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A subfolder with its parent's inode number on another device (an NFS submount) is scanned.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "usb/b.jpg": jpeg}, kind="nfs")
    kodi.stat_ids[source.local_dir] = (1, 2)
    kodi.stat_ids[source.local_dir / "usb"] = (7, 2)

    result = scan([source.path])

    assert result == ScanResult(2, 0, 0, 0, [], [], False)
    assert _rel_paths(library_db) == ["a.jpg", "usb/b.jpg"]


def test_each_skipped_folder_logs_one_warning_and_is_no_failure(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The two cycle folders give one warning each, naming them, and no failed count.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    _link(source, "x", ".")
    _link(source, "y", ".")
    root = str(source.local_dir)

    result = scan([source.path])

    assert result is not None and result.failed == 0
    warnings = _warnings(kodi)
    assert len(warnings) == 2
    assert f"{root}/x" in warnings[0] and f"{root}/y" in warnings[1]
