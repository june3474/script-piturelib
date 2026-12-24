"""Clean never judges records at or below a restricted root (T246, decision 2026-12-04).

Kodi refuses to list a folder of a locked or unshared Source (``RemoteAccessAllowed``). Clean used
to read that refusal as "the folder is gone" whenever the records' own root listed: an open outer
Source's records of the files inside a locked nested Source were proposed for deletion, and the
automatic update deleted them without a question when confirmation was off. Now such records are
simply not judged; a restricted root that cannot be listed is still reported unreachable, and
records of a Source removed from ``sources.xml`` are still orphaned.

Driven through ``clean.clean_library`` and ``autoupdate.run`` against the fake Kodi, after a real
scan. Each test names the break it catches; expected values are hand-written.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

import fakekodi
import pytest
from fakekodi import Source, SourceEntry
from picturelib.kodi import ui
from picturelib.library import autoupdate, clean
from picturelib.library.scan import scan

# Registers "delete empty albums" with the deletion, as every entry point's imports do.
import picturelib.library.albums  # noqa: F401  # isort: skip

NOTHING = "Nothing to clean."
JpegBuilder = Callable[..., bytes]


def _records(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """List every record by owning Source.

    Args:
        conn: A library connection.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    rows = conn.execute("SELECT source_root, rel_path FROM picture ORDER BY 1, 2").fetchall()
    return [(str(root), str(rel)) for root, rel in rows]


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of the notifications shown.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [str(c.args["message"]) for c in kodi.dialog_calls if c.method == "notification"]


def _nested(kodi: fakekodi.State, jpeg_bytes: JpegBuilder, trip: SourceEntry) -> Source:
    """Scan ``pics`` with ``pics/trip`` a Source of its own, then restrict ``trip``.

    ``trip`` is open while the scan runs (Kodi would refuse to list it otherwise), so both
    Sources own a record of ``trip/a.jpg`` and ``trip/b.jpg``; ``d.jpg`` has one record.

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.
        trip: The inner Source's entry as it is after the scan; its path is set here.

    Returns:
        The outer Source.
    """
    tree = {"trip/a.jpg": jpeg_bytes(), "trip/b.jpg": jpeg_bytes(), "d.jpg": jpeg_bytes()}
    outer = kodi.add_source(tree, name="pics")
    inner = trip._replace(paths=(f"{outer.path}trip/",))
    opened = inner._replace(lockmode=False, allowsharing="true")
    kodi.write_sources(SourceEntry("pics", (outer.path,)), opened)
    scan([outer.path])
    kodi.write_sources(SourceEntry("pics", (outer.path,)), inner)
    kodi.dialog_calls.clear()
    return outer


