"""Tests for Clean library (tasks T124, AC 6, 7, FR-018, FR-019, PRD §7.4.1, §7.4.2).

Rules come from PRD §7.4.1, §7.4.2, §7.9 and research R3 item 6, R15:

- Clean is one ``clean`` write job: the validity check, the summary (a dry run of the real
  deletion, rolled back), the confirmation (never closed by itself), then the deletion in one
  transaction. Other writes wait the whole time.
- Targets: records whose file is not in its folder's listing (the final-stage validity rule), and
  records whose owning Source (``source_root``) is no longer a Picture Source, whatever their
  files. Only that Source's records: in nested Sources the outer Source's record of the same file
  stays, while album members pointing at a deleted record go.
- Also targets: records of current Sources matching the exclusion glob patterns below their own
  Source root, even where the disk cannot be judged (2026-12-24). A record has one reason only.
- The files of a Source whose root cannot be opened are not judged; it is named in the summary or
  in a notice.
  A Source whose root opens but lists nothing (an unmounted path) is named in a warning line of
  the summary; its records go only if the user accepts that summary.
- Counts are records. Declining, cancelling the validity check, or a failure changes nothing.
  The deletion stage is shown in a background dialog, which has no cancel button, because the
  deletion cannot be interrupted. Files are never touched.

Every expected value is a hand-written literal or a path of a fixture Source.
"""

from __future__ import annotations

import shutil
import sqlite3
import unicodedata
import uuid
from pathlib import Path
from typing import Callable, Mapping, Sequence

import fakekodi
import pytest
import xbmc
import xbmcgui
from fakekodi import ProgressUpdate, Source
from picturelib.domain.smart import Condition
from picturelib.kodi import session, ui
from picturelib.library import clean, deletion, writer
from picturelib.library.clean import CleanPlan
from picturelib.library.deletion import Album, DeletionPlan
from picturelib.library.scan import scan
from picturelib.storage import db
from picturelib.storage import exclusions as exclusion_paths

from integration.library_builder import smart_album, smart_query

# Registers "delete empty albums" with the deletion, as every entry point's imports do.
import picturelib.library.albums  # noqa: F401  # isort: skip

EPOCH = 1_700_000_000  # 2023-11-14 22:13:20 UTC
ADDED = "2023-11-14 22:13:20"
LIBRARY_VERSION = "PictureLib.LibraryVersion"
CONFIRM = "Clean the library? The original files are not changed.[CR]"
NOTHING = "Nothing to clean."
ALBUM_EDIT = 30614  # "Open album manager", only a label for a second writer
YEOHAENG_NFD = unicodedata.normalize("NFD", "여행")  # "trip", as macOS writes it to disk
GAJOK_NFD = unicodedata.normalize("NFD", "가족")  # "family"

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment; progress then updates on percent changes only.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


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


# --- helpers -------------------------------------------------------------------------------------


def _define_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with picture Sources at these paths, in order.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths as written, such as ``"/m/pics/"``.
    """
    entries = "".join(
        f'<source><name>s{n}</name><path pathversion="1">{path}</path></source>'
        for n, path in enumerate(paths)
    )
    text = f"<sources><pictures>{entries}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def _photos(make_source: SourceBuilder, jpeg_bytes: JpegBuilder, name: str = "pics") -> Source:
    """Create and scan a Source holding ``a.jpg``, ``b.jpg`` and ``sub/c.jpg``.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        name: The Source (and folder) name.

    Returns:
        The Source, its three pictures registered.
    """
    tree = {"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes(), "sub/c.jpg": jpeg_bytes()}
    source = make_source(tree, name=name)
    scan([source.path])
    return source


def _empty(folder: Path) -> None:
    """Delete everything inside a folder, keeping the folder, as an unmounted mount point looks.

    Args:
        folder: The folder.
    """
    for entry in folder.iterdir():
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _records(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List every record by owning Source.

    Args:
        conn: A library connection.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    rows = conn.execute("SELECT source_root, rel_path FROM picture ORDER BY 1, 2").fetchall()
    return [(row[0], row[1]) for row in rows]


def _id(conn: sqlite3.Connection, source_root: str, rel_path: str) -> int:
    """Give the ID of a record.

    Args:
        conn: A library connection.
        source_root: Its owning Source root.
        rel_path: Its path below that root.

    Returns:
        The ID.
    """
    row = conn.execute(
        "SELECT id FROM picture WHERE source_root = ? AND rel_path = ?", (source_root, rel_path)
    )
    return int(row.fetchone()[0])


def _album(conn: sqlite3.Connection, name: str, *members: tuple[str, object]) -> int:
    """Create a standard album with members, as the album manager does.

    Args:
        conn: A library connection.
        name: The album name.
        *members: ``("picture_id", id)``, ``("folder_path", key)`` or ``("member_album_id", id)``,
            in position order.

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


def _members(conn: sqlite3.Connection, album_id: int) -> list[int]:
    """List the picture members of an album.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        The member record IDs, by position.
    """
    rows = conn.execute(
        "SELECT picture_id FROM album_member WHERE album_id = ? ORDER BY position", (album_id,)
    )
    return [int(row[0]) for row in rows.fetchall()]


