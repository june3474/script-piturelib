"""Tests for the fake ``xbmcvfs`` module, ``tests/fakes/xbmcvfs.py`` (tasks T010).

Kodi 20's ``xbmcvfs`` reports failure through return values, not exceptions: ``File`` on a path
that cannot be opened reads nothing and refuses writes, ``listdir`` returns empty lists, and
``exists`` returns ``False`` (``xbmc/interfaces/legacy/File.h``, ``ModuleXbmcvfs.cpp``).
"""

from __future__ import annotations

import os
from pathlib import Path

import fakekodi
import pytest
import xbmcvfs


@pytest.fixture
def share(tmp_path: Path) -> Path:
    """Register ``smb://nas/pics``; the server has no stored password.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The local directory behind the share.
    """
    local = tmp_path / "pics"
    local.mkdir()
    fakekodi.state.add_smb_share("nas", "pics", local)
    return local


def test_translate_path_maps_special_profile_into_fake_profile() -> None:
    """``special://profile/...`` lands in the fake profile directory, keeping the rest."""
    profile = fakekodi.state.special["profile"]

    translated = xbmcvfs.translatePath("special://profile/addon_data/script.picturelib/")

    assert translated == f"{profile}/addon_data/script.picturelib/"


def test_translate_path_leaves_other_paths_alone() -> None:
    """Non-special paths come back unchanged."""
    assert xbmcvfs.translatePath("smb://nas/pics/a.jpg") == "smb://nas/pics/a.jpg"


def test_file_round_trips_korean_text_through_utf8(tmp_path: Path) -> None:
    """Text written with ``write`` reads back identically, as UTF-8 on disk.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = str(tmp_path / "내보내기.json")
    text = '{"name": "가족 여행 🇰🇷"}'

    with xbmcvfs.File(path, "w") as handle:
        assert handle.write(text)
    with xbmcvfs.File(path) as handle:
        read_back = handle.read()

    assert read_back == text
    assert Path(path).read_bytes() == text.encode("utf-8")


def test_file_write_mode_truncates_existing_content(tmp_path: Path) -> None:
    """Opening with ``"w"`` replaces the old content instead of appending or overlaying.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "a.txt"
    path.write_bytes(b"old content")

    with xbmcvfs.File(str(path), "w") as handle:
        handle.write(b"new")

    assert path.read_bytes() == b"new"


def test_file_reads_bytes_from_position_after_seek(tmp_path: Path) -> None:
    """``seek``, ``readBytes(n)``, and ``size`` work on the bytes on disk.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "a.bin"
    path.write_bytes(b"0123456789")

    with xbmcvfs.File(str(path)) as handle:
        position = handle.seek(4)
        chunk = handle.readBytes(3)
        rest = handle.readBytes()
        size = handle.size()

    assert (position, chunk, rest, size) == (4, bytearray(b"456"), bytearray(b"789"), 10)


def test_file_over_smb_with_credentials_reads_share_file(share: Path) -> None:
    """A ``File`` on an SMB path with credentials reads the file behind the share.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    (share / "a.jpg").write_bytes(b"\xff\xd8jpeg")

    with xbmcvfs.File("smb://u:p@nas/pics/a.jpg") as handle:
        data = handle.readBytes()

    assert data == bytearray(b"\xff\xd8jpeg")


def test_file_on_unreachable_path_reads_nothing_and_refuses_writes(share: Path) -> None:
    """An unreachable path fails through return values, without raising.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    (share / "a.jpg").write_bytes(b"jpeg")

    with xbmcvfs.File("smb://nas/pics/a.jpg") as reader:
        data = reader.readBytes()
    with xbmcvfs.File("smb://nas/pics/b.json", "w") as writer:
        written = writer.write("x")

    assert (data, written) == (bytearray(), False)
    assert not (share / "b.json").exists()


def test_rename_moves_a_finished_temporary_file(tmp_path: Path) -> None:
    """``rename`` moves the file to its final name and reports success.

    Args:
        tmp_path: pytest's per-test directory.
    """
    tmp = tmp_path / "export.json.tmp"
    tmp.write_bytes(b"{}")

    renamed = xbmcvfs.rename(str(tmp), str(tmp_path / "export.json"))

    assert renamed
    assert sorted(p.name for p in tmp_path.iterdir()) == ["export.json"]


def test_rename_onto_existing_file_fails_and_keeps_both(tmp_path: Path) -> None:
    """``rename`` never overwrites: the result differs by platform in Kodi, so the fake refuses.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "a.tmp").write_bytes(b"new")
    (tmp_path / "a.json").write_bytes(b"old")

    renamed = xbmcvfs.rename(str(tmp_path / "a.tmp"), str(tmp_path / "a.json"))

    assert not renamed
    assert (tmp_path / "a.json").read_bytes() == b"old"
    assert (tmp_path / "a.tmp").read_bytes() == b"new"


