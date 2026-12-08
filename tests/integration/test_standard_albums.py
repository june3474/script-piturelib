"""Tests for the standard album service (tasks T087, AC 14, 17, 18, FR-021-FR-025, FR-054, PRD §8).

The service is ``library/albums.py`` over the album repository ``storage/albums.py``, on the real
SQLite library of the fake ``addon_data``:

- ``save_standard(conn, public_id, name, poster_id, members)`` creates (``public_id=None``) or
  overwrites a standard album. Validation order: the name (normalised, not empty, width <= 40,
  unique by ``name_key``), then the album dependency cycle, then the members. Members pointing at
  pictures, folders or albums deleted since the edit began are left out and counted (FR-054).
- ``check_members`` refuses members that are not registered (unregistered folders and pictures,
  unknown albums) and system albums, when they are added to an edit.
- ``plan_album_deletion`` and ``delete_albums`` list the other albums that lose a member or a
  condition, and delete albums with their members and the references to them (PRD §8). With
  "delete empty albums" on, the albums the deletion leaves empty go too, in the same
  transaction, and the dry run names them (T189).
- ``poster_candidates`` expands an album as edited.
- With "delete empty albums" on, a picture deletion deletes every standard album without
  members, parents left without members included (FR-021, PRD §7.4.1, §7.5, T258). An album
  with members whose result count is 0 is not empty. A save deletes no album (T258).

Standard albums resolve to one record per file of the current Sources: a picture member is listed
when its record belongs to a current Source, as its file's representative record (PRD §7.2).
Every expected value is a hand-written literal.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Callable, Sequence

import fakekodi
import pytest
import xbmc
from fakekodi import Source
from picturelib.domain.albums import Folder, Member, MemberAlbum, Picture
from picturelib.library import albums, deletion
from picturelib.library.albums import (
    AlbumCycleError,
    AlbumNameError,
    DuplicateNameError,
    InvalidMemberError,
    SaveResult,
    UnknownAlbumError,
)
from picturelib.library.deletion import Album, DeletionPlan
from picturelib.storage import albums as album_repo
from picturelib.storage import db, readmodels

from integration.library_builder import add, add_records, empty_standard_album, record, user_album

ROOTS = ("/m/P",)  # the current Source roots
OUTER, INNER = "/m/N", "/m/N/Trip"  # nested Sources
STRAY = "/m/Q/q.jpg"  # a record of a Source Kodi does not have: no album result counts it
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
SYSTEM_IDS = [
    "system.all-pictures",
    "system.all-videos",
    "system.all-media",
    "system.recently-added",
    "system.random",
]


# --- helpers ---------------------------------------------------------------------------------


def _stray(conn: sqlite3.Connection) -> Picture:
    """Register ``/m/Q/q.jpg``, of a Source Kodi does not have, as a member any album can hold.

    The save refuses an empty member list (T259); an album that only needs to exist holds this
    picture, which no album result counts. Registering it again keeps its one record.

    Args:
        conn: A library connection.

    Returns:
        Its picture member.
    """
    return Picture(add(conn, record(STRAY, "/m/Q"))[STRAY], STRAY)


def _save(
    conn: sqlite3.Connection,
    name: str,
    members: Sequence[Member] | None = None,
    poster: int | None = None,
    public_id: str | None = None,
) -> SaveResult:
    """Save a standard album through the service.

    Args:
        conn: A library connection.
        name: The name as typed.
        members: The members as edited; ``None`` for the stray picture alone (:func:`_stray`).
        poster: The designated poster.
        public_id: The album being edited, or ``None`` for a new one.

    Returns:
        The service's result.
    """
    edit = [_stray(conn)] if members is None else members
    return albums.save_standard(conn, public_id, name, poster, edit)


def _id(conn: sqlite3.Connection, public_id: str) -> int:
    """Give an album's internal ID.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        The ID.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return row.id


def _album(conn: sqlite3.Connection, public_id: str) -> readmodels.AlbumRow:
    """Read an album that must exist.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        The row.
    """
    row = readmodels.album_row(conn, public_id)
    assert row is not None
    return row


def _public_id(conn: sqlite3.Connection, name: str) -> str:
    """Give the public ID of the user album with a name.

    Args:
        conn: A library connection.
        name: The name.

    Returns:
        The public ID.
    """
    row = conn.execute("SELECT public_id FROM album WHERE name = ?", (name,)).fetchone()
    return str(row[0])


def _user_names(conn: sqlite3.Connection) -> list[str]:
    """List the user album names.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    rows = conn.execute("SELECT name FROM album WHERE type <> 'system' ORDER BY name")
    return [str(name) for (name,) in rows]


def _member_rows(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """List every stored member.

    Args:
        conn: A library connection.

    Returns:
        ``(album_id, position, picture_id, folder_path, member_album_id)``, by album and position.
    """
    rows = conn.execute(
        "SELECT album_id, position, picture_id, folder_path, member_album_id FROM album_member"
        " ORDER BY album_id, position"
    )
    return [tuple(row) for row in rows]


def _positions(conn: sqlite3.Connection, album_id: int) -> list[int]:
    """List the stored member positions of an album.

    Args:
        conn: A library connection.
        album_id: The album.

    Returns:
        The positions, ascending.
    """
    rows = conn.execute(
        "SELECT position FROM album_member WHERE album_id = ? ORDER BY position", (album_id,)
    )
    return [int(position) for (position,) in rows]


def _names(conn: sqlite3.Connection, ids: Sequence[int]) -> list[str]:
    """Turn picture IDs into file names, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The file names.
    """
    by_id = dict(conn.execute("SELECT id, file_name FROM picture").fetchall())
    return [by_id[picture_id] for picture_id in ids]


def _pictures(conn: sqlite3.Connection, *names: str) -> dict[str, Picture]:
    """Register images ``/m/P/<name>`` and give them as picture members.

    Args:
        conn: A library connection.
        *names: Paths below ``/m/P``.

    Returns:
        The picture member by name.
    """
    ids = add(conn, *(record(f"/m/P/{name}") for name in names))
    return {name: Picture(ids[f"/m/P/{name}"], f"/m/P/{name}") for name in names}


def _delete_pictures(conn: sqlite3.Connection, *members: Picture) -> DeletionPlan:
    """Delete picture records through the one deletion path, as remove and clean do.

    Args:
        conn: A library connection.
        *members: The pictures.

    Returns:
        What was deleted.
    """
    with db.transaction(conn):
        return deletion.delete(conn, [member.picture_id for member in members])


def _smart(conn: sqlite3.Connection, name: str, ref_album_id: int) -> int:
    """Create a smart album whose one condition refers to another album (US5 writes these).

    Args:
        conn: A library connection.
        name: The name.
        ref_album_id: The album its "album" condition refers to.

    Returns:
        The smart album's ID.
    """
    album_id = _id(conn, user_album(conn, name, "smart"))
    with db.transaction(conn):
        conn.execute("INSERT INTO smart_album (album_id) VALUES (?)", (album_id,))
        conn.execute(
            "INSERT INTO smart_category (album_id, category, position, joiner)"
            " VALUES (?, 'album', 4, 'and')",
            (album_id,),
        )
        conn.execute(
            "INSERT INTO smart_condition (album_id, category, seq, field, op, ref_album_id)"
            " VALUES (?, 'album', 0, 'album', 'in', ?)",
            (album_id, ref_album_id),
        )
    return album_id


def _link(conn: sqlite3.Connection, album_id: int, member_album_id: int, position: int) -> None:
    """Store an album member directly, bypassing the cycle check (a damaged database).

    Args:
        conn: A library connection.
        album_id: The holder.
        member_album_id: The member album.
        position: The position.
    """
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO album_member (album_id, position, member_album_id) VALUES (?, ?, ?)",
            (album_id, position, member_album_id),
        )


def _define_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``sources.xml`` with one picture Source per path.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths.
    """
    sources = "".join(
        f"<source><name>s{index}</name><path>{path}/</path></source>"
        for index, path in enumerate(paths)
    )
    text = f"<sources><pictures>{sources}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


def _warnings(kodi: fakekodi.State) -> list[str]:
    """List the warning-level log lines.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages.
    """
    return [message for message, level in kodi.log if level == xbmc.LOGWARNING]


def _tree_state(root: Path) -> list[tuple[str, int, int]]:
    """Snapshot every file below a directory: path, size and modification time.

    Args:
        root: The directory.

    Returns:
        ``(relative path, size, mtime in ns)`` per entry, sorted.
    """
    return sorted(
        (str(entry.relative_to(root)), entry.stat().st_size, entry.stat().st_mtime_ns)
        for entry in root.rglob("*")
    )


# --- create and name -------------------------------------------------------------------------


