"""Tests of the empty album definition (task T258, PRD §7.5, §7.4.1, FR-021, 2026-12-07).

An empty album is a standard album without members (no picture, folder or album member row) or
a smart album without date, place, folder or album conditions (the media type alone does not
count). The result count does not matter: an album with members or conditions whose result is 0
is not empty, and "Delete empty albums automatically" never deletes it. A smart album whose
definition cannot be read and the system albums are never empty.

- ``library.albums.is_empty_album`` decides it.
- The cascade after a picture deletion (``library.deletion``) and an album deletion
  (``plan_album_deletion`` and ``delete_albums``) deletes the albums empty by it, chains included:
  an album that loses its last member album, or a smart album that loses the last condition on
  a deleted album, is empty in turn.
- A save of either album manager deletes no album. A standard save whose members all pointed at
  what was deleted since the edit began (FR-054) is refused as an empty album, writing nothing.

Records under ``/m/P`` come from ``library_builder``; ``/m/P`` is the one Source in
``sources.xml``; ``/m/Q/q.jpg`` is a record of a Source Kodi does not have, so no album result
counts it. Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Dict

import fakekodi
import pytest
from picturelib.domain.albums import Member, MemberAlbum, Picture
from picturelib.domain.smart import Condition, SmartQuery
from picturelib.library import albums, deletion
from picturelib.library.deletion import Album, DeletionPlan
from picturelib.storage import albums as album_repo
from picturelib.storage import db

from integration.library_builder import (
    EVERY_FILE,
    add,
    empty_standard_album,
    record,
    smart_album,
    smart_query,
)

# A folder condition no record meets: a smart album with it has a condition and no result.
NOWHERE = {"folder": [Condition("last_folder", "eq", "없음")]}  # "none"
IMAGES_ONLY = {"media": [Condition("media_type", "is", "image")]}
STRAY = "/m/Q/q.jpg"


@pytest.fixture
def pics(library_db: sqlite3.Connection, kodi: fakekodi.State) -> dict[str, int]:
    """Register ``x``, ``y`` and ``z`` below the one Source ``/m/P``, and the stray ``q``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.

    Returns:
        The record IDs by letter.
    """
    source = "<source><name>P</name><path>/m/P/</path></source>"
    text = f"<sources><pictures>{source}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")
    ids = add(library_db, *(record(f"/m/P/{name}.jpg") for name in "xyz"))
    stray = add(library_db, record(STRAY, "/m/Q"))[STRAY]
    return {**{name: ids[f"/m/P/{name}.jpg"] for name in "xyz"}, "q": stray}


def _picture(pics: dict[str, int], name: str) -> Picture:
    """Give a registered picture as a member.

    Args:
        pics: The record IDs by letter.
        name: The letter.

    Returns:
        The picture member.
    """
    key = STRAY if name == "q" else f"/m/P/{name}.jpg"
    return Picture(pics[name], key)


def _id(conn: sqlite3.Connection, public_id: str) -> int:
    """Give an album's internal ID.

    Args:
        conn: A library connection.
        public_id: Its public ID.

    Returns:
        The ID.
    """
    row = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()
    return int(row[0])


def _standard(conn: sqlite3.Connection, name: str, *members: Member) -> int:
    """Save a standard album through the service.

    Args:
        conn: A library connection.
        name: The name.
        *members: Its members, in order.

    Returns:
        Its internal ID.
    """
    return _id(conn, albums.save_standard(conn, None, name, None, list(members)).public_id)


def _bare(conn: sqlite3.Connection, name: str) -> int:
    """Store a standard album without members, as an import or a deletion leaves one.

    The save refuses an empty member list (T259), so it goes through the repository.

    Args:
        conn: A library connection.
        name: The name.

    Returns:
        Its internal ID.
    """
    return _id(conn, empty_standard_album(conn, name))


def _smart(conn: sqlite3.Connection, name: str, query: SmartQuery) -> int:
    """Store a smart album directly, as a library from before the save's checks may hold it.

    Args:
        conn: A library connection.
        name: The name.
        query: Its definition.

    Returns:
        Its internal ID.
    """
    return _id(conn, smart_album(conn, name, query))


def _in(conn: sqlite3.Connection, album_id: int, op: str = "in") -> dict[str, list[Condition]]:
    """Give one ``album`` condition on an album.

    Args:
        conn: A library connection.
        album_id: The album.
        op: ``in`` or ``not_in``.

    Returns:
        The conditions of the ``album`` category.
    """
    row = conn.execute("SELECT public_id FROM album WHERE id = ?", (album_id,)).fetchone()
    return {"album": [Condition("album", op, str(row[0]))]}


def _public_id(conn: sqlite3.Connection, album_id: int) -> str:
    """Give an album's public ID.

    Args:
        conn: A library connection.
        album_id: Its internal ID.

    Returns:
        The public ID.
    """
    row = conn.execute("SELECT public_id FROM album WHERE id = ?", (album_id,)).fetchone()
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


def _delete_records(conn: sqlite3.Connection, *picture_ids: int) -> DeletionPlan:
    """Delete picture records through the one deletion path, as remove, clean and update do.

    Args:
        conn: A library connection.
        *picture_ids: The records.

    Returns:
        What was deleted.
    """
    with db.transaction(conn):
        return deletion.delete(conn, list(picture_ids))


def _damaged(conn: sqlite3.Connection) -> int:
    """Store a smart album whose definition cannot be read: its album category row is gone.

    Args:
        conn: A library connection.

    Returns:
        Its internal ID.
    """
    album_id = _smart(conn, "Damaged", smart_query({}))
    with db.transaction(conn):
        conn.execute(
            "DELETE FROM smart_category WHERE category = 'album' AND album_id = ?", (album_id,)
        )
    return album_id


def _system(conn: sqlite3.Connection) -> int:
    """Give the All pictures system album, which has neither members nor conditions.

    Args:
        conn: A library connection.

    Returns:
        Its internal ID.
    """
    return _id(conn, "system.all-pictures")


# --- the predicate -------------------------------------------------------------------------------

_Build = Callable[[sqlite3.Connection, Dict[str, int]], int]

CASES: dict[str, tuple[_Build, bool]] = {
    "standard-without-members": (lambda c, p: _bare(c, "Bare"), True),
    "standard-of-a-picture-no-source-has": (
        lambda c, p: _standard(c, "Stray", _picture(p, "q")),
        False,
    ),
    "standard-of-an-album-without-members": (
        lambda c, p: _standard(c, "Holder", MemberAlbum(_bare(c, "Bare"))),
        False,
    ),
    "smart-without-conditions": (lambda c, p: _smart(c, "None", smart_query({})), True),
    "smart-of-the-media-type-only": (
        lambda c, p: _smart(c, "Images", smart_query(IMAGES_ONLY)),
        True,
    ),
    "smart-matching-nothing": (lambda c, p: _smart(c, "Nowhere", smart_query(NOWHERE)), False),
    "smart-of-media-and-a-folder-condition": (
        lambda c, p: _smart(c, "All", smart_query({**IMAGES_ONLY, "folder": [EVERY_FILE]})),
        False,
    ),
    "smart-damaged": (lambda c, p: _damaged(c), False),
    "system": (lambda c, p: _system(c), False),
}


@pytest.mark.parametrize(("case", "empty"), [(k, v[1]) for k, v in CASES.items()], ids=list(CASES))
def test_an_album_is_empty_only_without_members_or_conditions(
    library_db: sqlite3.Connection, pics: dict[str, int], case: str, empty: bool
) -> None:
    """Members and conditions decide, not the result count; the media type alone is no condition.

    Catches: judging by the result count (the stray, holder and nowhere cases are 0), counting
    the media type as a condition, taking a damaged definition or a system album as empty.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        case: The album built.
        empty: Whether it is empty.
    """
    album_id = CASES[case][0](library_db, pics)

    assert albums.is_empty_album(library_db, album_id) is empty


# --- picture deletion ----------------------------------------------------------------------------


def _zero_results(conn: sqlite3.Connection, pics: dict[str, int]) -> None:
    """Build albums with members or conditions and no result.

    Stray holds only ``q``; Nowhere matches no record; Of Nowhere holds only Nowhere.

    Args:
        conn: A library connection.
        pics: The record IDs by letter.
    """
    _standard(conn, "Stray", _picture(pics, "q"))
    _standard(conn, "Of Nowhere", MemberAlbum(_smart(conn, "Nowhere", smart_query(NOWHERE))))


def test_picture_deletion_keeps_albums_with_members_or_conditions_but_no_result(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """With the setting on, deleting ``x`` deletes none of them: none is empty.

    Catches: the cascade judging by the result count, which is 0 for all three.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    _zero_results(library_db, pics)
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, pics["x"])

    assert done == DeletionPlan(1, [], [])
    assert _user_names(library_db) == ["Nowhere", "Of Nowhere", "Stray"]