def test_exists_needs_trailing_slash_for_folders(tmp_path: Path) -> None:
    """Folders are checked with a trailing slash, files without one.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "dir").mkdir()
    (tmp_path / "a.jpg").write_bytes(b"x")

    assert xbmcvfs.exists(f"{tmp_path}/dir/")
    assert xbmcvfs.exists(f"{tmp_path}/a.jpg")
    assert not xbmcvfs.exists(f"{tmp_path}/a.jpg/")
    assert not xbmcvfs.exists(f"{tmp_path}/missing.jpg")


def test_exists_is_false_for_unreachable_share(share: Path) -> None:
    """A file behind an SMB path Kodi cannot open does not exist for the addon.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    (share / "a.jpg").write_bytes(b"x")

    assert not xbmcvfs.exists("smb://nas/pics/a.jpg")


def test_exists_finds_a_file_of_a_locked_unshared_source() -> None:
    """``CFile::Exists`` checks no lock and no sharing: only JSON-RPC does (T246).

    A locked SMB Source with inline credentials still answers ``exists``; this is the path that
    leaked locked pictures into the lists on a real Kodi 21.3.
    """
    source = fakekodi.state.add_source(
        {"a.jpg": b"x"}, kind="smb", lockmode=True, allowsharing="false"
    )

    assert xbmcvfs.exists(f"{source.path}a.jpg")


def test_listdir_returns_folders_and_files_separately(tmp_path: Path) -> None:
    """``listdir`` returns ``(folders, files)`` by name.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "2024").mkdir()
    (tmp_path / "사진.jpg").write_bytes(b"x")

    dirs, files = xbmcvfs.listdir(f"{tmp_path}/")

    assert (dirs, files) == (["2024"], ["사진.jpg"])


def test_listdir_of_unreachable_folder_is_empty(share: Path) -> None:
    """An unreachable folder lists as empty instead of raising.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    (share / "a.jpg").write_bytes(b"x")

    assert xbmcvfs.listdir("smb://nas/pics/") == ([], [])


def test_mkdirs_creates_nested_folders(tmp_path: Path) -> None:
    """``mkdirs`` creates every missing level and reports success.

    Args:
        tmp_path: pytest's per-test directory.
    """
    assert xbmcvfs.mkdirs(f"{tmp_path}/a/b/c/")
    assert (tmp_path / "a" / "b" / "c").is_dir()


def test_delete_removes_file_and_reports_missing_file(tmp_path: Path) -> None:
    """``delete`` removes an existing file and returns ``False`` for a missing one.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "a.tmp").write_bytes(b"x")

    assert xbmcvfs.delete(str(tmp_path / "a.tmp"))
    assert not (tmp_path / "a.tmp").exists()
    assert not xbmcvfs.delete(str(tmp_path / "a.tmp"))


def test_stat_reports_size_and_mtime(tmp_path: Path) -> None:
    """``Stat`` exposes the file's size and modification time through methods.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "a.jpg"
    path.write_bytes(b"12345")
    os.utime(path, (1_700_000_000, 1_700_000_123))

    stat = xbmcvfs.Stat(str(path))

    assert (stat.st_size(), stat.st_mtime()) == (5, 1_700_000_123)


def test_stat_of_missing_file_is_zero(tmp_path: Path) -> None:
    """``Stat`` on a missing file does not raise; every field is zero.

    Args:
        tmp_path: pytest's per-test directory.
    """
    stat = xbmcvfs.Stat(str(tmp_path / "missing.jpg"))

    assert (stat.st_size(), stat.st_mtime()) == (0, 0)


def test_stat_gives_the_device_and_inode_of_the_folder_a_link_points_to(tmp_path: Path) -> None:
    """``Stat`` follows links: a link to a folder reports that folder's device and inode (T268).

    Args:
        tmp_path: pytest's per-test directory.
    """
    folder = tmp_path / "사진"
    folder.mkdir()
    (tmp_path / "링크").symlink_to(folder)
    fakekodi.state.add_nfs_export("nas", "pics", tmp_path)
    real = os.stat(folder)

    stat = xbmcvfs.Stat("nfs://nas/pics/링크/")

    assert (stat.st_dev(), stat.st_ino()) == (real.st_dev, real.st_ino)


def test_stat_of_missing_folder_has_device_and_inode_zero(tmp_path: Path) -> None:
    """``Stat`` of a path that cannot be read gives device and inode 0, like the other fields.

    Args:
        tmp_path: pytest's per-test directory.
    """
    stat = xbmcvfs.Stat(f"{tmp_path}/missing/")

    assert (stat.st_dev(), stat.st_ino()) == (0, 0)


def test_stat_reports_the_ids_a_test_declares_for_a_folder_and_the_links_to_it(
    tmp_path: Path,
) -> None:
    """``State.stat_ids`` replaces the real device and inode, as a server or Windows Kodi gives.

    Args:
        tmp_path: pytest's per-test directory.
    """
    folder = tmp_path / "a"
    folder.mkdir()
    (tmp_path / "link").symlink_to(folder)
    fakekodi.state.stat_ids[folder] = (7, 0)

    via_link = xbmcvfs.Stat(f"{tmp_path}/link/")
    other = xbmcvfs.Stat(f"{tmp_path}/")

    assert (via_link.st_dev(), via_link.st_ino()) == (7, 0)
    assert other.st_ino() == os.stat(tmp_path).st_ino