def test_new_album_is_a_standard_album_with_a_new_uuid_public_id(
    library_db: sqlite3.Connection,
) -> None:
    """Each new album gets its own lower-case UUID (FR-024) and the type ``standard``.

    Args:
        library_db: A library connection.
    """
    first = _save(library_db, "Trip")
    second = _save(library_db, "Home")

    assert UUID.fullmatch(first.public_id)
    assert UUID.fullmatch(second.public_id)
    assert first.public_id != second.public_id
    assert (_album(library_db, first.public_id).type, first.dropped) == ("standard", 0)


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("  Trip", "Trip"),
        ("Trip \t\n", "Trip"),
        (unicodedata.normalize("NFD", "사진"), "사진"),
        ("a  b", "a  b"),
    ],
    ids=["leading", "trailing", "nfd", "inner-spaces"],
)
def test_name_is_stored_stripped_and_in_nfc(
    library_db: sqlite3.Connection, typed: str, stored: str
) -> None:
    """FR-023: the name is validated and stored stripped and in NFC.

    Args:
        library_db: A library connection.
        typed: The name as typed.
        stored: The stored name.
    """
    saved = _save(library_db, typed)

    assert _album(library_db, saved.public_id).name == stored


@pytest.mark.parametrize(
    ("typed", "reason"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("가" * 21, "too_wide"),
        ("a" * 41, "too_wide"),
    ],
    ids=["empty", "blank", "21-cjk", "41-ascii"],
)
def test_invalid_name_is_refused_and_nothing_is_written(
    library_db: sqlite3.Connection, typed: str, reason: str
) -> None:
    """An empty name or one wider than 40 columns raises with its reason; no album is made.

    Args:
        library_db: A library connection.
        typed: The name as typed.
        reason: The expected ``AlbumNameError.reason``.
    """
    with pytest.raises(AlbumNameError) as raised:
        _save(library_db, typed)

    assert raised.value.reason == reason
    assert _user_names(library_db) == []


@pytest.mark.parametrize("typed", ["가" * 20, "a" * 40], ids=["20-cjk", "40-ascii"])
def test_name_exactly_40_columns_wide_is_accepted(
    library_db: sqlite3.Connection, typed: str
) -> None:
    """Width 40 is the largest valid name (PRD §7.5: 20 CJK or 40 Latin characters).

    Args:
        library_db: A library connection.
        typed: The name.
    """
    _save(library_db, typed)

    assert _user_names(library_db) == [typed]


@pytest.mark.parametrize(
    "typed",
    ["trip", "TRIP", "  tRiP ", unicodedata.normalize("NFD", "사진"), "STRASSE"],
    ids=["lower", "upper", "spaces", "nfd-hangul", "sharp-s-folded"],
)
def test_name_equal_after_case_folding_is_a_duplicate(
    library_db: sqlite3.Connection, typed: str
) -> None:
    """Names compare in NFC, case-folded (FR-023): each collides with an existing album.

    Args:
        library_db: A library connection.
        typed: The colliding name.
    """
    for existing in ("Trip", "사진", "Straße"):
        _save(library_db, existing)

    with pytest.raises(DuplicateNameError):
        _save(library_db, typed)

    assert _user_names(library_db) == ["Straße", "Trip", "사진"]


def test_full_width_name_is_not_a_duplicate(library_db: sqlite3.Connection) -> None:
    """Width variants differ after NFC and case folding: ``Ｔｒｉｐ`` and ``Trip`` both exist.

    Args:
        library_db: A library connection.
    """
    _save(library_db, "Trip")

    _save(library_db, "Ｔｒｉｐ")

    assert _user_names(library_db) == ["Trip", "Ｔｒｉｐ"]


def test_renaming_to_another_album_name_is_a_duplicate(library_db: sqlite3.Connection) -> None:
    """Renaming an album to a name another album has raises and keeps both names.

    Args:
        library_db: A library connection.
    """
    _save(library_db, "Trip")
    home = _save(library_db, "Home")

    with pytest.raises(DuplicateNameError):
        _save(library_db, "trip", public_id=home.public_id)

    assert _user_names(library_db) == ["Home", "Trip"]


def test_other_constraint_violations_are_not_reported_as_duplicate_names(
    library_db: sqlite3.Connection,
) -> None:
    """Only the ``name_key`` index means a duplicate name: a reused public ID raises as is.

    Args:
        library_db: A library connection.
    """
    trip = _save(library_db, "Trip")

    with pytest.raises(sqlite3.IntegrityError, match="album.public_id"):
        album_repo.create_standard(library_db, trip.public_id, "Home", None)


def test_rename_keeps_the_public_id(library_db: sqlite3.Connection) -> None:
    """FR-023: renaming (here only the case of its own name) keeps the public ID.

    Args:
        library_db: A library connection.
    """
    saved = _save(library_db, "Trip")

    renamed = _save(library_db, "TRIP", public_id=saved.public_id)

    assert renamed.public_id == saved.public_id
    assert _album(library_db, saved.public_id).name == "TRIP"
    assert _user_names(library_db) == ["TRIP"]


@pytest.mark.parametrize(
    "public_id", ["system.all-pictures", "4f1c2b8e-0000-4000-8000-000000000000"]
)
def test_saving_over_a_system_or_unknown_album_is_refused(
    library_db: sqlite3.Connection, public_id: str
) -> None:
    """Only an existing standard album can be overwritten.

    Args:
        library_db: A library connection.
        public_id: A system album, or no album.
    """
    with pytest.raises(UnknownAlbumError):
        _save(library_db, "Trip", public_id=public_id)

    assert _user_names(library_db) == []


# --- members ---------------------------------------------------------------------------------


def test_members_keep_the_order_they_were_added_in(library_db: sqlite3.Connection) -> None:
    """Pictures, folders and user albums are stored in the given order (FR-028).

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "b.jpg", "sub/a.jpg")
    inner = _id(library_db, _save(library_db, "Inner").public_id)
    given: list[Member] = [pics["b.jpg"], Folder("/m/P/sub"), MemberAlbum(inner), pics["sub/a.jpg"]]

    saved = _save(library_db, "Trip", given)

    assert album_repo.members(library_db, _id(library_db, saved.public_id)) == [
        Picture(pics["b.jpg"].picture_id, "/m/P/b.jpg"),
        Folder("/m/P/sub"),
        MemberAlbum(inner),
        Picture(pics["sub/a.jpg"].picture_id, "/m/P/sub/a.jpg"),
    ]


def test_edits_keep_the_order_and_never_renumber_positions(
    library_db: sqlite3.Connection,
) -> None:
    """Removing ``b`` and adding ``d`` keeps ``a, c`` at 1 and 3; ``d`` gets max + 1 = 4.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "c.jpg", "d.jpg")
    saved = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"], pics["c.jpg"]])
    album_id = _id(library_db, saved.public_id)

    _save(library_db, "Trip", [pics["a.jpg"], pics["c.jpg"], pics["d.jpg"]], None, saved.public_id)
    _save(library_db, "Trip", [pics["a.jpg"], pics["c.jpg"], pics["d.jpg"]], None, saved.public_id)

    assert album_repo.members(library_db, album_id) == [pics["a.jpg"], pics["c.jpg"], pics["d.jpg"]]
    assert _positions(library_db, album_id) == [1, 3, 4]


def test_members_added_after_removing_the_last_one_follow_the_new_last(
    library_db: sqlite3.Connection,
) -> None:
    """With ``c`` (position 3) removed, the new ``d`` takes max + 1 = 3.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "c.jpg", "d.jpg")
    saved = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"], pics["c.jpg"]])

    _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"], pics["d.jpg"]], None, saved.public_id)

    assert _positions(library_db, _id(library_db, saved.public_id)) == [1, 2, 3]


def test_duplicate_members_are_stored_once_at_their_first_position(
    library_db: sqlite3.Connection,
) -> None:
    """The same picture, folder or album given twice is one member.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "sub/b.jpg")
    inner = _id(library_db, _save(library_db, "Inner").public_id)
    a, folder, album = pics["a.jpg"], Folder("/m/P/sub"), MemberAlbum(inner)

    saved = _save(library_db, "Trip", [a, folder, a, album, folder, album])

    assert saved.dropped == 0
    assert album_repo.members(library_db, _id(library_db, saved.public_id)) == [a, folder, album]


def test_member_removed_and_added_again_is_stored_where_the_edit_shows_it(
    library_db: sqlite3.Connection,
) -> None:
    """``[a, b]``, then ``a`` removed and added again: stored as the manager shows it, ``[b, a]``.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    public_id = _save(library_db, "T", [pics["a.jpg"], pics["b.jpg"]]).public_id

    _save(library_db, "T", [pics["b.jpg"], pics["a.jpg"]], None, public_id)

    stored = album_repo.members(library_db, _id(library_db, public_id))
    assert [member.identity_key for member in stored if isinstance(member, Picture)] == [
        "/m/P/b.jpg",
        "/m/P/a.jpg",
    ]


def test_first_of_three_members_added_again_moves_to_the_end(
    library_db: sqlite3.Connection,
) -> None:
    """A folder, an album and a picture; the folder removed and added again goes last.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "sub/b.jpg")
    inner = _id(library_db, _save(library_db, "Inner").public_id)
    folder, album, a = Folder("/m/P/sub"), MemberAlbum(inner), pics["a.jpg"]
    public_id = _save(library_db, "Trip", [folder, album, a]).public_id

    _save(library_db, "Trip", [album, a, folder], None, public_id)

    assert album_repo.members(library_db, _id(library_db, public_id)) == [
        MemberAlbum(inner),
        Picture(pics["a.jpg"].picture_id, "/m/P/a.jpg"),
        Folder("/m/P/sub"),
    ]