def test_picture_deletion_keeps_an_album_whose_remaining_member_reaches_no_picture(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """Trip holds ``x`` and the stray ``q``: deleting ``x`` leaves it a member, so it stays.

    Catches: deleting an album that lost members because its result is 0 now.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    trip = _standard(library_db, "Trip", _picture(pics, "x"), _picture(pics, "q"))
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, pics["x"])

    assert done == DeletionPlan(1, [Album(trip, "Trip")], [])


def test_picture_deletion_keeps_a_smart_album_whose_conditions_no_longer_match(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """Images (every image) keeps its conditions when every image goes: it stays.

    Catches: deleting a smart album whose result count became 0.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    _smart(library_db, "Images", smart_query({**IMAGES_ONLY, "folder": [EVERY_FILE]}))
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, pics["x"], pics["y"], pics["z"], pics["q"])

    assert (done, _user_names(library_db)) == (DeletionPlan(4, [], []), ["Images"])


@pytest.mark.parametrize(("setting", "left"), [(True, []), (False, ["A", "B", "C"])])
def test_picture_deletion_takes_a_chain_of_albums_that_lose_their_last_member(
    library_db: sqlite3.Connection,
    pics: dict[str, int],
    kodi: fakekodi.State,
    setting: bool,
    left: list[str],
) -> None:
    """A holds ``x``, B only A, C only B: deleting ``x`` empties A, then B, then C.

    B and C have a member until the album they hold goes, so the cascade judges again after
    each deletion. With the setting off all three stay.

    Catches: a cascade that stops after one pass, or that runs with the setting off.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
        setting: ``delete_empty_albums``.
        left: The user albums left.
    """
    a = _standard(library_db, "A", _picture(pics, "x"))
    _standard(library_db, "C", MemberAlbum(_standard(library_db, "B", MemberAlbum(a))))
    kodi.settings["delete_empty_albums"] = setting

    _delete_records(library_db, pics["x"])

    assert _user_names(library_db) == left


