"""Tests for the Kodi adapters in ``picturelib.kodi`` (tasks T032-T039), run against the fakes.

- Logging hides credentials (constitution III).
- ``Files.GetDirectory`` is called with the research R5 parameters.
- The session ID and the heartbeat live in home-window properties (research R3), and
  ``PictureLib.LibraryVersion`` gets a new UUID per change (research R12).
- Progress dialogs follow research R15 and PRD §9.2: Kodi gets ``floor(done * 100 / total)``
  and the skin draws it, so no message carries a numeric percent.
"""

from __future__ import annotations

import contextlib
import fnmatch
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, ContextManager, Iterator, List, Literal, Tuple, cast

import fakekodi
import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
from fakekodi import ProgressUpdate
from picturelib.kodi import (
    jsonrpc,
    log,
    monitor,
    plugin,
    session,
    settings,
    ui,
    version,
    vfs,
    window,
)
from picturelib.library import scan as scan_module
from unit.test_strings import parse_po

EPOCH_2024_05_03 = 1714737501  # 2024-05-03 11:58:21 UTC
CLEAN = 30611  # "Clean library", used as a stage name
WAITING = 30004  # "Waiting", used as a second stage name
FILES = 30136  # "{count} files", used as a stage's count unit
NETWORK_SCAN = 30134  # "Scanning a network source can take a long time.", used as a note
SCAN_PART = 30411  # "1/2 Scan", the automatic update's first part
CLEAN_PART = 30412  # "2/2 Clean", its second part

ProgressFactory = Callable[[], "ContextManager[ui.Progress]"]


def _with_mtime(path: Path, epoch: int) -> None:
    """Set a file's or folder's modification time.

    Args:
        path: The file or folder.
        epoch: Seconds since the Unix epoch.
    """
    os.utime(path, (epoch, epoch))


# --- log (T033) ---------------------------------------------------------------------------------


def test_each_log_function_writes_a_prefixed_line_at_its_own_level(kodi: fakekodi.State) -> None:
    """Every level function writes one ``[script.picturelib]`` line at the matching Kodi level.

    Args:
        kodi: The fake Kodi state.
    """
    log.debug("d")
    log.info("i")
    log.warning("w")
    log.error("e")

    assert kodi.log == [
        ("[script.picturelib] d", xbmc.LOGDEBUG),
        ("[script.picturelib] i", xbmc.LOGINFO),
        ("[script.picturelib] w", xbmc.LOGWARNING),
        ("[script.picturelib] e", xbmc.LOGERROR),
    ]


def test_log_hides_credentials_and_keeps_korean_text(kodi: fakekodi.State) -> None:
    """A path with ``user:pass@`` is logged with ``<CRED>`` instead; Korean text is unchanged.

    Args:
        kodi: The fake Kodi state.
    """
    log.warning("사진 폴더를 열 수 없음: smb://user:pw@nas/사진/2024/")

    assert kodi.log == [
        ("[script.picturelib] 사진 폴더를 열 수 없음: smb://<CRED>@nas/사진/2024/", xbmc.LOGWARNING)
    ]


# --- settings (T034) ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "value", "read"),
    [
        ("autoupdate", True, lambda: settings.autoupdate()),
        ("autoupdate_confirm_delete", False, lambda: settings.autoupdate_confirm_delete()),
        ("scan_exclude_videos", True, lambda: settings.scan_exclude_videos()),
        ("exclude_case_sensitive", True, lambda: settings.exclude_case_sensitive()),
        ("exclude_file_globs", "*.png", lambda: settings.exclude_file_globs()),
        ("exclude_path_globs", "사진/임시/**|*/raw/*", lambda: settings.exclude_path_globs()),
        ("location_enabled", False, lambda: settings.location_enabled()),
        ("location_geocode", False, lambda: settings.location_geocode()),
        ("delete_empty_albums", True, lambda: settings.delete_empty_albums()),
        ("recent_album_count", 500, lambda: settings.recent_album_count()),
        ("random_album_count", 200, lambda: settings.random_album_count()),
        ("menu_slideshow", False, lambda: settings.menu_slideshow()),
        ("slideshow_exclude_videos", False, lambda: settings.slideshow_exclude_videos()),
    ],
)
def test_setting_accessor_returns_its_own_key_with_its_type(
    kodi: fakekodi.State, key: str, value: fakekodi.SettingValue, read: Callable[[], object]
) -> None:
    """Each accessor reads its own key (set to a non-default value) through the typed getter.

    Args:
        kodi: The fake Kodi state.
        key: The setting ID from ``resources/settings.xml``.
        value: A value different from the default.
        read: Calls the accessor under test.
    """
    kodi.settings[key] = value

    result = read()

    assert (result, type(result)) == (value, type(value))


def test_delete_empty_albums_is_on_in_a_kodi_with_the_settings_xml_defaults(
    tmp_path: Path,
) -> None:
    """T190: the add-on reads "Delete empty albums automatically" as on until the user changes it.

    ``tests/conftest.py`` turns it off for the other tests, so this one starts a fake Kodi of
    its own, seeded from ``resources/settings.xml`` as every fresh fake Kodi is.

    Args:
        tmp_path: An empty directory for the fresh Kodi's special folders.
    """
    fakekodi.reset(tmp_path)

    assert settings.delete_empty_albums() is True


def test_settings_are_read_again_on_every_call(kodi: fakekodi.State) -> None:
    """A change the user saves is seen by the next call, as the service runs for hours.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.settings["recent_album_count"] = 50
    first = settings.recent_album_count()
    kodi.settings["recent_album_count"] = 200

    assert (first, settings.recent_album_count()) == (50, 200)


# --- vfs (T035) ---------------------------------------------------------------------------------


def test_translate_turns_special_path_into_local_path(kodi: fakekodi.State) -> None:
    """``special://profile`` becomes the profile folder on disk.

    Args:
        kodi: The fake Kodi state.
    """
    path = vfs.translate("special://profile/addon_data/script.picturelib/MyPictures.db")

    assert path == f"{kodi.special['profile']}/addon_data/script.picturelib/MyPictures.db"


def test_translate_keeps_other_paths() -> None:
    """A network path is not changed (and keeps its credentials for access)."""
    assert vfs.translate("smb://user:pw@nas/pics/") == "smb://user:pw@nas/pics/"


def test_addon_resource_is_a_local_path_below_the_addon_resources_folder() -> None:
    """A shipped data file is found below ``resources/`` of the installed addon."""
    path = vfs.addon_resource("data", "geonames-cities15000.tsv.gz")

    assert path == str(fakekodi.REPO_ROOT / "resources" / "data" / "geonames-cities15000.tsv.gz")
    assert os.path.isfile(path)


def test_addon_resource_translates_a_special_addon_path(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If Kodi reports the addon folder as a ``special://`` path, the result is still local.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(
        xbmcaddon.Addon, "getAddonInfo", lambda self, id: "special://home/addons/script.picturelib/"
    )

    path = vfs.addon_resource("data", "x.tsv.gz")

    assert path == f"{kodi.special['home']}/addons/script.picturelib/resources/data/x.tsv.gz"


def test_folder_identity_of_a_local_link_is_the_device_and_inode_of_its_target(
    tmp_path: Path,
) -> None:
    """A local link to a folder has the identity of that folder: links are followed (T268).

    Args:
        tmp_path: pytest's per-test directory.
    """
    folder = tmp_path / "사진"
    folder.mkdir()
    (tmp_path / "링크").symlink_to(folder)
    real = os.stat(folder)

    assert vfs.folder_identity(f"{tmp_path}/링크/") == (real.st_dev, real.st_ino)


def test_folder_identity_of_a_local_folder_is_kept_when_kodis_stat_gives_inode_zero(
    kodi: fakekodi.State, tmp_path: Path
) -> None:
    """A local folder is identified by the operating system, not by ``xbmcvfs.Stat``.

    Kodi on Windows gives inode 0 through ``xbmcvfs.Stat``; the operating system gives the NTFS
    file ID, so a junction there is still recognised.

    Args:
        kodi: The fake Kodi state.
        tmp_path: pytest's per-test directory.
    """
    kodi.stat_ids[tmp_path] = (5, 0)
    real = os.stat(tmp_path)

    assert vfs.folder_identity(f"{tmp_path}/") == (real.st_dev, real.st_ino)


def test_folder_identity_translates_a_special_path(kodi: fakekodi.State) -> None:
    """A ``special://`` folder is identified as the local folder it stands for.

    Args:
        kodi: The fake Kodi state.
    """
    real = os.stat(kodi.special["profile"])

    assert vfs.folder_identity("special://profile/") == (real.st_dev, real.st_ino)


def test_folder_identity_of_a_missing_local_folder_is_none(tmp_path: Path) -> None:
    """A local folder that cannot be stat'ed has no identity.

    Args:
        tmp_path: pytest's per-test directory.
    """
    assert vfs.folder_identity(f"{tmp_path}/missing/") is None


@pytest.mark.parametrize(
    ("kind", "path"),
    [("nfs", "nfs://nas/pics1/앨범/"), ("smb", "smb://user:pw@nas/pics1/앨범/")],
)
def test_folder_identity_of_a_network_folder_is_what_kodis_stat_gives(
    kodi: fakekodi.State, kind: Literal["nfs", "smb"], path: str
) -> None:
    """A network folder gets the device and inode the server reports through ``xbmcvfs.Stat``.

    Args:
        kodi: The fake Kodi state.
        kind: The Source kind.
        path: The folder as the add-on opens it, credentials included.
    """
    source = kodi.add_source({"앨범/a.jpg": b"x"}, kind=kind)
    kodi.stat_ids[source.local_dir / "앨범"] = (9, 42)

    assert vfs.folder_identity(path) == (9, 42)


def test_folder_identity_is_none_when_the_inode_is_zero(kodi: fakekodi.State) -> None:
    """Inode 0 (Kodi on Windows, or a server without file IDs) is no identity.

    Args:
        kodi: The fake Kodi state.
    """
    source = kodi.add_source({"a.jpg": b"x"}, kind="nfs")
    kodi.stat_ids[source.local_dir] = (9, 0)

    assert vfs.folder_identity(source.path) is None


class _StatOfAnyServer(xbmcvfs.Stat):
    """A ``Stat`` that answers device 4 and inode 99 for any path, as a server with IDs would."""

    def __init__(self, path: str) -> None:
        """Answer without opening the path, which the fake cannot do for every protocol.

        Args:
            path: Any path.
        """
        self._size, self._mtime, self._dev, self._ino = 0, 0, 4, 99


@pytest.mark.parametrize(
    "path", ["ftp://user:pw@nas/pics/앨범/", "davs://nas/pics/", "FTP://nas/pics/", "upnp://x/1/"]
)
def test_folder_identity_of_another_protocol_is_none(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Only SMB and NFS were checked to give usable IDs; any other protocol has no identity.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        path: A folder of a protocol other than SMB and NFS.
    """
    monkeypatch.setattr(xbmcvfs, "Stat", _StatOfAnyServer)

    assert vfs.folder_identity(path) is None