def _all_records(outer: Source) -> list[tuple[str, str]]:
    """Give the records the scan of :func:`_nested` made.

    Args:
        outer: The outer Source.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    root = str(outer.local_dir)
    return [
        (root, "d.jpg"),
        (root, "trip/a.jpg"),
        (root, "trip/b.jpg"),
        (f"{root}/trip", "a.jpg"),
        (f"{root}/trip", "b.jpg"),
    ]


RESTRICTED_TRIPS = [
    pytest.param(SourceEntry("trip", (), lockmode=True), id="locked"),
    pytest.param(SourceEntry("trip", (), allowsharing="false"), id="unshared"),
]


@pytest.mark.parametrize("trip", RESTRICTED_TRIPS)
def test_clean_does_not_judge_outer_records_inside_a_restricted_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    trip: SourceEntry,
) -> None:
    """Breaks if Kodi's refusal to list ``trip/`` is read as its files being gone.

    The restricted root itself cannot be listed, so it is named unreachable, as before T246.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        trip: The restricted inner Source.
    """
    outer = _nested(kodi, jpeg_bytes, trip)

    deleted = clean.clean_library()

    assert (deleted, _records(library_db)) == (0, _all_records(outer))
    assert _notifications(kodi) == [
        f"Files not checked, cannot be reached: {outer.local_dir}/trip",
        NOTHING,
    ]


def test_clean_deletes_matching_records_inside_a_restricted_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if a pattern skips records the disk check cannot judge: matching needs no listing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    outer = _nested(kodi, jpeg_bytes, SourceEntry("trip", (), lockmode=True))
    root = str(outer.local_dir)
    kodi.settings["exclude_file_globs"] = "a.jpg"
    kodi.script_dialog("yesno", True)

    clean.clean_library()

    assert _records(library_db) == [
        (root, "d.jpg"),
        (root, "trip/b.jpg"),
        (f"{root}/trip", "b.jpg"),
    ]


def test_clean_still_deletes_a_file_gone_outside_the_restricted_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if the outer Source's other records stop being judged too.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    outer = _nested(kodi, jpeg_bytes, SourceEntry("trip", (), lockmode=True))
    (outer.local_dir / "d.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert (deleted, _records(library_db)) == (1, _all_records(outer)[1:])


def test_clean_judges_a_lockmode_source_the_user_unlocked(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if a ``<lockmode>`` alone stops the judging: an unlocked Source lists as usual.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    outer = _nested(kodi, jpeg_bytes, SourceEntry("trip", (), lockmode=True))
    kodi.unlocked_sources.add("trip")
    (outer.local_dir / "trip" / "a.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    root = str(outer.local_dir)
    assert (deleted, _records(library_db)) == (
        2,
        [(root, "d.jpg"), (root, "trip/b.jpg"), (f"{root}/trip", "b.jpg")],
    )


def test_clean_does_not_judge_a_lockmode_source_when_kodi_cannot_say(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Fail closed: breaks if a failed ``Files.GetSources`` lets Clean judge a lockmode Source.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    outer = _nested(kodi, jpeg_bytes, SourceEntry("trip", (), lockmode=True))
    kodi.unlocked_sources.add("trip")
    kodi.jsonrpc_errors.add("Files.GetSources")
    (outer.local_dir / "trip" / "a.jpg").unlink()

    deleted = clean.clean_library()

    assert (deleted, _records(library_db)) == (0, _all_records(outer))


def test_records_of_a_removed_source_are_still_orphaned(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if the restriction rule keeps the records of a Source gone from ``sources.xml``.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    outer = _nested(kodi, jpeg_bytes, SourceEntry("trip", (), allowsharing="false"))
    kodi.write_sources(SourceEntry("pics", (outer.path,), allowsharing="false"))
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert (deleted, _records(library_db)) == (2, _all_records(outer)[:3])


def test_automatic_update_deletes_nothing_inside_a_locked_nested_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if the update, with "confirm before deleting" off, deletes the outer records.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    outer = _nested(kodi, jpeg_bytes, SourceEntry("trip", (), lockmode=True))
    kodi.settings["autoupdate"] = True
    kodi.settings["autoupdate_confirm_delete"] = False

    deleted = autoupdate.run()

    assert (deleted, _records(library_db)) == (0, _all_records(outer))


# --- an open Source nested in the restricted one (decision 2026-12-05) -----------------------

THREE_LEVELS = (
    "open/a.jpg",
    "Trip/b.jpg",
    "Trip/mid/m.jpg",
    "Trip/mid/Public/c.jpg",
    "Trip/mid/Public/d.jpg",
)


def _three_levels(kodi: fakekodi.State, jpeg_bytes: JpegBuilder) -> str:
    """Scan ``pics`` with ``Trip`` and ``Trip/mid/Public`` Sources of their own; lock ``Trip``.

    Every Source is open while the scan runs, so each owns a record of every file below it.

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.

    Returns:
        The folder of ``pics`` (its identity key).
    """
    outer = kodi.add_source({rel: jpeg_bytes() for rel in THREE_LEVELS}, name="pics")
    root = str(outer.local_dir)
    public = SourceEntry("Public", (f"{root}/Trip/mid/Public/",))
    trip = SourceEntry("Trip", (f"{root}/Trip/",), lockmode=True)
    kodi.unlocked_sources.add("Trip")
    kodi.write_sources(SourceEntry("pics", (outer.path,)), trip, public)
    scan([outer.path])
    kodi.unlocked_sources.discard("Trip")
    kodi.dialog_calls.clear()
    return root


def _three_level_records(root: str) -> list[tuple[str, str]]:
    """Give the records :func:`_three_levels` makes.

    Args:
        root: The folder of ``pics``.

    Returns:
        ``(source_root, rel_path)`` per record, sorted.
    """
    return [
        (root, "Trip/b.jpg"),
        (root, "Trip/mid/Public/c.jpg"),
        (root, "Trip/mid/Public/d.jpg"),
        (root, "Trip/mid/m.jpg"),
        (root, "open/a.jpg"),
        (f"{root}/Trip", "b.jpg"),
        (f"{root}/Trip", "mid/Public/c.jpg"),
        (f"{root}/Trip", "mid/Public/d.jpg"),
        (f"{root}/Trip", "mid/m.jpg"),
        (f"{root}/Trip/mid/Public", "c.jpg"),
        (f"{root}/Trip/mid/Public", "d.jpg"),
    ]


def test_clean_judges_the_open_owners_records_inside_an_open_nested_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if ``Public``'s folder is not judged, or ``Trip``'s own record in it is.

    Kodi lists ``Public``'s folder (the deepest Source decides), so the records of the open
    owners of the deleted ``c.jpg`` go; ``Trip``'s record of it waits until ``Trip`` is open.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _three_levels(kodi, jpeg_bytes)
    Path(root, "Trip/mid/Public/c.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    kept = [r for r in _three_level_records(root) if r[0] == f"{root}/Trip" or "c.jpg" not in r[1]]
    assert (deleted, _records(library_db)) == (2, kept)


def test_clean_does_not_judge_the_restricted_part_around_an_open_nested_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if ``Trip``'s own folders (``Trip``, ``mid``) are judged once ``Public`` is open.

    Kodi refuses to list them, so judging them would delete the records of files that exist.
    ``Trip`` itself is still named unreachable.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _three_levels(kodi, jpeg_bytes)

    deleted = clean.clean_library()

    assert (deleted, _records(library_db)) == (0, _three_level_records(root))
    assert _notifications(kodi) == [f"Files not checked, cannot be reached: {root}/Trip", NOTHING]


def test_automatic_update_deletes_only_open_owners_records_of_a_gone_file(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if the update, confirmation off, deletes a record of a file that exists.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _three_levels(kodi, jpeg_bytes)
    Path(root, "Trip/mid/Public/c.jpg").unlink()
    kodi.settings["autoupdate"] = True
    kodi.settings["autoupdate_confirm_delete"] = False

    deleted = autoupdate.run()

    kept = [r for r in _three_level_records(root) if r[0] == f"{root}/Trip" or "c.jpg" not in r[1]]
    assert (deleted, _records(library_db)) == (2, kept)


def test_clean_never_judges_the_restricted_owners_records_even_where_kodi_lists_them(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if ``Trip``'s own record of the deleted ``c.jpg`` is judged through its root.

    ``Trip`` is also defined, open, by a ``<source>`` before the locked one: Kodi takes the first
    of equal matches (``CUtil::GetMatchingSource``) and lists ``Trip``'s root, but the root stays
    restricted for the add-on, so its access root is used for nothing but that root listing.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _three_levels(kodi, jpeg_bytes)
    kodi.write_sources(
        SourceEntry("pics", (f"{root}/",)),
        SourceEntry("Trip open", (f"{root}/Trip/",)),
        SourceEntry("Trip", (f"{root}/Trip/",), lockmode=True),
        SourceEntry("Public", (f"{root}/Trip/mid/Public/",)),
    )
    Path(root, "Trip/mid/Public/c.jpg").unlink()
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    kept = [r for r in _three_level_records(root) if r[0] == f"{root}/Trip" or "c.jpg" not in r[1]]
    assert (deleted, _records(library_db)) == (2, kept)


# --- a restricted Source matching the folder without ASCII case (T250) -----------------------
#
# Kodi picks the Source deciding a folder with StringUtils::StartsWithNoCase (only A-Z folded), so
# a restricted ``photos/private`` closes the real folder ``Photos/Private`` of an open ``Photos``.


def _scan_open(kodi: fakekodi.State, jpeg_bytes: JpegBuilder, name: str, rels: list[str]) -> str:
    """Scan one open Source holding these files.

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.
        name: The Source name, also its folder name below ``sources/``.
        rels: The files, relative to the Source folder.

    Returns:
        The Source folder (its identity key).
    """
    source = kodi.add_source({rel: jpeg_bytes() for rel in rels}, name=name)
    scan([source.path])
    kodi.dialog_calls.clear()
    return str(source.local_dir)


def _ids(conn: sqlite3.Connection, root: str) -> dict[str, int]:
    """Map the relative paths of a Source's records to their IDs.

    Args:
        conn: A library connection.
        root: The owning Source root.

    Returns:
        ``{rel_path: id}``.
    """
    rows = conn.execute("SELECT rel_path, id FROM picture WHERE source_root = ?", (root,))
    return {str(rel): int(record_id) for rel, record_id in rows}


def _plan_for_the_update(conn: sqlite3.Connection) -> clean.CleanPlan:
    """Make the plan the automatic update makes: empty roots left out.

    Args:
        conn: A library connection.

    Returns:
        The plan.
    """
    with ui.background_progress() as shown:
        plan = clean.plan_clean(conn, shown, delete_empty_roots=False)
    assert plan is not None
    return plan


CASE_FILES = ["Private/a.jpg", "Private/b.jpg", "d.jpg", "e.jpg"]


def _case_differing(kodi: fakekodi.State, jpeg_bytes: JpegBuilder, restriction: SourceEntry) -> str:
    """Scan an open ``Photos``, then add a restricted ``photos/private``, and delete ``d.jpg``.

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.
        restriction: The restricted Source's entry; its path is set here.

    Returns:
        The folder of ``Photos`` (its identity key).
    """
    root = _scan_open(kodi, jpeg_bytes, "Photos", CASE_FILES)
    private = restriction._replace(paths=(f"{Path(root).parent}/photos/private/",))
    kodi.write_sources(SourceEntry("Photos", (f"{root}/",)), private)
    Path(root, "d.jpg").unlink()
    return root


RESTRICTED_PRIVATES = [
    pytest.param(SourceEntry("private", (), lockmode=True), id="locked"),
    pytest.param(SourceEntry("private", (), allowsharing="false"), id="unshared"),
]


@pytest.mark.parametrize("private", RESTRICTED_PRIVATES)
def test_clean_does_not_judge_a_folder_kodi_closes_through_a_case_differing_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    private: SourceEntry,
) -> None:
    """Breaks if Kodi's refusal of ``Photos/Private`` deletes the records of its existing files.

    The deleted ``d.jpg`` beside it is still found.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        private: The restricted Source.
    """
    root = _case_differing(kodi, jpeg_bytes, private)
    kodi.script_dialog("yesno", True)

    deleted = clean.clean_library()

    assert (deleted, _records(library_db)) == (
        1,
        [(root, "Private/a.jpg"), (root, "Private/b.jpg"), (root, "e.jpg")],
    )


@pytest.mark.parametrize("private", RESTRICTED_PRIVATES)
def test_update_plan_does_not_judge_a_folder_kodi_closes_through_a_case_differing_source(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    private: SourceEntry,
) -> None:
    """Breaks if the automatic update's plan names a record of ``Photos/Private`` invalid.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        private: The restricted Source.
    """
    root = _case_differing(kodi, jpeg_bytes, private)
    ids = _ids(library_db, root)

    plan = _plan_for_the_update(library_db)

    assert plan.invalid == [ids["d.jpg"]]


def test_clean_does_not_judge_deeper_folders_below_a_case_differing_restricted_source(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if only the restricted Source's own folder is spared, not the ones below it.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _scan_open(kodi, jpeg_bytes, "Photos", ["Private/Deep/c.jpg", "Private/Deep/x/f.jpg"])
    private = SourceEntry("private", (f"{Path(root).parent}/photos/private/",), lockmode=True)
    kodi.write_sources(SourceEntry("Photos", (f"{root}/",)), private)

    plan = _plan_for_the_update(library_db)

    assert plan.invalid == []


TIE_ORDERS = [pytest.param(False, id="open-first"), pytest.param(True, id="restricted-first")]


@pytest.mark.parametrize("restricted_first", TIE_ORDERS)
def test_clean_does_not_judge_folders_of_a_source_tied_with_a_restricted_one(
    kodi: fakekodi.State,
    library_db: sqlite3.Connection,
    jpeg_bytes: JpegBuilder,
    restricted_first: bool,
) -> None:
    """Breaks if, of ``pics/Photos`` and a locked ``pics/photos``, only the first one counts.

    Kodi takes the first of the two (equally long) matches; the add-on is more cautious and judges
    nothing below them in either order: not even the record of the deleted ``Photos/a.jpg``.
    Outside them, the deleted ``d.jpg`` is still found.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
        restricted_first: Whether the locked ``photos`` comes first in ``sources.xml``.
    """
    root = _scan_open(kodi, jpeg_bytes, "pics", ["Photos/a.jpg", "Photos/b.jpg", "d.jpg"])
    opened = SourceEntry("Photos", (f"{root}/Photos/",))
    kodi.write_sources(SourceEntry("pics", (f"{root}/",)), opened)
    scan([f"{root}/Photos/"])
    locked = SourceEntry("photos", (f"{root}/photos/",), lockmode=True)
    tied = (locked, opened) if restricted_first else (opened, locked)
    kodi.write_sources(SourceEntry("pics", (f"{root}/",)), *tied)
    Path(root, "Photos/a.jpg").unlink()
    Path(root, "d.jpg").unlink()

    plan = _plan_for_the_update(library_db)

    assert plan.invalid == [_ids(library_db, root)["d.jpg"]]


def test_clean_judges_a_folder_whose_source_differs_only_in_non_ascii_case(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if ``Ä`` and ``ä`` are folded: Kodi lists ``Äpfel/privat``, so it is judged.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _scan_open(kodi, jpeg_bytes, "Äpfel", ["privat/a.jpg", "privat/b.jpg"])
    locked = SourceEntry("privat", (f"{Path(root).parent}/äpfel/privat/",), lockmode=True)
    kodi.write_sources(SourceEntry("Äpfel", (f"{root}/",)), locked)
    Path(root, "privat/a.jpg").unlink()

    plan = _plan_for_the_update(library_db)

    assert plan.invalid == [_ids(library_db, root)["privat/a.jpg"]]


def test_clean_judges_a_folder_a_longer_open_source_decides_without_case(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if a locked ``pics/Photos`` keeps ``Photos/Public``, which ``photos/public`` opens.

    The records of ``pics`` in ``Photos/Public`` are judged; the one in ``Photos`` itself is not.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    rels = ["Photos/x.jpg", "Photos/Public/c.jpg", "Photos/Public/d.jpg"]
    root = _scan_open(kodi, jpeg_bytes, "pics", rels)
    kodi.write_sources(
        SourceEntry("pics", (f"{root}/",)),
        SourceEntry("Photos", (f"{root}/Photos/",), lockmode=True),
        SourceEntry("public", (f"{root}/photos/public/",)),
    )
    Path(root, "Photos/x.jpg").unlink()
    Path(root, "Photos/Public/c.jpg").unlink()

    plan = _plan_for_the_update(library_db)

    assert plan.invalid == [_ids(library_db, root)["Photos/Public/c.jpg"]]


def test_clean_judges_a_folder_whose_case_differing_source_is_unlocked(
    kodi: fakekodi.State, library_db: sqlite3.Connection, jpeg_bytes: JpegBuilder
) -> None:
    """Breaks if any case-differing Source with a ``<lockmode>`` stops the judging once unlocked.

    Args:
        kodi: The fake Kodi state.
        library_db: A library connection.
        jpeg_bytes: The JPEG builder.
    """
    root = _scan_open(kodi, jpeg_bytes, "Photos", CASE_FILES)
    private = SourceEntry("private", (f"{Path(root).parent}/photos/private/",), lockmode=True)
    kodi.write_sources(SourceEntry("Photos", (f"{root}/",)), private)
    kodi.unlocked_sources.add("private")
    Path(root, "Private/a.jpg").unlink()

    plan = _plan_for_the_update(library_db)

    assert plan.invalid == [_ids(library_db, root)["Private/a.jpg"]]
