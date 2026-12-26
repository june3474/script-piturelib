"""Tests for adding and removing pictures (tasks T050, T061), against the fakes and a real library.

Rules come from PRD §7.3.2, §7.3.3, §7.4.1, §7.4.2, spec AC 5, FR-014, FR-015, FR-021, SC-004,
data-model §6.1 and research R3 item 6:

- ``remove_paths`` is one ``remove`` write job: the deletion summary (a dry run of the real
  deletion, rolled back), then the confirmation, which never closes by itself, then the deletion.
  The confirmation has three answers: cancel, "Remove", and "Remove, never add again".
- Removal deletes records and their album members, never files. "Never add again" adds the
  path to ``exclusion_path`` (``file`` for a picture, ``folder`` for a folder) in the same
  transaction; the next scan counts it as excluded. Without it the next scan registers it again.
- A declined or empty removal changes nothing, not even ``PictureLib.LibraryVersion``.
- ``add_picture`` registers one file as an ``add`` write job, listing only its folder.
- Nested Sources (research R6): a file has a record under every Source containing it. Adding
  creates the missing ones; removing a file or a folder deletes every Source's records, and the
  summary and the result count records.

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import json
import os
import sqlite3
import unicodedata
import uuid
from pathlib import Path
from typing import Callable, Iterator, Mapping

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import Source
from picturelib.kodi import session, vfs
from picturelib.library import deletion, remove, writer
from picturelib.library.deletion import Album, DeletionPlan
from picturelib.library.scan import ScanResult, scan
from picturelib.storage import db
from picturelib.storage import exclusions as exclusion_repo

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
LATER_MTIME = 1_714_741_101  # 2024-05-03 12:58:21 UTC
ADDED = "2023-11-14 22:13:20"
SAJIN_NFC = "사진"  # "사진" (photo) as two precomposed Hangul syllables
SAJIN_NFD = unicodedata.normalize("NFD", SAJIN_NFC)
LIBRARY_VERSION = "PictureLib.LibraryVersion"
# Kodi's answers to the confirmation by button slot (T191): yes = "Remove", no = "Remove, never add
# again", custom = "Cancel", so Estuary shows them left to right in that order; -1 is Back.
CANCELLED, NEVER_ADD, REMOVE, CANCEL = -1, 0, 1, 2
ALBUM_EDIT = 30614  # "Open album manager", only a label for a second writer
CONFIRM = "Remove from PictureLib? The original files are not changed.[CR]"

JpegBuilder = Callable[..., bytes]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment, so times are known literals.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


@pytest.fixture
def hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start the test with no post-delete hook registered, and drop the ones it registers.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(deletion, "_POST_DELETE", [])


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


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the folder of every ``Files.GetDirectory`` request; the fake still answers them.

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


def _keys(conn: sqlite3.Connection) -> list[str]:
    """List the registered identity keys.

    Args:
        conn: A library connection.

    Returns:
        The keys, sorted.
    """
    return [str(key) for (key,) in conn.execute("SELECT identity_key FROM picture ORDER BY 1")]


def _id(conn: sqlite3.Connection, identity_key: str) -> int:
    """Give a registered picture's ID.

    Args:
        conn: A library connection.
        identity_key: Its identity key.

    Returns:
        The ID.
    """
    row = conn.execute("SELECT id FROM picture WHERE identity_key = ?", (identity_key,))
    return int(row.fetchone()[0])


def _album(conn: sqlite3.Connection, name: str, *members: tuple[str, object]) -> int:
    """Create a standard album with members, as the album manager (US3) will.

    Args:
        conn: A library connection.
        name: The album name.
        *members: ``("picture_id", id)`` or ``("folder_path", key)``, in position order.

    Returns:
        The album ID.
    """
    with db.transaction(conn):
        cursor = conn.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', ?, ?, ?, ?)",
            (str(uuid.uuid4()), name, name.casefold(), ADDED, ADDED),
        )
        album_id = int(cursor.lastrowid or 0)
        for position, (column, value) in enumerate(members, start=1):
            conn.execute(
                f"INSERT INTO album_member (album_id, position, {column}) VALUES (?, ?, ?)",
                (album_id, position, value),
            )
    return album_id


def _members(conn: sqlite3.Connection, album_id: int) -> list[tuple[object, object]]:
    """List an album's members.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        ``(picture_id, folder_path)`` by position.
    """
    rows = conn.execute(
        "SELECT picture_id, folder_path FROM album_member WHERE album_id = ? ORDER BY position",
        (album_id,),
    )
    return [(row[0], row[1]) for row in rows.fetchall()]


def _exclusions(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """List the exclusion paths.

    Args:
        conn: A library connection.

    Returns:
        ``(identity_key, kind)`` per path, sorted.
    """
    return [(e.identity_key, e.kind) for e in exclusion_repo.list_all(conn)]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _confirmations(kodi: fakekodi.State) -> list[dict[str, object]]:
    """List the arguments of every three-button confirmation shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The arguments by Kodi parameter name, in order.
    """
    return [c.args for c in kodi.dialog_calls if c.method == "yesnocustom"]


def _tree_state(root: Path) -> list[tuple[str, int, int]]:
    """Snapshot every file and folder below a directory: path, size, and modification time.

    Args:
        root: The directory.

    Returns:
        ``(relative path, size, mtime in ns)`` for every entry, sorted.
    """
    return sorted(
        (str(entry.relative_to(root)), entry.stat().st_size, entry.stat().st_mtime_ns)
        for entry in root.rglob("*")
    )


def _jobs(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    rows = conn.execute("SELECT kind, status FROM write_job ORDER BY id").fetchall()
    return [(row[0], row[1]) for row in rows]


def _dump(conn: sqlite3.Connection) -> list[str]:
    """Dump the whole library as SQL text, to compare its content.

    Args:
        conn: A library connection.

    Returns:
        The statements that rebuild it.
    """
    return list(conn.iterdump())


def _nest_trip(kodi: fakekodi.State, source: Source, inner: str | None = None) -> None:
    """Make ``trip`` below a Source a Source of its own, after the Source in ``sources.xml``.

    Args:
        kodi: The fake Kodi state.
        source: The outer Source.
        inner: The inner Source's path as written; ``trip/`` below the outer path if ``None``.
    """
    inner = f"{source.path}trip/" if inner is None else inner
    text = (
        "<sources><pictures>"
        f'<source><name>outer</name><path pathversion="1">{source.path}</path></source>'
        f'<source><name>trip</name><path pathversion="1">{inner}</path></source>'
        "</pictures></sources>"
    )
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def _records(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List every record by owning Source.

    Args:
        conn: A library connection.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    rows = conn.execute("SELECT source_root, rel_path FROM picture ORDER BY 1, 2").fetchall()
    return [(row[0], row[1]) for row in rows]


def _photos(make_source: Callable[..., Source], jpeg_bytes: JpegBuilder) -> Source:
    """Create and scan a Source: ``trip/a.jpg``, ``trip/b.jpg``, ``trip/sub/c.jpg``, ``home/d.jpg``.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The Source, all four pictures registered.
    """
    source = make_source(
        {
            "trip/a.jpg": jpeg_bytes(),
            "trip/b.jpg": jpeg_bytes(),
            "trip/sub/c.jpg": jpeg_bytes(),
            "home/d.jpg": jpeg_bytes(),
        }
    )
    scan([source.path])
    return source


# --- removing a picture ------------------------------------------------------------------------


def test_removing_a_picture_deletes_only_its_record_and_keeps_the_file(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The removed picture's record goes; the file stays on disk, the other records stay.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    kodi.script_dialog("yesnocustom", REMOVE)

    removed = remove.remove_paths([f"{root}/trip/a.jpg"])

    assert removed == 1
    assert _keys(library_db) == [
        f"{root}/home/d.jpg",
        f"{root}/trip/b.jpg",
        f"{root}/trip/sub/c.jpg",
    ]
    assert (source.local_dir / "trip" / "a.jpg").is_file()
    assert _notifications(kodi)[-1] == "Removed from PictureLib: 1 records"


def test_removing_a_picture_deletes_its_members_and_clears_its_poster(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The picture's own members go and a poster showing it is cleared; other members stay.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    a_id, b_id = _id(library_db, f"{root}/trip/a.jpg"), _id(library_db, f"{root}/trip/b.jpg")
    trip = _album(library_db, "Trip", ("picture_id", a_id), ("picture_id", b_id))
    with db.transaction(library_db):
        library_db.execute("UPDATE album SET poster_picture_id = ? WHERE id = ?", (a_id, trip))
    kodi.script_dialog("yesnocustom", REMOVE)

    remove.remove_paths([f"{root}/trip/a.jpg"])

    assert _members(library_db, trip) == [(b_id, None)]
    poster = library_db.execute("SELECT poster_picture_id FROM album WHERE id = ?", (trip,))
    assert poster.fetchone() == (None,)


# --- removing a folder -------------------------------------------------------------------------


def test_removing_a_folder_deletes_every_record_below_it_and_nothing_beside_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """All records at any depth below the folder go; a sibling whose name starts alike stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source(
        {"trip/a.jpg": jpeg_bytes(), "trip/sub/c.jpg": jpeg_bytes(), "trip2/e.jpg": jpeg_bytes()}
    )
    scan([source.path])
    root = str(source.local_dir)
    kodi.script_dialog("yesnocustom", REMOVE)

    removed = remove.remove_paths([f"{root}/trip"])

    assert removed == 2
    assert _keys(library_db) == [f"{root}/trip2/e.jpg"]
    assert sorted(p.name for p in source.local_dir.rglob("*.jpg")) == ["a.jpg", "c.jpg", "e.jpg"]