@pytest.mark.parametrize("path", ["SMB://user:pw@nas/pics1/", "Nfs://nas/pics1/"])
def test_folder_identity_matches_the_smb_and_nfs_schemes_in_any_case(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """``SMB://`` and ``Nfs://`` are SMB and NFS paths: they get what ``xbmcvfs.Stat`` gives.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        path: An SMB or NFS folder with the scheme in another case.
    """
    monkeypatch.setattr(xbmcvfs, "Stat", _StatOfAnyServer)

    assert vfs.folder_identity(path) == (4, 99)


@pytest.mark.parametrize(
    ("relative", "expected"),
    [("a.jpg", True), ("sub/", True), ("missing.jpg", False), ("missing/", False)],
)
def test_exists_reports_files_and_slash_terminated_folders(
    tmp_path: Path, relative: str, expected: bool
) -> None:
    """A file path or a folder path ending with ``/`` exists; a missing one does not.

    Args:
        tmp_path: pytest's per-test directory.
        relative: The path below ``tmp_path``.
        expected: Whether it exists.
    """
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "sub").mkdir()

    assert vfs.exists(f"{tmp_path}/{relative}") is expected


@pytest.mark.parametrize(
    ("max_bytes", "expected"),
    [(4, b"0123"), (10, b"0123456789"), (100, b"0123456789"), (0, b"")],
)
def test_read_head_reads_at_most_max_bytes(tmp_path: Path, max_bytes: int, expected: bytes) -> None:
    """The head is cut at ``max_bytes``; ``0`` reads nothing (Kodi's ``readBytes(0)`` reads all).

    Args:
        tmp_path: pytest's per-test directory.
        max_bytes: The limit.
        expected: The bytes read.
    """
    (tmp_path / "a.jpg").write_bytes(b"0123456789")

    assert vfs.read_head(f"{tmp_path}/a.jpg", max_bytes) == expected


def test_read_head_of_unreadable_file_is_empty(tmp_path: Path) -> None:
    """A file Kodi cannot open reads as no bytes, as Kodi reports failures.

    Args:
        tmp_path: pytest's per-test directory.
    """
    assert vfs.read_head(f"{tmp_path}/missing.jpg", 128) == b""


def test_range_reader_reads_ranges_in_any_order(tmp_path: Path) -> None:
    """The reader knows the size and reads ranges forwards, backwards, and past the end.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "clip.mp4").write_bytes(b"0123456789")

    with vfs.RangeReader(f"{tmp_path}/clip.mp4") as reader:
        reads = [reader.read_range(6, 3), reader.read_range(2, 2), reader.read_range(8, 10)]
        empty = reader.read_range(3, 0)
        size = reader.size

    assert (size, reads, empty) == (10, [b"678", b"23", b"89"], b"")


def test_range_reader_reads_through_credentials_on_smb(kodi: fakekodi.State) -> None:
    """A file on a share opens through the credentials in its access path.

    Args:
        kodi: The fake Kodi state.
    """
    source = kodi.add_source({"clip.mp4": b"abcdef"}, kind="smb")

    with vfs.RangeReader(source.path + "clip.mp4") as reader:
        assert (reader.size, reader.read_range(1, 2)) == (6, b"bc")


def test_read_text_round_trips_korean_utf8(tmp_path: Path) -> None:
    """UTF-8 text with Korean comes back unchanged.

    Args:
        tmp_path: pytest's per-test directory.
    """
    text = "<sources><pictures><name>가족 사진 🎉</name></pictures></sources>"
    (tmp_path / "sources.xml").write_bytes(text.encode("utf-8"))

    assert vfs.read_text(f"{tmp_path}/sources.xml") == text


def test_read_text_of_missing_file_is_empty(tmp_path: Path) -> None:
    """A missing file reads as empty text, not an exception.

    Args:
        tmp_path: pytest's per-test directory.
    """
    assert vfs.read_text(f"{tmp_path}/sources.xml") == ""


def test_write_text_atomic_round_trips_korean_name_and_content(tmp_path: Path) -> None:
    """Chunks are joined into one UTF-8 file under the final name; no temporary file is left.

    Args:
        tmp_path: pytest's per-test directory.
    """
    chunks = ['{"이름": ', '"가족 여행 🎉"', "}"]

    final = vfs.write_text_atomic(f"{tmp_path}/", "사진-목록.json", chunks)

    assert final == f"{tmp_path}/사진-목록.json"
    assert (tmp_path / "사진-목록.json").read_bytes() == '{"이름": "가족 여행 🎉"}'.encode()
    assert vfs.read_text(final) == '{"이름": "가족 여행 🎉"}'
    assert os.listdir(tmp_path) == ["사진-목록.json"]


def test_write_text_atomic_adds_numbered_suffix_instead_of_overwriting(tmp_path: Path) -> None:
    """An existing name gets ``-2``, then ``-3`` (export-format §1); the old file is kept.

    Args:
        tmp_path: pytest's per-test directory.
    """
    name = "picturelib-export-20261110-120000.json"
    (tmp_path / name).write_text("old", encoding="utf-8")

    second = vfs.write_text_atomic(f"{tmp_path}/", name, ["two"])
    third = vfs.write_text_atomic(f"{tmp_path}/", name, ["three"])

    assert second == f"{tmp_path}/picturelib-export-20261110-120000-2.json"
    assert third == f"{tmp_path}/picturelib-export-20261110-120000-3.json"
    assert [(tmp_path / n).read_text(encoding="utf-8") for n in sorted(os.listdir(tmp_path))] == [
        "two",
        "three",
        "old",
    ]


def test_write_text_atomic_writes_into_hidden_temp_file_in_the_same_folder(tmp_path: Path) -> None:
    """While chunks are written, only a ``.picturelib-export-*.tmp`` file exists (export §1).

    Args:
        tmp_path: pytest's per-test directory.
    """
    seen: list[list[str]] = []

    def chunks() -> Iterator[str]:
        """Yield two chunks, noting the folder content in between.

        Yields:
            The file content in two pieces.
        """
        yield "{"
        seen.append(os.listdir(tmp_path))
        yield "}"

    vfs.write_text_atomic(f"{tmp_path}/", "picturelib-export-20261110-120000.json", chunks())

    assert len(seen) == 1 and len(seen[0]) == 1
    assert fnmatch.fnmatch(seen[0][0], ".picturelib-export-*.tmp")


class _Cancelled(Exception):
    """Raised by a test's chunk source to stand for the user canceling an export."""


def test_write_text_atomic_removes_temp_file_when_chunks_fail(tmp_path: Path) -> None:
    """A cancel or error while producing chunks leaves the folder as it was (export-format §1).

    Args:
        tmp_path: pytest's per-test directory.
    """

    def chunks() -> Iterator[str]:
        """Yield one chunk, then fail as a canceled export does.

        Yields:
            The first piece of the file.

        Raises:
            _Cancelled: Always, after the first chunk.
        """
        yield "{"
        raise _Cancelled

    with pytest.raises(_Cancelled):
        vfs.write_text_atomic(f"{tmp_path}/", "picturelib-export-20261110-120000.json", chunks())

    assert os.listdir(tmp_path) == []


def test_write_text_atomic_fails_when_a_chunk_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write Kodi reports as failed (such as a full disk) raises; no partial file is published.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's patcher, making only Kodi's file write report failure.
    """

    def refuse(self: xbmcvfs.File, buffer: str | bytes | bytearray) -> bool:
        """Report failure as Kodi does, without writing.

        Args:
            self: The open file.
            buffer: The data that was not written.

        Returns:
            ``False``.
        """
        return False

    monkeypatch.setattr(xbmcvfs.File, "write", refuse)

    with pytest.raises(OSError):
        vfs.write_text_atomic(f"{tmp_path}/", "export.json", ["{}"])

    assert os.listdir(tmp_path) == []


def _recorded_writes(monkeypatch: pytest.MonkeyPatch, *, fail_at: int = 0) -> list[bytes]:
    """Record every piece Kodi's file write gets; the fake still writes it.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        fail_at: The 1-based call that Kodi reports as failed, writing nothing; 0 for none.

    Returns:
        The pieces, in call order (a failed one included).
    """
    pieces: list[bytes] = []
    real = xbmcvfs.File.write

    def recording(self: xbmcvfs.File, buffer: str | bytes | bytearray) -> bool:
        """Note the piece, then write it as Kodi would, or report failure.

        Args:
            self: The open file.
            buffer: The data.

        Returns:
            Whether it was written.
        """
        pieces.append(bytes(buffer.encode("utf-8") if isinstance(buffer, str) else buffer))
        return len(pieces) != fail_at and real(self, buffer)

    monkeypatch.setattr(xbmcvfs.File, "write", recording)
    return pieces


# 200 chunks of 1,000 bytes each: Korean (3 bytes per syllable) and ASCII, about 195 KiB.
KOREAN_CHUNKS = [f'{{"n": {i:03d}, "이름": "{"가" * 325}"}},' for i in range(200)]


def test_write_text_atomic_gathers_small_chunks_into_few_writes_of_about_64_kib(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Many small chunks are written in a few pieces, not one ``write`` each (slow on SMB).

    Each piece but the last holds at least 64 KiB; the last holds the rest. The bytes are the
    chunks' UTF-8, unchanged, though pieces end inside no chunk's character.

    Catches: one ``write`` per chunk, a rest never flushed, bytes lost or doubled at a piece end.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    pieces = _recorded_writes(monkeypatch)
    expected = "".join(KOREAN_CHUNKS).encode("utf-8")

    final = vfs.write_text_atomic(f"{tmp_path}/", "목록.json", KOREAN_CHUNKS)

    assert len(expected) == 200_000
    assert len(pieces) == 4
    assert all(len(piece) >= 65_536 for piece in pieces[:-1])
    assert b"".join(pieces) == expected
    assert Path(final).read_bytes() == expected


def test_write_text_atomic_takes_chunks_one_at_a_time_and_writes_before_the_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chunks are taken as they come, so an export counts and cancels per record.

    Catches: reading every chunk first (``list(chunks)``) and writing only at the end.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    pieces = _recorded_writes(monkeypatch)
    taken_at_write: list[int] = []
    taken = 0

    def chunks() -> Iterator[str]:
        """Yield the chunks, counting them.

        Yields:
            Each chunk.
        """
        nonlocal taken
        for chunk in KOREAN_CHUNKS:
            taken += 1
            yield chunk
            if len(pieces) > len(taken_at_write):
                taken_at_write.append(taken)

    vfs.write_text_atomic(f"{tmp_path}/", "목록.json", chunks())

    assert taken_at_write[0] < len(KOREAN_CHUNKS)


@pytest.mark.parametrize("fail_at", [2, 4], ids=["later-piece", "final-flush"])
def test_write_text_atomic_fails_when_a_later_piece_or_the_rest_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at: int
) -> None:
    """A piece Kodi reports as failed after others were written raises; no file is left.

    Catches: checking only the first write, or not the final flush of the rest.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
        fail_at: The write call that fails: the second piece, or the last (the rest).
    """
    pieces = _recorded_writes(monkeypatch, fail_at=fail_at)

    with pytest.raises(OSError):
        vfs.write_text_atomic(f"{tmp_path}/", "목록.json", KOREAN_CHUNKS)

    assert len(pieces) == fail_at
    assert os.listdir(tmp_path) == []


def test_write_text_atomic_removes_temp_file_when_chunks_fail_after_pieces_were_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancel after some pieces reached the file still leaves the folder as it was.

    Catches: a written part left behind, or the gathered rest flushed into a file kept.

    Args:
        tmp_path: pytest's per-test directory.
        monkeypatch: pytest's monkeypatch fixture.
    """
    pieces = _recorded_writes(monkeypatch)

    def chunks() -> Iterator[str]:
        """Yield every chunk, then fail as a cancelled export does.

        Yields:
            The chunks.

        Raises:
            _Cancelled: After the last chunk.
        """
        yield from KOREAN_CHUNKS
        raise _Cancelled

    with pytest.raises(_Cancelled):
        vfs.write_text_atomic(f"{tmp_path}/", "목록.json", chunks())

    assert len(pieces) >= 1
    assert os.listdir(tmp_path) == []


