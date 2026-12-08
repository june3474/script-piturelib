"""Service-level tests of saving and deleting smart albums (tasks T114, T119, PRD §7.4.1, §7.8, §8).

- ``save_smart``: a new album gets a new UUID, an edit keeps its public
  ID; the checks run name, conditions, parentheses, cycle, then value forms, and a refused save
  changes nothing. ``album`` conditions on albums deleted since the edit began are left out, the
  parentheses tidied, and counted (FR-054), before the conditions check. The poster follows the
  standard save's rules.
- T227: a definition without date, place, folder or album conditions (none, or the media type
  alone) is refused with ``no_conditions`` by the save, Check and ``check_smart``.
- ``check_smart_album``, the manager's Check: the same checks in the same order, writing nothing,
  then the accessible result; conditions on deleted albums are not left out there (but for the
  conditions check, which judges the definition as the save stores it).
- Deleting an album a smart album refers to removes the condition and tidies the parentheses
  (data-model §6.3); the smart album is listed as losing a condition.
- "Delete empty albums automatically" covers smart albums: on a picture deletion and an album
  deletion (FR-021, T189). Only a smart album without date, place, folder or album conditions is
  empty (T227, T258): one left so by the deletion of the albums they referred to goes in the same
  cascade, named beforehand; one with conditions stays, whatever its result count; a damaged
  definition never goes. A save deletes no album (T258).

Records under ``/m/P`` come from ``library_builder``; ``/m/P`` is the one Source in
``sources.xml`` where the save reads the current Sources. Every expected value is a hand-written
literal.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Callable, NamedTuple, cast

import fakekodi
import pytest
from picturelib.domain.albums import Member, MemberAlbum, Picture
from picturelib.domain.smart import Condition, SmartQuery, ValidationError, ValidationLocation
from picturelib.library import albums, deletion
from picturelib.library.deletion import Album, DeletionPlan
from picturelib.storage import db, smart

from integration.library_builder import (
    EVERY_FILE,
    add,
    empty_standard_album,
    record,
    smart_album,
    smart_query,
)

# The media type alone selects nothing (T227): these also hold a condition every file meets.
IMAGES = {"media": [Condition("media_type", "is", "image")], "folder": [EVERY_FILE]}
VIDEOS = {"media": [Condition("media_type", "is", "video")], "folder": [EVERY_FILE]}


def _define_sources(kodi: fakekodi.State, *paths: str) -> None:
    """Replace ``special://profile/sources.xml`` with one picture Source per path.

    Args:
        kodi: The fake Kodi state.
        *paths: The Source paths.
    """
    sources = "".join(
        f"<source><name>s{index}</name><path>{path}</path></source>"
        for index, path in enumerate(paths)
    )
    text = f"<sources><pictures>{sources}</pictures></sources>"
    (kodi.special["profile"] / "sources.xml").write_text(text, encoding="utf-8")


@pytest.fixture
def library(library_db: sqlite3.Connection, kodi: fakekodi.State) -> dict[str, int]:
    """Give a library of three images and two clips below the one Source ``/m/P``.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.

    Returns:
        The record IDs by file name.
    """
    _define_sources(kodi, "/m/P")
    names = ("a.jpg", "b.mp4", "c.jpg", "d.jpg", "e.mov")
    ids = add(library_db, *(record(f"/m/P/{name}") for name in names))
    return {name: ids[f"/m/P/{name}"] for name in names}


def _row(conn: sqlite3.Connection, public_id: str) -> tuple[int, str, str]:
    """Read an album's internal ID, type and name.

    Args:
        conn: A library connection.
        public_id: The album's public ID.

    Returns:
        ``(id, type, name)``.
    """
    row = conn.execute(
        "SELECT id, type, name FROM album WHERE public_id = ?", (public_id,)
    ).fetchone()
    return int(row[0]), str(row[1]), str(row[2])


def _user_names(conn: sqlite3.Connection) -> list[str]:
    """List the user album names.

    Args:
        conn: A library connection.

    Returns:
        The names, sorted.
    """
    rows = conn.execute("SELECT name FROM album WHERE type <> 'system' ORDER BY name")
    return [str(name) for (name,) in rows]


def _stored(conn: sqlite3.Connection, public_id: str) -> SmartQuery | None:
    """Load a smart album's stored definition.

    Args:
        conn: A library connection.
        public_id: The album's public ID.

    Returns:
        The definition.
    """
    return smart.load_smart(conn, _row(conn, public_id)[0])


def _save(
    conn: sqlite3.Connection,
    name: str,
    query: SmartQuery,
    public_id: str | None = None,
    poster_id: int | None = None,
) -> albums.SaveResult:
    """Save a smart album through the service.

    Args:
        conn: A library connection.
        name: The name as typed.
        query: The definition.
        public_id: The album being edited, or ``None`` for a new one.
        poster_id: The designated poster.

    Returns:
        What the save did.
    """
    return albums.save_smart(conn, public_id, name, poster_id, query)


# --- creating and editing ---------------------------------------------------------------------


@pytest.mark.usefixtures("library")
def test_new_smart_album_gets_a_uuid_and_stores_its_definition(
    library_db: sqlite3.Connection,
) -> None:
    """A new album is of type smart, has a lower-case UUID and loads back as saved.

    Args:
        library_db: A library connection.
    """
    query = smart_query(IMAGES, limit=2)

    saved = _save(library_db, " 사진 ", query)  # "photos"

    assert str(uuid.UUID(saved.public_id)) == saved.public_id
    assert (_row(library_db, saved.public_id)[1:], saved.dropped) == (("smart", "사진"), 0)
    assert _stored(library_db, saved.public_id) == query


@pytest.mark.usefixtures("library")
def test_edit_keeps_the_public_id_and_replaces_name_and_definition(
    library_db: sqlite3.Connection,
) -> None:
    """Renamed "Clips" with videos only: same public ID, new name, new definition.

    Args:
        library_db: A library connection.
    """
    first = _save(library_db, "Images", smart_query(IMAGES)).public_id

    edited = _save(library_db, "Clips", smart_query(VIDEOS), public_id=first)

    assert edited.public_id == first
    assert _row(library_db, first)[1:] == ("smart", "Clips")
    assert _stored(library_db, first) == smart_query(VIDEOS)


@pytest.mark.usefixtures("library")
def test_name_equal_after_case_folding_is_a_duplicate_and_nothing_is_written(
    library_db: sqlite3.Connection,
) -> None:
    """A standard album "Trip" exists: a smart "TRIP" is refused.

    Args:
        library_db: A library connection.
    """
    empty_standard_album(library_db, "Trip")
    before = list(library_db.iterdump())

    with pytest.raises(albums.DuplicateNameError):
        _save(library_db, "TRIP", smart_query(IMAGES))

    assert list(library_db.iterdump()) == before


@pytest.mark.parametrize("kind", ["standard", "system", "unknown"])
@pytest.mark.usefixtures("library")
def test_saving_over_an_album_that_is_not_smart_is_refused(
    library_db: sqlite3.Connection, kind: str
) -> None:
    """Only a smart album can be edited as one.

    Args:
        library_db: A library connection.
        kind: What the edited public ID names.
    """
    public_id = {
        "standard": empty_standard_album(library_db, "Trip"),
        "system": "system.all-pictures",
        "unknown": "00000000-0000-4000-8000-000000000000",
    }[kind]

    with pytest.raises(albums.UnknownAlbumError):
        _save(library_db, "Smart", smart_query(IMAGES), public_id=public_id)


# --- the check order: name, parentheses, cycle, value forms -----------------------------------

UNBALANCED = ValidationError(ValidationLocation(1, None, "open"), "unbalanced_parens")
BAD_LIMIT = ValidationError(ValidationLocation(None, None, "limit"), "bad_limit")


class _Loop(NamedTuple):
    """A smart album ``Loop`` that the standard album ``Holder`` holds, and an unrelated ``Other``.

    Attributes:
        loop: Loop's public ID.
        holder: Holder's public ID.
        other: Other's public ID.
    """

    loop: str
    holder: str
    other: str


@pytest.fixture
def loop(library_db: sqlite3.Connection, library: dict[str, int]) -> _Loop:
    """Save Loop (images), Holder (Loop) and Other (a).

    Args:
        library_db: A library connection.
        library: The record IDs by file name.

    Returns:
        The public IDs.
    """
    loop_id = _save(library_db, "Loop", smart_query(IMAGES)).public_id
    holder = albums.save_standard(
        library_db, None, "Holder", None, [MemberAlbum(_row(library_db, loop_id)[0])]
    ).public_id
    other = albums.save_standard(
        library_db, None, "Other", None, [Picture(library["a.jpg"], "/m/P/a.jpg")]
    ).public_id
    return _Loop(loop_id, holder, other)


def _edit(
    names: _Loop, *, bracket: bool = False, cycle: bool = False, value: bool = False
) -> SmartQuery:
    """Build Loop's edited definition with the chosen problems.

    Args:
        names: The albums of :func:`loop`.
        bracket: Open a parenthesis before "taken after 2024-01-01" and never close it.
        cycle: Refer to Holder, which holds Loop, instead of Other.
        value: Set the limit to 0.

    Returns:
        The definition.
    """
    query = smart_query(
        {
            "date": [Condition("taken", "after", "2024-01-01")],
            "album": [Condition("album", "in", names.holder if cycle else names.other)],
        },
        limit=0 if value else None,
    )
    categories = list(query.categories)
    categories[1] = categories[1]._replace(open=int(bracket))
    return query._replace(categories=tuple(categories))


@pytest.mark.parametrize(
    ("name", "problems", "refusal"),
    [
        ("", {"bracket": True, "cycle": True, "value": True}, albums.AlbumNameError),
        ("other", {"bracket": True, "cycle": True, "value": True}, albums.DuplicateNameError),
        ("Loop", {"bracket": True, "cycle": True, "value": True}, albums.SmartQueryInvalid),
        ("Loop", {"bracket": True}, albums.SmartQueryInvalid),
        ("Loop", {"cycle": True, "value": True}, albums.AlbumCycleError),
        ("Loop", {"cycle": True}, albums.AlbumCycleError),
        ("Loop", {"value": True}, albums.SmartQueryInvalid),
    ],
    ids=[
        "name-first",
        "duplicate-before-brackets",
        "brackets-before-cycle",
        "brackets-alone",
        "cycle-before-values",
        "cycle-alone",
        "values-alone",
    ],
)
def test_checks_run_name_brackets_cycle_values_and_a_refused_save_writes_nothing(
    library_db: sqlite3.Connection,
    loop: _Loop,
    name: str,
    problems: dict[str, bool],
    refusal: type[Exception],
) -> None:
    """The first check that fails decides the refusal; the library stays as it was.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
        name: The name as typed.
        problems: The problems of the edited definition.
        refusal: The expected exception.
    """
    before = list(library_db.iterdump())

    with pytest.raises(refusal):
        _save(library_db, name, _edit(loop, **problems), public_id=loop.loop)

    assert list(library_db.iterdump()) == before


def test_bracket_refusal_carries_only_the_bracket_errors(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """The limit is wrong too, but the bracket check reports the unclosed bracket alone.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _save(library_db, "Loop", _edit(loop, bracket=True, value=True), public_id=loop.loop)

    assert refused.value.errors == [UNBALANCED]