def test_removing_a_folder_deletes_emptied_folder_members_and_keeps_the_others(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Folder members with no registered picture left go; one still holding pictures stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    album = _album(
        library_db,
        "Folders",
        ("folder_path", f"{root}/trip"),
        ("folder_path", f"{root}/trip/sub"),
        ("folder_path", f"{root}/home"),
    )
    kodi.script_dialog("yesnocustom", REMOVE)

    remove.remove_paths([f"{root}/trip/sub"])

    assert _members(library_db, album) == [(None, f"{root}/trip"), (None, f"{root}/home")]


# --- nested Sources (research R6) --------------------------------------------------------------


def test_removing_a_nested_picture_deletes_its_record_under_every_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Both records of ``trip/a.jpg`` go and are counted; ``trip/b.jpg`` keeps both of its own.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes(), "trip/b.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _nest_trip(kodi, source)
    scan([source.path])
    kodi.script_dialog("yesnocustom", REMOVE)

    removed = remove.remove_paths([f"{root}/trip/a.jpg"])

    assert removed == 2
    assert _records(library_db) == [(root, "trip/b.jpg"), (f"{root}/trip", "b.jpg")]
    assert _confirmations(kodi)[0]["message"] == CONFIRM + "To remove: 2 records"
    assert _notifications(kodi)[-1] == "Removed from PictureLib: 2 records"


def test_removing_a_folder_deletes_the_records_of_every_source_below_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Two files below both Sources are four records, all deleted and counted; ``d.jpg`` stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    tree = {"trip/a.jpg": jpeg_bytes(), "trip/sub/c.jpg": jpeg_bytes(), "d.jpg": jpeg_bytes()}
    source = make_source(tree, name="pics")
    root = str(source.local_dir)
    _nest_trip(kodi, source)
    scan([source.path])
    kodi.script_dialog("yesnocustom", REMOVE)

    removed = remove.remove_paths([f"{root}/trip"])

    assert removed == 4
    assert _records(library_db) == [(root, "d.jpg")]
    assert _confirmations(kodi)[0]["message"] == CONFIRM + "To remove: 4 records"
    assert _notifications(kodi)[-1] == "Removed from PictureLib: 4 records"


def test_add_of_a_nested_picture_registers_it_under_every_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A file below ``pics`` and ``pics/trip`` gets both records, each below its own root.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/x/a.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    _nest_trip(kodi, source)

    outcome = remove.add_picture(f"{source.path}trip/x/a.jpg")

    assert outcome == "added"
    assert _records(library_db) == [(root, "trip/x/a.jpg"), (f"{root}/trip", "x/a.jpg")]
    assert _notifications(kodi) == ["Added to PictureLib: a.jpg"]


def test_add_of_a_nested_picture_lists_its_folder_once(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    listed: list[str],
) -> None:
    """Both records come from one ``Files.GetDirectory`` of the picture's folder.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The listed folders.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, name="pics")
    _nest_trip(kodi, source)

    remove.add_picture(f"{source.path}trip/a.jpg")

    assert listed == [f"{source.local_dir}/trip/"]


def test_add_creates_the_missing_record_and_keeps_the_existing_one(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Registered before ``trip`` became a Source: the add creates ``trip``'s record only.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, name="pics")
    root = str(source.local_dir)
    scan([source.path])
    _nest_trip(kodi, source)

    outcome = remove.add_picture(f"{source.path}trip/a.jpg")

    assert outcome == "added"
    rows = library_db.execute("SELECT id, source_root, rel_path FROM picture ORDER BY id")
    assert rows.fetchall() == [(1, root, "trip/a.jpg"), (2, f"{root}/trip", "a.jpg")]
    assert _notifications(kodi)[-1] == "Added to PictureLib: a.jpg"


def test_add_of_a_picture_with_every_record_says_it_is_already_there(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Both records exist and are current: nothing changes, the notice says so.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, name="pics")
    _nest_trip(kodi, source)
    scan([source.path])
    before = _dump(library_db)
    bumps.clear()

    outcome = remove.add_picture(f"{source.path}trip/a.jpg")

    assert outcome == "unchanged"
    assert [line for line in _dump(library_db) if "write_job" not in line] == [
        line for line in before if "write_job" not in line
    ]
    assert bumps == []
    assert _notifications(kodi)[-1] == "Already in PictureLib: a.jpg"


def test_add_with_one_unreadable_record_says_added_and_keeps_the_readable_one(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read through ``NAS`` (the inner Source) the file gives no bytes: only ``pics`` is added.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, kind="smb", name="pics")
    _nest_trip(kodi, source, "smb://user:pw@NAS/pics/trip/")
    read_head = vfs.read_head
    monkeypatch.setattr(
        vfs,
        "read_head",
        lambda path, max_bytes: b"" if "@NAS/" in path else read_head(path, max_bytes),
    )

    outcome = remove.add_picture(f"{source.path}trip/a.jpg")

    assert outcome == "added"
    assert _records(library_db) == [("smb://nas/pics", "trip/a.jpg")]
    assert _notifications(kodi) == ["Added to PictureLib: a.jpg"]


def test_add_excluded_in_one_source_registers_it_under_the_other(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``raw/*`` matches ``raw/a.jpg`` below ``trip`` but not ``trip/raw/a.jpg`` below ``pics``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_file_globs"] = "raw/*"
    source = make_source({"trip/raw/a.jpg": jpeg_bytes()}, name="pics")
    _nest_trip(kodi, source)

    outcome = remove.add_picture(f"{source.path}trip/raw/a.jpg")

    assert outcome == "added"
    assert _records(library_db) == [(str(source.local_dir), "trip/raw/a.jpg")]
    assert _notifications(kodi) == ["Added to PictureLib: a.jpg"]


def test_add_below_a_folder_a_path_glob_matches_is_excluded(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The path pattern ``raw`` keeps ``trip/raw/x/a.jpg`` out, with the excluded notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kodi.settings["exclude_path_globs"] = "raw"
    source = make_source({"trip/raw/x/a.jpg": jpeg_bytes()})

    outcome = remove.add_picture(f"{source.path}trip/raw/x/a.jpg")

    assert outcome == "excluded"
    assert _keys(library_db) == []
    assert _notifications(kodi) == ["Excluded from scanning, not added: a.jpg"]


def test_add_registered_in_one_source_and_excluded_in_the_other_is_already_there(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """``pics`` has its current record and ``trip`` excludes it: "already in", not "excluded".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/raw/a.jpg": jpeg_bytes()}, name="pics")
    scan([source.path])
    _nest_trip(kodi, source)
    kodi.settings["exclude_file_globs"] = "raw/*"

    outcome = remove.add_picture(f"{source.path}trip/raw/a.jpg")

    assert outcome == "unchanged"
    assert _records(library_db) == [(str(source.local_dir), "trip/raw/a.jpg")]
    assert _notifications(kodi)[-1] == "Already in PictureLib: a.jpg"


# --- "never add again" (PRD §7.3.2, §7.3.3) ---------------------------------------------------


def test_never_add_excludes_a_removed_picture_as_a_file(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Choosing "Remove, never add again" on a picture adds its key as a ``file`` exclusion.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    remove.remove_paths([f"{root}/trip/a.jpg"])

    assert _exclusions(library_db) == [(f"{root}/trip/a.jpg", "file")]
    assert f"{root}/trip/a.jpg" not in _keys(library_db)


def test_never_add_excludes_a_removed_folder_as_a_folder(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Choosing "Remove, never add again" on a folder adds its key as a ``folder`` exclusion.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    remove.remove_paths([f"{root}/trip"])

    assert _exclusions(library_db) == [(f"{root}/trip", "folder")]


def test_plain_remove_adds_no_exclusion(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A plain "Remove" without "never add again" leaves the exclusion paths empty.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    kodi.script_dialog("yesnocustom", REMOVE)

    remove.remove_paths([f"{root}/trip"])

    assert _exclusions(library_db) == []


def test_next_scan_counts_never_add_paths_as_excluded(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """After "never add again" on a picture and a folder, a rescan excludes all three files.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    kodi.script_dialog("yesnocustom", NEVER_ADD)
    remove.remove_paths([f"{root}/home/d.jpg"])
    kodi.script_dialog("yesnocustom", NEVER_ADD)
    remove.remove_paths([f"{root}/trip/sub"])

    result = scan([source.path])

    assert result == ScanResult(0, 0, 2, 0, [], [], False)
    assert _keys(library_db) == [f"{root}/trip/a.jpg", f"{root}/trip/b.jpg"]


def test_picture_removed_without_never_add_is_registered_by_the_next_scan(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A plain removal is not remembered: the next scan adds the folder's pictures again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    kodi.script_dialog("yesnocustom", REMOVE)
    remove.remove_paths([f"{root}/trip"])

    result = scan([source.path])

    assert result == ScanResult(3, 0, 0, 0, [], [], False)
    assert len(_keys(library_db)) == 4


def test_released_exclusion_is_registered_by_the_next_scan(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """FR-021: after releasing the path in "Manage excluded paths", a rescan adds it again.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    from picturelib.ui import common
    from picturelib.ui import exclusions as exclusions_ui

    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    kodi.script_dialog("yesnocustom", NEVER_ADD)
    remove.remove_paths([f"{root}/home/d.jpg"])
    # The picker window (T192) with its list and OK button: Space selects the one path, OK.
    kodi.window_layouts[exclusions_ui.XML_FILE] = {
        common.EXCLUSIONS_LIST: xbmcgui.ControlList,
        common.EXCLUSIONS_OK: xbmcgui.ControlButton,
    }
    kodi.script_window(fakekodi.press(xbmcgui.ACTION_PAUSE), fakekodi.click(common.EXCLUSIONS_OK))

    exclusions_ui.run()
    result = scan([source.path])

    assert result == ScanResult(1, 0, 0, 0, [], [], False)
    assert f"{root}/home/d.jpg" in _keys(library_db)


def test_never_add_is_rolled_back_with_the_deletion_when_the_job_fails(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deletion and exclusion share one transaction: if adding the exclusion fails, no record goes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)

    def failing_add(conn: sqlite3.Connection, identity_key: str, kind: str) -> None:
        """Fail as a full disk would, after the records were deleted in the transaction.

        Args:
            conn: The job's connection.
            identity_key: The path to exclude.
            kind: ``file`` or ``folder``.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(exclusion_repo, "add", failing_add)
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    removed = remove.remove_paths([f"{root}/trip"])

    assert removed is None
    assert len(_keys(library_db)) == 4
    assert _jobs(library_db)[-1] == ("remove", "failed")


# --- the confirmation (research R3 item 6) ------------------------------------------------------


@pytest.mark.parametrize("answer", [CANCEL, CANCELLED], ids=["cancel", "cancelled"])
def test_declined_removal_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
    answer: int,
) -> None:
    """Cancel or back: no record, member or exclusion changes and the library version stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
        answer: Kodi's answer to the confirmation.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    _album(library_db, "Trip", ("picture_id", _id(library_db, f"{root}/trip/a.jpg")))
    before = [line for line in _dump(library_db) if "write_job" not in line]
    shown = len(_notifications(kodi))
    bumps.clear()
    kodi.script_dialog("yesnocustom", answer)

    removed = remove.remove_paths([f"{root}/trip"])

    assert removed == 0
    assert [line for line in _dump(library_db) if "write_job" not in line] == before
    assert bumps == []
    assert len(_notifications(kodi)) == shown


def test_removal_changes_the_library_version_exactly_once(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """A confirmed removal signals one library change, and the property holds that version.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    bumps.clear()
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    remove.remove_paths([f"{root}/trip"])

    assert len(bumps) == 1
    assert session.get_home_property(LIBRARY_VERSION) == bumps[0]


def test_confirmation_shows_the_summary_and_never_closes_by_itself(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """The dialog has the record count, shrinking albums, the three answers and no ``autoclose``.

    The labels sit in the slots Estuary shows as [Remove][Remove, never add again][Cancel], and the
    focus starts on Cancel: Kodi's custom button, control 12 (T191).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    _album(library_db, "Trip", ("picture_id", _id(library_db, f"{root}/trip/a.jpg")))
    _album(library_db, "Home", ("picture_id", _id(library_db, f"{root}/home/d.jpg")))
    kodi.script_dialog("yesnocustom", CANCEL)

    remove.remove_paths([f"{root}/trip"])

    assert _confirmations(kodi) == [
        {
            "heading": "PictureLib",
            "message": CONFIRM + "To remove: 3 records[CR]Albums losing members: Trip",
            "customlabel": "Cancel",
            "nolabel": "Remove, never add again",
            "yeslabel": "Remove",
            "autoclose": 0,
            "defaultbutton": 12,
        }
    ]


def test_summary_confirmation_and_deletion_run_inside_one_remove_job(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While the confirmation is open its ``remove`` job is running; it is the only job after.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    scanned = _jobs(library_db)
    seen: list[list[tuple[object, object]]] = []
    real = xbmcgui.Dialog.yesnocustom

    def observing(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> int:
        """Note the job table while the dialog is open, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        seen.append(_jobs(library_db))
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(xbmcgui.Dialog, "yesnocustom", observing)
    kodi.script_dialog("yesnocustom", REMOVE)

    remove.remove_paths([f"{root}/trip"])

    assert seen == [[*scanned, ("remove", "running")]]
    assert _jobs(library_db) == [*scanned, ("remove", "succeeded")]


def test_another_write_waits_while_the_confirmation_is_open(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write requested while the user reads the summary is queued and does not run.

    The user cancels its "Waiting" window, so the test needs no second thread.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    ran: list[str] = []
    real = xbmcgui.Dialog.yesnocustom

    def with_second_writer(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> int:
        """Ask for another write job while the dialog is open, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        kodi.cancel_progress_when = lambda updates: True
        writer.run_write_job("album_edit", ALBUM_EDIT, lambda job: ran.append("album_edit"))
        kodi.cancel_progress_when = None
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(xbmcgui.Dialog, "yesnocustom", with_second_writer)
    kodi.script_dialog("yesnocustom", REMOVE)

    remove.remove_paths([f"{root}/trip"])

    assert ran == []
    assert [record.heading for record in kodi.progress][-1] == "Waiting"
    assert _jobs(library_db)[-2:] == [("remove", "succeeded"), ("album_edit", "cancelled")]


def test_folder_without_registered_pictures_is_reported_without_asking(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Nothing to remove: a notice, no confirmation, no exclusion and no version change.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = make_source({"empty/readme.txt": b"not a picture", "a.jpg": jpeg_bytes()})
    scan([source.path])
    bumps.clear()

    removed = remove.remove_paths([f"{source.local_dir}/empty"])

    assert removed == 0
    assert _confirmations(kodi) == []
    assert _notifications(kodi)[-1] == "Nothing in PictureLib to remove: empty"
    assert (bumps, _exclusions(library_db)) == ([], [])


def test_removal_never_changes_the_original_files(
    kodi: fakekodi.State, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """SC-004: every file and folder keeps its size and modification time through removals.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    before = _tree_state(source.local_dir)
    kodi.script_dialog("yesnocustom", NEVER_ADD)
    kodi.script_dialog("yesnocustom", REMOVE)

    remove.remove_paths([f"{root}/trip/a.jpg"])
    remove.remove_paths([root])

    assert _tree_state(source.local_dir) == before


# --- the deletion summary (PRD §7.4.2) ----------------------------------------------------------


def test_plan_deletion_leaves_the_database_content_unchanged(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """The dry run deletes records and members for real, then rolls every change back.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    a_id = _id(library_db, f"{root}/trip/a.jpg")
    _album(library_db, "Trip", ("picture_id", a_id), ("folder_path", f"{root}/trip"))
    before = _dump(library_db)

    deletion.plan_deletion(library_db, [a_id, _id(library_db, f"{root}/trip/b.jpg")])

    assert _dump(library_db) == before
    assert not library_db.in_transaction


def test_plan_deletion_counts_what_the_deletion_then_does(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """The plan names the records and the standard albums that lose members, as deleting does.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    ids = [_id(library_db, f"{root}/trip/{name}") for name in ("a.jpg", "b.jpg", "sub/c.jpg")]
    trip = _album(library_db, "Trip", ("picture_id", ids[0]))
    family = _album(library_db, "family", ("folder_path", f"{root}/trip/sub"))
    _album(library_db, "Home", ("picture_id", _id(library_db, f"{root}/home/d.jpg")))
    expected = DeletionPlan(3, [Album(family, "family"), Album(trip, "Trip")], [])

    plan = deletion.plan_deletion(library_db, ids)
    with db.transaction(library_db):
        done = deletion.delete(library_db, ids)

    assert plan == expected
    assert done == expected
    assert _keys(library_db) == [f"{root}/home/d.jpg"]


def test_plan_deletion_of_nothing_is_empty(library_db: sqlite3.Connection) -> None:
    """No IDs, or IDs of no record, delete nothing.

    Args:
        library_db: A library connection.
    """
    assert deletion.plan_deletion(library_db, []) == DeletionPlan(0, [], [])
    assert deletion.plan_deletion(library_db, [999]) == DeletionPlan(0, [], [])


@pytest.mark.usefixtures("hooks")
def test_post_delete_hook_runs_in_the_dry_run_and_is_rolled_back(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """A registered hook (US3: delete empty albums) sees the removed members inside the dry run.

    What it deletes is listed in ``albums_to_delete``, not in ``affected_albums``, and rolled back.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    a_id, d_id = _id(library_db, f"{root}/trip/a.jpg"), _id(library_db, f"{root}/home/d.jpg")
    trip = _album(library_db, "Trip", ("picture_id", a_id))
    home = _album(library_db, "Home", ("picture_id", a_id), ("picture_id", d_id))
    seen: list[dict[int, int]] = []

    def delete_trip(conn: sqlite3.Connection, removed: Mapping[int, int]) -> list[Album]:
        """Delete the album "Trip" as an emptied album.

        Args:
            conn: The connection, in the deletion's transaction.
            removed: Removed members by album.

        Returns:
            The deleted album.
        """
        seen.append(dict(removed))
        conn.execute("DELETE FROM album WHERE id = ?", (trip,))
        return [Album(trip, "Trip")]

    deletion.register_post_delete(delete_trip)
    before = _dump(library_db)

    plan = deletion.plan_deletion(library_db, [a_id])

    assert plan == DeletionPlan(1, [Album(home, "Home")], [Album(trip, "Trip")])
    assert seen == [{trip: 1, home: 1}]
    assert _dump(library_db) == before


def test_summary_lists_the_records_and_both_album_kinds() -> None:
    """Each part of the summary is on its own line; album names are joined by commas."""
    plan = DeletionPlan(12, [Album(7, "Trip"), Album(8, "가족")], [Album(9, "Old")])

    assert deletion.format_summary(plan) == (
        "To remove: 12 records[CR]Albums losing members: Trip, 가족[CR]Albums to be deleted: Old"
    )


def test_summary_without_albums_has_only_the_record_count() -> None:
    """No album line appears when no album changes."""
    assert deletion.format_summary(DeletionPlan(1, [], [])) == "To remove: 1 records"


def test_summary_shows_the_record_count_with_thousands_separators() -> None:
    """A large count is grouped by thousands, as the scan progress shows its counts."""
    plan = DeletionPlan(1_234_567, [], [])

    assert deletion.format_summary(plan) == "To remove: 1,234,567 records"


# --- adding one picture -------------------------------------------------------------------------


def test_add_registers_a_hangul_nfd_picture_of_an_smb_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """An NFD Korean file on SMB gets an NFC key without credentials and its disk ``rel_path``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({f"{SAJIN_NFD}/{SAJIN_NFD}.jpg": jpeg_bytes()}, kind="smb")

    outcome = remove.add_picture(f"{source.path}{SAJIN_NFD}/{SAJIN_NFD}.jpg")

    assert outcome == "added"
    rows = library_db.execute("SELECT identity_key, source_root, rel_path FROM picture")
    assert rows.fetchall() == [
        (
            f"smb://nas/pics1/{SAJIN_NFC}/{SAJIN_NFC}.jpg",
            "smb://nas/pics1",
            f"{SAJIN_NFD}/{SAJIN_NFD}.jpg",
        )
    ]
    assert _notifications(kodi) == [f"Added to PictureLib: {SAJIN_NFC}.jpg"]
    assert all("user:pw" not in str(call.args) for call in kodi.dialog_calls)


def test_add_lists_only_the_folder_of_the_picture_once(
    make_source: Callable[..., Source], jpeg_bytes: JpegBuilder, listed: list[str]
) -> None:
    """One ``Files.GetDirectory`` call, for the picture's folder; sibling folders are not read.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listed: The listed folders.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes(), "trip/sub/c.jpg": jpeg_bytes()}, kind="smb")

    remove.add_picture(f"{source.path}trip/a.jpg")

    assert listed == ["smb://user:pw@nas/pics1/trip/"]


def test_add_of_a_file_given_in_nfc_finds_it_listed_in_nfd(
    library_db: sqlite3.Connection, make_source: Callable[..., Source], jpeg_bytes: JpegBuilder
) -> None:
    """The listing is matched by identity key, so another normal form of the name still finds it.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({f"{SAJIN_NFD}.jpg": jpeg_bytes()})

    outcome = remove.add_picture(f"{source.path}{SAJIN_NFC}.jpg")

    assert outcome == "added"
    rel = library_db.execute("SELECT rel_path FROM picture").fetchall()
    assert rel == [(f"{SAJIN_NFD}.jpg",)]


# --- doubled separators in a user's path (T226, AC 2) ------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        pytest.param("{path}/여행//a.jpg", id="local-doubled"),
        pytest.param("{path}여행///a.jpg", id="local-tripled"),
    ],
)
def test_add_through_doubled_separators_stores_the_clean_key_and_path(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    written: str,
) -> None:
    """A picture added through ``//`` gets the key and ``rel_path`` of its clean path.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        written: The path given, ``{path}`` standing for the Source path.
    """
    source = make_source({"여행/a.jpg": jpeg_bytes()})

    outcome = remove.add_picture(written.format(path=source.path))

    assert outcome == "added"
    rows = library_db.execute("SELECT identity_key, rel_path FROM picture").fetchall()
    assert rows == [(f"{source.local_dir}/여행/a.jpg", "여행/a.jpg")]


def test_add_of_a_registered_picture_through_doubled_separators_adds_no_second_record(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Adding a registered SMB picture again through ``//`` says it is there and adds nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"여행/a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])

    outcome = remove.add_picture("smb://user:pw@nas//pics1//여행/a.jpg")

    assert outcome == "unchanged"
    assert _records(library_db) == [("smb://nas/pics1", "여행/a.jpg")]
    assert _notifications(kodi)[-1] == "Already in PictureLib: a.jpg"


def test_scan_through_doubled_separators_still_excludes_a_never_add_folder(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """An exclusion path (an identity key) also matches files found through a ``//`` target.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    kodi.script_dialog("yesnocustom", NEVER_ADD)
    remove.remove_paths([f"{root}/trip"])

    result = scan([f"{source.path}/trip//"])

    assert result == ScanResult(0, 0, 3, 0, [], [], False)
    assert _keys(library_db) == [f"{root}/home/d.jpg"]


def test_add_runs_as_an_add_job_and_changes_the_library_version(
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Adding goes through the write queue as one ``add`` job and signals one change.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = make_source({"a.jpg": jpeg_bytes()})

    remove.add_picture(f"{source.path}a.jpg")

    rows = library_db.execute("SELECT kind, label, status FROM write_job").fetchall()
    assert rows == [("add", "Add to PictureLib", "succeeded")]
    assert len(bumps) == 1


@pytest.mark.parametrize(
    ("setting", "excluded_key"),
    [("trip/*.jpg", None), ("", "trip"), ("", "trip/a.jpg")],
    ids=["glob", "folder-exclusion", "file-exclusion"],
)
def test_add_of_an_excluded_file_changes_nothing_and_says_why(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
    setting: str,
    excluded_key: str | None,
) -> None:
    """A glob pattern, an excluded folder or an excluded file keeps it out, with a notice.

    The folder's files were seen before, so its row does not change either (T275).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
        setting: The glob pattern setting.
        excluded_key: The exclusion path below the Source root, or ``None``.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()})
    kodi.settings["exclude_file_globs"] = setting
    if excluded_key is not None:
        with db.transaction(library_db):
            kind = "file" if excluded_key.endswith(".jpg") else "folder"
            exclusion_repo.add(library_db, f"{source.local_dir}/{excluded_key}", kind)
    scan([source.path])
    kodi.dialog_calls.clear()
    bumps.clear()

    outcome = remove.add_picture(f"{source.path}trip/a.jpg")

    assert outcome == "excluded"
    assert _keys(library_db) == []
    assert _notifications(kodi) == ["Excluded from scanning, not added: a.jpg"]
    assert bumps == []


@pytest.mark.parametrize("path", ["/elsewhere/a.jpg", "plugin://plugin.image.x/a.jpg"])
def test_add_outside_every_source_changes_nothing_and_says_why(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    path: str,
) -> None:
    """A file in no Picture Source (or a virtual path) is not added; the notice says why.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        path: The file outside every Source.
    """
    make_source({"a.jpg": jpeg_bytes()})

    outcome = remove.add_picture(path)

    assert outcome == "outside"
    assert _keys(library_db) == []
    assert _notifications(kodi) == ["Not in a picture source: a.jpg"]


def test_add_of_a_registered_changed_picture_updates_it(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """A registered file whose modification time changed is read again into the same record.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    record_id = _id(library_db, f"{source.local_dir}/a.jpg")
    file = source.local_dir / "a.jpg"
    file.write_bytes(jpeg_bytes(size=(640, 480)))
    os.utime(file, (LATER_MTIME, LATER_MTIME))

    outcome = remove.add_picture(f"{source.path}a.jpg")

    assert outcome == "updated"
    rows = library_db.execute("SELECT id, width, file_mtime FROM picture").fetchall()
    assert rows == [(record_id, 640, "2024-05-03T12:58:21Z")]
    assert _notifications(kodi)[-1] == "Updated in PictureLib: a.jpg"


def test_add_of_a_current_picture_changes_nothing(
    kodi: fakekodi.State,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """An unchanged registered file is not read again, and the version stays.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    scan([source.path])
    bumps.clear()

    outcome = remove.add_picture(f"{source.path}a.jpg")

    assert outcome == "unchanged"
    assert bumps == []
    assert _notifications(kodi)[-1] == "Already in PictureLib: a.jpg"


@pytest.mark.parametrize("missing", [False, True], ids=["empty-file", "deleted-file"])
def test_add_of_a_file_that_cannot_be_read_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    missing: bool,
) -> None:
    """A file that gives no bytes, or is gone from its folder, fails with a notice.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        missing: Delete the file instead of making it unreadable.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()})
    if missing:
        (source.local_dir / "a.jpg").unlink()
    else:
        monkeypatch.setattr("picturelib.kodi.vfs.read_head", lambda path, max_bytes: b"")

    outcome = remove.add_picture(f"{source.path}a.jpg")

    assert outcome == "failed"
    assert _keys(library_db) == []
    assert _notifications(kodi) == ["Could not read, not added: a.jpg"]


def test_add_of_a_folder_named_like_a_picture_adds_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Only a listed file matches; a folder ``odd.jpg`` given without its ``/`` is not a picture.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"odd.jpg/a.jpg": jpeg_bytes()})

    outcome = remove.add_picture(f"{source.path}odd.jpg")

    assert outcome == "failed"
    assert _keys(library_db) == []
    assert _notifications(kodi) == ["Could not read, not added: odd.jpg"]


def test_add_of_a_file_whose_folder_cannot_be_listed_fails(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """An unreachable Source gives the "could not read" notice and changes nothing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    kodi.disconnect(source.path)

    outcome = remove.add_picture(f"{source.path}a.jpg")

    assert outcome == "failed"
    assert _keys(library_db) == []


def test_add_waiting_behind_another_job_that_the_user_cancels_adds_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Cancel in the "Waiting" window: no record, no notice beyond the waiting window.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})
    with db.transaction(library_db, immediate=True):
        library_db.execute(
            "INSERT INTO write_job (kind, label, session, status, requested_at)"
            " VALUES ('clean', 'Clean', ?, 'running', ?)",
            (session.session_id(), ADDED),
        )
    session.write_heartbeat(1)
    kodi.cancel_progress_when = lambda updates: True

    outcome = remove.add_picture(f"{source.path}a.jpg")

    assert outcome is None
    assert (_keys(library_db), _notifications(kodi)) == ([], [])


def test_remove_waiting_behind_another_job_that_the_user_cancels_removes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Cancel in the "Waiting" window: no summary, no confirmation, no change.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    root = str(_photos(make_source, jpeg_bytes).local_dir)
    with db.transaction(library_db, immediate=True):
        library_db.execute(
            "INSERT INTO write_job (kind, label, session, status, requested_at)"
            " VALUES ('clean', 'Clean', ?, 'running', ?)",
            (session.session_id(), ADDED),
        )
    session.write_heartbeat(2)
    kodi.cancel_progress_when = lambda updates: True
    bumps.clear()

    removed = remove.remove_paths([f"{root}/trip"])

    assert removed is None
    assert (_confirmations(kodi), bumps, len(_keys(library_db))) == ([], [], 4)


def _all_text_values(conn: sqlite3.Connection) -> Iterator[str]:
    """Give every text value of the library's tables.

    Args:
        conn: A library connection.

    Yields:
        The values.
    """
    tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        for row in conn.execute(f"SELECT * FROM {table}"):
            yield from (value for value in row if isinstance(value, str))


def test_removal_and_exclusion_of_an_smb_folder_store_no_credentials(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: Callable[..., Source],
    jpeg_bytes: JpegBuilder,
) -> None:
    """Constitution III: the exclusion row, the dialogs and the log carry no ``user:pw``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, kind="smb")
    remove.add_picture(f"{source.path}trip/a.jpg")
    kodi.script_dialog("yesnocustom", NEVER_ADD)

    remove.remove_paths(["smb://nas/pics1/trip"])

    assert _exclusions(library_db) == [("smb://nas/pics1/trip", "folder")]
    assert [v for v in _all_text_values(library_db) if "user:pw" in v] == []
    assert all("user:pw" not in str(call.args) for call in kodi.dialog_calls)
    assert all("user:pw" not in line for line, _ in kodi.log)