def test_write_text_atomic_removes_temp_file_when_rename_fails(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused rename raises ``OSError`` without credentials and leaves no temporary file.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's patcher, making only Kodi's rename report failure.
    """
    source = kodi.add_source({}, kind="smb")

    def refuse(file: str, newFile: str) -> bool:
        """Report failure as Kodi does, without renaming.

        Args:
            file: The current path.
            newFile: The new path.

        Returns:
            ``False``.
        """
        return False

    monkeypatch.setattr(xbmcvfs, "rename", refuse)

    with pytest.raises(OSError) as raised:
        vfs.write_text_atomic(source.path, "export.json", ["{}"])

    assert "user:pw" not in str(raised.value)
    assert os.listdir(source.local_dir) == []


def test_write_text_atomic_to_unwritable_folder_fails_without_credentials(
    kodi: fakekodi.State,
) -> None:
    """A folder that cannot be written raises ``OSError`` whose text hides the credentials.

    Args:
        kodi: The fake Kodi state.
    """
    source = kodi.add_source({}, kind="smb")
    kodi.disconnect(source.path)

    with pytest.raises(OSError) as raised:
        vfs.write_text_atomic(source.path, "export.json", ["{}"])

    assert "user:pw" not in str(raised.value)
    assert os.listdir(source.local_dir) == []


# --- jsonrpc (T036) -----------------------------------------------------------------------------


def test_get_directory_returns_name_mtime_size_and_kind(kodi: fakekodi.State) -> None:
    """Each entry is ``(file name, lastmodified as UTC text, size, is_dir)``.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    source = kodi.add_source({"2024/a.jpg": b"abc", "가족 사진.jpg": b"12345"})
    _with_mtime(source.local_dir / "2024", EPOCH_2024_05_03)
    _with_mtime(source.local_dir / "가족 사진.jpg", EPOCH_2024_05_03 + 60)

    entries = jsonrpc.get_directory(source.path)

    assert entries == [
        ("2024", "2024-05-03T11:58:21Z", 0, True),
        ("가족 사진.jpg", "2024-05-03T11:59:21Z", 5, False),
    ]
    assert (entries[1].name, entries[1].size, entries[1].is_dir) == ("가족 사진.jpg", 5, False)


def _listed_lastmodified(monkeypatch: pytest.MonkeyPatch, lastmodified: str) -> str:
    """List a folder whose only file Kodi reports with the given ``lastmodified`` text.

    Args:
        monkeypatch: pytest's patcher, replacing only Kodi's JSON-RPC answer.
        lastmodified: The text Kodi returns for the file.

    Returns:
        The entry's ``lastmodified`` as ``get_directory`` hands it on.
    """
    item = {
        "file": "smb://nas/pics/a.jpg",
        "filetype": "file",
        "label": "a.jpg",
        "lastmodified": lastmodified,
        "size": 3,
        "type": "unknown",
    }
    limits = {"end": 1, "start": 0, "total": 1}
    answer = {"id": 1, "jsonrpc": "2.0", "result": {"files": [item], "limits": limits}}
    monkeypatch.setattr(xbmc, "executeJSONRPC", lambda request: json.dumps(answer))
    (entry,) = jsonrpc.get_directory("smb://nas/pics/")
    return entry.lastmodified


@pytest.mark.parametrize(
    ("tz", "listed", "expected"),
    [
        ("Asia/Seoul", "2026-11-24 15:26:44", "2026-11-24T06:26:44Z"),  # KST, UTC+9
        ("America/New_York", "2026-11-24 01:26:44", "2026-11-24T06:26:44Z"),  # EST, UTC-5
        ("America/New_York", "2024-05-12 01:30:00", "2024-05-12T05:30:00Z"),  # EDT, UTC-4
        ("Asia/Seoul", "2024-01-01 09:00:00", "2024-01-01T00:00:00Z"),  # back over a year end
    ],
)
def test_get_directory_turns_kodi_local_lastmodified_into_utc(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, tz: str, listed: str, expected: str
) -> None:
    """Kodi's local time of its current zone becomes UTC text, so a zone change changes nothing.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's patcher, replacing only Kodi's JSON-RPC answer.
        tz: The ``TZ`` Kodi sets.
        listed: The ``lastmodified`` text Kodi returns (local time of ``tz``).
        expected: The same moment in UTC, hand-derived.
    """
    kodi.set_timezone(tz)

    assert _listed_lastmodified(monkeypatch, listed) == expected


@pytest.mark.parametrize(
    "listed",
    [
        "",
        "yesterday",
        "2024-05-12",
        "2024-05-12 01:30:00.5",
        "2024/05/12 01:30:00",
        "2024-05-12 1a:30:00",
    ],
)
def test_get_directory_keeps_lastmodified_that_is_not_kodis_date_time_text(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, listed: str
) -> None:
    """Text not of the ``YYYY-MM-DD HH:MM:SS`` shape (or not numbers) is handed on unchanged.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's patcher, replacing only Kodi's JSON-RPC answer.
        listed: The ``lastmodified`` text Kodi returns.
    """
    kodi.set_timezone("Asia/Seoul")

    assert _listed_lastmodified(monkeypatch, listed) == listed


@pytest.mark.parametrize(
    ("function", "error"),
    [("mktime", OverflowError("mktime argument out of range")), ("gmtime", OSError(22, "EINVAL"))],
)
def test_get_directory_keeps_lastmodified_the_platform_cannot_convert(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, function: str, error: Exception
) -> None:
    """A time the platform's ``time`` functions reject (e.g. a 32-bit ``time_t``) stays as listed.

    This 64-bit platform converts every four-digit year, so the platform limit is simulated by
    making the one ``time`` function raise as a narrow platform does.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's patcher, replacing Kodi's JSON-RPC answer and one ``time`` function.
        function: The ``time`` function that fails.
        error: What it raises.
    """
    kodi.set_timezone("Asia/Seoul")

    def failing(*args: object) -> float:
        """Fail as the platform's ``time`` function does for an out-of-range time.

        Args:
            *args: Ignored.

        Raises:
            Exception: Always, the parametrized error.
        """
        raise error

    monkeypatch.setattr(time, function, failing)

    assert _listed_lastmodified(monkeypatch, "2099-12-31 23:59:59") == "2099-12-31 23:59:59"


def test_get_directory_of_empty_folder_is_empty(tmp_path: Path) -> None:
    """An empty folder lists as no entries.

    Args:
        tmp_path: pytest's per-test directory.
    """
    assert jsonrpc.get_directory(f"{tmp_path}/") == []


def test_get_directory_result_without_files_member_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A result with only ``limits`` lists as no entries (unverified Kodi shape for empty folders).

    Args:
        monkeypatch: pytest's patcher, replacing only Kodi's JSON-RPC answer.
    """
    answer = {"id": 1, "jsonrpc": "2.0", "result": {"limits": {"end": 0, "start": 0, "total": 0}}}
    monkeypatch.setattr(xbmc, "executeJSONRPC", lambda request: json.dumps(answer))

    assert jsonrpc.get_directory("smb://nas/pics/empty/") == []


def test_get_directory_lists_share_through_credentials_without_returning_them(
    kodi: fakekodi.State,
) -> None:
    """A share opened with ``user:pass@`` lists its files; no entry carries the credentials.

    Args:
        kodi: The fake Kodi state.
    """
    source = kodi.add_source({"a.jpg": b"xy"}, kind="smb")

    entries = jsonrpc.get_directory(source.path)

    assert [(e.name, e.size, e.is_dir) for e in entries] == [("a.jpg", 2, False)]
    assert "user:pw" not in repr(entries)


@pytest.mark.parametrize("disconnect", [False, True])
def test_get_directory_error_raises_directory_unavailable_without_credentials(
    kodi: fakekodi.State, disconnect: bool
) -> None:
    """A JSON-RPC error (missing folder, unreachable Source) becomes ``DirectoryUnavailable``.

    Args:
        kodi: The fake Kodi state.
        disconnect: Make the whole Source unreachable instead of asking for a missing folder.
    """
    source = kodi.add_source({"a.jpg": b"xy"}, kind="smb")
    folder = source.path if disconnect else source.path + "missing/"
    if disconnect:
        kodi.disconnect(source.path)

    with pytest.raises(jsonrpc.DirectoryUnavailable) as raised:
        jsonrpc.get_directory(folder)

    assert "user:pw" not in str(raised.value)
    assert "smb://<CRED>@nas/pics1/" in str(raised.value)


# --- session (T037) -----------------------------------------------------------------------------


def test_session_id_is_created_once_as_uuid_in_home_property(kodi: fakekodi.State) -> None:
    """An empty ``PictureLib.Session`` gets a UUID, which later calls return unchanged.

    Args:
        kodi: The fake Kodi state.
    """
    first = session.session_id()

    uuid.UUID(first)
    assert session.session_id() == first
    assert xbmcgui.Window(10000).getProperty("PictureLib.Session") == first


def test_session_id_reuses_value_set_by_another_interpreter() -> None:
    """A session ID already in the home window is used as is."""
    xbmcgui.Window(10000).setProperty("PictureLib.Session", "set-by-service")

    assert session.session_id() == "set-by-service"


def test_library_version_changes_on_every_bump_within_one_second(kodi: fakekodi.State) -> None:
    """Two bumps at the same clock time give two different values (research R12).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(EPOCH_2024_05_03)
    xbmcgui.Window(10000).setProperty("PictureLib.LibraryVersion", "before")

    first = session.bump_library_version()
    second = session.bump_library_version()

    assert len({"before", first, second}) == 3
    uuid.UUID(second)
    assert xbmcgui.Window(10000).getProperty("PictureLib.LibraryVersion") == second


@pytest.mark.parametrize("stored", ["", "set-by-another-interpreter"], ids=["unset", "set"])
def test_library_version_reads_the_home_window_property(stored: str) -> None:
    """The version is read from ``PictureLib.LibraryVersion``; unset reads as empty.

    Args:
        stored: The value another interpreter left in the home window.
    """
    xbmcgui.Window(10000).setProperty("PictureLib.LibraryVersion", stored)
    xbmcgui.Window(10000).setProperty("PictureLib.Session", "not-the-version")

    assert session.library_version() == stored


def test_heartbeat_is_written_and_read_as_clock_time(kodi: fakekodi.State) -> None:
    """``PictureLib.Job.<id>.Alive`` holds the clock time, read back as seconds (research R3).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.5)

    session.write_heartbeat(7)

    assert xbmcgui.Window(10000).getProperty("PictureLib.Job.7.Alive") != ""
    assert session.heartbeat_at(7) == 1000.5


def test_heartbeat_of_job_without_property_is_none() -> None:
    """A job that never wrote a heartbeat has none."""
    assert session.heartbeat_at(7) is None


def test_clear_heartbeat_removes_only_that_job(kodi: fakekodi.State) -> None:
    """Clearing one job's heartbeat leaves the other jobs' heartbeats.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.5)
    session.write_heartbeat(7)
    session.write_heartbeat(8)

    session.clear_heartbeat(7)

    assert (session.heartbeat_at(7), session.heartbeat_at(8)) == (None, 1000.5)
    assert xbmcgui.Window(10000).getProperty("PictureLib.Job.7.Alive") == ""


