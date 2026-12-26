"""What a scan records of each folder's picture files (task T275, data-model §3 ``folder_art``).

A lookup never reads the file system, so the scan writes down, for every folder it lists, the name
of its ``folder.jpg`` and a fingerprint of its image files. The rows feed the folder art of
``/v2/`` (external-lookup §8.2) and tell when Kodi's cached picture of a folder is out of date
(T277, ``test_folder_composite_cache.py``).

Driven through ``scan.scan`` and ``remove.add_picture`` on fake Sources and a real library file.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import unicodedata
from typing import Callable

import fakekodi
import pytest
from fakekodi import Source, SourceEntry
from picturelib.kodi import session
from picturelib.library import remove
from picturelib.library import scan as scan_module
from picturelib.library.scan import scan
from picturelib.storage import db, folder_art

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
MTIME = 1_714_737_501  # 2024-05-03 11:58:21 UTC
LIBRARY_VERSION = "PictureLib.LibraryVersion"
SAJIN = "사진"  # "photo", NFC
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN)

SourceBuilder = Callable[..., Source]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment, so listing times are known literals.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


def _art(conn: sqlite3.Connection) -> dict[str, tuple[str | None, str]]:
    """Read the ``folder_art`` table.

    Args:
        conn: A library connection.

    Returns:
        ``(folder_jpg, images)`` by folder key.
    """
    return {str(key): (name, images) for key, name, images in conn.execute(
        "SELECT folder_key, folder_jpg, images FROM folder_art")}  # fmt: skip


def _jpg_names(conn: sqlite3.Connection) -> dict[str, str | None]:
    """Read the recorded ``folder.jpg`` names.

    Args:
        conn: A library connection.

    Returns:
        ``folder_jpg`` by folder key.
    """
    return {key: name for key, (name, _) in _art(conn).items()}


def _version() -> str:
    """Give the library version skins watch.

    Returns:
        The home window property.
    """
    return session.get_home_property(LIBRARY_VERSION)


def test_every_listed_folder_gets_a_row_also_without_pictures_or_when_excluded(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Folders of folders, of other files and excluded ones all have a row, keyed in NFC.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    kodi.settings["exclude_path_globs"] = "skipped"
    source = make_source(
        {f"{SAJIN_NFD}/deep/a.jpg": b"x", "docs/readme.txt": b"x", "skipped/folder.jpg": b"x"}
    )
    root = str(source.local_dir)

    scan([source.path])

    assert _jpg_names(library_db) == {
        root: None,
        f"{root}/{SAJIN}": None,
        f"{root}/{SAJIN}/deep": None,
        f"{root}/docs": None,
        f"{root}/skipped": "folder.jpg",
    }


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["a.jpg"], None),
        (["folder.jpg"], "folder.jpg"),
        (["Folder.JPG"], "Folder.JPG"),
        (["FOLDER.JPG", "Folder.jpg", "folder.jpg"], "folder.jpg"),
        (["folder.jpeg", "folder.png", "my folder.jpg"], None),
    ],
    ids=["none", "exact", "other-case", "exact-wins", "other-names"],
)
def test_folder_jpg_is_recorded_under_its_name_on_disk(
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    names: list[str],
    expected: str | None,
) -> None:
    """The name is matched without case but stored as listed; the exact ``folder.jpg`` wins.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        names: The files in the folder.
        expected: The recorded name.
    """
    source = make_source({name: b"x" for name in names})

    scan([source.path])

    assert _jpg_names(library_db) == {str(source.local_dir): expected}


def test_a_folder_named_folder_jpg_is_not_the_folder_picture(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Only a file counts.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"folder.jpg/a.jpg": b"x"})

    scan([source.path])

    assert _jpg_names(library_db)[str(source.local_dir)] is None


def test_images_is_the_sha1_of_the_sorted_image_files_with_their_time_and_size(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The fingerprint covers excluded images too, and neither videos nor other files.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source(
        {f"{SAJIN}.JPG": b"abc", "folder.jpg": b"x", "clip.mp4": b"x", "notes.txt": b"x"}
    )
    for name in (f"{SAJIN}.JPG", "folder.jpg"):
        os.utime(source.local_dir / name, (MTIME, MTIME))
    listed = f"folder.jpg\x002024-05-03T11:58:21Z\x001\n{SAJIN}.JPG\x002024-05-03T11:58:21Z\x003\n"

    scan([source.path])

    expected = hashlib.sha1(listed.encode("utf-8")).hexdigest()
    assert _art(library_db) == {str(source.local_dir): ("folder.jpg", expected)}


@pytest.mark.parametrize("change", ["add", "delete", "size", "time", "rename"])
def test_any_change_of_an_image_file_changes_the_fingerprint_and_the_library_version(
    library_db: sqlite3.Connection, make_source: SourceBuilder, change: str
) -> None:
    """Skins must reload: a changed excluded image alone changes no record, but the art.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        change: What happens to the folder's excluded image.
    """
    source = make_source({"a.txt": b"x", "folder.jpg": b"x"})
    file = source.local_dir / "folder.jpg"
    os.utime(file, (MTIME, MTIME))
    scan([source.path])
    before, version = _art(library_db), _version()
    if change == "add":
        (source.local_dir / "thumb.jpg").write_bytes(b"x")
    elif change == "delete":
        file.unlink()
    elif change == "rename":
        file.rename(source.local_dir / "Folder.jpg")
    else:
        file.write_bytes(b"xy" if change == "size" else b"x")
        time = MTIME if change == "size" else MTIME + 1
        os.utime(file, (time, time))

    scan([source.path])

    root = str(source.local_dir)
    assert _art(library_db)[root][1] != before[root][1]
    assert _version() != version


def test_a_scan_that_changes_nothing_writes_no_row_and_keeps_the_library_version(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """Only rows that differ are written; a new video or text file is no difference.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x", "sub/b.jpg": b"x"})
    scan([source.path])
    before, version = _art(library_db), _version()
    (source.local_dir / "notes.txt").write_bytes(b"x")
    library_db.execute(
        "CREATE TRIGGER no_write BEFORE INSERT ON folder_art BEGIN SELECT RAISE(FAIL, 'w'); END"
    )

    result = scan([source.path])

    assert result is not None
    assert (_art(library_db), _version()) == (before, version)


