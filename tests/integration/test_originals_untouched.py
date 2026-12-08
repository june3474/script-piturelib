"""No write operation changes a file or folder of a Source (tasks T142, SC-004, AC 5, AC 25).

Two Sources, a local folder and an SMB share with its credentials in its path, hold pictures,
video clips and files that are no pictures (a text file, an XMP sidecar, a hidden folder, an empty
folder), with Korean names. Every file and folder is given a fixed past modification time with
odd nanoseconds, so a rewrite, even of the same bytes, shows.

Each test runs one write operation through its entry in the add-on (the context menus, the
settings actions Clean, Export and Import, ``scan.scan`` and ``remove.add_picture`` as the menu
calls them, the album service in the write jobs the album managers run) and compares the whole
tree of both Sources before and after: the entries (hidden ones included), and for each its kind,
mode, size, modification time in nanoseconds and, for a file, its SHA-256. A folder's
modification time also changes when a file is created in it and deleted again, so a temporary
file left nowhere still shows. Each test also checks that the operation did its work (records
added, changed or deleted, albums saved and deleted, a file exported, a list played), so an
operation that did nothing cannot pass. Changes the test itself makes to arrange a case (a file
edited, deleted or added) happen before the first snapshot.

What this cannot see: a change undone with its times restored (``os.utime``), extended
attributes, and access times, which reading a file may change.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import Callable, Dict, NamedTuple, Tuple

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source
from picturelib import entry
from picturelib.domain.albums import Folder, Member, Picture
from picturelib.domain.smart import Condition
from picturelib.kodi import vfs
from picturelib.library import albums, remove, scan, writer
from picturelib.storage import db
from picturelib.ui import transfer

from integration.library_builder import smart_query

JpegBuilder = Callable[..., bytes]
Mp4Builder = Callable[..., bytes]
Entry = Tuple[str, int, int, int, str]
Snapshot = Dict[str, Entry]

PAST_NS = 1_600_000_000_123_456_789  # 2020-09-13 12:26:40.123456789 UTC
EDITED_NS = PAST_NS + 86_400_000_000_000  # a day later: the time of a file the user wrote
LOCAL = "로컬"  # "local"
SHARE = "공유"  # "shared"
NEVER_ADD = 0  # the removal question's "Remove, never add again"


class Trees(NamedTuple):
    """The two Sources of a test.

    Attributes:
        local: The local Source.
        smb: The SMB Source, credentials in its path.
    """

    local: Source
    smb: Source


def _entry(path: Path) -> Entry:
    """Describe one file or folder as the snapshot compares it.

    Args:
        path: The entry.

    Returns:
        Its kind (``file`` or ``dir``), mode, size, modification time in nanoseconds and, for a
        file, its SHA-256 (``""`` for a folder).
    """
    info = path.lstat()
    is_dir = path.is_dir() and not path.is_symlink()
    digest = "" if is_dir else hashlib.sha256(path.read_bytes()).hexdigest()
    return ("dir" if is_dir else "file", info.st_mode, info.st_size, info.st_mtime_ns, digest)


def snapshot(*roots: Path) -> Snapshot:
    """Record every entry below some folders, hidden ones included, and the folders themselves.

    Args:
        *roots: The Source folders.

    Returns:
        ``"<root name>/<relative path>"`` to its :func:`_entry`.
    """
    found: Snapshot = {}
    for root in roots:
        found[root.name] = _entry(root)
        for folder, dirs, files in os.walk(root):
            for name in [*dirs, *files]:
                path = Path(folder, name)
                found[f"{root.name}/{path.relative_to(root).as_posix()}"] = _entry(path)
    return found


def _age(root: Path) -> None:
    """Give every entry below a folder, and the folder, the same past modification time.

    Args:
        root: The folder.
    """
    for folder, dirs, files in os.walk(root, topdown=False):
        for name in [*files, *dirs]:
            os.utime(Path(folder, name), ns=(PAST_NS, PAST_NS))
    os.utime(root, ns=(PAST_NS, PAST_NS))


def _arrange(path: Path, content: bytes | None) -> None:
    """Change a Source the way the user would, then age its folder again.

    A file written gets :data:`EDITED_NS`, later than the scan saw, as an edit gives it.

    Args:
        path: The file to write, or to delete when ``content`` is ``None``.
        content: The new bytes.
    """
    if content is None:
        path.unlink()
    else:
        path.write_bytes(content)
    os.utime(path.parent, ns=(PAST_NS, PAST_NS))
    if content is not None:
        os.utime(path, ns=(EDITED_NS, EDITED_NS))


@pytest.fixture
def trees(
    kodi: fakekodi.State,
    jpeg_bytes: JpegBuilder,
    mp4_bytes: Mp4Builder,
    tmp_path: Path,
) -> Trees:
    """Create the two Sources, aged, and an export folder outside both.

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.
        mp4_bytes: The MP4 builder.
        tmp_path: pytest's per-test directory, for the export folder.

    Returns:
        The Sources.
    """
    rotated = jpeg_bytes(taken="2024:05:03 11:58:21", orientation=6, gps=(37.5665, 126.978))
    local = kodi.add_source(
        {
            "2024/서울/a.jpg": rotated,
            "2024/서울/b.jpg": jpeg_bytes(taken="2024:05:04 09:00:00"),
            "2024/clip.mp4": mp4_bytes(3_800_000_000),
            "2024/notes.txt": "메모".encode(),
            "2024/서울/a.jpg.xmp": b"<x:xmpmeta/>",
            ".hidden/secret.jpg": jpeg_bytes(),
            "2023/가족.jpg": jpeg_bytes(),
        },
        name=LOCAL,
    )
    (local.local_dir / "empty").mkdir()
    smb = kodi.add_source(
        {
            "trip/c.jpg": jpeg_bytes(),
            "trip/d.mp4": mp4_bytes(3_800_000_000),
            "trip/readme.md": b"#",
        },
        kind="smb",
        name=SHARE,
    )
    _age(local.local_dir)
    _age(smb.local_dir)
    (tmp_path / "export").mkdir()
    return Trees(local, smb)


@pytest.fixture
def scanned(trees: Trees) -> Trees:
    """Scan both Sources first.

    Args:
        trees: The Sources.

    Returns:
        The same Sources, registered.
    """
    assert scan.scan([trees.local.path, trees.smb.path]) is not None
    return trees


def _untouched(trees: Trees, act: Callable[[], object]) -> object:
    """Run an operation and check that neither Source changed in any way.

    Args:
        trees: The Sources.
        act: The operation.

    Returns:
        What the operation returned.
    """
    roots = (trees.local.local_dir, trees.smb.local_dir)
    before = snapshot(*roots)
    done = act()
    assert snapshot(*roots) == before
    return done


def _query(sql: str, *params: object) -> list[tuple[object, ...]]:
    """Read the library.

    Args:
        sql: A query.
        *params: Its parameters.

    Returns:
        Its rows.
    """
    conn = db.open_library()
    try:
        return [tuple(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _records() -> list[str]:
    """List the registered files.

    Returns:
        Their paths below their Source, sorted.
    """
    return sorted(str(row[0]) for row in _query("SELECT rel_path FROM picture"))


def _focus(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    """Open the context menu on an item, as Kodi sets ``sys.listitem``.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        path: The item's path, as the window has it.
    """
    monkeypatch.setattr(sys, "listitem", xbmcgui.ListItem(path=path), raising=False)


ALL = ["2023/가족.jpg", "2024/clip.mp4", "2024/서울/a.jpg", "2024/서울/b.jpg", "trip/c.jpg"]
ALL += ["trip/d.mp4"]


def test_snapshot_sees_a_rewrite_with_the_same_bytes(trees: Trees) -> None:
    """Rewriting a file with its own bytes changes its time, so the snapshot differs.

    Catches: a snapshot that compares names and hashes only and misses a rewrite.

    Args:
        trees: The Sources.
    """
    file = trees.local.local_dir / "2024" / "notes.txt"
    before = snapshot(trees.local.local_dir)

    file.write_bytes(file.read_bytes())

    assert snapshot(trees.local.local_dir) != before


def test_snapshot_sees_a_temporary_file_created_and_deleted(trees: Trees) -> None:
    """A file created and deleted again changes its folder's time, so the snapshot differs.

    Args:
        trees: The Sources.
    """
    folder = trees.smb.local_dir / "trip"
    before = snapshot(trees.smb.local_dir)

    (folder / ".tmp").write_bytes(b"")
    (folder / ".tmp").unlink()

    assert snapshot(trees.smb.local_dir) != before


def test_scan_registers_every_picture_and_changes_no_file(trees: Trees) -> None:
    """Scanning both Sources registers their six pictures and clips and nothing else.

    Args:
        trees: The Sources.
    """
    result = _untouched(trees, lambda: scan.scan([trees.local.path, trees.smb.path]))

    assert result == scan.ScanResult(6, 0, 0, 0, [], [], False)
    assert _records() == ALL


def test_scan_of_an_edited_file_updates_its_record_and_changes_no_file(
    scanned: Trees, jpeg_bytes: JpegBuilder
) -> None:
    """The user edits a picture; the next scan reads it again and writes nothing back.

    Args:
        scanned: The registered Sources.
        jpeg_bytes: The JPEG builder.
    """
    edited = scanned.local.local_dir / "2024" / "서울" / "b.jpg"
    _arrange(edited, jpeg_bytes(taken="2025:01:01 10:00:00", orientation=3))

    result = _untouched(scanned, lambda: scan.scan([scanned.local.path]))

    assert result == scan.ScanResult(0, 1, 0, 0, [], [], False)
    taken = _query("SELECT taken_at FROM picture WHERE rel_path = ?", "2024/서울/b.jpg")
    assert taken == [("2025-01-01 10:00:00",)]


def test_add_registers_the_picture_and_changes_no_file(
    scanned: Trees, jpeg_bytes: JpegBuilder
) -> None:
    """The context menu's "Add to PictureLib" on a new file of the SMB Source registers it alone.

    Args:
        scanned: The registered Sources.
        jpeg_bytes: The JPEG builder.
    """
    _arrange(scanned.smb.local_dir / "trip" / "new.jpg", jpeg_bytes())

    outcome = _untouched(scanned, lambda: remove.add_picture(f"{scanned.smb.path}trip/new.jpg"))

    assert outcome == scan.ADDED
    assert _records() == sorted([*ALL, "trip/new.jpg"])


def test_remove_with_never_add_deletes_the_records_and_changes_no_file(
    kodi: fakekodi.State, scanned: Trees, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The removal's "Remove, never add again" on a folder deletes its records and keeps its files.

    Args:
        kodi: The fake Kodi state.
        scanned: The registered Sources.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _focus(monkeypatch, f"{scanned.local.path}2024/")
    kodi.script_dialog("select", 1)  # Remove from PictureLib
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    _untouched(scanned, entry.run_context_library)

    assert _records() == ["2023/가족.jpg", "trip/c.jpg", "trip/d.mp4"]
    assert _query("SELECT identity_key, kind FROM exclusion_path") == [
        (f"{scanned.local.local_dir}/2024", "folder")
    ]


def test_clean_deletes_the_record_of_a_deleted_file_and_changes_no_file(
    kodi: fakekodi.State, scanned: Trees
) -> None:
    """The user deletes a file; Clean library deletes its record and touches nothing else.

    Args:
        kodi: The fake Kodi state.
        scanned: The registered Sources.
    """
    _arrange(scanned.smb.local_dir / "trip" / "c.jpg", None)
    kodi.script_dialog("yesno", True)

    deleted = _untouched(scanned, lambda: entry.ACTIONS["clean"]({"action": "clean"}))

    assert deleted == 1
    assert _records() == [name for name in ALL if name != "trip/c.jpg"]


def _picture(rel_path: str) -> Picture:
    """Look a registered picture up.

    Args:
        rel_path: Its path below its Source.

    Returns:
        The picture member.
    """
    ((picture_id, key),) = _query(
        "SELECT id, identity_key FROM picture WHERE rel_path = ?", rel_path
    )
    assert isinstance(picture_id, int)
    return Picture(picture_id, str(key))


def _save_edit_and_delete_albums() -> list[str]:
    """Save a standard and a smart album, rename one, delete the other, in their write jobs.

    Returns:
        The names of the albums left.
    """
    poster = _picture("2024/서울/a.jpg")
    members: list[Member] = [Folder(poster.identity_key.rsplit("/", 1)[0]), poster]
    saved = writer.run_write_job(
        "album_edit",
        30236,
        lambda job: albums.save_standard(job.conn, None, "가족 여행", poster.picture_id, members),
    )
    assert saved is not None
    query = smart_query({"folder": [Condition("last_folder", "eq", "trip")]})
    smart = writer.run_write_job(
        "album_edit", 30236, lambda job: albums.save_smart(job.conn, None, "여행", None, query)
    )
    assert smart is not None
    writer.run_write_job(
        "album_edit",
        30236,
        lambda job: albums.save_standard(job.conn, saved.public_id, "서울", None, members),
    )
    writer.run_write_job(
        "album_delete", 30208, lambda job: albums.delete_albums(job.conn, [smart.public_id])
    )
    return [str(row[0]) for row in _query("SELECT name FROM album WHERE type != 'system'")]


def test_album_save_edit_and_delete_change_no_file(scanned: Trees) -> None:
    """Saving albums with a folder, a picture and a poster, editing and deleting change no file.

    Args:
        scanned: The registered Sources.
    """
    left = _untouched(scanned, _save_edit_and_delete_albums)

    assert left == ["서울"]
    assert _records() == ALL


def test_export_writes_its_file_outside_the_sources_and_changes_no_file(
    kodi: fakekodi.State, scanned: Trees, tmp_path: Path
) -> None:
    """The export writes one file to the chosen folder and nothing into a Source.

    Args:
        kodi: The fake Kodi state.
        scanned: The registered Sources.
        tmp_path: pytest's per-test directory, holding the export folder.
    """
    kodi.script_dialog("browse", f"{tmp_path / 'export'}/")

    _untouched(scanned, transfer.run_export)

    assert len(list((tmp_path / "export").glob("picturelib-export-*.json"))) == 1


def _empty_library() -> None:
    """Delete the library files, so the next open starts an empty library."""
    library = Path(vfs.translate(db.LIBRARY_PATH))
    for leftover in library.parent.glob(library.name + "*"):
        leftover.unlink()


def test_import_into_an_empty_library_adds_the_records_and_changes_no_file(
    kodi: fakekodi.State, scanned: Trees, tmp_path: Path
) -> None:
    """Importing an export into an empty library brings every record back; no file changes.

    The import checks each record's file through its Source, so it reads both trees.

    Args:
        kodi: The fake Kodi state.
        scanned: The registered Sources.
        tmp_path: pytest's per-test directory, holding the export folder.
    """
    kodi.script_dialog("browse", f"{tmp_path / 'export'}/")
    transfer.run_export()
    (exported,) = (tmp_path / "export").glob("*.json")
    _empty_library()
    assert _records() == []
    kodi.script_dialog("browse", str(exported))
    kodi.script_dialog("yesno", True)

    _untouched(scanned, transfer.run_import)

    assert _records() == ALL


def test_slideshow_plays_the_folder_and_changes_no_file(
    kodi: fakekodi.State, scanned: Trees, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recursive slideshow of a Source folder writes its token file only.

    Args:
        kodi: The fake Kodi state.
        scanned: The registered Sources.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _focus(monkeypatch, f"{scanned.smb.path}trip/")

    _untouched(scanned, entry.run_context_slideshow)

    assert [b.startswith("SlideShow(plugin://") for b in kodi.builtins] == [True]