def test_home_property_is_set_read_and_cleared() -> None:
    """Home-window properties are shared with skins and other interpreters."""
    session.set_home_property("PictureLib.MenuFolderSlideshow", "true")
    shown = xbmcgui.Window(10000).getProperty("PictureLib.MenuFolderSlideshow")
    read = session.get_home_property("PictureLib.MenuFolderSlideshow")
    session.clear_home_property("PictureLib.MenuFolderSlideshow")

    assert (shown, read) == ("true", "true")
    assert session.get_home_property("PictureLib.MenuFolderSlideshow") == ""


def test_notice_claim_succeeds_only_the_first_time() -> None:
    """A notice is claimed once per session: the second claim of the same kind fails."""
    assert [session.claim_notice("scan"), session.claim_notice("scan")] == [True, False]


def test_notice_claims_of_different_kinds_are_independent() -> None:
    """Claiming the scan notice leaves the browse notice free (spec FR-057: once per kind)."""
    session.claim_notice("scan")

    assert session.claim_notice("browse") is True


def test_notice_claim_is_free_again_once_its_home_property_is_gone() -> None:
    """The claim lives in ``PictureLib.NetworkNotice.<kind>``, which a Kodi restart removes."""
    session.claim_notice("scan")
    xbmcgui.Window(10000).clearProperty("PictureLib.NetworkNotice.scan")

    assert session.claim_notice("scan") is True


def test_notice_claimed_by_another_interpreter_is_not_claimed_again() -> None:
    """Another interpreter's claim is seen through the shared home window."""
    xbmcgui.Window(10000).setProperty("PictureLib.NetworkNotice.browse", "1")

    assert session.claim_notice("browse") is False


def test_notice_shown_tells_whether_the_kind_was_claimed() -> None:
    """``notice_shown`` reads the claim without taking it."""
    before = session.notice_shown("browse")
    still_free = session.notice_shown("browse")
    session.claim_notice("browse")

    assert (before, still_free, session.notice_shown("browse")) == (False, False, True)


# --- ui: dialogs (T038) -------------------------------------------------------------------------


def _last_call(kodi: fakekodi.State) -> tuple[str, object, object]:
    """Summarize the last dialog call.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The method name, heading, and message of the last ``Dialog`` call.
    """
    call = kodi.dialog_calls[-1]
    return call.method, call.args.get("heading"), call.args.get("message")


def test_tr_returns_string_from_strings_po() -> None:
    """``tr`` looks up a ``strings.po`` ID."""
    assert ui.tr(WAITING) == "Waiting"


def test_notify_shows_string_by_id_under_addon_name(kodi: fakekodi.State) -> None:
    """A notification takes its text from ``strings.po`` and is titled ``PictureLib``.

    Args:
        kodi: The fake Kodi state.
    """
    ui.notify(30007)

    assert _last_call(kodi) == ("notification", "PictureLib", "Coming soon.")


def test_notify_fills_placeholders_of_the_string(kodi: fakekodi.State) -> None:
    """Fields given by name fill the string's ``{name}`` placeholders.

    Args:
        kodi: The fake Kodi state.
    """
    ui.notify(30006, job="스캔", reason="disk full", action="Retry")

    assert _last_call(kodi) == ("notification", "PictureLib", "스캔 failed: disk full. Retry")


@pytest.mark.parametrize(("time_ms", "shown_for"), [({}, 0), ({"time_ms": 10000}, 10000)])
def test_notify_passes_its_display_time_to_kodi(
    kodi: fakekodi.State, time_ms: dict[str, int], shown_for: int
) -> None:
    """Kodi gets ``time=0`` (its default, 5 s) unless a display time is given; it fills no field.

    Args:
        kodi: The fake Kodi state.
        time_ms: The display time keyword given to ``notify``, if any.
        shown_for: The ``time`` Kodi gets.
    """
    ui.notify(30006, job="Scan", reason="disk full", action="Retry", **time_ms)

    call = kodi.dialog_calls[-1]
    assert (call.args["message"], call.args["time"]) == ("Scan failed: disk full. Retry", shown_for)


# Part strings of the result notifications and their prefixes (#30430-#30436, #30414).
ADDED_FILES, UPDATED_FILES, EXCLUDED_FILES, FAILED_ITEMS, DELETED_RECORDS = range(30430, 30435)
SCAN_CANCELLED = 30436
AUTO_UPDATE_DONE = 30414


def _scan_parts(added: int, updated: int, excluded: int, failed: int) -> list[tuple[int, int]]:
    """Give a scan result's parts in the order the scan passes them.

    Args:
        added: Files added.
        updated: Files updated.
        excluded: Files excluded.
        failed: Items failed.

    Returns:
        ``(string ID, count)`` per part.
    """
    return [
        (ADDED_FILES, added),
        (UPDATED_FILES, updated),
        (EXCLUDED_FILES, excluded),
        (FAILED_ITEMS, failed),
    ]


def _update_parts(added: int, updated: int, failed: int, deleted: int) -> list[tuple[int, int]]:
    """Give an automatic update result's parts in the order the update passes them.

    Args:
        added: Files added.
        updated: Files updated.
        failed: Items failed.
        deleted: Records deleted.

    Returns:
        ``(string ID, count)`` per part.
    """
    return [
        (ADDED_FILES, added),
        (UPDATED_FILES, updated),
        (FAILED_ITEMS, failed),
        (DELETED_RECORDS, deleted),
    ]


@pytest.mark.parametrize(
    ("parts", "prefix", "shown"),
    [
        (_scan_parts(1, 0, 0, 0), {}, "Added 1 files"),
        (_scan_parts(3, 0, 1, 2), {}, "Added 3 files, excluded 1 files, failed 2 items"),
        (_scan_parts(0, 2, 0, 0), {}, "Updated 2 files"),
        (_scan_parts(0, 0, 5, 0), {}, "Excluded 5 files"),
        (_scan_parts(0, 0, 0, 4), {}, "Failed 4 items"),
        (_scan_parts(0, 0, 0, 0), {}, "No changes"),
        (
            _update_parts(200000, 0, 0, 0),
            {"prefix_id": AUTO_UPDATE_DONE},
            "Automatic update done: added 200000 files",
        ),
        (
            _update_parts(5, 2, 1, 3),
            {"prefix_id": AUTO_UPDATE_DONE},
            "Automatic update done: added 5 files, updated 2 files, failed 1 items,"
            " deleted 3 records",
        ),
        (
            _update_parts(0, 0, 0, 3),
            {"prefix_id": AUTO_UPDATE_DONE},
            "Automatic update done: deleted 3 records",
        ),
        (
            _update_parts(0, 0, 0, 0),
            {"prefix_id": AUTO_UPDATE_DONE},
            "Automatic update done: No changes",
        ),
        (
            _scan_parts(2, 0, 0, 0),
            {"prefix_id": SCAN_CANCELLED, "say_no_changes": False},
            "Scan cancelled: added 2 files",
        ),
        (
            _scan_parts(0, 0, 0, 0),
            {"prefix_id": SCAN_CANCELLED, "say_no_changes": False},
            "Scan cancelled:",
        ),
    ],
    ids=[
        "scan-added-only",
        "scan-zero-in-the-middle",
        "scan-updated-capitalized",
        "scan-excluded-capitalized",
        "scan-failed-capitalized",
        "scan-nothing",
        "update-added-only",
        "update-all-four-in-order",
        "update-deleted-only",
        "update-nothing",
        "cancelled-added-only",
        "cancelled-nothing",
    ],
)
def test_notify_counts_shows_only_the_non_zero_parts(
    kodi: fakekodi.State, parts: list[tuple[int, int]], prefix: dict[str, Any], shown: str
) -> None:
    """Zero counts are left out; the rest keep their order, joined by ", " (user, 2026-11-27).

    Without a prefix the first part opens the sentence and is capitalized; with every count 0
    the message is "No changes", after the prefix if any, or the prefix alone when asked so.

    Args:
        kodi: The fake Kodi state.
        parts: ``(string ID, count)`` per part, in the caller's order.
        prefix: The prefix and "No changes" keywords given.
        shown: The expected message.
    """
    ui.notify_counts(parts, **prefix)

    assert _last_call(kodi) == ("notification", "PictureLib", shown)


def test_notify_counts_keeps_kodis_default_display_time(kodi: fakekodi.State) -> None:
    """A result notification gets ``time=0``, Kodi's default of 5 s, not the longer notice's.

    Args:
        kodi: The fake Kodi state.
    """
    ui.notify_counts(_scan_parts(1, 0, 0, 0))

    assert kodi.dialog_calls[-1].args["time"] == 0


def _korean_tr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``ui.tr`` return the Korean ``msgstr`` of ``ko_kr/strings.po``, as Kodi in Korean does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    path = fakekodi.REPO_ROOT / "resources/language/resource.language.ko_kr/strings.po"
    korean = {i: msgstr for i, (_, msgstr) in parse_po(path.read_text(encoding="utf-8")).items()}
    monkeypatch.setattr(ui, "tr", korean.__getitem__)


@pytest.mark.parametrize(
    ("parts", "prefix", "shown"),
    [
        (_scan_parts(3, 0, 1, 2), {}, "추가 3파일, 제외 1파일, 실패 2건"),
        (_scan_parts(0, 0, 0, 0), {}, "변경 없음"),
        (
            _scan_parts(2, 0, 0, 0),
            {"prefix_id": SCAN_CANCELLED, "say_no_changes": False},
            "스캔을 취소했습니다. 추가 2파일",
        ),
        (
            _scan_parts(0, 0, 0, 0),
            {"prefix_id": SCAN_CANCELLED, "say_no_changes": False},
            "스캔을 취소했습니다.",
        ),
        (
            _update_parts(5, 2, 1, 3),
            {"prefix_id": AUTO_UPDATE_DONE},
            "자동 업데이트 완료: 추가 5파일, 갱신 2파일, 실패 1건, 삭제 3레코드",
        ),
        (
            _update_parts(0, 0, 0, 0),
            {"prefix_id": AUTO_UPDATE_DONE},
            "자동 업데이트 완료: 변경 없음",
        ),
    ],
    ids=[
        "scan-zero-in-the-middle",
        "scan-nothing",
        "cancelled-added-only",
        "cancelled-nothing",
        "update-all-four",
        "update-nothing",
    ],
)
def test_notify_counts_in_korean(
    kodi: fakekodi.State,
    monkeypatch: pytest.MonkeyPatch,
    parts: list[tuple[int, int]],
    prefix: dict[str, Any],
    shown: str,
) -> None:
    """The Korean parts carry their units (파일, 건, 레코드); the fakes show only English.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        parts: ``(string ID, count)`` per part, in the caller's order.
        prefix: The prefix and "No changes" keywords given.
        shown: The expected message.
    """
    _korean_tr(monkeypatch)

    ui.notify_counts(parts, **prefix)

    assert _last_call(kodi) == ("notification", "PictureLib", shown)


@pytest.mark.parametrize("method", ["notification", "ok"])
def test_dialog_text_hides_credentials_in_fields(kodi: fakekodi.State, method: str) -> None:
    """A path with ``user:pass@`` in a field is shown with ``<CRED>`` (constitution III).

    Args:
        kodi: The fake Kodi state.
        method: The dialog shown: ``notify`` makes a notification, ``ok`` an ok dialog.
    """
    show = ui.notify if method == "notification" else ui.ok

    show(30006, job="Scan", reason="smb://user:pw@nas/사진/ is offline", action="Retry")

    assert _last_call(kodi) == (
        method,
        "PictureLib",
        "Scan failed: smb://<CRED>@nas/사진/ is offline. Retry",
    )


def test_ok_shows_string_by_id(kodi: fakekodi.State) -> None:
    """``ok`` shows a ``strings.po`` message.

    Args:
        kodi: The fake Kodi state.
    """
    ui.ok(30005)

    assert _last_call(kodi) == (
        "ok",
        "PictureLib",
        "Another library task is running. This task starts when it finishes.",
    )