def _user_albums(conn: sqlite3.Connection) -> list[str]:
    """List the user album names.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    rows = conn.execute("SELECT name FROM album WHERE type <> 'system' ORDER BY name")
    return [str(row[0]) for row in rows.fetchall()]


def _content(conn: sqlite3.Connection) -> list[str]:
    """Dump the library without the write job queue, to compare its content.

    Args:
        conn: A library connection.

    Returns:
        The statements that rebuild it, except those of ``write_job``.
    """
    return [line for line in conn.iterdump() if "write_job" not in line]


def _jobs(conn: sqlite3.Connection) -> list[tuple[object, object]]:
    """List the write jobs.

    Args:
        conn: A library connection.

    Returns:
        ``(kind, status)`` per job, in request order.
    """
    rows = conn.execute("SELECT kind, status FROM write_job ORDER BY id").fetchall()
    return [(row[0], row[1]) for row in rows]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _questions(kodi: fakekodi.State) -> list[str]:
    """List the messages of every yes/no question asked so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "yesno"]


def _shown_text(kodi: fakekodi.State) -> list[str]:
    """Collect every text shown in dialogs and progress windows, and every log line.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The texts.
    """
    shown = [str(arg) for call in kodi.dialog_calls for arg in call.args.values()]
    shown += [update.message for record in kodi.progress for update in record.updates]
    return shown + [message for message, _ in kodi.log]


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


def _fail_on_second_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """Register a post-delete hook that fails the real deletion but not the dry run before it.

    The hook runs after the records are deleted inside the transaction, so a working rollback
    must undo them.

    Args:
        monkeypatch: pytest's monkeypatch fixture (restores the hook list).
    """
    monkeypatch.setattr(deletion, "_POST_DELETE", list(deletion._POST_DELETE))
    calls: list[int] = []

    def failing(conn: sqlite3.Connection, removed: Mapping[int, int]) -> list[Album]:
        """Pass in the dry run, then fail as a full disk would.

        Args:
            conn: The connection, in the deletion's transaction.
            removed: Removed members by album.

        Returns:
            No album.

        Raises:
            sqlite3.OperationalError: On the second call.
        """
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("database or disk is full")
        return []

    deletion.register_post_delete(failing)


# --- delete targets (PRD §7.4.1) -------------------------------------------------------------


def test_records_of_files_gone_from_disk_are_deleted_and_the_others_stay(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``a.jpg`` and ``sub/c.jpg`` were deleted from disk: their records go, ``b.jpg`` stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "sub" / "c.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == 2
    assert _records(library_db) == [(str(source.local_dir), "b.jpg")]


def test_records_below_a_folder_gone_from_disk_are_deleted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """A deleted folder cannot be listed while its root can: its records are invalid (PRD §7.9).

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    shutil.rmtree(source.local_dir / "sub")
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    root = str(source.local_dir)
    assert _records(library_db) == [(root, "a.jpg"), (root, "b.jpg")]


def test_folder_with_the_file_name_does_not_keep_the_record(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """A folder named ``a.jpg`` where the file was is not the file: the record goes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "a.jpg").mkdir()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    root = str(source.local_dir)
    assert _records(library_db) == [(root, "b.jpg"), (root, "sub/c.jpg")]


def test_korean_named_files_in_disk_spelling_are_kept(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """NFD Hangul names on disk are found as stored; only the deleted file's record goes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    korean = f"{YEOHAENG_NFD}/{GAJOK_NFD}.jpg"
    source = make_source({korean: jpeg_bytes(), "gone.jpg": jpeg_bytes()}, name="pics")
    scan([source.path])
    (source.local_dir / "gone.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == 1
    assert _records(library_db) == [(str(source.local_dir), korean)]


def test_records_of_a_source_no_longer_defined_are_deleted_although_their_files_exist(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Removing ``old`` from Kodi's Sources makes its records targets; ``pics`` keeps its own.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kept = _photos(make_source, jpeg_bytes)
    old = _photos(make_source, jpeg_bytes, name="old")
    _define_sources(kodi, kept.path)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    root = str(kept.local_dir)
    assert deleted == 3
    assert _records(library_db) == [(root, "a.jpg"), (root, "b.jpg"), (root, "sub/c.jpg")]
    assert (old.local_dir / "a.jpg").is_file()


def test_summary_counts_the_records_of_removed_sources_separately(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """One missing file and three records of a removed Source: 4 to delete, 3 of them orphaned.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kept = _photos(make_source, jpeg_bytes)
    _photos(make_source, jpeg_bytes, name="old")
    (kept.local_dir / "a.jpg").unlink()
    _define_sources(kodi, kept.path)
    kodi.script_dialog("yesno", False)

    clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 4 records[CR]Of these, from sources no longer in Kodi: 3 records"
    ]