def test_picture_deletion_takes_a_chain_through_an_album_condition(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """S's only condition is "in A", C holds only S: deleting ``x`` (A's only member) takes all.

    Catches: a cascade that does not judge again a smart album that lost its last condition,
    or the standard album holding it.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    a = _standard(library_db, "A", _picture(pics, "x"))
    s = _smart(library_db, "S", smart_query(_in(library_db, a)))
    c = _standard(library_db, "C", MemberAlbum(s))
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, pics["x"])

    assert done == DeletionPlan(1, [], [Album(a, "A"), Album(c, "C"), Album(s, "S")])
    assert _user_names(library_db) == []


# --- album deletion ------------------------------------------------------------------------------


def test_album_deletion_keeps_albums_with_members_or_conditions_but_no_result(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """With the setting on, deleting Other (``y``) deletes none of the albums of no result.

    Catches: the album deletion's cascade judging by the result count.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    _zero_results(library_db, pics)
    other = _public_id(library_db, _standard(library_db, "Other", _picture(pics, "y")))
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [other])
    albums.delete_albums(library_db, [other])

    assert planned == albums.AlbumDeletionPlan([], [])
    assert _user_names(library_db) == ["Nowhere", "Of Nowhere", "Stray"]


def test_album_deletion_takes_a_chain_of_albums_that_lose_their_last_member(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """B holds only A, C only B, D holds C and ``y``: deleting A takes B and C; D shrinks.

    Catches: a cascade that stops after the first album it deletes.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    a = _standard(library_db, "A", _picture(pics, "x"))
    b = _standard(library_db, "B", MemberAlbum(a))
    c = _standard(library_db, "C", MemberAlbum(b))
    d = _standard(library_db, "D", MemberAlbum(c), _picture(pics, "y"))
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, a)])
    shrinking = albums.delete_albums(library_db, [_public_id(library_db, a)])

    assert planned == albums.AlbumDeletionPlan([Album(d, "D")], [Album(b, "B"), Album(c, "C")])
    assert (shrinking, _user_names(library_db)) == ([Album(d, "D")], ["D"])


def test_album_deletion_takes_a_chain_through_an_album_condition(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """S's only condition is "not in A", C holds only S: deleting A takes S, then C.

    Catches: a cascade that does not judge again the standard album holding a smart album the
    cascade deleted.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    a = _standard(library_db, "A", _picture(pics, "x"))
    s = _smart(library_db, "S", smart_query(_in(library_db, a, "not_in")))
    c = _standard(library_db, "C", MemberAlbum(s))
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, a)])

    assert planned == albums.AlbumDeletionPlan([], [Album(c, "C"), Album(s, "S")])