def test_brackets_on_a_category_without_conditions_are_a_bracket_error(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """Place has no condition but "(" and ")": both are refused.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    query = _edit(loop)
    categories = list(query.categories)
    categories[2] = categories[2]._replace(open=1, close=1)

    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _save(library_db, "Loop", query._replace(categories=tuple(categories)), public_id=loop.loop)

    assert refused.value.errors == [
        ValidationError(ValidationLocation(2, None, "open"), "empty_category_parens"),
        ValidationError(ValidationLocation(2, None, "close"), "empty_category_parens"),
    ]


def test_cycle_refusal_names_the_albums_on_it(library_db: sqlite3.Connection, loop: _Loop) -> None:
    """Loop (renamed Loop 2) -> Holder -> Loop.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    with pytest.raises(albums.AlbumCycleError) as refused:
        _save(library_db, "Loop 2", _edit(loop, cycle=True), public_id=loop.loop)

    assert refused.value.names == ["Loop 2", "Holder", "Loop 2"]


def test_smart_album_in_its_own_condition_is_a_cycle(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """Loop -> Loop.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    query = smart_query({"album": [Condition("album", "in", loop.loop)]})

    with pytest.raises(albums.AlbumCycleError) as refused:
        _save(library_db, "Loop", query, public_id=loop.loop)

    assert refused.value.names == ["Loop", "Loop"]


def test_value_refusal_carries_the_value_errors(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """Limit 0.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _save(library_db, "Loop", _edit(loop, value=True), public_id=loop.loop)

    assert refused.value.errors == [BAD_LIMIT]


# --- check_smart_album: the manager's Check runs the save's checks and writes nothing ---------

ROOTS = ("/m/P",)


def _check(
    conn: sqlite3.Connection, name: str, query: SmartQuery, public_id: str | None = None
) -> list[int]:
    """Check an edit as the manager's Check does.

    Args:
        conn: A library connection.
        name: The name as typed.
        query: The definition.
        public_id: The album being edited, or ``None`` for a new one.

    Returns:
        The accessible result.
    """
    return albums.check_smart_album(conn, ROOTS, public_id, name, query)


@pytest.mark.parametrize(
    ("name", "problems", "refusal"),
    [
        ("", {"bracket": True, "cycle": True, "value": True}, albums.AlbumNameError),
        ("가" * 21, {"bracket": True, "cycle": True, "value": True}, albums.AlbumNameError),
        ("other", {"bracket": True, "cycle": True, "value": True}, albums.DuplicateNameError),
        ("Loop", {"bracket": True, "cycle": True, "value": True}, albums.SmartQueryInvalid),
        ("Loop", {"cycle": True, "value": True}, albums.AlbumCycleError),
        ("Loop", {"cycle": True}, albums.AlbumCycleError),
        ("Loop", {"value": True}, albums.SmartQueryInvalid),
    ],
    ids=[
        "name-first",
        "name-too-wide",
        "duplicate-before-brackets",
        "brackets-before-cycle",
        "cycle-before-values",
        "cycle-alone",
        "values-alone",
    ],
)
def test_check_runs_name_brackets_cycle_values_and_writes_nothing(
    library_db: sqlite3.Connection,
    loop: _Loop,
    name: str,
    problems: dict[str, bool],
    refusal: type[Exception],
) -> None:
    """Check refuses with the first failing check, in the save's order; nothing is written.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
        name: The name as typed.
        problems: The problems of the edited definition.
        refusal: The expected exception.
    """
    before = list(library_db.iterdump())

    with pytest.raises(refusal):
        _check(library_db, name, _edit(loop, **problems), public_id=loop.loop)

    assert list(library_db.iterdump()) == before


@pytest.mark.parametrize(
    ("problems", "errors"),
    [({"bracket": True, "value": True}, [UNBALANCED]), ({"value": True}, [BAD_LIMIT])],
    ids=["brackets-alone-reported", "values"],
)
def test_check_refusal_carries_the_errors_of_the_failing_check(
    library_db: sqlite3.Connection,
    loop: _Loop,
    problems: dict[str, bool],
    errors: list[ValidationError],
) -> None:
    """The bracket check reports only the bracket errors; the value check the rest.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
        problems: The problems of the edited definition.
        errors: The errors the refusal carries.
    """
    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _check(library_db, "Loop", _edit(loop, **problems), public_id=loop.loop)

    assert refused.value.errors == errors


def test_check_does_not_count_the_edited_albums_own_name_as_a_duplicate(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """Loop, checked as "LOOP", is no duplicate of itself (its files are not on disk: no result).

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    assert _check(library_db, " LOOP ", _edit(loop), public_id=loop.loop) == []


@pytest.mark.parametrize(
    "typed", ["CAFE\u0301", "café", "  Café  "], ids=["nfd-upper", "lower", "padded"]
)
@pytest.mark.usefixtures("library")
def test_check_of_a_new_album_refuses_a_name_equal_after_nfc_and_case_folding(
    library_db: sqlite3.Connection, typed: str
) -> None:
    """A standard album "Café" (NFC) exists: a new smart album may not take its name.

    Args:
        library_db: A library connection.
        typed: The new album's name, as typed.
    """
    empty_standard_album(library_db, "Café")

    with pytest.raises(albums.DuplicateNameError):
        _check(library_db, typed, smart_query(IMAGES))


def test_check_names_the_albums_of_a_smart_standard_smart_cycle_and_writes_nothing(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """Loop (renamed Loop 2) "in Holder", which holds Loop: Loop 2 > Holder > Loop 2.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    before = list(library_db.iterdump())

    with pytest.raises(albums.AlbumCycleError) as refused:
        _check(library_db, "Loop 2", _edit(loop, cycle=True), public_id=loop.loop)

    assert refused.value.names == ["Loop 2", "Holder", "Loop 2"]
    assert list(library_db.iterdump()) == before


def test_check_of_a_smart_album_in_its_own_condition_is_a_cycle(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """Loop "in Loop": Loop > Loop.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    query = smart_query({"album": [Condition("album", "in", loop.loop)]})

    with pytest.raises(albums.AlbumCycleError) as refused:
        _check(library_db, "Loop", query, public_id=loop.loop)

    assert refused.value.names == ["Loop", "Loop"]


def test_check_of_a_new_album_in_the_album_that_holds_another_is_no_cycle(
    library_db: sqlite3.Connection, loop: _Loop
) -> None:
    """A new album "in Holder" depends on Holder and Loop, but nothing depends on it.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
    """
    query = smart_query({"album": [Condition("album", "in", loop.holder)]})

    assert _check(library_db, "New", query) == []


def _files(
    conn: sqlite3.Connection, make_source: Callable[..., fakekodi.Source], *names: str
) -> tuple[list[str], dict[str, int]]:
    """Register records of a Source whose files exist, but ``gone.jpg``.

    Args:
        conn: A library connection.
        make_source: The Source builder.
        *names: The file names, ``gone.jpg`` registered without a file.

    Returns:
        The current Source roots and the record IDs by file name.
    """
    source = make_source({name: b"x" for name in names if name != "gone.jpg"})
    root = str(source.local_dir)
    ids = add(conn, *(record(f"{root}/{name}", root) for name in names))
    return [root], {name: ids[f"{root}/{name}"] for name in names}


def test_check_gives_the_accessible_result_up_to_the_limit(
    library_db: sqlite3.Connection, make_source: Callable[..., fakekodi.Source]
) -> None:
    """Images by path, limit 2: a.jpg and c.jpg; gone.jpg has no file and takes no place.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    roots, ids = _files(library_db, make_source, "a.jpg", "b.mp4", "gone.jpg", "c.jpg", "d.jpg")
    query = smart_query(IMAGES, limit=2)

    found = albums.check_smart_album(library_db, roots, None, "Images", query)

    assert found == [ids["a.jpg"], ids["c.jpg"]]


def test_check_keeps_a_condition_on_an_album_deleted_meanwhile(
    library_db: sqlite3.Connection, make_source: Callable[..., fakekodi.Source]
) -> None:
    """Every file "in Gone": the condition stays at Check and matches nothing (FR-054).

    The save leaves it out; left out at Check, a.jpg would be the result.

    Args:
        library_db: A library connection.
        make_source: The Source builder.
    """
    roots, _ = _files(library_db, make_source, "a.jpg")
    gone = _gone(library_db, "Gone")
    query = smart_query({"folder": [EVERY_FILE], "album": [Condition("album", "in", gone)]})

    assert albums.check_smart_album(library_db, roots, None, "Smart", query) == []


# --- FR-054: conditions on albums deleted since the edit began --------------------------------


def _gone(conn: sqlite3.Connection, name: str) -> str:
    """Create a standard album and delete it, as another job may while the edit is open.

    Args:
        conn: A library connection.
        name: Its name.

    Returns:
        Its public ID, which no album has any more.
    """
    public_id = empty_standard_album(conn, name)
    albums.delete_albums(conn, [public_id])
    return public_id


def _with_brackets(query: SmartQuery, *brackets: tuple[int, int, int, str]) -> SmartQuery:
    """Set the parentheses and joins of some categories.

    Args:
        query: The definition.
        *brackets: ``(category index, open, close, join)``.

    Returns:
        The definition with those categories changed.
    """
    categories = list(query.categories)
    for index, opened, closed, join in brackets:
        categories[index] = categories[index]._replace(open=opened, close=closed, join=join)
    return query._replace(categories=tuple(categories))


AFTER = Condition("taken", "after", "2024-01-01")


@pytest.mark.usefixtures("library")
def test_condition_on_a_deleted_album_is_left_out_counted_and_brackets_tidied(
    library_db: sqlite3.Connection,
) -> None:
    """``image AND (after 2024 OR in Gone)`` is saved as ``image AND after 2024`` (§6.3).

    Args:
        library_db: A library connection.
    """
    gone = _gone(library_db, "Gone")
    edited = smart_query(
        {"media": IMAGES["media"], "date": [AFTER], "album": [Condition("album", "in", gone)]}
    )
    edited = _with_brackets(edited, (1, 1, 0, "and"), (4, 0, 1, "or"))

    saved = _save(library_db, "Recent", edited)

    expected = _with_brackets(
        smart_query({"media": IMAGES["media"], "date": [AFTER]}), (4, 0, 0, "or")
    )
    assert (saved.dropped, _stored(library_db, saved.public_id)) == (1, expected)


@pytest.mark.usefixtures("library")
def test_conditions_on_deleted_albums_are_counted_and_the_others_kept(
    library_db: sqlite3.Connection,
) -> None:
    """Two gone, one kept: 2 left out, "not in Kept" stays.

    Args:
        library_db: A library connection.
    """
    first, second = _gone(library_db, "First"), _gone(library_db, "Second")
    kept = empty_standard_album(library_db, "Kept")
    conditions = [
        Condition("album", "in", first),
        Condition("album", "not_in", kept),
        Condition("album", "in", second),
    ]

    saved = _save(library_db, "Smart", smart_query({"album": conditions}))

    assert (saved.dropped, _stored(library_db, saved.public_id)) == (
        2,
        smart_query({"album": [Condition("album", "not_in", kept)]}),
    )


@pytest.mark.usefixtures("library")
def test_leaving_out_a_condition_comes_before_the_bracket_check(
    library_db: sqlite3.Connection,
) -> None:
    """The "(" before "in Gone" is unmatched; once the condition is left out, so is the bracket.

    Args:
        library_db: A library connection.
    """
    gone = _gone(library_db, "Gone")
    edited = smart_query({**IMAGES, "album": [Condition("album", "in", gone)]})

    saved = _save(library_db, "Images", _with_brackets(edited, (4, 1, 0, "and")))

    assert (saved.dropped, _stored(library_db, saved.public_id)) == (1, smart_query(IMAGES))


@pytest.mark.parametrize(
    "value", ["system.all-pictures", "not-a-uuid"], ids=["system", "malformed"]
)
@pytest.mark.usefixtures("library")
def test_reference_to_a_system_album_or_a_malformed_id_stays_and_is_refused(
    library_db: sqlite3.Connection, value: str
) -> None:
    """Such a value never named a user album: it is not left out but fails the value check.

    Args:
        library_db: A library connection.
        value: The ``album`` condition's value.
    """
    before = list(library_db.iterdump())

    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _save(library_db, "Smart", smart_query({"album": [Condition("album", "in", value)]}))

    assert refused.value.errors == [ValidationError(ValidationLocation(4, 0, "value"), "bad_value")]
    assert list(library_db.iterdump()) == before


# --- T227: a definition without date, place, folder or album conditions is refused ------------

NO_CONDITIONS = ValidationError(ValidationLocation(1, None, "conditions"), "no_conditions")


def _refusal(
    kind: str, conn: sqlite3.Connection, name: str, query: SmartQuery, public_id: str | None
) -> None:
    """Run one of the entry points that check an edit: the save or Check.

    Args:
        kind: ``save`` or ``check``.
        conn: A library connection.
        name: The name as typed.
        query: The definition.
        public_id: The album being edited, or ``None`` for a new one.
    """
    if kind == "save":
        albums.save_smart(conn, public_id, name, None, query)
    else:
        albums.check_smart_album(conn, ("/m/P",), public_id, name, query)


ENTRY_POINTS = pytest.mark.parametrize("kind", ["save", "check"])


@ENTRY_POINTS
@pytest.mark.parametrize(
    "conditions",
    [
        pytest.param({}, id="no-conditions"),
        pytest.param({"media": IMAGES["media"]}, id="pictures-only"),
        pytest.param({"media": VIDEOS["media"]}, id="videos-only"),
    ],
)
@pytest.mark.usefixtures("library")
def test_definition_without_conditions_is_refused_and_nothing_is_written(
    library_db: sqlite3.Connection, kind: str, conditions: dict[str, list[Condition]]
) -> None:
    """The media type alone selects nothing: the album would be empty (T227).

    Args:
        library_db: A library connection.
        kind: The entry point.
        conditions: The definition's conditions.
    """
    before = list(library_db.iterdump())

    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _refusal(kind, library_db, "Empty", smart_query(conditions), None)

    assert refused.value.errors == [NO_CONDITIONS]
    assert list(library_db.iterdump()) == before


def _empty_with(*, brackets: bool = False, limit: int | None = None) -> SmartQuery:
    """Build a definition without conditions that also has another problem.

    Args:
        brackets: Put "(" and ")" on the place category, which has no condition.
        limit: The limit; 0 is a value error.

    Returns:
        The definition.
    """
    query = smart_query({}, limit=limit)
    return _with_brackets(query, (2, 1, 1, "and")) if brackets else query


@ENTRY_POINTS
@pytest.mark.parametrize(
    ("name", "query", "refusal"),
    [
        (" ", _empty_with(), albums.AlbumNameError),
        ("other", _empty_with(), albums.DuplicateNameError),
        ("Loop", _empty_with(brackets=True), albums.SmartQueryInvalid),
        ("Loop", _empty_with(limit=0), albums.SmartQueryInvalid),
        (
            "Loop",
            smart_query({"media": [Condition("media_type", "is", "photo")]}),
            albums.SmartQueryInvalid,
        ),
    ],
    ids=["name-first", "duplicate-first", "before-brackets", "before-values", "before-media-value"],
)
def test_no_conditions_comes_after_the_name_and_before_brackets_and_values(
    library_db: sqlite3.Connection,
    loop: _Loop,
    kind: str,
    name: str,
    query: SmartQuery,
    refusal: type[Exception],
) -> None:
    """The name is checked first; then the missing conditions, whatever else is wrong.

    Args:
        library_db: A library connection.
        loop: The albums of :func:`loop`.
        kind: The entry point.
        name: The name as typed.
        query: The definition.
        refusal: The expected exception; a ``SmartQueryInvalid`` carries only the new error.
    """
    with pytest.raises(refusal) as refused:
        _refusal(kind, library_db, name, query, loop.loop)

    if refusal is albums.SmartQueryInvalid:
        assert cast(albums.SmartQueryInvalid, refused.value).errors == [NO_CONDITIONS]


@ENTRY_POINTS
@pytest.mark.usefixtures("library")
def test_only_condition_on_an_album_deleted_meanwhile_is_refused_as_no_conditions(
    library_db: sqlite3.Connection, kind: str
) -> None:
    """Images "in Gone": once the condition on the deleted album is left out, only media is left.

    Args:
        library_db: A library connection.
        kind: The entry point.
    """
    gone = _gone(library_db, "Gone")
    edited = smart_query({"media": IMAGES["media"], "album": [Condition("album", "in", gone)]})
    before = list(library_db.iterdump())

    with pytest.raises(albums.SmartQueryInvalid) as refused:
        _refusal(kind, library_db, "Images", _with_brackets(edited, (4, 1, 0, "and")), None)

    assert refused.value.errors == [NO_CONDITIONS]
    assert list(library_db.iterdump()) == before


@pytest.mark.usefixtures("library")
def test_stored_empty_definition_is_saved_again_only_with_a_condition(
    library_db: sqlite3.Connection,
) -> None:
    """An old album without conditions opens, but its edit must add one to be saved.

    Args:
        library_db: A library connection.
    """
    old = smart_album(library_db, "Old", smart_query({}))

    with pytest.raises(albums.SmartQueryInvalid):
        _save(library_db, "Old", smart_query({}), public_id=old)
    saved = _save(library_db, "Old", smart_query(IMAGES), public_id=old)

    assert (saved.public_id, _stored(library_db, old)) == (old, smart_query(IMAGES))


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(smart_query({}), id="no-conditions"),
        pytest.param(smart_query({"media": IMAGES["media"]}), id="pictures-only"),
        pytest.param(_empty_with(limit=0), id="before-values"),
    ],
)
@pytest.mark.usefixtures("library")
def test_check_smart_refuses_a_definition_without_conditions(
    library_db: sqlite3.Connection, query: SmartQuery
) -> None:
    """The poster button's evaluation refuses it too, before the value forms.

    Args:
        library_db: A library connection.
        query: The definition.
    """
    with pytest.raises(albums.SmartQueryInvalid) as refused:
        albums.check_smart(library_db, ("/m/P",), query)

    assert refused.value.errors == [NO_CONDITIONS]


# --- the designated poster --------------------------------------------------------------------


def _poster(conn: sqlite3.Connection, public_id: str) -> int | None:
    """Read an album's designated poster.

    Args:
        conn: A library connection.
        public_id: The album.

    Returns:
        The poster's picture ID, or ``None`` for the first picture.
    """
    (poster,) = conn.execute(
        "SELECT poster_picture_id FROM album WHERE public_id = ?", (public_id,)
    ).fetchone()
    return None if poster is None else int(poster)


def test_poster_the_definition_reaches_is_kept(
    library_db: sqlite3.Connection, library: dict[str, int]
) -> None:
    """Image c is among the images.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
    """
    saved = _save(library_db, "Images", smart_query(IMAGES), poster_id=library["c.jpg"])

    assert _poster(library_db, saved.public_id) == library["c.jpg"]


@pytest.mark.parametrize(
    ("poster", "limit"), [("b.mp4", None), ("d.jpg", 2)], ids=["not-matched", "beyond-the-limit"]
)
def test_poster_the_definition_does_not_reach_is_saved_as_none_and_not_counted(
    library_db: sqlite3.Connection, library: dict[str, int], poster: str, limit: int | None
) -> None:
    """A clip is no image; with limit 2 the album holds a and c only, not d.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        poster: The designated poster's file.
        limit: The definition's limit.
    """
    saved = _save(library_db, "Images", smart_query(IMAGES, limit=limit), poster_id=library[poster])

    assert (_poster(library_db, saved.public_id), saved.dropped) == (None, 0)


def test_edit_that_no_longer_reaches_the_poster_resets_it(
    library_db: sqlite3.Connection, library: dict[str, int]
) -> None:
    """Images with poster c, edited to clips: the poster goes.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
    """
    first = _save(library_db, "Media", smart_query(IMAGES), poster_id=library["c.jpg"]).public_id

    _save(library_db, "Media", smart_query(VIDEOS), public_id=first, poster_id=library["c.jpg"])

    assert _poster(library_db, first) is None


@pytest.mark.usefixtures("library")
def test_deleted_poster_is_saved_as_none(library_db: sqlite3.Connection) -> None:
    """A picture deleted since the edit began (no record 9999) is no poster.

    Args:
        library_db: A library connection.
    """
    saved = _save(library_db, "Images", smart_query(IMAGES), poster_id=9999)

    assert _poster(library_db, saved.public_id) is None


# --- deleting an album a smart album refers to (data-model §6.3) ------------------------------


def _standard(conn: sqlite3.Connection, name: str, *members: Member) -> str:
    """Save a standard album through the service.

    Args:
        conn: A library connection.
        name: The name.
        *members: Its members, in order.

    Returns:
        Its public ID.
    """
    return albums.save_standard(conn, None, name, None, list(members)).public_id


def _a_and_b_or_c(conn: sqlite3.Connection, target: str) -> SmartQuery:
    """Build ``image AND (after 2024 OR in <target>)``.

    Args:
        conn: A library connection.
        target: The album of the ``album`` condition.

    Returns:
        The definition.
    """
    query = smart_query(
        {"media": IMAGES["media"], "date": [AFTER], "album": [Condition("album", "in", target)]}
    )
    return _with_brackets(query, (1, 1, 0, "and"), (4, 0, 1, "or"))


@pytest.mark.usefixtures("library")
def test_deleting_a_referenced_album_leaves_a_and_b(library_db: sqlite3.Connection) -> None:
    """``A AND (B OR C)`` with C's album deleted becomes ``A AND B``; the album lost a condition.

    Args:
        library_db: A library connection.
    """
    target = empty_standard_album(library_db, "C")
    holder = _save(library_db, "Holder", _a_and_b_or_c(library_db, target)).public_id

    shrinking = albums.delete_albums(library_db, [target])

    expected = _with_brackets(
        smart_query({"media": IMAGES["media"], "date": [AFTER]}), (4, 0, 0, "or")
    )
    assert (shrinking, _stored(library_db, holder)) == (
        [Album(_row(library_db, holder)[0], "Holder")],
        expected,
    )


@pytest.mark.usefixtures("library")
def test_deleting_a_referenced_album_removes_every_unmatched_open_bracket(
    library_db: sqlite3.Connection,
) -> None:
    """``image AND (after 2024 AND (every file) AND in Z)`` loses Z and the unmatched open.

    It becomes ``image AND after 2024 AND (every file)``.

    Args:
        library_db: A library connection.
    """
    target = empty_standard_album(library_db, "Z")
    query = smart_query({**IMAGES, "date": [AFTER], "album": [Condition("album", "in", target)]})
    holder = _save(
        library_db,
        "Holder",
        _with_brackets(query, (1, 1, 0, "and"), (3, 1, 1, "and"), (4, 0, 1, "and")),
    ).public_id

    albums.delete_albums(library_db, [target])

    expected = _with_brackets(smart_query({**IMAGES, "date": [AFTER]}), (3, 1, 1, "and"))
    assert _stored(library_db, holder) == expected


@pytest.mark.usefixtures("library")
def test_plan_album_deletion_names_the_smart_album_once_and_changes_nothing(
    library_db: sqlite3.Connection,
) -> None:
    """Holder refers to both deleted albums: it is named once, by the plan and the deletion.

    Args:
        library_db: A library connection.
    """
    c, d = empty_standard_album(library_db, "C"), empty_standard_album(library_db, "D")
    conditions = [Condition("album", "in", c), Condition("album", "not_in", d)]
    holder = _save(library_db, "Holder", smart_query({"album": conditions})).public_id
    before = list(library_db.iterdump())

    planned = albums.plan_album_deletion(library_db, [c, d])
    unchanged = list(library_db.iterdump()) == before
    done = albums.delete_albums(library_db, [c, d])

    expected = [Album(_row(library_db, holder)[0], "Holder")]
    assert (planned, unchanged, done) == (albums.AlbumDeletionPlan(expected, []), True, expected)
    assert _stored(library_db, holder) == smart_query({})


@pytest.mark.usefixtures("library")
def test_deleting_a_smart_album_with_its_target_leaves_neither(
    library_db: sqlite3.Connection,
) -> None:
    """Both go in one deletion; nothing is listed as shrinking.

    Args:
        library_db: A library connection.
    """
    target = empty_standard_album(library_db, "C")
    holder = _save(library_db, "Holder", _a_and_b_or_c(library_db, target)).public_id

    assert (albums.delete_albums(library_db, [target, holder]), _user_names(library_db)) == ([], [])


# --- "Delete empty albums automatically" covers smart albums (FR-021, PRD §7.4.1) --------------


def _in(public_id: str) -> dict[str, list[Condition]]:
    """Give the conditions of a definition holding the pictures of one album.

    Args:
        public_id: The target album.

    Returns:
        One ``album in`` condition.
    """
    return {"album": [Condition("album", "in", public_id)]}


def _delete_records(conn: sqlite3.Connection, *picture_ids: int) -> DeletionPlan:
    """Delete picture records through the one deletion path, as remove and clean do.

    Args:
        conn: A library connection.
        *picture_ids: The records.

    Returns:
        What was deleted.
    """
    with db.transaction(conn):
        return deletion.delete(conn, list(picture_ids))


def _ids(conn: sqlite3.Connection, *public_ids: str) -> list[int]:
    """Give the internal IDs of albums.

    Args:
        conn: A library connection.
        *public_ids: Their public IDs.

    Returns:
        The internal IDs, in order.
    """
    return [_row(conn, public_id)[0] for public_id in public_ids]


NOWHERE = {"folder": [Condition("last_folder", "eq", "없음")]}  # "none": no picture matches


def test_setting_on_picture_deletion_deletes_a_smart_album_in_an_emptied_album(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """Deleting a empties T (a) and so "Smart in T": both go in one pass.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    holder = _save(library_db, "Smart in T", smart_query(_in(target))).public_id
    kodi.settings["delete_empty_albums"] = True
    s, t = _ids(library_db, holder, target)

    done = _delete_records(library_db, library["a.jpg"])

    assert done == DeletionPlan(1, [], [Album(s, "Smart in T"), Album(t, "T")])
    assert _user_names(library_db) == []


def test_setting_on_picture_deletion_keeps_a_smart_album_whose_conditions_match_nothing_now(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """Deleting the three images leaves "Images" no result, but its conditions: it stays (T258).

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    _save(library_db, "Images", smart_query(IMAGES))
    _save(library_db, "Clips", smart_query(VIDEOS))
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, library["a.jpg"], library["c.jpg"], library["d.jpg"])

    assert (done.albums_to_delete, _user_names(library_db)) == ([], ["Clips", "Images"])


def test_setting_on_smart_album_not_in_a_deleted_album_stays_and_loses_the_condition(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """Images not in T: T (a) is emptied and deleted; the smart album keeps c, d and loses it.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    query = smart_query({**IMAGES, "album": [Condition("album", "not_in", target)]})
    holder = _save(
        library_db, "Others", _with_brackets(query, (3, 1, 0, "and"), (4, 0, 1, "and"))
    ).public_id
    kodi.settings["delete_empty_albums"] = True
    s, t = _ids(library_db, holder, target)

    done = _delete_records(library_db, library["a.jpg"])

    assert done == DeletionPlan(1, [Album(s, "Others")], [Album(t, "T")])
    assert _stored(library_db, holder) == smart_query(IMAGES)


def test_setting_on_smart_album_that_never_matched_stays_with_any_picture_deletion(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """Nowhere never matched but has a condition: deleting the unrelated clip e keeps it (T258).

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    _save(library_db, "Nowhere", smart_query(NOWHERE))
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, library["e.mov"])

    assert (done.albums_to_delete, _user_names(library_db)) == ([], ["Nowhere"])


def test_setting_off_picture_deletion_keeps_emptied_smart_albums(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """With the setting off, T (now empty) loses a and stays; so do the smart albums.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    _save(library_db, "Smart in T", smart_query(_in(target)))
    _save(library_db, "Nowhere", smart_query(NOWHERE))
    kodi.settings["delete_empty_albums"] = False

    done = _delete_records(library_db, library["a.jpg"])

    assert done == DeletionPlan(1, [Album(_ids(library_db, target)[0], "T")], [])
    assert _user_names(library_db) == ["Nowhere", "Smart in T", "T"]


def test_setting_on_chain_of_smart_albums_on_an_emptied_album_goes_in_one_pass(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """S2 in S1, S1 in T, T holds a: deleting a deletes all three.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    s1 = _save(library_db, "S1", smart_query(_in(target))).public_id
    s2 = _save(library_db, "S2", smart_query(_in(s1))).public_id
    kodi.settings["delete_empty_albums"] = True
    ids = _ids(library_db, s1, s2, target)

    done = _delete_records(library_db, library["a.jpg"])

    assert done.albums_to_delete == [Album(ids[0], "S1"), Album(ids[1], "S2"), Album(ids[2], "T")]
    assert _user_names(library_db) == []


def test_setting_on_plan_deletion_names_the_smart_albums_and_changes_nothing(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """The confirmation's summary names "Smart in T" among the albums to be deleted.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    holder = _save(library_db, "Smart in T", smart_query(_in(target))).public_id
    kodi.settings["delete_empty_albums"] = True
    s, t = _ids(library_db, holder, target)
    before = list(library_db.iterdump())

    planned = deletion.plan_deletion(library_db, [library["a.jpg"]])

    assert planned.albums_to_delete == [Album(s, "Smart in T"), Album(t, "T")]
    assert "Smart in T" in deletion.format_summary(planned)
    assert list(library_db.iterdump()) == before


def test_setting_on_album_deletion_also_deletes_the_smart_album_it_empties(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """T1 holds T0 (a); "Smart in T1": deleting T0 empties both, the plan names them.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    t0 = _standard(library_db, "T0", Picture(library["a.jpg"], "/m/P/a.jpg"))
    t1 = _standard(library_db, "T1", MemberAlbum(_ids(library_db, t0)[0]))
    holder = _save(library_db, "Smart in T1", smart_query(_in(t1))).public_id
    kodi.settings["delete_empty_albums"] = True
    s, t = _ids(library_db, holder, t1)

    planned = albums.plan_album_deletion(library_db, [t0])
    albums.delete_albums(library_db, [t0])

    assert planned == albums.AlbumDeletionPlan([], [Album(s, "Smart in T1"), Album(t, "T1")])
    assert _user_names(library_db) == []


def test_setting_on_damaged_smart_album_is_kept(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """A definition that cannot be read is not taken as empty: it is never deleted unseen.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    damaged = _save(library_db, "Damaged", smart_query(NOWHERE)).public_id
    with db.transaction(library_db):
        library_db.execute(
            "DELETE FROM smart_category WHERE category = 'album' AND album_id = ?",
            (_ids(library_db, damaged)[0],),
        )
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, library["e.mov"])

    assert (done.albums_to_delete, _user_names(library_db)) == ([], ["Damaged"])


# --- T227: a smart album that loses its last date, place, folder or album condition is empty ---


def _only(op: str, target: str, *, media: bool = False) -> SmartQuery:
    """Build a definition whose one non-media condition refers to an album.

    Args:
        op: ``in`` or ``not_in``.
        target: The album.
        media: Also hold the image condition.

    Returns:
        The definition.
    """
    conditions = {"album": [Condition("album", op, target)]}
    return smart_query({**IMAGES_ONLY, **conditions} if media else conditions)


IMAGES_ONLY = {"media": IMAGES["media"]}
ONLY_CONDITION = pytest.mark.parametrize(
    ("op", "media"),
    [("in", False), ("not_in", False), ("in", True), ("not_in", True)],
    ids=["in", "not-in", "media-and-in", "media-and-not-in"],
)


@ONLY_CONDITION
def test_setting_on_deleting_the_album_of_the_only_condition_deletes_the_smart_album(
    library_db: sqlite3.Connection,
    library: dict[str, int],
    kodi: fakekodi.State,
    op: str,
    media: bool,
) -> None:
    """C holds a; Smart refers only to C: the plan names Smart as deleted too, then it goes.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
        op: The condition's operator.
        media: Whether Smart also holds the image condition.
    """
    c = _standard(library_db, "C", Picture(library["a.jpg"], "/m/P/a.jpg"))
    smart_id = _save(library_db, "Smart", _only(op, c, media=media)).public_id
    kodi.settings["delete_empty_albums"] = True
    (s,) = _ids(library_db, smart_id)

    planned = albums.plan_album_deletion(library_db, [c])
    shrinking = albums.delete_albums(library_db, [c])

    assert planned == albums.AlbumDeletionPlan([], [Album(s, "Smart")])
    assert (shrinking, _user_names(library_db)) == ([], [])


@ONLY_CONDITION
def test_setting_off_the_smart_album_that_lost_its_only_condition_stays_and_shows_nothing(
    library_db: sqlite3.Connection,
    library: dict[str, int],
    kodi: fakekodi.State,
    op: str,
    media: bool,
) -> None:
    """With the setting off, Smart loses the condition, is named as shrinking and is empty.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
        op: The condition's operator.
        media: Whether Smart also holds the image condition.
    """
    c = _standard(library_db, "C", Picture(library["a.jpg"], "/m/P/a.jpg"))
    smart_id = _save(library_db, "Smart", _only(op, c, media=media)).public_id
    kodi.settings["delete_empty_albums"] = False
    (s,) = _ids(library_db, smart_id)

    planned = albums.plan_album_deletion(library_db, [c])
    shrinking = albums.delete_albums(library_db, [c])

    assert planned == albums.AlbumDeletionPlan([Album(s, "Smart")], [])
    assert (shrinking, _user_names(library_db)) == ([Album(s, "Smart")], ["Smart"])
    assert albums.resolve_album(library_db, ROOTS, smart_id) == []
    assert _stored(library_db, smart_id) == smart_query(IMAGES_ONLY if media else {})


@pytest.mark.parametrize("media", [False, True], ids=["not-in", "media-and-not-in"])
def test_setting_on_picture_deletion_deletes_the_smart_album_not_in_the_emptied_album(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State, media: bool
) -> None:
    """Deleting a empties T, and "Not in T" (the rest) loses its only condition: it goes too.

    It is empty then: named in the plan's summary and deleted in the same cascade.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
        media: Whether "Not in T" also holds the image condition.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    holder = _save(library_db, "Not in T", _only("not_in", target, media=media)).public_id
    kodi.settings["delete_empty_albums"] = True
    s, t = _ids(library_db, holder, target)

    planned = deletion.plan_deletion(library_db, [library["a.jpg"]])
    done = _delete_records(library_db, library["a.jpg"])

    expected = [Album(s, "Not in T"), Album(t, "T")]
    assert (planned.albums_to_delete, done.albums_to_delete) == (expected, expected)
    assert "Not in T" in deletion.format_summary(planned)
    assert _user_names(library_db) == []


def test_setting_on_chain_on_a_smart_album_that_lost_its_only_condition_goes_too(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """When T goes, "Not in T" loses its only condition; P holds only it, "In S" is in it.

    Every album is judged before anything is deleted; the albums whose results the deletion
    changed (a lost condition) are judged again, so all four go in the same picture deletion.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    not_in = _save(library_db, "Not in T", _only("not_in", target)).public_id
    parent = _standard(library_db, "P", MemberAlbum(_ids(library_db, not_in)[0]))
    in_s = _save(library_db, "In S", _only("in", not_in)).public_id
    kodi.settings["delete_empty_albums"] = True
    i, n, p, t = _ids(library_db, in_s, not_in, parent, target)

    done = _delete_records(library_db, library["a.jpg"])

    assert done.albums_to_delete == [
        Album(i, "In S"),
        Album(n, "Not in T"),
        Album(p, "P"),
        Album(t, "T"),
    ]
    assert _user_names(library_db) == []


def test_setting_on_album_deletion_cascade_deletes_the_smart_album_not_in_an_emptied_album(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """T1 holds T0 (a); "Not in T1": deleting T0 empties T1, whose deletion empties the third.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    t0 = _standard(library_db, "T0", Picture(library["a.jpg"], "/m/P/a.jpg"))
    t1 = _standard(library_db, "T1", MemberAlbum(_ids(library_db, t0)[0]))
    holder = _save(library_db, "Not in T1", _only("not_in", t1)).public_id
    kodi.settings["delete_empty_albums"] = True
    s, t = _ids(library_db, holder, t1)

    planned = albums.plan_album_deletion(library_db, [t0])
    albums.delete_albums(library_db, [t0])

    assert planned == albums.AlbumDeletionPlan([], [Album(s, "Not in T1"), Album(t, "T1")])
    assert _user_names(library_db) == []


def test_setting_on_cascade_keeps_a_smart_album_whose_lost_condition_held_its_pictures(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """Nowhere or not in T holds b to e through T; once T goes only "nowhere" is left: 0.

    It still has a condition, so it is not empty (T258): it stays and is named as shrinking, as
    "Others" (images not in T), which keeps c and d after losing the same condition.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    target = _standard(library_db, "T", Picture(library["a.jpg"], "/m/P/a.jpg"))
    not_t = [Condition("album", "not_in", target)]
    either = _with_brackets(smart_query({**NOWHERE, "album": not_t}), (4, 0, 0, "or"))
    nowhere = _save(library_db, "Nowhere or not in T", either).public_id
    others = _save(library_db, "Others", smart_query({**IMAGES, "album": not_t})).public_id
    kodi.settings["delete_empty_albums"] = True
    n, o, t = _ids(library_db, nowhere, others, target)

    done = _delete_records(library_db, library["a.jpg"])

    assert done == DeletionPlan(
        1, [Album(n, "Nowhere or not in T"), Album(o, "Others")], [Album(t, "T")]
    )
    assert _user_names(library_db) == ["Nowhere or not in T", "Others"]


@pytest.mark.parametrize("conditions", [{}, IMAGES_ONLY], ids=["no-conditions", "pictures-only"])
def test_setting_on_stored_definition_without_conditions_goes_with_any_picture_deletion(
    library_db: sqlite3.Connection,
    library: dict[str, int],
    kodi: fakekodi.State,
    conditions: dict[str, list[Condition]],
) -> None:
    """An old album saved without conditions loads but is empty: deleting e deletes it.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
        conditions: Its stored conditions.
    """
    old = _ids(library_db, smart_album(library_db, "Old", smart_query(conditions)))[0]
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, library["e.mov"])

    assert (done.albums_to_delete, _user_names(library_db)) == ([Album(old, "Old")], [])


def test_setting_on_damaged_definition_without_conditions_is_kept(
    library_db: sqlite3.Connection, library: dict[str, int], kodi: fakekodi.State
) -> None:
    """Four category rows and no condition: damaged, so never deleted unseen.

    Args:
        library_db: A library connection.
        library: The record IDs by file name.
        kodi: The fake Kodi state.
    """
    damaged = smart_album(library_db, "Damaged", smart_query({}))
    with db.transaction(library_db):
        library_db.execute(
            "DELETE FROM smart_category WHERE category = 'album' AND album_id = ?",
            (_ids(library_db, damaged)[0],),
        )
    kodi.settings["delete_empty_albums"] = True

    done = _delete_records(library_db, library["e.mov"])

    assert (done.albums_to_delete, _user_names(library_db)) == ([], ["Damaged"])


# --- a save deletes no album (T258) -----------------------------------------------------------


@pytest.mark.parametrize(
    "conditions",
    [NOWHERE, "in", "not_in", IMAGES],
    ids=["matches-nothing", "in-an-empty-album", "not-in-an-empty-album", "with-pictures"],
)
@pytest.mark.usefixtures("library")
def test_setting_on_a_save_deletes_no_album(
    library_db: sqlite3.Connection, kodi: fakekodi.State, conditions: object
) -> None:
    """The standard album Empty has no members; Smart is saved, and both stay, whatever it counts.

    Catches: a save that still deletes the saved album when its result count is 0, or the
    albums empty already.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
        conditions: Smart's conditions, or ``in``/``not_in`` Empty.
    """
    empty = empty_standard_album(library_db, "Empty")
    kodi.settings["delete_empty_albums"] = True
    if isinstance(conditions, str):
        conditions = {"album": [Condition("album", conditions, empty)]}

    saved = _save(library_db, "Smart", smart_query(cast("dict[str, list[Condition]]", conditions)))

    assert (saved.dropped, _user_names(library_db)) == (0, ["Empty", "Smart"])


@pytest.mark.usefixtures("library")
def test_setting_on_editing_a_smart_album_to_match_nothing_keeps_it(
    library_db: sqlite3.Connection, kodi: fakekodi.State
) -> None:
    """Images edited to match nothing: the save stores the new definition and keeps the album.

    Args:
        library_db: A library connection.
        kodi: The fake Kodi state.
    """
    images = _save(library_db, "Images", smart_query(IMAGES)).public_id
    kodi.settings["delete_empty_albums"] = True

    _save(library_db, "Images", smart_query(NOWHERE), public_id=images)

    assert (_stored(library_db, images), _user_names(library_db)) == (
        smart_query(NOWHERE),
        ["Images"],
    )