def test_middle_member_added_again_moves_to_the_end(library_db: sqlite3.Connection) -> None:
    """``[a, Inner, c]`` with the album ``Inner`` removed and added again is ``[a, c, Inner]``.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "c.jpg")
    inner = _id(library_db, _save(library_db, "Inner").public_id)
    a, album, c = pics["a.jpg"], MemberAlbum(inner), pics["c.jpg"]
    public_id = _save(library_db, "Trip", [a, album, c]).public_id

    _save(library_db, "Trip", [a, c, album], None, public_id)

    assert album_repo.members(library_db, _id(library_db, public_id)) == [
        Picture(pics["a.jpg"].picture_id, "/m/P/a.jpg"),
        Picture(pics["c.jpg"].picture_id, "/m/P/c.jpg"),
        MemberAlbum(inner),
    ]


def test_first_member_removed_and_a_new_one_added_follow_the_edit(
    library_db: sqlite3.Connection,
) -> None:
    """``[a, b, c]`` without ``a`` and with the new ``d`` is ``[b, c, d]``.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "c.jpg", "d.jpg")
    public_id = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"], pics["c.jpg"]]).public_id

    _save(library_db, "Trip", [pics["b.jpg"], pics["c.jpg"], pics["d.jpg"]], None, public_id)

    stored = album_repo.members(library_db, _id(library_db, public_id))
    assert [member.identity_key for member in stored if isinstance(member, Picture)] == [
        "/m/P/b.jpg",
        "/m/P/c.jpg",
        "/m/P/d.jpg",
    ]


def test_unchanged_edit_writes_no_member_row(library_db: sqlite3.Connection) -> None:
    """Saving the stored ``[a, b, c]`` again changes no ``album_member`` row.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "c.jpg")
    edited = [pics["a.jpg"], pics["b.jpg"], pics["c.jpg"]]
    album_id = _id(library_db, _save(library_db, "Trip", edited).public_id)
    before = library_db.total_changes

    with db.transaction(library_db):
        dropped = album_repo.replace_members(library_db, album_id, edited)

    assert (dropped, library_db.total_changes - before) == (0, 0)
    assert album_repo.members(library_db, album_id) == edited


def test_duplicates_in_a_reordered_edit_are_stored_once_at_their_first_place(
    library_db: sqlite3.Connection,
) -> None:
    """Stored ``[a, b, c]``, edited ``[b, a, b, c, a]``: ``[b, a, c]``, nothing left out.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "c.jpg")
    a, b, c = pics["a.jpg"], pics["b.jpg"], pics["c.jpg"]
    public_id = _save(library_db, "Trip", [a, b, c]).public_id

    saved = _save(library_db, "Trip", [b, a, b, c, a], None, public_id)

    stored = album_repo.members(library_db, _id(library_db, public_id))
    keys = [member.identity_key for member in stored if isinstance(member, Picture)]
    assert (keys, saved.dropped) == (["/m/P/b.jpg", "/m/P/a.jpg", "/m/P/c.jpg"], 0)


def test_member_gone_in_the_middle_is_left_out_and_the_rest_follow_the_edit(
    library_db: sqlite3.Connection,
) -> None:
    """Stored ``[a, b, c]``; ``b`` deleted during the edit ``[c, b, a]``: ``[c, a]``, 1 left out.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "c.jpg")
    a, b, c = pics["a.jpg"], pics["b.jpg"], pics["c.jpg"]
    public_id = _save(library_db, "Trip", [a, b, c]).public_id
    _delete_pictures(library_db, b)

    saved = _save(library_db, "Trip", [c, b, a], None, public_id)

    stored = album_repo.members(library_db, _id(library_db, public_id))
    keys = [member.identity_key for member in stored if isinstance(member, Picture)]
    assert (keys, saved.dropped) == (["/m/P/c.jpg", "/m/P/a.jpg"], 1)


def test_album_without_members_lists_and_resolves_to_nothing(
    library_db: sqlite3.Connection,
) -> None:
    """An album without members (an import or a deletion leaves one) has an empty result.

    The save refuses to make one (T259), so it is made through the repository.

    Args:
        library_db: A library connection.
    """
    _pictures(library_db, "a.jpg")

    empty = empty_standard_album(library_db, "Empty")

    listed = albums.album_list(library_db, ROOTS)[5:]
    assert [(view.public_id, view.picture_count) for view in listed] == [(empty, 0)]
    assert albums.resolve_album(library_db, ROOTS, empty) == []
    assert _member_rows(library_db) == []


def test_system_album_member_is_refused_and_nothing_is_written(
    library_db: sqlite3.Connection,
) -> None:
    """FR-027: a system album cannot be a member.

    Args:
        library_db: A library connection.
    """
    system = MemberAlbum(_id(library_db, "system.all-pictures"))

    with pytest.raises(InvalidMemberError) as raised:
        _save(library_db, "Trip", [system])

    assert raised.value.members == [system]
    assert (_user_names(library_db), _member_rows(library_db)) == ([], [])


@pytest.mark.parametrize(
    "member",
    [
        Folder("/m/P/none"),
        Folder("/m/P/a.jpg"),
        Folder("/m/P/su"),
        Picture(9999, "/m/P/gone.jpg"),
        MemberAlbum(9999),
        MemberAlbum(1),
    ],
    ids=["no-records", "picture-path", "name-prefix", "unknown-picture", "unknown-album", "system"],
)
def test_check_members_refuses_unregistered_items_and_system_albums(
    library_db: sqlite3.Connection, member: Member
) -> None:
    """Members must be registered (PRD §7.7): a folder needs a record below it.

    Album 1 is ``system.all-pictures``, the first album of every new library.

    Args:
        library_db: A library connection.
        member: The refused member.
    """
    pics = _pictures(library_db, "a.jpg", "sub/b.jpg")
    inner = _id(library_db, _save(library_db, "Inner").public_id)
    good: list[Member] = [pics["a.jpg"], Folder("/m/P/sub"), Folder("/m/P"), MemberAlbum(inner)]

    with pytest.raises(InvalidMemberError) as raised:
        albums.check_members(library_db, good + [member])

    assert raised.value.members == [member]


def test_check_members_accepts_registered_items_and_user_albums(
    library_db: sqlite3.Connection,
) -> None:
    """Registered pictures, folders with records below them, standard and smart albums pass.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "sub/b.jpg")
    inner = _id(library_db, _save(library_db, "Inner").public_id)
    smart = _smart(library_db, "Smart", inner)

    albums.check_members(
        library_db, [pics["a.jpg"], Folder("/m/P/sub"), MemberAlbum(inner), MemberAlbum(smart)]
    )


def test_large_folder_member_lists_every_picture_in_natural_order(
    library_db: sqlite3.Connection,
) -> None:
    """A folder of 1200 images expands to all of them, ``IMG_2`` before ``IMG_10``.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, *(record(f"/m/P/big/IMG_{n}.jpg") for n in range(1200, 0, -1)))

    saved = _save(library_db, "Big", [Folder("/m/P/big")])
    found = albums.resolve_album(library_db, ROOTS, saved.public_id)

    assert found == [ids[f"/m/P/big/IMG_{n}.jpg"] for n in range(1, 1201)]


def test_many_picture_members_resolve_in_member_order(library_db: sqlite3.Connection) -> None:
    """1200 picture members (more than one statement binds) keep their order.

    Args:
        library_db: A library connection.
    """
    ids = add(library_db, *(record(f"/m/P/{n}.jpg") for n in range(1200)))
    given = [Picture(ids[f"/m/P/{n}.jpg"], f"/m/P/{n}.jpg") for n in range(1199, -1, -1)]

    saved = _save(library_db, "Many", given)

    found = albums.resolve_album(library_db, ROOTS, saved.public_id)
    assert found == [ids[f"/m/P/{n}.jpg"] for n in range(1199, -1, -1)]


# --- resolution ------------------------------------------------------------------------------


def test_album_resolves_members_in_order_folders_naturally_albums_depth_first(
    library_db: sqlite3.Connection,
) -> None:
    """``z``, then folder ``f`` (``IMG_9``, ``IMG_10``, ``sub/c``), then album Inner, then ``a``.

    ``IMG_9`` is also a member of Inner and ``z`` comes again last: each file is listed once, at
    its first position (FR-026, FR-028).

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "z.jpg", "a.jpg", "f/IMG_10.jpg", "f/IMG_9.jpg", "f/sub/c.jpg")
    pics.update(_pictures(library_db, "i.jpg"))
    inner = _save(library_db, "Inner", [pics["i.jpg"], pics["f/IMG_9.jpg"]])
    given: list[Member] = [
        pics["z.jpg"],
        Folder("/m/P/f"),
        MemberAlbum(_id(library_db, inner.public_id)),
        pics["a.jpg"],
        pics["z.jpg"],
    ]

    saved = _save(library_db, "Trip", given)

    found = albums.resolve_album(library_db, ROOTS, saved.public_id)
    assert _names(library_db, found) == [
        "z.jpg",
        "IMG_9.jpg",
        "IMG_10.jpg",
        "c.jpg",
        "i.jpg",
        "a.jpg",
    ]