def test_summary_without_removed_sources_has_no_orphan_line(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Only missing files: the summary is the record count alone.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", False)

    clean.clean_library()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records"]


def test_summary_shows_every_count_with_thousands_separators(kodi: fakekodi.State) -> None:
    """Every count of the summary is grouped by thousands, as the scan shows.

    Args:
        kodi: The fake Kodi state.
    """
    plan = CleanPlan(
        invalid=list(range(1, 11)),
        orphaned=list(range(100, 1_334)),
        empty_root=list(range(10_000, 12_000)),
        unreachable_sources=[],
        empty_root_sources=["/media/usb"],
        dry_run=DeletionPlan(4_744, [], []),
        excluded=list(range(20_000, 21_500)),
    )
    kodi.script_dialog("yesno", False)

    clean.confirm(plan)

    assert _questions(kodi) == [
        CONFIRM + "To remove: 4,744 records"
        "[CR]Of these, from sources no longer in Kodi: 1,234 records"
        "[CR]Of these, only because of exclusion patterns: 1,500 records"
        "[CR]Warning: these sources are empty, maybe not mounted."
        " Their 2,000 records are included: /media/usb"
    ]


# --- nested Sources (PRD §7.4.1, user decision 2026-11-12) --------------------------------------


def _nested(kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder) -> Source:
    """Scan ``pics`` with ``pics/trip`` a Source of its own: trip files get two records each.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The outer Source.
    """
    tree = {"trip/a.jpg": jpeg_bytes(), "trip/b.jpg": jpeg_bytes(), "d.jpg": jpeg_bytes()}
    source = make_source(tree, name="pics")
    _define_sources(kodi, source.path, f"{source.path}trip/")
    scan([source.path])
    return source


def test_removing_the_inner_source_deletes_only_its_records(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``pics/trip`` is no longer a Source: its two records go, the outer records of the files stay.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested(kodi, make_source, jpeg_bytes)
    root = str(source.local_dir)
    _define_sources(kodi, source.path)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == 2
    assert _records(library_db) == [(root, "d.jpg"), (root, "trip/a.jpg"), (root, "trip/b.jpg")]
    assert _questions(kodi) == [
        CONFIRM + "To remove: 2 records[CR]Of these, from sources no longer in Kodi: 2 records"
    ]


def test_member_of_the_deleted_inner_record_goes_although_the_outer_record_stays(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """A member points at one record: it is deleted with it, not moved to the outer record.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested(kodi, make_source, jpeg_bytes)
    root = str(source.local_dir)
    inner_a = _id(library_db, f"{root}/trip", "a.jpg")
    outer_a = _id(library_db, root, "trip/a.jpg")
    trip = _album(library_db, "Trip", ("picture_id", inner_a), ("picture_id", outer_a))
    _define_sources(kodi, source.path)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _members(library_db, trip) == [outer_a]


def test_file_registered_only_through_the_removed_inner_source_leaves_the_library(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Scanned while only ``pics/trip`` was a Source, ``a.jpg`` has no outer record: it is gone.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"trip/a.jpg": jpeg_bytes()}, name="pics")
    _define_sources(kodi, f"{source.path}trip/")
    scan([f"{source.path}trip/"])
    _define_sources(kodi, source.path)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _records(library_db) == []
    assert (source.local_dir / "trip" / "a.jpg").is_file()


def test_rescanning_the_outer_source_does_not_save_the_inner_records(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """A scan never moves a record to another Source, so clean still finds the inner records.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _nested(kodi, make_source, jpeg_bytes)
    root = str(source.local_dir)
    _define_sources(kodi, source.path)
    scan([source.path])
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == 2
    assert _records(library_db) == [(root, "d.jpg"), (root, "trip/a.jpg"), (root, "trip/b.jpg")]


# --- unreachable and empty roots (PRD §7.4.1) ---------------------------------------------------


def test_records_of_an_unreachable_source_are_not_judged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``far`` cannot be opened: even its deleted file keeps its record; ``pics`` is cleaned.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    far = _photos(make_source, jpeg_bytes, name="far")
    (near.local_dir / "a.jpg").unlink()
    (far.local_dir / "a.jpg").unlink()
    kodi.disconnect(far.path)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == 1
    assert [rel for root, rel in _records(library_db) if root == str(far.local_dir)] == [
        "a.jpg",
        "b.jpg",
        "sub/c.jpg",
    ]


def test_summary_names_unreachable_sources_without_credentials(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An inline-credential SMB Source that is off is named by its identity key.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    nas = make_source({"x.jpg": jpeg_bytes()}, kind="smb", credentials="inline", name="nas")
    scan([nas.path])
    (near.local_dir / "a.jpg").unlink()
    kodi.disconnect(nas.path)
    kodi.script_dialog("yesno", False)

    clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 1 records[CR]Files not checked, cannot be reached: smb://nas/nas"
    ]


def test_only_an_unreachable_source_is_reported_without_asking(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Nothing could be judged: no question, only a notice naming the Source and "Nothing to clean".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    far = _photos(make_source, jpeg_bytes, name="far")
    kodi.disconnect(far.path)
    shown = len(_notifications(kodi))
    bumps.clear()

    deleted = clean.clean_library()

    assert deleted == 0
    assert _questions(kodi) == []
    assert _notifications(kodi)[shown:] == [
        f"Files not checked, cannot be reached: {far.local_dir}",
        NOTHING,
    ]
    assert bumps == []
    assert len(_records(library_db)) == 3


def test_records_of_an_empty_root_are_deleted_after_the_warning_is_accepted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``usb`` lists nothing (not mounted): the summary warns, and accepting it deletes them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    usb = _photos(make_source, jpeg_bytes, name="usb")
    _empty(usb.local_dir)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 3 records[CR]Warning: these sources are empty, maybe not mounted."
        f" Their 3 records are included: {usb.local_dir}"
    ]
    assert deleted == 3
    assert [root for root, _ in _records(library_db)] == [str(near.local_dir)] * 3


def test_records_of_an_empty_root_stay_when_the_warning_is_declined(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Without the user's consent an empty root's records are never deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    usb = _photos(make_source, jpeg_bytes, name="usb")
    _empty(usb.local_dir)
    kodi.script_dialog("yesno", False)

    deleted = clean.clean_library()

    assert deleted == 0
    assert len(_records(library_db)) == 3


def test_root_holding_only_a_folder_is_not_an_empty_root(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """A root listing an (empty) subfolder is mounted: its missing files are ordinary targets.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"sub/c.jpg": jpeg_bytes()}, name="pics")
    scan([source.path])
    (source.local_dir / "sub" / "c.jpg").unlink()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records"]
    assert _records(library_db) == []


# --- the plan --------------------------------------------------------------------------------


def test_plan_sorts_the_targets_by_reason(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Missing file, removed Source, empty root and unreachable Source each land in their field.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    old = make_source({"o.jpg": jpeg_bytes()}, name="old")
    usb = make_source({"u.jpg": jpeg_bytes()}, name="usb")
    far = make_source({"f.jpg": jpeg_bytes()}, name="far")
    scan([near.path, old.path, usb.path, far.path])
    (near.local_dir / "b.jpg").unlink()
    _empty(usb.local_dir)
    _define_sources(kodi, near.path, usb.path, far.path)
    kodi.disconnect(far.path)
    ids = {
        name: _id(library_db, str(source.local_dir), rel)
        for name, source, rel in (("b", near, "b.jpg"), ("o", old, "o.jpg"), ("u", usb, "u.jpg"))
    }

    with ui.progress() as shown:
        plan = clean.plan_clean(library_db, shown)

    assert plan == CleanPlan(
        invalid=[ids["b"]],
        orphaned=[ids["o"]],
        empty_root=[ids["u"]],
        unreachable_sources=[str(far.local_dir)],
        empty_root_sources=[str(usb.local_dir)],
        dry_run=DeletionPlan(3, [], []),
    )


def _empty_root_with_album(
    kodi: fakekodi.State,
    conn: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> dict[str, int]:
    """Make ``pics/b.jpg`` gone, ``old`` removed and ``usb`` empty; album USB holds ``u.jpg``.

    "Delete empty albums" is on, so deleting ``u.jpg`` would delete USB too.

    Args:
        kodi: The fake Kodi state.
        conn: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The record IDs of ``b.jpg``, ``o.jpg`` and ``u.jpg`` by ``b``, ``o`` and ``u``, and the
        USB album's ID by ``album``.
    """
    near = _photos(make_source, jpeg_bytes)
    old = make_source({"o.jpg": jpeg_bytes()}, name="old")
    usb = make_source({"u.jpg": jpeg_bytes()}, name="usb")
    scan([old.path, usb.path])
    ids = {
        name: _id(conn, str(source.local_dir), rel)
        for name, source, rel in (("b", near, "b.jpg"), ("o", old, "o.jpg"), ("u", usb, "u.jpg"))
    }
    ids["album"] = _album(conn, "USB", ("picture_id", ids["u"]))
    (near.local_dir / "b.jpg").unlink()
    _empty(usb.local_dir)
    _define_sources(kodi, near.path, usb.path)
    kodi.settings["delete_empty_albums"] = True
    return ids


def test_plan_without_empty_roots_leaves_their_records_out_of_the_targets_and_the_dry_run(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The automatic update's plan: ``u.jpg`` and its album are not deleted; ``usb`` is named.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    ids = _empty_root_with_album(kodi, library_db, make_source, jpeg_bytes)
    usb = kodi.sources[2].local_dir

    with ui.background_progress() as shown:
        plan = clean.plan_clean(library_db, shown, delete_empty_roots=False)

    assert plan == CleanPlan(
        invalid=[ids["b"]],
        orphaned=[ids["o"]],
        empty_root=[],
        unreachable_sources=[],
        empty_root_sources=[str(usb)],
        dry_run=DeletionPlan(2, [], []),
    )


def test_plan_by_default_includes_the_empty_roots_and_what_deleting_them_does(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The manual clean's plan, unchanged: ``u.jpg`` is a target and USB would be deleted with it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    ids = _empty_root_with_album(kodi, library_db, make_source, jpeg_bytes)
    usb = kodi.sources[2].local_dir

    with ui.background_progress() as shown:
        plan = clean.plan_clean(library_db, shown)

    assert plan == CleanPlan(
        invalid=[ids["b"]],
        orphaned=[ids["o"]],
        empty_root=[ids["u"]],
        unreachable_sources=[],
        empty_root_sources=[str(usb)],
        dry_run=DeletionPlan(3, [], [Album(ids["album"], "USB")]),
    )


def test_plan_leaves_the_library_unchanged(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The summary's dry run deletes records, members and emptied albums, then rolls back.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    _album(library_db, "Trip", ("picture_id", _id(library_db, root, "a.jpg")))
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["delete_empty_albums"] = True
    before = list(library_db.iterdump())

    with ui.progress() as shown:
        plan = clean.plan_clean(library_db, shown)

    assert plan is not None
    assert plan.dry_run.albums_to_delete != []
    assert list(library_db.iterdump()) == before
    assert not library_db.in_transaction


# --- records matching the exclusion patterns (PRD §7.4.1, user decision 2026-12-24) --------------

A, B, C = "a.jpg", "b.jpg", "sub/c.jpg"


@pytest.mark.parametrize(
    ("changed", "kept"),
    [
        pytest.param({"exclude_file_globs": "b.jpg"}, [A, C], id="file-name"),
        pytest.param({"exclude_file_globs": "sub/*"}, [A, B], id="file-path"),
        pytest.param({"exclude_file_globs": "/c.jpg"}, [A, B, C], id="file-anchored-elsewhere"),
        pytest.param({"exclude_path_globs": "sub"}, [A, B], id="folder"),
        pytest.param({"exclude_path_globs": "b.jpg"}, [A, B, C], id="folder-glob-on-a-file"),
        pytest.param({"exclude_file_globs": "B.JPG"}, [A, C], id="case-ignored-by-default"),
        pytest.param(
            {
                "exclude_file_globs": "B.JPG",
                "exclude_path_globs": "SUB",
                "exclude_case_sensitive": True,
            },
            [A, B, C],
            id="case-sensitive",
        ),
        pytest.param({"exclude_file_globs": ""}, [A, B, C], id="no-pattern"),
        pytest.param({"exclude_file_globs": "[abc|b.jpg"}, [A, C], id="invalid-one-ignored"),
    ],
)
def test_records_matching_the_exclusion_patterns_are_deleted(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    changed: dict[str, bool | int | str],
    kept: list[str],
) -> None:
    """The files are all on disk and registered before the patterns are set, as the scan matches.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        changed: The exclusion settings changed after the scan.
        kept: The records that stay.
    """
    source = _photos(make_source, jpeg_bytes)
    before = _tree_state(source.local_dir)
    kodi.settings.update(changed)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert [rel for _, rel in _records(library_db)] == kept
    assert deleted == 3 - len(kept)
    assert _tree_state(source.local_dir) == before


@pytest.mark.parametrize(
    "changed", [{"exclude_file_globs": "가족.*"}, {"exclude_path_globs": "여행"}]
)
def test_korean_patterns_match_records_in_disk_spelling(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    changed: dict[str, bool | int | str],
) -> None:
    """A typed (NFC) pattern matches the NFD name or folder stored in the record.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        changed: The exclusion setting changed after the scan.
    """
    korean = f"{YEOHAENG_NFD}/{GAJOK_NFD}.jpg"
    source = make_source({korean: jpeg_bytes(), "a.jpg": jpeg_bytes()}, name="pics")
    scan([source.path])
    kodi.settings.update(changed)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _records(library_db) == [(str(source.local_dir), "a.jpg")]


@pytest.mark.parametrize(
    ("pattern", "gone"),
    [
        pytest.param("trip/a.jpg", ("", "trip/a.jpg"), id="outer-record"),
        pytest.param("/a.jpg", ("/trip", "a.jpg"), id="inner-record"),
    ],
)
def test_pattern_is_matched_below_each_records_own_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    pattern: str,
    gone: tuple[str, str],
) -> None:
    """Of the two records of ``trip/a.jpg`` only that of the Source the pattern fits goes.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        pattern: The ``exclude_file_globs`` setting.
        gone: The deleted record: its Source root below ``pics``, and its relative path.
    """
    source = _nested(kodi, make_source, jpeg_bytes)
    root = str(source.local_dir)
    before = _records(library_db)
    kodi.settings["exclude_file_globs"] = pattern
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert set(before) - set(_records(library_db)) == {(root + gone[0], gone[1])}


def test_summary_counts_the_records_only_the_patterns_delete(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """All three match, ``a.jpg`` is also gone from disk: 3 to delete, 2 only by the pattern.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["exclude_file_globs"] = "*.jpg"
    kodi.script_dialog("yesno", False)

    deleted = clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 3 records[CR]Of these, only because of exclusion patterns: 2 records"
    ]
    assert (deleted, len(_records(library_db))) == (0, 3)


def test_plan_lists_a_matching_record_once_under_its_first_reason(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Every record matches: the gone, orphaned and empty-root ones keep their own reason.

    The unreachable Source's record needs no disk to match, so it is a target too.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    near = _photos(make_source, jpeg_bytes)
    old = make_source({"o.jpg": jpeg_bytes()}, name="old")
    usb = make_source({"u.jpg": jpeg_bytes()}, name="usb")
    far = make_source({"f.jpg": jpeg_bytes()}, name="far")
    scan([old.path, usb.path, far.path])
    (near.local_dir / "b.jpg").unlink()
    _empty(usb.local_dir)
    _define_sources(kodi, near.path, usb.path, far.path)
    kodi.disconnect(far.path)
    kodi.settings["exclude_file_globs"] = "*.jpg"
    near_root = str(near.local_dir)

    with ui.progress() as shown:
        plan = clean.plan_clean(library_db, shown)

    assert plan == CleanPlan(
        invalid=[_id(library_db, near_root, "b.jpg")],
        orphaned=[_id(library_db, str(old.local_dir), "o.jpg")],
        empty_root=[_id(library_db, str(usb.local_dir), "u.jpg")],
        unreachable_sources=[str(far.local_dir)],
        empty_root_sources=[str(usb.local_dir)],
        dry_run=DeletionPlan(6, [], []),
        excluded=[
            _id(library_db, near_root, "a.jpg"),
            _id(library_db, near_root, "sub/c.jpg"),
            _id(library_db, str(far.local_dir), "f.jpg"),
        ],
    )


def test_matching_record_of_an_unreachable_source_is_deleted_and_the_others_stay(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """``far`` is off: ``b.jpg`` matches and goes, and the summary says its files were not checked.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    far = _photos(make_source, jpeg_bytes, name="far")
    kodi.disconnect(far.path)
    kodi.settings["exclude_file_globs"] = "b.jpg"
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    root = str(far.local_dir)
    assert _records(library_db) == [(root, "a.jpg"), (root, "sub/c.jpg")]
    assert _questions(kodi) == [
        CONFIRM + "To remove: 1 records[CR]Of these, only because of exclusion patterns: 1 records"
        f"[CR]Files not checked, cannot be reached: {root}"
    ]


def test_summary_names_the_album_deleted_with_its_only_matching_picture(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """The dry run includes the matching records: Trip holds only ``b.jpg`` and goes with it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    b_id = _id(library_db, str(source.local_dir), "b.jpg")
    _album(library_db, "Trip", ("picture_id", b_id))
    kodi.settings["delete_empty_albums"] = True
    kodi.settings["exclude_file_globs"] = "b.jpg"
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 1 records[CR]Albums to be deleted: Trip"
        "[CR]Of these, only because of exclusion patterns: 1 records"
    ]
    assert _user_albums(library_db) == []


def test_invalid_patterns_are_named_in_a_log_warning(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Both settings' invalid patterns are logged as written; nothing is deleted for them.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    _photos(make_source, jpeg_bytes)
    kodi.settings["exclude_file_globs"] = "[abc"
    kodi.settings["exclude_path_globs"] = "사진["
    kodi.log.clear()

    deleted = clean.clean_library()

    warnings = [message for message, level in kodi.log if level == xbmc.LOGWARNING]
    assert deleted == 0
    assert warnings == [
        "[script.picturelib] clean: invalid exclusion patterns ignored: [abc | 사진["
    ]


def test_exclusion_paths_and_the_video_setting_delete_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Only the glob patterns make targets: an excluded path and a registered video stay.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes(), "clip.mp4": b"clip"}, name="pics")
    scan([source.path])
    root = str(source.local_dir)
    with db.transaction(library_db):
        exclusion_paths.add(library_db, f"{root}/a.jpg", "file")
    kodi.settings["scan_exclude_videos"] = True

    deleted = clean.clean_library()

    assert deleted == 0
    assert _records(library_db) == [(root, "a.jpg"), (root, "clip.mp4")]


# --- the summary's albums (PRD §7.4.2, FR-019) ---------------------------------------------------


def test_summary_names_the_standard_albums_that_lose_members(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Trip holds ``a.jpg`` (gone) and ``b.jpg``; Home holds only ``b.jpg`` and is not named.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    root = str(source.local_dir)
    a_id, b_id = _id(library_db, root, "a.jpg"), _id(library_db, root, "b.jpg")
    _album(library_db, "Trip", ("picture_id", a_id), ("picture_id", b_id))
    _album(library_db, "Home", ("picture_id", b_id))
    (source.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", False)

    clean.clean_library()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records[CR]Albums losing members: Trip"]


def _cascade(conn: sqlite3.Connection, root: str) -> None:
    """Make Trip hold only ``a.jpg`` and Parent hold only Trip; Home holds ``b.jpg``.

    Args:
        conn: A library connection.
        root: The Source root holding the pictures.
    """
    trip = _album(conn, "Trip", ("picture_id", _id(conn, root, "a.jpg")))
    _album(conn, "Parent", ("member_album_id", trip))
    _album(conn, "Home", ("picture_id", _id(conn, root, "b.jpg")))


def test_summary_names_cascading_album_deletions_when_the_setting_is_on(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """With "Delete empty albums" on, Trip empties and so does Parent: both listed and deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    _cascade(library_db, str(source.local_dir))
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _questions(kodi) == [
        CONFIRM + "To remove: 1 records[CR]Albums to be deleted: Parent, Trip"
    ]
    assert _user_albums(library_db) == ["Home"]


def test_summary_names_no_album_deletion_when_the_setting_is_off(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Setting off: Trip only loses its member; every album stays.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    _cascade(library_db, str(source.local_dir))
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["delete_empty_albums"] = False
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records[CR]Albums losing members: Trip"]
    assert _user_albums(library_db) == ["Home", "Parent", "Trip"]


def test_clean_keeps_albums_with_members_or_conditions_but_no_result(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Nowhere matches no record, Holder holds only Nowhere: with the setting on, both stay.

    Neither is empty (PRD §7.5, T258): Nowhere has a condition and Holder a member, although
    both results are 0. The summary names no album to delete.

    Catches: the clean's cascade judging albums by their result count.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    nowhere = smart_album(
        library_db, "Nowhere", smart_query({"folder": [Condition("last_folder", "eq", "없음")]})
    )
    (nowhere_id,) = library_db.execute(
        "SELECT id FROM album WHERE public_id = ?", (nowhere,)
    ).fetchone()
    _album(library_db, "Holder", ("member_album_id", nowhere_id))
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["delete_empty_albums"] = True
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _questions(kodi) == [CONFIRM + "To remove: 1 records"]
    assert _user_albums(library_db) == ["Holder", "Nowhere"]


# --- confirmation, result and write job (research R3 item 6) ------------------------------------


def test_declined_clean_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """No: records, members and albums stay, no version change and no result notification.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = _photos(make_source, jpeg_bytes)
    _cascade(library_db, str(source.local_dir))
    (source.local_dir / "a.jpg").unlink()
    kodi.settings["delete_empty_albums"] = True
    before = _content(library_db)
    shown = len(_notifications(kodi))
    bumps.clear()
    kodi.script_dialog("yesno", False)

    deleted = clean.clean_library()

    assert deleted == 0
    assert _content(library_db) == before
    assert (bumps, _notifications(kodi)[shown:]) == ([], [])


def test_accepted_clean_notifies_the_deleted_record_count(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The result notification counts records.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "b.jpg").unlink()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _notifications(kodi)[-1] == "Library cleaned: deleted 2 records"


def _abort_while_asked(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> None:
    """Make Kodi send its abort signal (``raise_abort``) while the question is open.

    Kodi closes its dialogs as it shuts down; the question then returns as scripted.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    real = xbmcgui.Dialog.yesno

    def aborting(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
        """Start shutting down, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        kodi.raise_abort()
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", aborting)


@pytest.mark.parametrize(("shutting_down", "expected"), [(False, 1), (True, 0)])
def test_yes_given_while_kodi_shuts_down_deletes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    shutting_down: bool,
    expected: int,
) -> None:
    """Kodi closing the question returns "yes" unasked (Tier 2): that is no consent (PRD §7.4.3).

    The same "yes" without the shutdown deletes, so the guard is not an "always no".

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        shutting_down: Whether Kodi starts shutting down while the question is open.
        expected: The records deleted.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    if shutting_down:
        _abort_while_asked(monkeypatch, kodi)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == expected
    assert len(_records(library_db)) == 3 - expected


def test_clean_changes_the_library_version_exactly_once(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder, bumps: list[str]
) -> None:
    """A clean that deleted records signals one library change; the property holds it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    bumps.clear()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert len(bumps) == 1
    assert session.get_home_property(LIBRARY_VERSION) == bumps[0]


def test_clean_library_with_nothing_to_delete_asks_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Every file is there: no question, "Nothing to clean." and no version change.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    _photos(make_source, jpeg_bytes)
    before = _content(library_db)
    bumps.clear()

    deleted = clean.clean_library()

    assert deleted == 0
    assert _questions(kodi) == []
    assert _notifications(kodi)[-1] == NOTHING
    assert (bumps, _content(library_db)) == ([], before)


def test_confirmation_never_closes_by_itself(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The user started the clean: the question waits for an answer, "No" focused.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", False)

    clean.clean_library()

    (call,) = [c for c in kodi.dialog_calls if c.method == "yesno"]
    assert (call.args["autoclose"], call.args["defaultbutton"]) == (0, xbmcgui.DLG_YESNO_NO_BTN)


def test_check_confirmation_and_deletion_run_inside_one_clean_job(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While the question is open its ``clean`` job runs; it is the only job added.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    scanned = _jobs(library_db)
    seen: list[list[tuple[object, object]]] = []
    real = xbmcgui.Dialog.yesno

    def observing(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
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

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", observing)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert seen == [[*scanned, ("clean", "running")]]
    assert _jobs(library_db) == [*scanned, ("clean", "succeeded")]


def test_another_write_waits_while_the_confirmation_is_open(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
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
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    ran: list[str] = []
    real = xbmcgui.Dialog.yesno

    def with_second_writer(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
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

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", with_second_writer)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert ran == []
    assert [record.heading for record in kodi.progress][-2] == "Waiting"
    assert _jobs(library_db)[-2:] == [("clean", "succeeded"), ("album_edit", "cancelled")]


def test_failure_during_the_deletion_rolls_everything_back(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
    bumps: list[str],
) -> None:
    """An error after the records were deleted in the transaction undoes the whole deletion.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
        bumps: The library version changes.
    """
    source = _photos(make_source, jpeg_bytes)
    _album(library_db, "Trip", ("picture_id", _id(library_db, str(source.local_dir), "a.jpg")))
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "b.jpg").unlink()
    before = _content(library_db)
    bumps.clear()
    _fail_on_second_call(monkeypatch)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted is None
    assert _content(library_db) == before
    assert _jobs(library_db)[-1] == ("clean", "failed")
    assert bumps == []


def test_job_end_status_commits_with_the_deletion(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deletion and ``succeeded`` commit together (research R3), whatever fails after them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    real = xbmcgui.DialogProgressBG.update

    def failing_at_the_end(
        self: xbmcgui.DialogProgressBG, percent: int = 0, heading: str = "", message: str = ""
    ) -> None:
        """Fail the deletion stage's final update, which comes after the commit.

        Args:
            self: The dialog.
            percent: The percentage.
            heading: The title.
            message: The text.

        Raises:
            RuntimeError: For the final update of the deletion stage.
        """
        if heading == "PictureLib: Deleting" and percent == 100:
            raise RuntimeError("dialog gone")
        real(self, percent, heading, message)

    monkeypatch.setattr(xbmcgui.DialogProgressBG, "update", failing_at_the_end)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    root = str(source.local_dir)
    assert _records(library_db) == [(root, "b.jpg"), (root, "sub/c.jpg")]
    assert _jobs(library_db)[-1] == ("clean", "succeeded")


def test_clean_waiting_behind_another_job_that_the_user_cancels_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Cancelled in the "Waiting" window: no check runs, nothing is asked, the job is cancelled.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    before = _content(library_db)
    kodi.cancel_progress_when = lambda updates: True

    def clean_while_running(job: writer.WriteJob) -> int | None:
        """Request a clean while this job runs.

        Args:
            job: The running job.

        Returns:
            What the clean returned.
        """
        return clean.clean_library()

    outcome = writer.run_write_job("album_edit", ALBUM_EDIT, clean_while_running)

    assert outcome is None
    assert _questions(kodi) == []
    assert _content(library_db) == before
    assert _jobs(library_db)[-2:] == [("album_edit", "succeeded"), ("clean", "cancelled")]


# --- files, credentials ------------------------------------------------------------------------


def test_clean_never_changes_the_original_files(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """SC-004: every remaining file and folder keeps its size and modification time.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    kept = _photos(make_source, jpeg_bytes)
    old = _photos(make_source, jpeg_bytes, name="old")
    (kept.local_dir / "a.jpg").unlink()
    _define_sources(kodi, kept.path)
    before = (_tree_state(kept.local_dir), _tree_state(old.local_dir))
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert (_tree_state(kept.local_dir), _tree_state(old.local_dir)) == before


def test_smb_source_is_checked_through_its_credentials_and_never_shows_them(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """An inline-credential share is listed with its credentials; no text shows or logs them.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    nas = make_source(
        {"a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, kind="smb", credentials="inline"
    )
    scan([nas.path])
    (nas.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert deleted == 1
    assert _records(library_db) == [("smb://nas/pics1", "b.jpg")]
    assert [text for text in _shown_text(kodi) if "user:pw" in text] == []


# --- progress and cancel (research R15) ----------------------------------------------------------


def _is_clean_stage(record: fakekodi.ProgressRecord) -> bool:
    """Tell whether a progress dialog shows a stage of Clean library.

    Args:
        record: The dialog's record.

    Returns:
        Whether it is the validity stage (a modal dialog whose text starts with the stage name)
        or the deletion stage (a dialog whose heading is ``PictureLib: Deleting``).
    """
    if not record.updates:
        return False
    first = record.updates[0]
    return first.message.startswith("Checking validity") or first.heading == "PictureLib: Deleting"


def _clean_dialogs(kodi: fakekodi.State) -> list[list[ProgressUpdate]]:
    """List the updates of the progress dialogs opened after the setup's scans.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The updates of each clean dialog, in creation order.
    """
    return [record.updates for record in kodi.progress if _is_clean_stage(record)]


def test_validity_check_counts_the_folders_checked_of_the_folders_with_pictures(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Two folders hold pictures (``pics`` and ``sub``); ``empty`` holds none and is not counted.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "empty").mkdir()
    (source.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", False)

    clean.clean_library()

    assert _clean_dialogs(kodi) == [
        [
            ProgressUpdate(0, "PictureLib", "Checking validity\n0 / 2 folders"),
            ProgressUpdate(50, "PictureLib", "Checking validity\n1 / 2 folders - pics"),
            ProgressUpdate(100, "PictureLib", "Checking validity\n2 / 2 folders - sub"),
        ]
    ]


def test_deletion_counts_the_deleted_records_of_the_targets(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The deletion stage starts at 0 of the targets and reaches them all after the commit.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "b.jpg").unlink()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _clean_dialogs(kodi)[1] == [
        ProgressUpdate(0, "PictureLib: Deleting", "0 / 2 records"),
        ProgressUpdate(100, "PictureLib: Deleting", "2 / 2 records"),
    ]


def test_progress_dialogs_are_closed_before_the_question_and_at_the_end(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The validity dialog is closed while the question is open; the deletion dialog at the end.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    open_while_asked: list[int] = []
    real = xbmcgui.Dialog.yesno

    def observing(self: xbmcgui.Dialog, *args: object, **kwargs: object) -> bool:
        """Count the open progress dialogs, then answer as scripted.

        Args:
            self: The dialog.
            *args: The dialog's arguments.
            **kwargs: The dialog's keyword arguments.

        Returns:
            The scripted answer.
        """
        open_while_asked.append(sum(not record.closed for record in kodi.progress))
        return real(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(xbmcgui.Dialog, "yesno", observing)
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert open_while_asked == [0]
    assert [record.closed for record in kodi.progress] == [True] * len(kodi.progress)


def _cancel_after_first_folder(updates: Sequence[ProgressUpdate]) -> bool:
    """Cancel a validity check once its first folder is counted.

    Args:
        updates: The dialog's updates so far.

    Returns:
        Whether the user has pressed cancel.
    """
    return any(update.message.startswith("Checking validity\n1 /") for update in updates)


def test_cancel_during_the_validity_check_changes_nothing(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    bumps: list[str],
) -> None:
    """Cancelled after the first folder: no further folder, no question, no change, no bump.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        bumps: The library version changes.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "sub" / "c.jpg").unlink()
    before = _content(library_db)
    bumps.clear()
    kodi.cancel_progress_when = _cancel_after_first_folder

    deleted = clean.clean_library()

    assert deleted == 0
    assert _clean_dialogs(kodi)[0][-1].message == "Checking validity\n1 / 2 folders - pics"
    assert _questions(kodi) == []
    assert (_content(library_db), bumps) == (before, [])


def _abort_after_first_folder(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> None:
    """Send Kodi's abort signal (``raise_abort``) once the validity check counts its first folder.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.
    """
    real = xbmcgui.DialogProgress.update

    def aborting(self: xbmcgui.DialogProgress, percent: int, message: str = "") -> None:
        """Show the update; Kodi starts shutting down after the first folder.

        Args:
            self: The dialog.
            percent: The percentage.
            message: The text.
        """
        real(self, percent, message)
        if message.startswith("Checking validity\n1 /"):
            kodi.raise_abort()

    monkeypatch.setattr(xbmcgui.DialogProgress, "update", aborting)


def test_kodi_shutting_down_during_the_validity_check_stops_it_as_a_cancel_does(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kodi's abort after the first folder: no further folder, no question, nothing deleted.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    (source.local_dir / "sub" / "c.jpg").unlink()
    before = _content(library_db)
    _abort_after_first_folder(monkeypatch, kodi)

    deleted = clean.clean_library()

    assert deleted == 0
    assert _clean_dialogs(kodi)[0][-1].message == "Checking validity\n1 / 2 folders - pics"
    assert _questions(kodi) == []
    assert _content(library_db) == before


def test_deletion_stage_has_no_cancel_button(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The check is a cancelable modal dialog; the deletion, which cannot stop, is a background one.

    Kodi's Python ``DialogProgress`` cannot hide its cancel button, so showing the deletion there
    would offer a button that does nothing (user decision 2026-11-19).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _photos(make_source, jpeg_bytes)
    (source.local_dir / "a.jpg").unlink()
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert [record.kind for record in kodi.progress if _is_clean_stage(record)] == [
        "modal",
        "background",
    ]