def test_album_deletion_keeps_a_smart_album_left_with_a_condition_matching_nothing(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """S is "nowhere AND in A": deleting A leaves it "nowhere", a condition, so it shrinks.

    Catches: deleting a smart album that lost a condition because its result count is 0.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    a = _standard(library_db, "A", _picture(pics, "x"))
    s = _smart(library_db, "S", smart_query({**NOWHERE, **_in(library_db, a)}))
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [_public_id(library_db, a)])

    assert planned == albums.AlbumDeletionPlan([Album(s, "S")], [])


def test_album_deletion_with_the_setting_on_deletes_a_media_only_smart_album(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """Images has the media type only: empty, so any album deletion takes it.

    Catches: counting the media type as a condition.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    images = _smart(library_db, "Images", smart_query(IMAGES_ONLY))
    other = _public_id(library_db, _standard(library_db, "Other", _picture(pics, "y")))
    kodi.settings["delete_empty_albums"] = True

    planned = albums.plan_album_deletion(library_db, [other])

    assert planned == albums.AlbumDeletionPlan([], [Album(images, "Images")])


# --- saves delete no album -----------------------------------------------------------------------


def test_standard_save_of_an_album_without_result_deletes_no_album(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """With the setting on, saving Stray (``q`` only) keeps it and the empty Bare.

    Catches: a save that still runs the cascade.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    _bare(library_db, "Bare")
    kodi.settings["delete_empty_albums"] = True

    albums.save_standard(library_db, None, "Stray", None, [_picture(pics, "q")])

    assert _user_names(library_db) == ["Bare", "Stray"]


def test_smart_save_of_an_album_without_result_deletes_no_album(
    library_db: sqlite3.Connection, pics: dict[str, int], kodi: fakekodi.State
) -> None:
    """With the setting on, saving Nowhere keeps it and the empty Bare.

    Catches: a smart save that still runs the cascade.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        kodi: The fake Kodi state.
    """
    _bare(library_db, "Bare")
    kodi.settings["delete_empty_albums"] = True

    albums.save_smart(library_db, None, "Nowhere", None, smart_query(NOWHERE))

    assert _user_names(library_db) == ["Bare", "Nowhere"]


@pytest.mark.parametrize("gone", ["picture", "album"])
def test_new_standard_album_whose_members_were_all_deleted_meanwhile_is_refused(
    library_db: sqlite3.Connection, pics: dict[str, int], gone: str
) -> None:
    """Every member was deleted since the edit began (FR-054): the save is refused, no album.

    Catches: saving an album left without members after leaving out what was deleted.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
        gone: What the one member points at.
    """
    if gone == "picture":
        member: Member = _picture(pics, "x")
        _delete_records(library_db, pics["x"])
    else:
        old = _standard(library_db, "Old", _picture(pics, "x"))
        member = MemberAlbum(old)
        albums.delete_albums(library_db, [_public_id(library_db, old)])
    before = list(library_db.iterdump())

    with pytest.raises(albums.EmptyAlbumError):
        albums.save_standard(library_db, None, "New", None, [member])

    assert list(library_db.iterdump()) == before


def test_edited_standard_album_whose_members_were_all_deleted_meanwhile_keeps_what_it_was(
    library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """Trip (``x``, ``y``) edited to "Holiday" of ``x``; ``x`` is deleted first: refused.

    Catches: writing the new name or the member rows before refusing.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
    """
    trip_id = _standard(library_db, "Trip", _picture(pics, "x"), _picture(pics, "y"))
    trip = _public_id(library_db, trip_id)
    _delete_records(library_db, pics["x"])
    before = list(library_db.iterdump())

    with pytest.raises(albums.EmptyAlbumError):
        albums.save_standard(library_db, trip, "Holiday", None, [_picture(pics, "x")])

    assert list(library_db.iterdump()) == before


def test_standard_save_keeping_one_member_after_leaving_out_the_deleted_ones_is_saved(
    library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """``x`` deleted meanwhile, ``y`` kept: the save stores ``y`` and counts ``x`` left out.

    Catches: refusing every save that left a member out.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
    """
    _delete_records(library_db, pics["x"])

    saved = albums.save_standard(
        library_db, None, "New", None, [_picture(pics, "x"), _picture(pics, "y")]
    )

    assert saved.dropped == 1
    assert _user_names(library_db) == ["New"]


# --- T259: the refusal names what was left out; an empty member list is refused ------------------


def test_refusal_after_leaving_out_the_deleted_members_carries_them_in_order(
    library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """``y`` and ``x`` given, both deleted meanwhile: the error carries ``y`` then ``x``.

    The album manager names them with the labels it shows (T259).

    Catches: an error that carries no member, or loses the given order.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
    """
    _delete_records(library_db, pics["x"], pics["y"])

    with pytest.raises(albums.EmptyAlbumError) as refused:
        albums.save_standard(
            library_db, None, "New", None, [_picture(pics, "y"), _picture(pics, "x")]
        )

    assert refused.value.members == [
        Picture(pics["y"], "/m/P/y.jpg"),
        Picture(pics["x"], "/m/P/x.jpg"),
    ]


def test_new_standard_album_with_no_members_is_refused_writing_nothing(
    library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """``save_standard`` of a new album with an empty member list: refused, no album (T259).

    Catches: a library that still creates an empty album when the caller sends no member.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
    """
    before = list(library_db.iterdump())

    with pytest.raises(albums.EmptyAlbumError) as refused:
        albums.save_standard(library_db, None, "New", None, [])

    assert refused.value.members == []
    assert list(library_db.iterdump()) == before


def test_edited_standard_album_saved_with_no_members_keeps_its_name_and_members(
    library_db: sqlite3.Connection, pics: dict[str, int]
) -> None:
    """Trip (``x``, ``y``) saved as "Holiday" with no member: refused; Trip keeps both (T259).

    Catches: emptying the album, or writing the new name before refusing.

    Args:
        library_db: A library connection.
        pics: The record IDs by letter.
    """
    trip_id = _standard(library_db, "Trip", _picture(pics, "x"), _picture(pics, "y"))
    trip = _public_id(library_db, trip_id)
    before = list(library_db.iterdump())

    with pytest.raises(albums.EmptyAlbumError) as refused:
        albums.save_standard(library_db, trip, "Holiday", None, [])

    assert refused.value.members == []
    assert list(library_db.iterdump()) == before
    assert _user_names(library_db) == ["Trip"]
    assert album_repo.members(library_db, trip_id) == [
        Picture(pics["x"], "/m/P/x.jpg"),
        Picture(pics["y"], "/m/P/y.jpg"),
    ]