def _nested(conn: sqlite3.Connection) -> list[int]:
    """Add ``Trip/a.jpg`` and ``Trip/b.jpg`` with a record of each of the nested Sources.

    Args:
        conn: A library connection.

    Returns:
        The record IDs: ``a`` outer, ``a`` inner, ``b`` outer, ``b`` inner (1-4).
    """
    return add_records(
        conn,
        record(f"{INNER}/a.jpg", OUTER),
        record(f"{INNER}/a.jpg", INNER),
        record(f"{INNER}/b.jpg", OUTER),
        record(f"{INNER}/b.jpg", INNER),
    )


@pytest.mark.parametrize(
    ("member", "roots", "expected"),
    [
        (1, (OUTER, INNER), [1]),
        (2, (OUTER, INNER), [1]),
        (2, (INNER,), [2]),
        (1, (INNER,), []),
        (2, (OUTER,), []),
    ],
    ids=[
        "representative-member",
        "inner-member-shown-by-representative",
        "outer-gone-inner-represents",
        "member-of-gone-source",
        "member-of-gone-inner-source",
    ],
)
def test_picture_member_lists_its_file_by_the_representative_record(
    library_db: sqlite3.Connection, member: int, roots: tuple[str, ...], expected: list[int]
) -> None:
    """A picture member of a current Source shows its file once, by its representative record.

    A member whose record belongs to a Source gone from ``sources.xml`` is not shown, like any
    record of such a Source (PRD §7.2), even if the file has a record of a current Source.

    Args:
        library_db: A library connection.
        member: The member's record ID (see :func:`_nested`).
        roots: The current Source roots.
        expected: The resolved record IDs.
    """
    _nested(library_db)
    saved = _save(library_db, "Trip", [Picture(member, f"{INNER}/a.jpg")])

    assert albums.resolve_album(library_db, roots, saved.public_id) == expected


def test_same_file_through_a_picture_and_a_folder_member_is_listed_once(
    library_db: sqlite3.Connection,
) -> None:
    """The inner record of ``a`` and folder ``Trip`` list ``a`` once, then ``b``, by outer records.

    Args:
        library_db: A library connection.
    """
    _nested(library_db)
    saved = _save(library_db, "Trip", [Picture(2, f"{INNER}/a.jpg"), Folder(INNER)])

    assert albums.resolve_album(library_db, (OUTER, INNER), saved.public_id) == [1, 3]


@pytest.mark.parametrize(
    ("roots", "expected"),
    [((OUTER, INNER), [1, 3]), ((INNER,), [2, 4]), ((OUTER,), [1, 3]), ((), [])],
    ids=["both-current", "outer-gone", "inner-gone", "none-current"],
)
def test_folder_member_lists_the_representative_records_of_the_current_sources(
    library_db: sqlite3.Connection, roots: tuple[str, ...], expected: list[int]
) -> None:
    """Folder ``Trip`` lists ``a`` and ``b`` once each, by a record of a current Source.

    Args:
        library_db: A library connection.
        roots: The current Source roots.
        expected: The resolved record IDs (see :func:`_nested`).
    """
    _nested(library_db)
    saved = _save(library_db, "Trip", [Folder(INNER)])

    assert albums.resolve_album(library_db, roots, saved.public_id) == expected


def test_album_list_counts_standard_albums_by_file(library_db: sqlite3.Connection) -> None:
    """A standard album's count is its resolved length: two records of a file count once.

    Args:
        library_db: A library connection.
    """
    _nested(library_db)
    saved = _save(library_db, "Trip", [Picture(2, f"{INNER}/a.jpg"), Folder(INNER)])

    listed = albums.album_list(library_db, (OUTER, INNER))

    assert [(view.public_id, view.picture_count) for view in listed[5:]] == [(saved.public_id, 2)]


# --- cycles ----------------------------------------------------------------------------------


def test_album_containing_itself_is_a_cycle(library_db: sqlite3.Connection) -> None:
    """Saving an album as its own member raises with the album's name twice; nothing changes.

    Args:
        library_db: A library connection.
    """
    saved = _save(library_db, "Trip")
    trip = _id(library_db, saved.public_id)

    with pytest.raises(AlbumCycleError) as raised:
        _save(library_db, "Trip", [MemberAlbum(trip)], None, saved.public_id)

    assert raised.value.names == ["Trip", "Trip"]
    assert album_repo.members(library_db, trip) == [_stray(library_db)]


def test_indirect_cycle_names_the_albums_on_it_with_the_edited_name(
    library_db: sqlite3.Connection,
) -> None:
    """A contains B contains C; C renamed to Sea and given A is ``Sea, A, B, Sea``.

    The rename is rolled back with the refused edit.

    Args:
        library_db: A library connection.
    """
    c = _save(library_db, "C")
    b = _save(library_db, "B", [MemberAlbum(_id(library_db, c.public_id))])
    a = _save(library_db, "A", [MemberAlbum(_id(library_db, b.public_id))])

    with pytest.raises(AlbumCycleError) as raised:
        _save(library_db, "Sea", [MemberAlbum(_id(library_db, a.public_id))], None, c.public_id)

    assert raised.value.names == ["Sea", "A", "B", "Sea"]
    assert _user_names(library_db) == ["A", "B", "C"]


def test_cycle_through_a_smart_album_condition_is_refused(library_db: sqlite3.Connection) -> None:
    """Smart album S refers to A by an "album" condition; A cannot contain S.

    Args:
        library_db: A library connection.
    """
    a = _save(library_db, "A")
    smart = _smart(library_db, "S", _id(library_db, a.public_id))

    with pytest.raises(AlbumCycleError) as raised:
        _save(library_db, "A", [MemberAlbum(smart)], None, a.public_id)

    assert raised.value.names == ["A", "S", "A"]


@pytest.mark.parametrize(
    ("name", "error"),
    [("", AlbumNameError), ("Home", DuplicateNameError)],
    ids=["empty", "duplicate"],
)
def test_name_is_checked_before_the_cycle(
    library_db: sqlite3.Connection, name: str, error: type[Exception]
) -> None:
    """An edit with a bad name and a cycle reports the name.

    Args:
        library_db: A library connection.
        name: The bad name.
        error: The expected error.
    """
    _save(library_db, "Home")
    saved = _save(library_db, "Trip")

    with pytest.raises(error):
        _save(
            library_db, name, [MemberAlbum(_id(library_db, saved.public_id))], None, saved.public_id
        )


def test_edit_that_removes_a_damaged_cycle_is_saved(library_db: sqlite3.Connection) -> None:
    """A damaged database has A and B containing each other; saving A without B succeeds.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "x.jpg")
    a = _save(library_db, "A")
    b = _save(library_db, "B")
    a_id, b_id = _id(library_db, a.public_id), _id(library_db, b.public_id)
    # Position 1 holds the stray picture each album was saved with.
    _link(library_db, a_id, b_id, 2)
    _link(library_db, b_id, a_id, 2)

    _save(library_db, "A", [pics["x.jpg"]], None, a.public_id)

    assert album_repo.members(library_db, a_id) == [pics["x.jpg"]]


def test_damaged_cycle_below_a_new_member_is_refused(library_db: sqlite3.Connection) -> None:
    """With A and B containing each other, a new album cannot take A: ``A, B, A``.

    Args:
        library_db: A library connection.
    """
    a = _save(library_db, "A")
    b = _save(library_db, "B")
    a_id, b_id = _id(library_db, a.public_id), _id(library_db, b.public_id)
    # Position 1 holds the stray picture each album was saved with.
    _link(library_db, a_id, b_id, 2)
    _link(library_db, b_id, a_id, 2)

    with pytest.raises(AlbumCycleError) as raised:
        _save(library_db, "C", [MemberAlbum(a_id)])

    assert raised.value.names == ["A", "B", "A"]
    assert _user_names(library_db) == ["A", "B"]


# --- posters ---------------------------------------------------------------------------------


def test_poster_is_set_changed_and_unset(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The designated poster is stored on creation, changed by an edit, cleared by ``None``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state; ``/m/P`` is the one Source.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    members = [pics["a.jpg"], pics["b.jpg"]]
    saved = _save(library_db, "Trip", members, pics["b.jpg"].picture_id)
    created = _album(library_db, saved.public_id).poster_id
    _save(library_db, "Trip", members, pics["a.jpg"].picture_id, saved.public_id)
    changed = _album(library_db, saved.public_id).poster_id

    _save(library_db, "Trip", members, None, saved.public_id)

    assert (created, changed) == (pics["b.jpg"].picture_id, pics["a.jpg"].picture_id)
    assert _album(library_db, saved.public_id).poster_id is None


def test_deleting_the_poster_picture_unsets_the_poster(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """FR-025: once the designated picture's record is deleted, the album has no poster.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state; ``/m/P`` is the one Source.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    saved = _save(library_db, "Trip", [Folder("/m/P")], pics["b.jpg"].picture_id)
    assert _album(library_db, saved.public_id).poster_id == pics["b.jpg"].picture_id

    _delete_pictures(library_db, pics["b.jpg"])

    assert _album(library_db, saved.public_id).poster_id is None