def test_ok_lines_shows_one_message_of_the_lines_in_order_without_credentials(
    kodi: fakekodi.State,
) -> None:
    """``ok_lines`` shows its lines as one message, ``[CR]`` between them, credentials hidden.

    Catches: a dialog per line, another separator or order, a path shown with its password.

    Args:
        kodi: The fake Kodi state.
    """
    ui.ok_lines(["가져왔습니다.", "smb://user:pw@nas/사진"])

    assert [_last_call(kodi)] == [("ok", "PictureLib", "가져왔습니다.[CR]smb://<CRED>@nas/사진")]
    assert len(kodi.dialog_calls) == 1


def _abort_while_asked(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State, method: str) -> None:
    """Make Kodi send its abort signal (``raise_abort``) while a question is open.

    Kodi closes its dialogs as it shuts down; the question then returns as scripted.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
        method: The ``Dialog`` method, ``"yesno"`` or ``"yesnocustom"``.
    """
    real = getattr(xbmcgui.Dialog, method)

    def aborting(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> object:
        """Start shutting down, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        kodi.raise_abort()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(xbmcgui.Dialog, method, aborting)


@pytest.mark.parametrize("answer", [True, False])
def test_yes_no_answer_given_while_kodi_shuts_down_is_no(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, answer: bool
) -> None:
    """A question Kodi closes as it shuts down returns unasked; that answer is never yes.

    No monitor exists before the question, as in a script that asks first thing.

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        answer: What the closed dialog returns.
    """
    _abort_while_asked(monkeypatch, kodi, "yesno")
    kodi.script_dialog("yesno", answer)

    assert ui.yes_no(30005) is False


def test_yes_no_asks_nothing_while_kodi_shuts_down(kodi: fakekodi.State) -> None:
    """Once Kodi is shutting down no question is shown, and the answer is no.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.abort_requested = True

    assert (ui.yes_no(30005), kodi.dialog_calls) == (False, [])


@pytest.mark.parametrize("answer", [-1, 0, 1, 2])
def test_yes_no_custom_answer_given_while_kodi_shuts_down_is_cancel(
    kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch, answer: int
) -> None:
    """Any button of a question Kodi closes as it shuts down counts as cancelled (``None``).

    "No" is not safe: some callers act on it (Remove's "No" is "Remove and never add").

    Args:
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
        answer: What the closed dialog returns.
    """
    _abort_while_asked(monkeypatch, kodi, "yesnocustom")
    kodi.script_dialog("yesnocustom", answer)

    assert ui.yes_no_custom(30005, 30008, no_id=30002, yes_id=30001) is None


def test_yes_no_custom_asks_nothing_while_kodi_shuts_down(kodi: fakekodi.State) -> None:
    """Once Kodi is shutting down no question is shown, and the answer is cancel.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.abort_requested = True

    assert (ui.yes_no_custom(30005, 30008, no_id=30002, yes_id=30001), kodi.dialog_calls) == (
        None,
        [],
    )


@pytest.mark.parametrize(("answer", "autoclose"), [(True, 0), (False, 60000)])
def test_yes_no_returns_answer_and_passes_autoclose(
    kodi: fakekodi.State, answer: bool, autoclose: int
) -> None:
    """The user's answer comes back; ``autoclose`` reaches Kodi (0 never closes, research R3).

    Args:
        kodi: The fake Kodi state.
        answer: The scripted answer.
        autoclose: Milliseconds before the dialog closes itself.
    """
    kodi.script_dialog("yesno", answer)

    result = ui.yes_no(30005, autoclose=autoclose) if autoclose else ui.yes_no(30005)

    assert result is answer
    assert kodi.dialog_calls[-1].args["autoclose"] == autoclose
    assert _last_call(kodi)[1:] == (
        "PictureLib",
        "Another library task is running. This task starts when it finishes.",
    )


@pytest.mark.parametrize(
    ("response", "expected"), [(0, ui.NO), (1, ui.YES), (2, ui.CUSTOM), (-1, None)]
)
def test_yes_no_custom_returns_the_button_or_none_on_cancel(
    kodi: fakekodi.State, response: int, expected: int | None
) -> None:
    """The pressed button comes back; Kodi's ``-1`` (back, cancelled) becomes ``None``.

    Args:
        kodi: The fake Kodi state.
        response: Kodi's answer.
        expected: The wrapper's result.
    """
    kodi.script_dialog("yesnocustom", response)

    assert ui.yes_no_custom(30005, 30008, no_id=30002, yes_id=30001) == expected


def test_yes_no_custom_shows_its_labels_and_never_closes_by_itself(kodi: fakekodi.State) -> None:
    """Labels come from ``strings.po``, fields fill the message, and there is no ``autoclose``.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.script_dialog("yesnocustom", 0)

    ui.yes_no_custom(
        30006, 30008, no_id=30002, yes_id=30001, job="Scan", reason="smb://u:p@nas/x", action="-"
    )

    assert kodi.dialog_calls[-1].args == {
        "heading": "PictureLib",
        "message": "Scan failed: smb://<CRED>@nas/x. -",
        "customlabel": "Try again.",
        "nolabel": "Cancel",
        "yeslabel": "OK",
        "autoclose": 0,
        "defaultbutton": xbmcgui.DLG_YESNO_NO_BTN,
    }


@pytest.mark.parametrize(("focus", "control"), [(ui.NO, 10), (ui.YES, 11), (ui.CUSTOM, 12)])
def test_yes_no_custom_focuses_the_chosen_button(
    kodi: fakekodi.State, focus: int, control: int
) -> None:
    """``focus`` names a button; Kodi gets its control ID (GUIDialogBoxBase.h) as ``defaultbutton``.

    Args:
        kodi: The fake Kodi state.
        focus: The button to focus at first.
        control: Kodi's control ID of that button.
    """
    kodi.script_dialog("yesnocustom", 0)

    ui.yes_no_custom(30005, 30008, no_id=30002, yes_id=30001, focus=focus)

    assert kodi.dialog_calls[-1].args["defaultbutton"] == control


@pytest.mark.parametrize(("response", "expected"), [(1, 1), (-1, None)])
def test_select_returns_index_or_none_on_cancel(
    kodi: fakekodi.State, response: int, expected: int | None
) -> None:
    """The picked index comes back; Kodi's ``-1`` (cancel) becomes ``None``.

    Args:
        kodi: The fake Kodi state.
        response: Kodi's answer.
        expected: The wrapper's result.
    """
    kodi.script_dialog("select", response)

    result = ui.select(WAITING, ["가족", "여행"], preselect=1)

    assert result == expected
    call = kodi.dialog_calls[-1]
    assert (call.args["heading"], call.args["list"], call.args["preselect"]) == (
        "Waiting",
        ["가족", "여행"],
        1,
    )


@pytest.mark.parametrize(("response", "expected"), [(1, 1), (0, 0), (-1, None)])
def test_context_menu_shows_entries_by_id_and_returns_index_or_none_on_cancel(
    kodi: fakekodi.State, response: int, expected: int | None
) -> None:
    """The menu shows each entry's string; the picked index comes back, ``-1`` (back) is ``None``.

    Args:
        kodi: The fake Kodi state.
        response: Kodi's answer.
        expected: The wrapper's result.
    """
    kodi.script_dialog("contextmenu", response)

    result = ui.context_menu([WAITING, CLEAN])

    assert result == expected
    assert kodi.dialog_calls[-1].args["list"] == ["Waiting", "Clean library"]


@pytest.mark.parametrize(("response", "expected"), [("가족 여행", "가족 여행"), ("", None)])
def test_text_input_returns_text_or_none_when_empty(
    kodi: fakekodi.State, response: str, expected: str | None
) -> None:
    """Typed text (Korean included) comes back; Kodi's empty answer (cancel) is ``None``.

    Args:
        kodi: The fake Kodi state.
        response: Kodi's answer.
        expected: The wrapper's result.
    """
    kodi.script_dialog("input", response)

    result = ui.text_input(WAITING, default="새 앨범")

    assert result == expected
    call = kodi.dialog_calls[-1]
    assert (call.args["heading"], call.args["defaultt"]) == ("Waiting", "새 앨범")


def test_regional_date_format_reads_kodi_21_dateshortraw(kodi: fakekodi.State) -> None:
    """Kodi 21 gives the short date format raw; ``dateshort`` (a formatted date) is not asked.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.regions.update({"dateshortraw": "D. M. YYYY", "dateshort": "1. 12. 2026"})

    assert ui.regional_date_format() == "D. M. YYYY"
    assert kodi.region_queries == ["dateshortraw"]


def test_regional_date_format_falls_back_to_kodi_20_strftime_dateshort(
    kodi: fakekodi.State,
) -> None:
    """Kodi 20.5 has no ``dateshortraw`` (``""``) and gives the format strftime style instead.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.regions["dateshort"] = "%d/%m/%Y"

    assert ui.regional_date_format() == "%d/%m/%Y"
    assert kodi.region_queries == ["dateshortraw", "dateshort"]


def test_regional_date_format_is_empty_when_kodi_gives_neither(kodi: fakekodi.State) -> None:
    """Without either value the caller falls back to its default format.

    Args:
        kodi: The fake Kodi state.
    """
    assert ui.regional_date_format() == ""


@pytest.mark.parametrize("dateshort", ["2026-12-01", "01/12/2026", "1. 12. 2026"])
def test_regional_date_format_never_takes_a_formatted_date_for_a_format(
    kodi: fakekodi.State, dateshort: str
) -> None:
    """Kodi 21 ``dateshort`` is today's date; with an empty ``dateshortraw`` it is not a format.

    Args:
        kodi: The fake Kodi state.
        dateshort: Kodi 21's formatted date.
    """
    kodi.regions.update({"dateshortraw": "", "dateshort": dateshort})

    assert ui.regional_date_format() == ""


@pytest.mark.parametrize(
    ("response", "expected"), [("smb://nas/백업/", "smb://nas/백업/"), ("", None)]
)
def test_browse_folder_returns_folder_or_none_on_cancel(
    kodi: fakekodi.State, response: str, expected: str | None
) -> None:
    """A folder picked from file sources comes back; cancel is ``None``.

    Args:
        kodi: The fake Kodi state.
        response: Kodi's answer.
        expected: The wrapper's result.
    """
    kodi.script_dialog("browse", response)

    result = ui.browse_folder(WAITING)

    assert result == expected
    call = kodi.dialog_calls[-1]
    assert (call.args["type"], call.args["heading"], call.args["shares"]) == (0, "Waiting", "files")


@pytest.mark.parametrize(
    ("response", "expected"), [("/home/kodi/export.json", "/home/kodi/export.json"), ("", None)]
)
def test_browse_file_returns_file_or_none_on_cancel(
    kodi: fakekodi.State, response: str, expected: str | None
) -> None:
    """A file picked with the given mask comes back; cancel is ``None``.

    Args:
        kodi: The fake Kodi state.
        response: Kodi's answer.
        expected: The wrapper's result.
    """
    kodi.script_dialog("browse", response)

    result = ui.browse_file(WAITING, ".json")

    assert result == expected
    call = kodi.dialog_calls[-1]
    assert (call.args["type"], call.args["shares"], call.args["mask"]) == (1, "files", ".json")


def test_error_with_action_shows_job_reason_and_action_without_credentials(
    kodi: fakekodi.State,
) -> None:
    """The FR-052 error names the job, the reason, and what to do; paths lose credentials.

    Args:
        kodi: The fake Kodi state.
    """
    ui.error_with_action("Export", "cannot write smb://user:pw@nas/백업/x.json", 30002)

    assert _last_call(kodi) == (
        "ok",
        "Error",
        "Export failed: cannot write smb://<CRED>@nas/백업/x.json. Cancel",
    )


# --- ui: progress (T038, research R15) ----------------------------------------------------------

BOTH_KINDS = pytest.mark.parametrize(
    "open_progress",
    [lambda: ui.progress(), lambda: ui.background_progress()],
    ids=["modal", "background"],
)


def _shown(kodi: fakekodi.State) -> list[ProgressUpdate]:
    """Return what the one progress dialog of the test showed.

    Args:
        kodi: The fake Kodi state.

    Returns:
        Its updates in order.
    """
    assert len(kodi.progress) == 1
    return kodi.progress[0].updates


@pytest.mark.parametrize(
    ("done", "percent", "counts"),
    [
        (28, 0, "28 / 2,900"),
        (29, 1, "29 / 2,900"),
        (1234, 42, "1,234 / 2,900"),
        (2899, 99, "2,899 / 2,900"),
        (2900, 100, "2,900 / 2,900"),
    ],
)
def test_modal_progress_shows_floor_percent_with_stage_and_counts(
    kodi: fakekodi.State, done: int, percent: int, counts: str
) -> None:
    """Percent is ``floor(done * 100 / total)``, so 100 comes only when the stage is done.

    Args:
        kodi: The fake Kodi state.
        done: Items processed.
        percent: The expected bar value.
        counts: The expected second line.
    """
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.stage(CLEAN, total=2900)
        kodi.set_time(1001.0)
        progress.advance(done)

    assert _shown(kodi)[-1] == ProgressUpdate(percent, "PictureLib", f"Clean library\n{counts}")
    assert kodi.progress[0].kind == "modal"


def test_modal_progress_starts_stage_at_zero() -> None:
    """A new stage shows 0 and its total at once."""
    with ui.progress() as progress:
        progress.stage(CLEAN, total=2900)

    assert fakekodi.state.progress[0].updates == [
        ProgressUpdate(0, "PictureLib", "Clean library\n0 / 2,900")
    ]


def test_stage_with_zero_total_is_complete() -> None:
    """A stage with nothing to do shows 100 (research R15)."""
    with ui.progress() as progress:
        progress.stage(CLEAN, total=0)

    assert fakekodi.state.progress[0].updates == [
        ProgressUpdate(100, "PictureLib", "Clean library\n0 / 0")
    ]


def test_modal_progress_of_unknown_total_hides_bar_and_shows_count(kodi: fakekodi.State) -> None:
    """Without a total the bar is hidden (percent ``-1``) and only the count is shown.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.stage(CLEAN)
        kodi.set_time(1001.0)
        progress.advance(1234)

    assert _shown(kodi) == [
        ProgressUpdate(None, "PictureLib", "Clean library\n0"),
        ProgressUpdate(None, "PictureLib", "Clean library\n1,234"),
    ]


def test_modal_progress_shows_current_folder_after_counts(kodi: fakekodi.State) -> None:
    """The second line ends with the current folder (Korean kept as is).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.stage(CLEAN, total=3)
        progress.advance(detail="2024/가족 여행")

    assert _shown(kodi)[-1].message == "Clean library\n1 / 3 - 2024/가족 여행"


def test_progress_detail_hides_credentials(kodi: fakekodi.State) -> None:
    """A folder path with ``user:pass@`` never reaches the dialog text.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.stage(CLEAN, total=3)
        progress.advance(detail="smb://user:pw@nas/pics/2024")

    assert _shown(kodi)[-1].message == "Clean library\n1 / 3 - smb://<CRED>@nas/pics/2024"


@pytest.mark.parametrize(
    ("total", "first", "last"),
    [
        (2900, "Clean library\n0 / 2,900 files", "Clean library\n1,234 / 2,900 files - set-001"),
        (None, "Clean library\n0 files", "Clean library\n1,234 files - set-001"),
    ],
    ids=["with-total", "without-total"],
)
def test_modal_progress_puts_the_stage_unit_on_the_counts(
    kodi: fakekodi.State, total: int | None, first: str, last: str
) -> None:
    """A stage with a unit shows it around the counts, before the folder (tasks T165).

    Args:
        kodi: The fake Kodi state.
        total: The stage total, or ``None``.
        first: The expected second line when the stage starts.
        last: The expected second line after 1,234 items in ``set-001``.
    """
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.stage(CLEAN, total, unit_id=FILES)
        kodi.set_time(1001.0)
        progress.advance(1234, detail="set-001")

    assert [u.message for u in _shown(kodi)] == [first, last]


@pytest.mark.parametrize(
    ("total", "message"), [(2900, "1,234 / 2,900 files"), (None, "1,234 files")]
)
def test_background_progress_puts_the_stage_unit_on_the_counts(
    kodi: fakekodi.State, total: int | None, message: str
) -> None:
    """The background dialog's count line carries the stage unit too (tasks T165).

    Args:
        kodi: The fake Kodi state.
        total: The stage total, or ``None``.
        message: The expected text after 1,234 items.
    """
    kodi.set_time(1000.0)
    with ui.background_progress() as progress:
        progress.stage(CLEAN, total, unit_id=FILES)
        kodi.set_time(1001.0)
        progress.advance(1234, detail="set-001")

    assert (_shown(kodi)[-1].heading, _shown(kodi)[-1].message) == (
        "PictureLib: Clean library",
        message,
    )


def test_stage_without_unit_does_not_keep_the_previous_stage_unit(kodi: fakekodi.State) -> None:
    """The unit belongs to its stage: a next stage without one shows plain numbers.

    Args:
        kodi: The fake Kodi state.
    """
    with ui.progress() as progress:
        progress.stage(CLEAN, 10, unit_id=FILES)
        progress.stage(WAITING, 4)

    assert [u.message for u in _shown(kodi)] == ["Clean library\n0 / 10 files", "Waiting\n0 / 4"]


def test_background_progress_titles_stage_and_shows_counts_only(kodi: fakekodi.State) -> None:
    """The background dialog is titled ``PictureLib: <stage>``; its text is the counts only.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.background_progress() as progress:
        progress.stage(CLEAN, total=2900)
        kodi.set_time(1001.0)
        progress.advance(1234, detail="2024/가족 여행")

    assert _shown(kodi)[-1] == ProgressUpdate(42, "PictureLib: Clean library", "1,234 / 2,900")
    assert kodi.progress[0].kind == "background"


def test_background_progress_of_unknown_total_shows_count(kodi: fakekodi.State) -> None:
    """Without a total the background text is the count so far.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.background_progress() as progress:
        progress.stage(WAITING)
        kodi.set_time(1001.0)
        progress.advance(5)

    assert [(u.heading, u.message) for u in _shown(kodi)] == [
        ("PictureLib: Waiting", "0"),
        ("PictureLib: Waiting", "5"),
    ]


def test_modal_progress_shows_its_note_above_the_stage_on_every_update(
    kodi: fakekodi.State,
) -> None:
    """A note stays the first line through every update and stage, folder included (T201).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.note(NETWORK_SCAN)
        progress.stage(CLEAN, total=3)
        kodi.set_time(1001.0)
        progress.advance(detail="2024/가족 여행")
        kodi.set_time(1002.0)
        progress.advance()
        progress.stage(WAITING)

    assert [u.message for u in _shown(kodi)] == [
        "Scanning a network source can take a long time.\nClean library\n0 / 3",
        "Scanning a network source can take a long time.\nClean library\n1 / 3 - 2024/가족 여행",
        "Scanning a network source can take a long time.\nClean library\n2 / 3",
        "Scanning a network source can take a long time.\nWaiting\n0",
    ]


def test_progress_note_alone_shows_nothing_until_the_first_stage(kodi: fakekodi.State) -> None:
    """Setting a note sends no update by itself; the first stage shows it.

    Args:
        kodi: The fake Kodi state.
    """
    with ui.progress() as progress:
        progress.note(NETWORK_SCAN)

    assert _shown(kodi) == []


def test_background_progress_ignores_the_note(kodi: fakekodi.State) -> None:
    """The background dialog has no room for a note: it shows what it shows without one (T201).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.background_progress() as progress:
        progress.note(NETWORK_SCAN)
        progress.stage(CLEAN, total=2900)
        kodi.set_time(1001.0)
        progress.advance(1234, detail="2024/가족 여행")

    assert _shown(kodi) == [
        ProgressUpdate(0, "PictureLib: Clean library", "0 / 2,900"),
        ProgressUpdate(42, "PictureLib: Clean library", "1,234 / 2,900"),
    ]


@pytest.mark.parametrize(
    ("open_progress", "shows"),
    [
        (lambda: ui.progress(), True),
        (lambda: ui.background_progress(), False),
        (lambda: contextlib.nullcontext(scan_module._NoProgress()), False),
    ],
    ids=["modal", "background", "no-op"],
)
def test_only_the_modal_progress_can_show_a_note(
    open_progress: ProgressFactory, shows: bool
) -> None:
    """Callers ask before using up a once-per-session note (T201): only the modal one shows it.

    Args:
        open_progress: ``ui.progress``, ``ui.background_progress`` or the one-file scan's no-op.
        shows: Whether that progress shows a note.
    """
    with open_progress() as progress:
        assert progress.shows_notes is shows


def test_background_progress_heads_each_stage_with_its_part(kodi: fakekodi.State) -> None:
    """A job in parts heads its stages ``PictureLib: <part> — <stage>`` (automatic update, T128).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_time(1000.0)
    with ui.background_progress() as progress:
        progress.part(SCAN_PART)
        progress.stage(CLEAN, total=2)
        kodi.set_time(1001.0)
        progress.advance()
        progress.part(CLEAN_PART)
        progress.stage(WAITING)

    assert _shown(kodi) == [
        ProgressUpdate(0, "PictureLib: 1/2 Scan — Clean library", "0 / 2"),
        ProgressUpdate(50, "PictureLib: 1/2 Scan — Clean library", "1 / 2"),
        ProgressUpdate(50, "PictureLib: 2/2 Clean — Waiting", "0"),
    ]


def test_modal_progress_does_not_show_the_part(kodi: fakekodi.State) -> None:
    """Only the background dialog shows a part; the modal dialog's text stays the stage and count.

    Args:
        kodi: The fake Kodi state.
    """
    with ui.progress() as progress:
        progress.part(SCAN_PART)
        progress.stage(CLEAN, total=3)

    assert _shown(kodi) == [ProgressUpdate(0, "PictureLib", "Clean library\n0 / 3")]


@BOTH_KINDS
def test_progress_text_never_contains_a_numeric_percent(
    kodi: fakekodi.State, open_progress: ProgressFactory
) -> None:
    """No heading or message shows ``NN%``; the skin draws the percent (PRD §9.2).

    Args:
        kodi: The fake Kodi state.
        open_progress: ``ui.progress`` or ``ui.background_progress``.
    """
    kodi.set_time(1000.0)
    with open_progress() as progress:
        progress.stage(CLEAN, total=200)
        for step in range(200):
            kodi.set_time(1001.0 + step)
            progress.advance(detail="2024")
        progress.stage(WAITING)
        kodi.set_time(2000.0)
        progress.advance(50)

    texts = [u.heading + "\n" + u.message for u in _shown(kodi)]
    assert len(texts) == 203
    assert [t for t in texts if re.search(r"\d\s*%", t)] == []


@BOTH_KINDS
def test_progress_skips_same_percent_within_0_2_seconds_of_last_shown(
    kodi: fakekodi.State, open_progress: ProgressFactory
) -> None:
    """An update is shown if the percent changed or 0.2 s passed since the last shown one.

    Args:
        kodi: The fake Kodi state.
        open_progress: ``ui.progress`` or ``ui.background_progress``.
    """
    kodi.set_time(1000.0)
    with open_progress() as progress:
        progress.stage(CLEAN, total=1000)  # shown: 0 / 1,000
        progress.advance()  # 0 %, 0 s: skipped
        kodi.set_time(1000.19)
        progress.advance()  # 0 %, 0.19 s since the last shown: skipped
        kodi.set_time(1000.21)
        progress.advance()  # 0.21 s since the last shown: shown
        progress.advance(7)  # 1 %, a new percent: shown at once
        progress.advance()  # 1 %, 0 s: skipped

    counts = [u.message.splitlines()[-1] for u in _shown(kodi)]
    assert counts == ["0 / 1,000", "3 / 1,000", "10 / 1,000"]


@BOTH_KINDS
def test_new_stage_is_shown_at_once(kodi: fakekodi.State, open_progress: ProgressFactory) -> None:
    """A stage change is never throttled, even at the same percent and the same moment.

    Args:
        kodi: The fake Kodi state.
        open_progress: ``ui.progress`` or ``ui.background_progress``.
    """
    kodi.set_time(1000.0)
    with open_progress() as progress:
        progress.stage(CLEAN, total=10)
        progress.stage(WAITING, total=10)

    shown = _shown(kodi)
    assert len(shown) == 2
    assert "Waiting" in shown[1].heading + shown[1].message


@BOTH_KINDS
def test_new_stage_restarts_the_count(kodi: fakekodi.State, open_progress: ProgressFactory) -> None:
    """Counts belong to a stage; the next stage starts again from zero.

    Args:
        kodi: The fake Kodi state.
        open_progress: ``ui.progress`` or ``ui.background_progress``.
    """
    kodi.set_time(1000.0)
    with open_progress() as progress:
        progress.stage(CLEAN, total=10)
        progress.advance(10)
        progress.stage(WAITING, total=4)
        kodi.set_time(1001.0)
        progress.advance()

    assert _shown(kodi)[-1].message.splitlines()[-1] == "1 / 4"
    assert _shown(kodi)[-1].percent == 25


def test_modal_progress_reports_user_cancel(kodi: fakekodi.State) -> None:
    """``cancelled`` turns true once the user cancels the modal dialog.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.cancel_progress_when = lambda updates: len(updates) >= 2
    kodi.set_time(1000.0)
    with ui.progress() as progress:
        progress.stage(CLEAN, total=10)
        before = progress.cancelled()
        progress.advance()
        after = progress.cancelled()

    assert (before, after) == (False, True)


def test_background_progress_has_no_user_cancel(kodi: fakekodi.State) -> None:
    """The background dialog has no cancel button (research R15); only Kodi's shutdown stops it.

    Args:
        kodi: The fake Kodi state.
    """
    with ui.background_progress() as progress:
        progress.stage(CLEAN, total=10)
        progress.advance()

        assert progress.cancelled() is False


@BOTH_KINDS
@pytest.mark.parametrize("fail", [False, True])
def test_progress_dialog_closes_when_block_ends(
    kodi: fakekodi.State, open_progress: ProgressFactory, fail: bool
) -> None:
    """The dialog closes when the ``with`` block ends, normally or by an exception.

    Args:
        kodi: The fake Kodi state.
        open_progress: ``ui.progress`` or ``ui.background_progress``.
        fail: Whether the block raises.
    """
    expectation: ContextManager[object] = (
        pytest.raises(_Cancelled) if fail else contextlib.nullcontext()
    )
    with expectation, open_progress() as progress:
        progress.stage(CLEAN, total=1)
        if fail:
            raise _Cancelled

    assert [r.closed for r in kodi.progress] == [True]


# --- ui: waiting window (T041, research R3, R15) ------------------------------------------------


def test_waiting_window_shows_title_and_reason_without_bar(kodi: fakekodi.State) -> None:
    """The "Waiting" window says why it waits; with no known end the bar is hidden.

    Args:
        kodi: The fake Kodi state.
    """
    with ui.waiting():
        pass

    (record,) = kodi.progress
    assert (record.kind, record.heading) == ("modal", "Waiting")
    assert record.updates == [
        ProgressUpdate(
            None, "Waiting", "Another library task is running. This task starts when it finishes."
        )
    ]


def test_waiting_window_reports_user_cancel(kodi: fakekodi.State) -> None:
    """``cancelled`` turns true once the user presses the window's cancel button.

    Args:
        kodi: The fake Kodi state.
    """
    answers = iter([False, True])
    kodi.cancel_progress_when = lambda updates: next(answers)

    with ui.waiting() as waiting:
        checks = (waiting.cancelled(), waiting.cancelled())

    assert checks == (False, True)


@pytest.mark.parametrize("fail", [False, True])
def test_waiting_window_closes_when_block_ends(kodi: fakekodi.State, fail: bool) -> None:
    """The window closes when the ``with`` block ends, normally or by an exception.

    Args:
        kodi: The fake Kodi state.
        fail: Whether the block raises.
    """
    expectation: ContextManager[object] = (
        pytest.raises(_Cancelled) if fail else contextlib.nullcontext()
    )
    with expectation, ui.waiting():
        assert [r.closed for r in kodi.progress] == [False]
        if fail:
            raise _Cancelled

    assert [r.closed for r in kodi.progress] == [True]


# --- monitor (T041, T043) -----------------------------------------------------------------------


def test_wait_waits_the_given_seconds_and_reports_no_shutdown(kodi: fakekodi.State) -> None:
    """``wait`` hands its timeout to Kodi and returns false while Kodi keeps running.

    Args:
        kodi: The fake Kodi state.
    """
    waits: list[float] = []
    kodi.on_wait = waits.append

    assert monitor.wait(1.0) is False
    assert waits == [1.0]


def test_wait_reports_shutdown(kodi: fakekodi.State) -> None:
    """``wait`` returns true when Kodi is shutting down.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.abort_requested = True

    assert monitor.wait(1.0) is True


@pytest.mark.parametrize("shutting_down", [False, True])
def test_aborted_tells_whether_kodi_is_shutting_down(
    kodi: fakekodi.State, shutting_down: bool
) -> None:
    """``aborted`` reports Kodi's shutdown without waiting.

    Args:
        kodi: The fake Kodi state.
        shutting_down: Whether Kodi is shutting down.
    """
    waits: list[float] = []
    kodi.on_wait = waits.append
    kodi.abort_requested = shutting_down

    assert (monitor.aborted(), waits) == (shutting_down, [])


def test_wait_for_abort_waits_without_timeout_until_shutdown(kodi: fakekodi.State) -> None:
    """``wait_for_abort`` keeps waiting (no timeout) until Kodi shuts down, then returns.

    Args:
        kodi: The fake Kodi state.
    """
    waits: list[float] = []

    def shut_down_on_third_wait(timeout: float) -> None:
        """Note the wait; Kodi starts shutting down during the third one.

        Args:
            timeout: The timeout passed to ``waitForAbort``.
        """
        waits.append(timeout)
        kodi.abort_requested = len(waits) >= 3

    kodi.on_wait = shut_down_on_third_wait

    monitor.wait_for_abort()

    assert waits == [-1, -1, -1]


def test_started_monitor_gets_the_settings_changes_and_is_the_one_waited_on(
    kodi: fakekodi.State,
) -> None:
    """``start`` makes the one monitor: Kodi's callbacks reach it, and the loop waits on it.

    Args:
        kodi: The fake Kodi state.
    """
    changes: list[str] = []
    seen: list[int] = []

    def change_then_shut_down_on_second_wait(timeout: float) -> None:
        """The user saves the settings; Kodi starts shutting down during the second wait.

        Args:
            timeout: The timeout passed to ``waitForAbort``.
        """
        kodi.notify_settings_changed()
        seen.append(len(kodi.monitors))
        kodi.abort_requested = len(seen) >= 2

    kodi.on_wait = change_then_shut_down_on_second_wait

    monitor.start(lambda: changes.append("changed"))
    monitor.wait_for_abort()

    assert (seen, changes) == ([1, 1], ["changed", "changed"])


def test_wait_and_aborted_see_an_abort_sent_after_their_first_use(kodi: fakekodi.State) -> None:
    """Kodi 21.3 signals only the monitors alive: every check after the first uses the same one.

    Args:
        kodi: The fake Kodi state.
    """
    assert monitor.aborted() is False

    kodi.raise_abort()

    assert (monitor.aborted(), monitor.wait(1.0)) == (True, True)


def test_wait_for_abort_returns_at_once_for_an_abort_sent_before_it(
    kodi: fakekodi.State,
) -> None:
    """The service's monitor, started before its work, still knows of an abort sent meanwhile.

    Args:
        kodi: The fake Kodi state.
    """
    waits: list[float] = []

    def bounded(timeout: float) -> None:
        """Note the wait; fail if the loop goes on.

        Args:
            timeout: The timeout passed to ``waitForAbort``.
        """
        waits.append(timeout)
        if len(waits) > 3:
            pytest.fail("the service's loop missed Kodi's abort")

    kodi.on_wait = bounded
    monitor.start(lambda: None)
    kodi.raise_abort()

    monitor.wait_for_abort()

    assert waits == [-1]


# --- plugin (T039) ------------------------------------------------------------------------------

PluginItems = List[Tuple[str, xbmcgui.ListItem, bool]]


@pytest.fixture
def plugin_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start the test as Kodi starts a plugin: ``sys.argv`` is base URL, handle, query.

    Args:
        monkeypatch: pytest's patcher, restoring ``sys.argv`` afterwards.
    """
    monkeypatch.setattr(sys, "argv", ["plugin://script.picturelib/v1/albums", "7", "?id=x"])


def _added_items(kodi: fakekodi.State) -> PluginItems:
    """Return the items of the single ``addDirectoryItems`` call.

    Args:
        kodi: The fake Kodi state.

    Returns:
        ``(url, listitem, is_folder)`` per item.
    """
    calls = [c for c in kodi.plugin_calls if c.function == "addDirectoryItems"]
    assert len(calls) == 1 and calls[0].args["handle"] == 7
    return cast(PluginItems, calls[0].args["items"])


@pytest.mark.usefixtures("plugin_argv")
def test_handle_is_second_argument() -> None:
    """The plugin handle is ``sys.argv[1]`` as a number."""
    assert plugin.handle() == 7


@pytest.mark.usefixtures("plugin_argv")
def test_add_items_adds_picture_with_info_tag_and_properties(kodi: fakekodi.State) -> None:
    """A picture becomes a ``ListItem`` with art, properties, and ``InfoTagPicture`` fields.

    Args:
        kodi: The fake Kodi state.
    """
    item = plugin.Item(
        label="가족.jpg",
        path="smb://nas/사진/가족.jpg",
        art={"thumb": "smb://nas/사진/가족.jpg"},
        properties={"picturelib.media_type": "image", "picturelib.last_folder": "사진"},
        resolution=(4000, 3000),
        taken_at="2024-05-03 11:58:21",
    )

    plugin.add_items([item])

    ((url, listitem, is_folder),) = _added_items(kodi)
    tag = listitem.getPictureInfoTag()
    assert (url, is_folder, listitem.getLabel(), listitem.getPath()) == (
        "smb://nas/사진/가족.jpg",
        False,
        "가족.jpg",
        "smb://nas/사진/가족.jpg",
    )
    assert listitem.getArt("thumb") == "smb://nas/사진/가족.jpg"
    assert listitem.getProperty("picturelib.media_type") == "image"
    assert listitem.getProperty("picturelib.last_folder") == "사진"
    assert (tag.fake_resolution, tag.fake_datetime_taken) == ((4000, 3000), "2024-05-03T11:58:21")


@pytest.mark.usefixtures("plugin_argv")
def test_add_items_gives_kodi_the_size_of_an_item_that_has_one(kodi: fakekodi.State) -> None:
    """A size, 0 and past 4 GiB too, reaches the item's ``m_dwSize``; an item without one keeps 0.

    Kodi's picture info window shows that size as "File size" (T252).

    Args:
        kodi: The fake Kodi state.
    """
    items = [
        plugin.Item(label="big.mov", path="/m/big.mov", size=4_294_967_296),
        plugin.Item(label="empty.png", path="/m/empty.png", size=0),
        plugin.Item(label="unknown.jpg", path="/m/unknown.jpg"),
    ]

    plugin.add_items(items)

    sizes = [(listitem.getLabel(), listitem.fake_size) for _, listitem, _ in _added_items(kodi)]
    assert sizes == [("big.mov", 4_294_967_296), ("empty.png", 0), ("unknown.jpg", 0)]


@pytest.mark.usefixtures("plugin_argv")
def test_add_items_adds_folder_without_picture_info(kodi: fakekodi.State) -> None:
    """A folder item is marked as a folder and gets no resolution or date.

    Args:
        kodi: The fake Kodi state.
    """
    folder = plugin.Item(
        label="2024", path="plugin://script.picturelib/v1/dates?year=2024", is_folder=True
    )

    plugin.add_items([folder])

    ((url, listitem, is_folder),) = _added_items(kodi)
    tag = listitem.getPictureInfoTag()
    assert (url, is_folder, listitem.getLabel()) == (
        "plugin://script.picturelib/v1/dates?year=2024",
        True,
        "2024",
    )
    assert (tag.fake_resolution, tag.fake_datetime_taken) == (None, None)


@pytest.mark.usefixtures("plugin_argv")
def test_add_items_passes_the_total(kodi: fakekodi.State) -> None:
    """Kodi gets the number of items for its loading progress.

    Args:
        kodi: The fake Kodi state.
    """
    plugin.add_items([plugin.Item(label="a", path="a"), plugin.Item(label="b", path="b")])

    assert [c.args["totalItems"] for c in kodi.plugin_calls] == [2]


@pytest.mark.usefixtures("plugin_argv")
@pytest.mark.parametrize("succeeded", [True, False])
def test_end_reports_success_for_the_handle(kodi: fakekodi.State, succeeded: bool) -> None:
    """``end`` finishes this handle's directory with the given result.

    Args:
        kodi: The fake Kodi state.
        succeeded: Whether the listing worked.
    """
    plugin.end(succeeded)

    ((function, args),) = kodi.plugin_calls
    assert (function, args["handle"], args["succeeded"]) == ("endOfDirectory", 7, succeeded)


@pytest.mark.usefixtures("plugin_argv")
def test_set_content_sets_type_for_the_handle(kodi: fakekodi.State) -> None:
    """``set_content`` sets this handle's content type.

    Args:
        kodi: The fake Kodi state.
    """
    plugin.set_content("images")

    ((function, args),) = kodi.plugin_calls
    assert (function, args) == ("setContent", {"handle": 7, "content": "images"})


@pytest.mark.usefixtures("plugin_argv")
def test_set_category_sets_the_directory_category_for_the_handle(kodi: fakekodi.State) -> None:
    """``set_category`` sets this handle's category, which Kodi shows after the add-on's name.

    Args:
        kodi: The fake Kodi state.
    """
    plugin.set_category("가족 여행")

    ((function, args),) = kodi.plugin_calls
    assert (function, args) == ("setPluginCategory", {"handle": 7, "category": "가족 여행"})


def test_run_builtin_runs_command(kodi: fakekodi.State) -> None:
    """A builtin command reaches Kodi unchanged.

    Args:
        kodi: The fake Kodi state.
    """
    plugin.run_builtin("SlideShow(plugin://script.picturelib/internal/slideshow?token=abc)")

    assert kodi.builtins == ["SlideShow(plugin://script.picturelib/internal/slideshow?token=abc)"]


# --- window: the addon's skin windows (T094, album-manager-ui.md §1) ------------------------------


def test_show_opens_the_window_from_the_addon_skin_folder_at_1080i() -> None:
    """``show`` opens the window over the addon's ``skins/Default/1080i`` file, modally."""
    created: list[tuple[str, str, str, str]] = []

    class Probe(window.Dialog):
        """A window that records how it was created and closes as it opens."""

        def __init__(
            self,
            xmlFilename: str,
            scriptPath: str,
            defaultSkin: str = "Default",
            defaultRes: str = "720p",
        ) -> None:
            """Record the arguments Kodi gets.

            Args:
                xmlFilename: The XML file name.
                scriptPath: The addon path.
                defaultSkin: The skin folder.
                defaultRes: The resolution folder.
            """
            super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
            created.append((xmlFilename, scriptPath, defaultSkin, defaultRes))

        def onInit(self) -> None:
            """Close at once, ending ``doModal``."""
            self.close()

    window.show(Probe, "script-picturelib-probe.xml")

    repo = str(Path(__file__).resolve().parents[2])
    assert created == [("script-picturelib-probe.xml", repo, "Default", "1080i")]


def test_list_item_carries_labels_art_and_properties() -> None:
    """A window list item gets both labels, its art, and its properties."""
    item = window.list_item(
        "가족 여행", "1,234", art={"thumb": "/m/P/a.jpg"}, properties={"album_type": "standard"}
    )

    assert (item.getLabel(), item.getLabel2()) == ("가족 여행", "1,234")
    assert (item.getArt("thumb"), item.getProperty("album_type")) == ("/m/P/a.jpg", "standard")


def test_list_item_without_art_or_properties_has_none() -> None:
    """Art and properties are optional."""
    item = window.list_item("Trip")

    assert (item.getLabel2(), item.getArt("thumb"), item.getProperty("album_type")) == ("", "", "")


@pytest.mark.parametrize(("offscreen", "locks"), [(False, 1), (True, 0)], ids=["gui", "offscreen"])
def test_list_item_built_offscreen_takes_no_gui_lock(
    kodi: fakekodi.State, offscreen: bool, locks: int
) -> None:
    """An offscreen item is built without Kodi's GUI lock; by default its art takes it (T182).

    Args:
        kodi: The fake Kodi state.
        offscreen: Whether the item is built offscreen.
        locks: The GUI locks building it takes: one for the art, none offscreen.
    """
    item = window.list_item("사진.jpg", art={"thumb": "/m/P/사진.jpg"}, offscreen=offscreen)
    taken = kodi.gui_lock_calls

    assert (taken, item.getLabel(), item.getArt("thumb")) == (locks, "사진.jpg", "/m/P/사진.jpg")


def test_list_control_gives_the_list_of_the_window(kodi: fakekodi.State) -> None:
    """``list_control`` returns the window's list control by ID, ready for items.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.window_layouts["w.xml"] = {50: xbmcgui.ControlList}
    dialog = window.Dialog("w.xml", "/addon")

    control = dialog.list_control(50)
    control.addItem(window.list_item("a"))

    assert (control.getId(), control.size()) == (50, 1)


def test_current_window_id_is_kodis_active_window(kodi: fakekodi.State) -> None:
    """``current_window_id`` gives the window Kodi shows, such as the add-on browser (10040).

    Args:
        kodi: The fake Kodi state.
    """
    kodi.window_id = 10040

    assert window.current_window_id() == 10040


def test_is_active_asks_kodi_whether_the_named_window_is_active(kodi: fakekodi.State) -> None:
    """``is_active`` asks ``Window.IsActive(<name>)`` and returns Kodi's answer.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.window_id = 10002

    answers = (window.is_active("pictures"), window.is_active("slideshow"))

    assert answers == (True, False)
    assert kodi.condition_queries == ["Window.IsActive(pictures)", "Window.IsActive(slideshow)"]


def test_media_path_is_the_absolute_path_of_a_file_in_the_addon_skin_media_folder() -> None:
    """``media_path`` joins the add-on path (the repository here) and the skin's media folder."""
    repo = str(Path(__file__).resolve().parents[2])

    assert window.media_path("가족.png") == f"{repo}/resources/skins/Default/media/가족.png"


# --- Kodi's settings, cached textures and version (T276, T277) ------------------------------------


@pytest.mark.parametrize("value", [True, False])
def test_setting_value_is_kodis(kodi: fakekodi.State, value: bool) -> None:
    """The value of a Kodi setting, not of the add-on's.

    Args:
        kodi: The fake Kodi state.
        value: The value set.
    """
    kodi.kodi_settings["pictures.generatethumbs"] = value

    assert jsonrpc.get_setting_value("pictures.generatethumbs") is value


def test_textures_of_a_url_are_those_with_exactly_that_url(kodi: fakekodi.State) -> None:
    """Kodi compares with ``LIKE``, where the ``%`` of an encoded URL matches any text.

    Args:
        kodi: The fake Kodi state.
    """
    url = "image://picturefolder@%2fm%2fa%2f/"
    kodi.textures.update(
        {
            1: url,
            2: "image://picturefolder@%2fm%2fz%2fa%2f/",
            3: "image://picturefolder@%2fm%2fA%2f/",
        }
    )

    assert jsonrpc.get_texture_ids(url) == [1]


def test_removed_texture_is_gone(kodi: fakekodi.State) -> None:
    """Only the texture with the ID goes.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.textures.update({1: "image://a/", 2: "image://b/"})

    jsonrpc.remove_texture(1)

    assert kodi.textures == {2: "image://b/"}


@pytest.mark.parametrize(
    ("method", "call"),
    [
        ("Settings.GetSettingValue", lambda: jsonrpc.get_setting_value("pictures.generatethumbs")),
        ("Textures.GetTextures", lambda: jsonrpc.get_texture_ids("image://smb://u:pw@nas/a/")),
        ("Textures.RemoveTexture", lambda: jsonrpc.remove_texture(1)),
    ],
    ids=["setting", "get", "remove"],
)
def test_a_refused_request_raises_without_credentials(
    kodi: fakekodi.State, method: str, call: Callable[[], object]
) -> None:
    """Kodi's error becomes one exception that names the method.

    Args:
        kodi: The fake Kodi state.
        method: The method that fails.
        call: The adapter's call of it.
    """
    kodi.jsonrpc_errors.add(method)

    with pytest.raises(jsonrpc.RequestFailed, match=method) as raised:
        call()

    assert "u:pw" not in str(raised.value)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("21.3 (21.3.0) Git:20251031-a1b2c3d4", 21),
        ("20.5 (20.5.0) Git:20240303-f7d2fc2d", 20),
        ("22.0-ALPHA1 (21.90.700) Git:x", 22),
        ("", 20),
        ("Busy", 20),
    ],
    ids=["21", "20", "alpha", "empty", "busy"],
)
def test_kodi_major_version_is_read_from_the_build_version(
    kodi: fakekodi.State, label: str, expected: int
) -> None:
    """A label without a leading number counts as Kodi 20, the oldest supported.

    Args:
        kodi: The fake Kodi state.
        label: ``System.BuildVersion``.
        expected: The major version.
    """
    kodi.info_labels["System.BuildVersion"] = label

    assert version.kodi_major() == expected