def test_only_the_folder_that_changed_is_written(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The other folder's row is not touched.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"one/a.jpg": b"x", "two/b.jpg": b"x"})
    scan([source.path])
    before = _art(library_db)
    root = str(source.local_dir)
    (source.local_dir / "one" / "c.jpg").write_bytes(b"x")

    scan([source.path])

    after = _art(library_db)
    assert {key for key in after if after[key] != before[key]} == {f"{root}/one"}


@pytest.mark.parametrize("percent", [None, 0], ids=["checking-folders", "processing"])
def test_a_cancelled_scan_writes_no_row(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    percent: int | None,
) -> None:
    """Cancel leaves the rows for the next scan, which then still sees every difference.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        percent: The bar's percentage at which the user cancels; ``None`` while folders are
            checked.
    """
    source = make_source({"a.jpg": b"x", "sub/folder.jpg": b"x"})
    kodi.cancel_progress_when = lambda updates: updates[-1].percent == percent

    result = scan([source.path])

    assert result is not None
    assert result.cancelled
    assert _art(library_db) == {}


def test_a_folder_that_cannot_be_listed_keeps_its_row(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A server that is off says nothing about the folder; a new folder gets no row either.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"off/folder.jpg": b"x", "on/a.jpg": b"x"})
    scan([source.path])
    before = _art(library_db)
    (source.local_dir / "off" / "folder.jpg").unlink()
    (source.local_dir / "new").mkdir()
    kodi.disconnect(f"{source.local_dir}/off")
    kodi.disconnect(f"{source.local_dir}/new")

    scan([source.path])

    assert _art(library_db) == before


def test_a_cycle_gets_no_row(library_db: sqlite3.Connection, make_source: SourceBuilder) -> None:
    """A link back to the folder above it is listed but not walked, so it has no pictures.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x"})
    (source.local_dir / "loop").symlink_to(".")

    scan([source.path])

    assert list(_art(library_db)) == [str(source.local_dir)]


def test_more_folders_than_sqlite_binds_are_all_recorded(
    library_db: sqlite3.Connection,
) -> None:
    """33,000 folders: SQLite binds at most 32,766 values in one statement (999 before 3.32).

    Args:
        library_db: A library connection.
    """
    keys = [f"/m/{n}" for n in range(33000)]
    seen = {key: folder_art.FolderArt(None, "x") for key in keys}

    with db.transaction(library_db):
        folder_art.store(library_db, seen)

    assert folder_art.load(library_db, [*keys, "/m/none"]) == seen


# --- adding one file -----------------------------------------------------------------------------


def test_adding_one_file_records_its_folder_and_no_other(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """``Add`` lists one folder, so it writes one row, with the whole folder in it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"trip/a.jpg": b"x", "trip/Folder.jpg": b"x", "b.jpg": b"x"})

    remove.add_picture(f"{source.path}trip/a.jpg")

    added = _art(library_db)
    scan([source.path])
    key = f"{source.local_dir}/trip"
    assert added == {key: _art(library_db)[key]}
    assert added[key][0] == "Folder.jpg"


def test_adding_an_excluded_folder_jpg_still_changes_the_library_version(
    library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """The file is left out of the library, but it is the folder's picture now: skins reload.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x"})
    scan([source.path])
    version = _version()
    (source.local_dir / "folder.jpg").write_bytes(b"x")

    outcome = remove.add_picture(f"{source.path}folder.jpg")

    assert outcome == scan_module.EXCLUDED
    assert _jpg_names(library_db) == {str(source.local_dir): "folder.jpg"}
    assert _version() != version


def test_adding_a_current_file_of_a_recorded_folder_keeps_the_library_version(
    make_source: SourceBuilder,
) -> None:
    """Nothing changed, so no widget reloads.

    Args:
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x"})
    scan([source.path])
    version = _version()

    outcome = remove.add_picture(f"{source.path}a.jpg")

    assert (outcome, _version()) == (scan_module.UNCHANGED, version)


def test_smb_and_nested_sources_store_one_row_per_folder_without_credentials(
    kodi: fakekodi.State, library_db: sqlite3.Connection, make_source: SourceBuilder
) -> None:
    """A folder of two Sources has one row, under the key without ``user:pw``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"trip/a.jpg": b"x"}, kind="smb", name="pics")
    kodi.write_sources(
        SourceEntry("pics", (source.path,)), SourceEntry("trip", (f"{source.path}trip/",))
    )

    scan([source.path, f"{source.path}trip/"])

    assert sorted(_art(library_db)) == ["smb://nas/pics", "smb://nas/pics/trip"]