def test_poster_deleted_since_the_edit_began_is_saved_as_automatic(
    library_db: sqlite3.Connection,
) -> None:
    """A designated picture deleted while editing leaves the saved album without a poster.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    _delete_pictures(library_db, pics["b.jpg"])

    saved = _save(library_db, "Trip", [pics["a.jpg"]], pics["b.jpg"].picture_id)

    assert _album(library_db, saved.public_id).poster_id is None


def _poster_after_edit(
    conn: sqlite3.Connection,
    kodi: fakekodi.State,
    before: Callable[[dict[str, Member]], Sequence[Member]],
    after: Callable[[dict[str, Member]], Sequence[Member]],
) -> int | None:
    """Save Trip with ``f/b.jpg`` as its poster, save it again with other members, read the poster.

    ``/m/P`` is the one Source. The members are built from ``a`` (``a.jpg``), ``b``
    (``f/b.jpg``), ``f`` (folder ``/m/P/f``), ``inner`` (album Inner: ``b``) and ``middle``
    (album Middle: Inner).

    Args:
        conn: A library connection.
        kodi: The fake Kodi state.
        before: Trip's members when the poster was designated.
        after: Trip's members as edited.

    Returns:
        The poster Trip has after the second save.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(conn, "a.jpg", "f/b.jpg")
    inner = MemberAlbum(_id(conn, _save(conn, "Inner", [pics["f/b.jpg"]]).public_id))
    middle = MemberAlbum(_id(conn, _save(conn, "Middle", [inner]).public_id))
    parts: dict[str, Member] = {
        "a": pics["a.jpg"],
        "b": pics["f/b.jpg"],
        "f": Folder("/m/P/f"),
        "inner": inner,
        "middle": middle,
    }
    poster = pics["f/b.jpg"].picture_id
    saved = _save(conn, "Trip", before(parts), poster)
    assert _album(conn, saved.public_id).poster_id == poster
    _save(conn, "Trip", after(parts), poster, saved.public_id)
    return _album(conn, saved.public_id).poster_id


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (lambda m: [m["a"], m["b"]], lambda m: [m["a"]]),
        (lambda m: [m["a"], m["f"]], lambda m: [m["a"]]),
        (lambda m: [m["a"], m["inner"]], lambda m: [m["a"]]),
        (lambda m: [m["a"], m["middle"]], lambda m: [m["a"]]),
    ],
    ids=["picture", "folder", "member-album", "album-in-member-album"],
)
def test_poster_whose_member_was_removed_is_saved_as_automatic(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    before: Callable[[dict[str, Member]], Sequence[Member]],
    after: Callable[[dict[str, Member]], Sequence[Member]],
) -> None:
    """The poster ``b`` is no longer reached once the member holding it is removed: none is stored.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        before: Trip's members when the poster was designated.
        after: Trip's members as edited, without the one that reached ``b``.
    """
    assert _poster_after_edit(library_db, kodi, before, after) is None


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (lambda m: [m["a"], m["b"]], lambda m: [m["b"]]),
        (lambda m: [m["a"], m["f"]], lambda m: [m["f"]]),
        (lambda m: [m["a"], m["middle"]], lambda m: [m["middle"]]),
        (lambda m: [m["b"], m["f"]], lambda m: [m["f"]]),
        (lambda m: [m["b"], m["f"]], lambda m: [m["b"]]),
        (lambda m: [m["inner"], m["f"]], lambda m: [m["f"]]),
        (lambda m: [m["a"], m["b"]], lambda m: [m["a"], m["b"]]),
    ],
    ids=[
        "other-picture-removed",
        "picture-still-in-folder",
        "still-in-album-in-member-album",
        "picture-removed-folder-kept",
        "folder-removed-picture-kept",
        "album-removed-folder-kept",
        "no-member-change",
    ],
)
def test_poster_still_reached_by_a_member_is_kept(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    before: Callable[[dict[str, Member]], Sequence[Member]],
    after: Callable[[dict[str, Member]], Sequence[Member]],
) -> None:
    """The poster ``b`` stays while a member still reaches it, directly or below or through one.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        before: Trip's members when the poster was designated.
        after: Trip's members as edited, one of them still reaching ``b``.
    """
    pics_b = 2  # ``a.jpg`` is record 1, ``f/b.jpg`` record 2

    assert _poster_after_edit(library_db, kodi, before, after) == pics_b


def test_poster_reset_is_not_counted_as_a_dropped_member(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """A poster saved as none because its member was removed is not in the FR-054 count.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    saved = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"]], pics["b.jpg"].picture_id)

    result = _save(library_db, "Trip", [pics["a.jpg"]], pics["b.jpg"].picture_id, saved.public_id)

    assert result == SaveResult(saved.public_id, 0)
    assert _album(library_db, saved.public_id).poster_id is None


def test_new_album_with_a_poster_none_of_its_members_reach_has_no_poster(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Creating an album with a poster outside its members stores none.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg", "b.jpg")

    saved = _save(library_db, "Trip", [pics["a.jpg"]], pics["b.jpg"].picture_id)

    assert _album(library_db, saved.public_id).poster_id is None


def test_album_without_a_poster_stays_without_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Saving an album with no poster designated never picks one.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    saved = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"]])

    _save(library_db, "Trip", [pics["b.jpg"]], None, saved.public_id)

    assert _album(library_db, saved.public_id).poster_id is None


@pytest.mark.parametrize(
    ("poster", "roots", "expected"),
    [
        (1, (OUTER, INNER), 1),
        (2, (OUTER, INNER), 2),
        (2, (INNER,), 2),
        (1, (INNER,), None),
        (2, (OUTER,), None),
        (1, (), None),
    ],
    ids=[
        "representative",
        "other-record-of-a-current-source",
        "outer-gone-inner-represents",
        "record-of-gone-outer-source",
        "record-of-gone-inner-source",
        "no-current-source",
    ],
)
def test_poster_follows_the_representative_record_rules(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    poster: int,
    roots: tuple[str, ...],
    expected: int | None,
) -> None:
    """A poster record of a current Source is reached through its file, like a picture member.

    Folder ``Trip`` lists ``a`` by record 1 with both Sources, by record 2 without the outer one.
    A poster record of a Source gone from ``sources.xml`` is not reached, though its file is.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        poster: The designated record of ``a`` (1 outer, 2 inner, see :func:`_nested`).
        roots: The Sources in ``sources.xml`` at the save.
        expected: The stored poster.
    """
    _nested(library_db)
    _define_sources(kodi, *roots)

    saved = _save(library_db, "Trip", [Folder(INNER)], poster)

    assert _album(library_db, saved.public_id).poster_id == expected


def test_poster_of_a_source_removed_from_kodi_is_reset_by_the_next_save(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Members unchanged, the poster's Source left ``sources.xml``: the next save stores none.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg")
    saved = _save(library_db, "Trip", [pics["a.jpg"]], pics["a.jpg"].picture_id)
    _define_sources(kodi, "/m/Q")

    _save(library_db, "Trip", [pics["a.jpg"]], pics["a.jpg"].picture_id, saved.public_id)

    assert _album(library_db, saved.public_id).poster_id is None


@pytest.mark.parametrize("error", [DuplicateNameError, AlbumCycleError], ids=["duplicate", "cycle"])
def test_refused_save_keeps_the_poster_and_the_members(
    library_db: sqlite3.Connection, kodi: fakekodi.State, error: type[Exception]
) -> None:
    """A save refused for a duplicate name or a cycle changes nothing, the poster included.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        error: Why the save is refused.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    _save(library_db, "Home")
    poster = pics["b.jpg"].picture_id
    saved = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"]], poster)
    trip = MemberAlbum(_id(library_db, saved.public_id))
    edited: list[Member] = [pics["a.jpg"]] if error is DuplicateNameError else [trip]
    name = "Home" if error is DuplicateNameError else "Trip"

    with pytest.raises(error):
        _save(library_db, name, edited, poster, saved.public_id)

    expected = ("Trip", 2, [pics["a.jpg"], pics["b.jpg"]])
    row = _album(library_db, saved.public_id)
    assert (row.name, row.poster_id, album_repo.members(library_db, row.id)) == expected


def test_poster_candidates_expand_the_members_as_edited(library_db: sqlite3.Connection) -> None:
    """The candidates of an unsaved edit: ``b``, folder ``f`` (``c``), then Inner (``a``).

    The stored members (``a`` only) do not count.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "f/c.jpg")
    inner = _save(library_db, "Inner", [pics["a.jpg"]])
    saved = _save(library_db, "Trip", [pics["a.jpg"]])
    edited: list[Member] = [
        pics["b.jpg"],
        Folder("/m/P/f"),
        MemberAlbum(_id(library_db, inner.public_id)),
    ]

    found = albums.poster_candidates(library_db, ROOTS, saved.public_id, edited)

    assert _names(library_db, found) == ["b.jpg", "c.jpg", "a.jpg"]


def test_poster_candidates_of_a_new_album(library_db: sqlite3.Connection) -> None:
    """A new album (no public ID yet) expands its edited members too.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg")

    found = albums.poster_candidates(library_db, ROOTS, None, [pics["b.jpg"], pics["a.jpg"]])

    assert _names(library_db, found) == ["b.jpg", "a.jpg"]


# --- deletion of albums ----------------------------------------------------------------------


def _family(conn: sqlite3.Connection) -> dict[str, int]:
    """Build Trip (``a``, folder ``f``) contained by Holiday and Year, and Smart referring to it.

    Args:
        conn: A library connection.

    Returns:
        The album IDs by name, and ``a`` (the picture ID of ``a.jpg``).
    """
    pics = _pictures(conn, "a.jpg", "f/b.jpg")
    trip = _id(conn, _save(conn, "Trip", [pics["a.jpg"], Folder("/m/P/f")]).public_id)
    year = _id(conn, _save(conn, "Year", [MemberAlbum(trip), pics["a.jpg"]]).public_id)
    holiday = _id(conn, _save(conn, "holiday", [MemberAlbum(trip)]).public_id)
    smart = _smart(conn, "Smart", trip)
    return {
        "Trip": trip,
        "Year": year,
        "holiday": holiday,
        "Smart": smart,
        "a": pics["a.jpg"].picture_id,
    }


def test_plan_album_deletion_lists_the_albums_losing_members_and_changes_nothing(
    library_db: sqlite3.Connection,
) -> None:
    """PRD §8: the albums losing a member or a condition, by case-folded name.

    Args:
        library_db: A library connection.
    """
    ids = _family(library_db)
    trip = _public_id(library_db, "Trip")
    before = list(library_db.iterdump())

    planned = albums.plan_album_deletion(library_db, [trip])

    assert planned == albums.AlbumDeletionPlan(
        [
            Album(ids["holiday"], "holiday"),
            Album(ids["Smart"], "Smart"),
            Album(ids["Year"], "Year"),
        ],
        [],
    )
    assert list(library_db.iterdump()) == before


def test_delete_removes_the_album_its_members_and_the_references_to_it(
    library_db: sqlite3.Connection,
) -> None:
    """Deleting Trip deletes it, its members, its member entries and the condition on it.

    The albums that stay are returned; picture records stay.

    Args:
        library_db: A library connection.
    """
    ids = _family(library_db)

    affected = albums.delete_albums(library_db, [_public_id(library_db, "Trip")])

    assert affected == [
        Album(ids["holiday"], "holiday"),
        Album(ids["Smart"], "Smart"),
        Album(ids["Year"], "Year"),
    ]
    assert _user_names(library_db) == ["Smart", "Year", "holiday"]
    assert _member_rows(library_db) == [(ids["Year"], 2, ids["a"], None, None)]
    conditions = library_db.execute("SELECT count(*) FROM smart_condition").fetchone()[0]
    pictures = library_db.execute("SELECT count(*) FROM picture").fetchone()[0]
    assert (conditions, pictures) == (0, 2)


def test_deleting_several_albums_lists_only_the_albums_that_stay(
    library_db: sqlite3.Connection,
) -> None:
    """Deleting Trip and Year lists holiday and Smart, not Year.

    Args:
        library_db: A library connection.
    """
    ids = _family(library_db)
    doomed = [_public_id(library_db, "Trip"), _public_id(library_db, "Year")]

    affected = albums.delete_albums(library_db, doomed)

    assert affected == [Album(ids["holiday"], "holiday"), Album(ids["Smart"], "Smart")]
    assert _user_names(library_db) == ["Smart", "holiday"]


def test_system_and_unknown_ids_are_never_deleted(library_db: sqlite3.Connection) -> None:
    """FR-027: system albums stay; an unknown public ID deletes nothing.

    Args:
        library_db: A library connection.
    """
    trip = _save(library_db, "Trip")
    given = ["system.all-pictures", "4f1c2b8e-0000-4000-8000-000000000000", trip.public_id]
    assert _user_names(library_db) == ["Trip"]

    assert albums.delete_albums(library_db, given) == []

    rows = library_db.execute("SELECT public_id FROM album ORDER BY id").fetchall()
    assert [public_id for (public_id,) in rows] == SYSTEM_IDS


def test_deleting_an_album_keeps_the_original_files(
    library_db: sqlite3.Connection, make_source: Callable[..., Source]
) -> None:
    """Album deletion never touches files (PRD §8).

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    source = make_source({"a.jpg": b"x", "f/b.jpg": b"y"})
    root = str(source.local_dir)
    ids = add(library_db, record(f"{root}/a.jpg", root), record(f"{root}/f/b.jpg", root))
    trip = _save(library_db, "Trip", [Picture(ids[f"{root}/a.jpg"], f"{root}/a.jpg")])
    before = _tree_state(source.local_dir)
    assert _user_names(library_db) == ["Trip"]

    albums.delete_albums(library_db, [trip.public_id])

    assert _tree_state(source.local_dir) == before
    assert _user_names(library_db) == []


# --- FR-054 ----------------------------------------------------------------------------------


@pytest.mark.parametrize("new", [True, False], ids=["new-album", "edited-album"])
def test_save_leaves_out_members_deleted_since_the_edit_began_and_counts_them(
    library_db: sqlite3.Connection, new: bool
) -> None:
    """Picture ``a``, folder ``f`` and album Gone vanish while editing: 3 dropped, ``b`` saved.

    Args:
        library_db: A library connection.
        new: Whether the edit creates the album.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg", "f/c.jpg")
    c = pics["f/c.jpg"]
    gone = _save(library_db, "Gone")
    trip = None if new else _save(library_db, "Trip").public_id
    edited: list[Member] = [
        pics["a.jpg"],
        Folder("/m/P/f"),
        MemberAlbum(_id(library_db, gone.public_id)),
        pics["b.jpg"],
    ]
    _delete_pictures(library_db, pics["a.jpg"], c)
    albums.delete_albums(library_db, [gone.public_id])

    saved = _save(library_db, "Trip", edited, None, trip)

    assert saved.dropped == 3
    assert album_repo.members(library_db, _id(library_db, saved.public_id)) == [pics["b.jpg"]]


def test_picture_member_whose_record_id_was_reused_is_left_out(
    library_db: sqlite3.Connection,
) -> None:
    """``b`` (the last record) deleted and ``c`` registered with its ID: the edit's ``b`` is gone.

    Record IDs are reused (``INTEGER PRIMARY KEY``); a picture member carries its identity key,
    so it never turns into another file.

    Args:
        library_db: A library connection.
    """
    pics = _pictures(library_db, "a.jpg", "b.jpg")
    _delete_pictures(library_db, pics["b.jpg"])
    reused = _pictures(library_db, "c.jpg")["c.jpg"]
    assert reused.picture_id == pics["b.jpg"].picture_id

    saved = _save(library_db, "Trip", [pics["a.jpg"], pics["b.jpg"]])

    assert saved.dropped == 1
    assert album_repo.members(library_db, _id(library_db, saved.public_id)) == [pics["a.jpg"]]


# --- damaged database ------------------------------------------------------------------------


@pytest.mark.parametrize("public_id", ["trip", "4F1C2B8E-0000-4000-8000-000000000000"])
def test_user_album_with_a_malformed_public_id_is_skipped_with_a_warning(
    library_db: sqlite3.Connection, kodi: fakekodi.State, public_id: str
) -> None:
    """data-model §5: the album list and resolution skip that album only and log a warning.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        public_id: The malformed public ID (not a lower-case UUID).
    """
    pics = _pictures(library_db, "a.jpg")
    good = _save(library_db, "Good", [pics["a.jpg"]])
    with db.transaction(library_db):
        library_db.execute(
            "INSERT INTO album (public_id, type, name, name_key, created_at, modified_at)"
            " VALUES (?, 'standard', 'Bad', 'bad', '2024-01-01 00:00:00', '2024-01-01 00:00:00')",
            (public_id,),
        )

    listed = albums.album_list(library_db, ROOTS)
    found = albums.resolve_album(library_db, ROOTS, public_id)

    assert [view.public_id for view in listed] == SYSTEM_IDS + [good.public_id]
    assert found == []
    assert len([line for line in _warnings(kodi) if public_id in line]) == 2


# --- "delete empty albums" -------------------------------------------------------------------


def _emptying(conn: sqlite3.Connection, kodi: fakekodi.State) -> dict[str, int]:
    """Build Trip (``x``), Parent (Trip), Mixed (Trip, ``y``) and Other (``z``) over ``/m/P``.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state; ``/m/P`` becomes the one Source.

    Returns:
        The album IDs by name, and the picture IDs of ``x``, ``y`` and ``z``.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(conn, "x.jpg", "y.jpg", "z.jpg", "w.jpg")
    trip = _id(conn, _save(conn, "Trip", [pics["x.jpg"]]).public_id)
    parent = _id(conn, _save(conn, "Parent", [MemberAlbum(trip)]).public_id)
    mixed = _id(conn, _save(conn, "Mixed", [MemberAlbum(trip), pics["y.jpg"]]).public_id)
    other = _id(conn, _save(conn, "Other", [pics["z.jpg"]]).public_id)
    ids = {"Trip": trip, "Parent": parent, "Mixed": mixed, "Other": other}
    ids.update({name[0]: picture.picture_id for name, picture in pics.items()})
    return ids


def test_setting_on_deletes_the_emptied_album_and_its_emptied_parents(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Deleting ``x`` empties Trip and so Parent; Mixed keeps ``y``, Other keeps ``z``.

    Mixed loses Trip, which the cascade deletes, so it is listed as losing members.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True

    with db.transaction(library_db):
        done = deletion.delete(library_db, [ids["x"]])

    assert done == DeletionPlan(
        1,
        [Album(ids["Mixed"], "Mixed")],
        [Album(ids["Parent"], "Parent"), Album(ids["Trip"], "Trip")],
    )
    assert _user_names(library_db) == ["Mixed", "Other"]


def test_setting_off_keeps_emptied_albums(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """FR-021: with the setting off, emptied albums stay.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = False

    with db.transaction(library_db):
        done = deletion.delete(library_db, [ids["x"]])

    assert done == DeletionPlan(1, [Album(ids["Trip"], "Trip")], [])
    assert _user_names(library_db) == ["Mixed", "Other", "Parent", "Trip"]


def test_plan_deletion_lists_exactly_the_albums_the_deletion_deletes(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """The dry run lists Parent and Trip and changes nothing; the deletion then deletes them.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True
    before = list(library_db.iterdump())

    planned = deletion.plan_deletion(library_db, [ids["x"], ids["z"]])
    unchanged = list(library_db.iterdump()) == before
    with db.transaction(library_db):
        done = deletion.delete(library_db, [ids["x"], ids["z"]])

    expected = [
        Album(ids["Other"], "Other"),
        Album(ids["Parent"], "Parent"),
        Album(ids["Trip"], "Trip"),
    ]
    assert (planned.albums_to_delete, unchanged) == (expected, True)
    assert done == planned
    assert _user_names(library_db) == ["Mixed"]


def test_folder_member_emptied_by_a_deletion_empties_its_album(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Deleting the last record below folder ``f`` empties an album holding only ``f``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    pics = _pictures(library_db, "f/q.jpg")
    folder = _id(library_db, _save(library_db, "Folder", [Folder("/m/P/f")]).public_id)
    kodi.settings["delete_empty_albums"] = True

    done = _delete_pictures(library_db, pics["f/q.jpg"])

    assert done.albums_to_delete == [Album(folder, "Folder")]
    assert _user_names(library_db) == ["Mixed", "Other", "Parent", "Trip"]
    assert album_repo.members(library_db, ids["Trip"]) != []


def test_album_already_empty_is_deleted_with_any_picture_deletion(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """PRD §7.4.1: an album without members is empty, whatever emptied it, and goes too.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    empty = _id(library_db, empty_standard_album(library_db, "Empty"))
    kodi.settings["delete_empty_albums"] = True

    with db.transaction(library_db):
        done = deletion.delete(library_db, [ids["w"]])

    assert done == DeletionPlan(1, [], [Album(empty, "Empty")])


def test_deletion_of_no_record_deletes_no_album(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Unknown record IDs delete nothing, so no empty album goes either.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _emptying(library_db, kodi)
    empty_standard_album(library_db, "Empty")
    kodi.settings["delete_empty_albums"] = True

    planned = deletion.plan_deletion(library_db, [9999])

    assert planned == DeletionPlan(0, [], [])
    assert _user_names(library_db) == ["Empty", "Mixed", "Other", "Parent", "Trip"]


def test_album_whose_pictures_are_not_of_a_current_source_is_not_empty(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """An album of ``/m/Q`` records only counts 0 but has a member: it stays (T258).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    stray = add(library_db, record("/m/Q/q.jpg", "/m/Q"))["/m/Q/q.jpg"]
    _save(library_db, "Gone", [Picture(stray, "/m/Q/q.jpg")])
    kodi.settings["delete_empty_albums"] = True

    with db.transaction(library_db):
        done = deletion.delete(library_db, [ids["w"]])

    assert done.albums_to_delete == []
    assert _user_names(library_db) == ["Gone", "Mixed", "Other", "Parent", "Trip"]


# --- a save deletes no album (T258) ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "members", "public_id"),
    [("Gone", ["q"], None), ("Other", ["w"], "Other")],
    ids=["no-current-source", "with-pictures"],
)
def test_setting_on_a_save_deletes_no_album(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    name: str,
    members: list[str],
    public_id: str | None,
) -> None:
    """Bare (no members) stays, and so does the saved album and Parent (Trip only), whatever.

    ``q`` is a record of ``/m/Q``, not a current Source: an album of it alone counts 0. A save
    with no members is refused (T259, ``test_empty_album_definition``).

    Catches: a save that still runs the cascade (T186, removed by T258).

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        name: The name as typed.
        members: The picture members, by letter.
        public_id: The name of the album edited, or ``None`` for a new one.
    """
    ids = _emptying(library_db, kodi)
    ids["q"] = add(library_db, record("/m/Q/q.jpg", "/m/Q"))["/m/Q/q.jpg"]
    empty_standard_album(library_db, "Bare")
    kodi.settings["delete_empty_albums"] = True
    edited = None if public_id is None else _public_id(library_db, public_id)
    root = {"q": "/m/Q"}
    edit: list[Member] = [Picture(ids[m], f"{root.get(m, '/m/P')}/{m}.jpg") for m in members]

    done = albums.save_standard(library_db, edited, name, None, edit)

    assert done == SaveResult(_public_id(library_db, name), 0)
    left = {"Bare", "Mixed", "Other", "Parent", "Trip", name}
    assert _user_names(library_db) == sorted(left)


# --- "delete empty albums" on album deletion (T189) ------------------------------------------


def test_setting_on_album_deletion_deletes_the_albums_it_leaves_empty(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Deleting Trip empties Parent (Trip only), which goes too; Mixed keeps ``y``, Other ``z``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True

    albums.delete_albums(library_db, [_public_id(library_db, "Trip")])

    assert _user_names(library_db) == ["Mixed", "Other"]


def test_setting_on_album_deletion_returns_only_the_albums_that_lost_members_and_stay(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Parent lost Trip but was deleted with it, so only Mixed (which keeps ``y``) is returned.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True

    affected = albums.delete_albums(library_db, [_public_id(library_db, "Trip")])

    assert affected == [Album(ids["Mixed"], "Mixed")]


def test_setting_on_album_deletion_deletes_a_chain_of_emptied_parents_in_one_go(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Grand holds only Parent, which holds only Trip: deleting Trip deletes all three.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    _save(library_db, "Grand", [MemberAlbum(ids["Parent"])])
    kodi.settings["delete_empty_albums"] = True

    albums.delete_albums(library_db, [_public_id(library_db, "Trip")])

    assert _user_names(library_db) == ["Mixed", "Other"]


def test_setting_off_album_deletion_keeps_the_albums_it_leaves_empty(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """FR-021: with the setting off, Parent stays (empty) and is returned with Mixed.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = False

    affected = albums.delete_albums(library_db, [_public_id(library_db, "Trip")])

    assert affected == [Album(ids["Mixed"], "Mixed"), Album(ids["Parent"], "Parent")]
    assert _user_names(library_db) == ["Mixed", "Other", "Parent"]


def test_setting_on_deleting_two_albums_deletes_the_album_only_both_together_empty(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Both holds Trip and Other: deleting the two empties it (and Parent); Mixed stays.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _emptying(library_db, kodi)
    _save(library_db, "Both", [MemberAlbum(ids["Trip"]), MemberAlbum(ids["Other"])])
    kodi.settings["delete_empty_albums"] = True
    doomed = [_public_id(library_db, "Trip"), _public_id(library_db, "Other")]

    affected = albums.delete_albums(library_db, doomed)

    assert (affected, _user_names(library_db)) == ([Album(ids["Mixed"], "Mixed")], ["Mixed"])


def test_setting_on_album_deletion_also_deletes_albums_empty_already(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """PRD §7.4.1: Bare, without members, goes with any album deletion, here Other's.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _emptying(library_db, kodi)
    empty_standard_album(library_db, "Bare")
    kodi.settings["delete_empty_albums"] = True

    albums.delete_albums(library_db, [_public_id(library_db, "Other")])

    assert _user_names(library_db) == ["Mixed", "Parent", "Trip"]


@pytest.mark.parametrize(
    ("setting", "shrinking", "also_deleted", "left"),
    [
        (True, ["Mixed"], ["Bare", "Parent"], ["Mixed", "Other"]),
        (False, ["Mixed", "Parent"], [], ["Bare", "Mixed", "Other", "Parent"]),
    ],
    ids=["setting-on", "setting-off"],
)
def test_plan_album_deletion_names_what_the_deletion_then_does_and_changes_nothing(
    library_db: sqlite3.Connection,
    kodi: fakekodi.State,
    setting: bool,
    shrinking: list[str],
    also_deleted: list[str],
    left: list[str],
) -> None:
    """The dry run names the albums losing members and those deleted too; nothing changes.

    The deletion then returns the same shrinking albums and leaves the albums named as left.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        setting: The ``delete_empty_albums`` setting.
        shrinking: The names of the albums that lose a member and stay.
        also_deleted: The names of the albums deleted with Trip.
        left: The user albums after the deletion.
    """
    _emptying(library_db, kodi)
    empty_standard_album(library_db, "Bare")
    kodi.settings["delete_empty_albums"] = setting
    trip = _public_id(library_db, "Trip")
    before = list(library_db.iterdump())

    planned = albums.plan_album_deletion(library_db, [trip])
    unchanged = list(library_db.iterdump()) == before
    done = albums.delete_albums(library_db, [trip])

    named = ([a.name for a in planned.shrinking], [a.name for a in planned.also_deleted])
    assert (named, unchanged) == ((shrinking, also_deleted), True)
    assert (done, _user_names(library_db)) == (planned.shrinking, left)


def test_setting_on_system_and_unknown_ids_delete_nothing_and_cascade_nothing(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """FR-027: no album is deleted, so Bare (empty already) stays too.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _emptying(library_db, kodi)
    empty_standard_album(library_db, "Bare")
    kodi.settings["delete_empty_albums"] = True
    given = ["system.all-pictures", "4f1c2b8e-0000-4000-8000-000000000000"]

    planned = albums.plan_album_deletion(library_db, given)
    done = albums.delete_albums(library_db, given)

    assert (planned, done) == (albums.AlbumDeletionPlan([], []), [])
    assert _user_names(library_db) == ["Bare", "Mixed", "Other", "Parent", "Trip"]
    rows = library_db.execute("SELECT public_id FROM album WHERE type = 'system' ORDER BY id")
    assert [public_id for (public_id,) in rows] == SYSTEM_IDS


def test_setting_on_a_failing_cascade_rolls_the_album_deletion_back(
    library_db: sqlite3.Connection, kodi: fakekodi.State, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cascade runs in the deletion's transaction: a read failing while judging keeps Trip.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _emptying(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True
    trip = _public_id(library_db, "Trip")

    def fail(conn: sqlite3.Connection, album_id: int) -> bool:
        """Fail as a broken disk would.

        Args:
            conn: The deletion's connection.
            album_id: The album judged.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(albums, "is_empty_album", fail)

    with pytest.raises(sqlite3.OperationalError):
        albums.delete_albums(library_db, [trip])

    assert _user_names(library_db) == ["Mixed", "Other", "Parent", "Trip"]


# --- albums losing a member through the "delete empty albums" cascade ------------------------


def _holding(conn: sqlite3.Connection, name: str, *members: Member) -> int:
    """Save a standard album through the service and give its internal ID.

    Args:
        conn: A library connection.
        name: The name.
        *members: Its members, in order.

    Returns:
        The album's ID.
    """
    return _id(conn, _save(conn, name, list(members)).public_id)


def _cascade(conn: sqlite3.Connection, kodi: fakekodi.State) -> dict[str, int]:
    """Build A (``x``), B (A only) and D (B, ``y``) over ``/m/P``.

    Args:
        conn: A library connection.
        kodi: The fake Kodi state; ``/m/P`` becomes the one Source.

    Returns:
        The album IDs by name, and the picture ID of ``x``.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(conn, "x.jpg", "y.jpg")
    a = _holding(conn, "A", pics["x.jpg"])
    b = _holding(conn, "B", MemberAlbum(a))
    d = _holding(conn, "D", MemberAlbum(b), pics["y.jpg"])
    return {"A": a, "B": b, "D": d, "x": pics["x.jpg"].picture_id}


def test_setting_on_album_deletion_lists_the_survivor_whose_member_the_cascade_deleted(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Deleting A empties B, which goes too: D lost B and stays, so plan and deletion name D.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _cascade(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True
    a = _public_id(library_db, "A")

    planned = albums.plan_album_deletion(library_db, [a])
    done = albums.delete_albums(library_db, [a])

    assert planned == albums.AlbumDeletionPlan([Album(ids["D"], "D")], [Album(ids["B"], "B")])
    assert (done, _user_names(library_db)) == ([Album(ids["D"], "D")], ["D"])


def test_setting_on_picture_deletion_lists_the_survivor_whose_member_the_cascade_deleted(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Deleting ``x`` empties A and so B, which both go: D lost B and stays.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _cascade(library_db, kodi)
    kodi.settings["delete_empty_albums"] = True

    planned = deletion.plan_deletion(library_db, [ids["x"]])
    with db.transaction(library_db):
        done = deletion.delete(library_db, [ids["x"]])

    expected = DeletionPlan(1, [Album(ids["D"], "D")], [Album(ids["A"], "A"), Album(ids["B"], "B")])
    assert (planned, done) == (expected, expected)
    assert _user_names(library_db) == ["D"]


def test_setting_on_album_deletion_lists_the_survivor_at_the_end_of_a_deleted_chain(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """A in B in C (each the only member), C in D with ``y``: B and C go, only D shrinks.

    C lost B but is deleted itself, so it is not listed as shrinking.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "x.jpg", "y.jpg")
    a = _holding(library_db, "A", pics["x.jpg"])
    b = _holding(library_db, "B", MemberAlbum(a))
    c = _holding(library_db, "C", MemberAlbum(b))
    d = _holding(library_db, "D", MemberAlbum(c), pics["y.jpg"])
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, "A")])

    assert planned == albums.AlbumDeletionPlan([Album(d, "D")], [Album(b, "B"), Album(c, "C")])


def test_setting_on_survivor_losing_two_cascade_deleted_members_is_listed_once(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """B1 and B2 each hold only A; D holds both and ``y``: deleting A lists D once.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "x.jpg", "y.jpg")
    a = _holding(library_db, "A", pics["x.jpg"])
    b1 = _holding(library_db, "B1", MemberAlbum(a))
    b2 = _holding(library_db, "B2", MemberAlbum(a))
    d = _holding(library_db, "D", MemberAlbum(b1), MemberAlbum(b2), pics["y.jpg"])
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, "A")])

    assert planned == albums.AlbumDeletionPlan([Album(d, "D")], [Album(b1, "B1"), Album(b2, "B2")])


def test_setting_on_survivor_losing_a_member_at_both_levels_is_listed_once(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """D holds A itself and B (A only): deleting A takes A from D, then the cascade takes B.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "x.jpg", "y.jpg")
    a = _holding(library_db, "A", pics["x.jpg"])
    b = _holding(library_db, "B", MemberAlbum(a))
    d = _holding(library_db, "D", MemberAlbum(a), MemberAlbum(b), pics["y.jpg"])
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, "A")])

    assert planned == albums.AlbumDeletionPlan([Album(d, "D")], [Album(b, "B")])


def test_setting_on_smart_album_losing_a_condition_to_the_cascade_is_listed(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Smart's condition refers to B (A only): deleting A deletes B, so Smart loses it and stays.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    _define_sources(kodi, "/m/P")
    pics = _pictures(library_db, "x.jpg")
    a = _holding(library_db, "A", pics["x.jpg"])
    b = _holding(library_db, "B", MemberAlbum(a))
    smart = _smart(library_db, "Smart", b)
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, "A")])

    assert planned == albums.AlbumDeletionPlan([Album(smart, "Smart")], [Album(b, "B")])


def test_setting_off_album_deletion_lists_only_the_album_that_lost_the_deleted_one(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """No cascade: B (now empty) loses A and stays; D keeps B and is not listed.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    ids = _cascade(library_db, kodi)
    kodi.settings["delete_empty_albums"] = False
    a = _public_id(library_db, "A")

    planned = albums.plan_album_deletion(library_db, [a])
    done = albums.delete_albums(library_db, [a])

    assert planned == albums.AlbumDeletionPlan([Album(ids["B"], "B")], [])
    assert (done, _user_names(library_db)) == ([Album(ids["B"], "B")], ["B", "D"])
