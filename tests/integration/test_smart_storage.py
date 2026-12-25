"""Integration tests for persisted smart-album definitions and deletion cleanup."""

from __future__ import annotations

import importlib.util
import random
import sqlite3
import unicodedata
from typing import Iterable, Sequence, cast

import pytest
from picturelib.domain.smart import Category, Condition, SmartQuery, Sort
from picturelib.storage import db, migrations, smart

from . import library_builder

TARGET_ID = "123e4567-e89b-12d3-a456-426614174000"
ROOT = library_builder.ROOT
PATH_SORT = Sort("path", "asc")


def _album_id(conn: sqlite3.Connection, public_id: str) -> int:
    """Look up an album's internal ID.

    Args:
        conn: A library connection.
        public_id: Album public ID.

    Returns:
        The matching internal ID.
    """
    row = conn.execute("SELECT id FROM album WHERE public_id = ?", (public_id,)).fetchone()
    assert row is not None
    return int(row[0])


def _query(target_id: str = TARGET_ID) -> SmartQuery:
    """Build one valid definition using all six categories and scalar kinds.

    Args:
        target_id: Public ID stored by the album condition.

    Returns:
        A query with brackets, Korean text, random sort, and a limit.
    """
    return SmartQuery(
        (
            Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
            Category("date", "or", 1, 0, (Condition("taken", "within_days", 7),)),
            Category("place", "and", 0, 1, (Condition("city", "eq", " 서울 "),)),
            Category("folder", "or", 0, 0, (Condition("last_folder", "contains", "여행"),)),
            Category("album", "and", 0, 0, (Condition("album", "not_in", target_id),)),
            Category("path", "or", 0, 0, (Condition("items", "under", "/사진/旅行/写真"),)),
        ),
        Sort("random", None),
        27,
    )


def _smart_album(conn: sqlite3.Connection, name: str = "Smart") -> tuple[str, int]:
    """Create a smart album and return both identifiers.

    Args:
        conn: A library connection.
        name: Unique album name.

    Returns:
        Its public ID and internal ID.
    """
    public_id = library_builder.user_album(conn, name, "smart")
    return public_id, _album_id(conn, public_id)


def _saved_query(conn: sqlite3.Connection) -> int:
    """Create references and save the full example definition.

    Args:
        conn: A library connection.

    Returns:
        Internal ID of the smart album.
    """
    target_public = library_builder.user_album(conn, "Target")
    _, album_id = _smart_album(conn)
    with db.transaction(conn):
        smart.save_smart(conn, album_id, _query(target_public))
    return album_id


def _load_capturing_damage(
    conn: sqlite3.Connection, album_id: int
) -> SmartQuery | None | Exception:
    """Turn a decoder exception into an assertion-visible result during damaged-row tests.

    Args:
        conn: A library connection.
        album_id: Internal smart-album ID.

    Returns:
        The loader result, or an exception that incorrectly escaped it.
    """
    try:
        return smart.load_smart(conn, album_id)
    except (TypeError, ValueError) as error:
        return error


def _empty_eval_query(sort: Sort = PATH_SORT, limit: int | None = None) -> SmartQuery:
    """Build an evaluation query with no conditions.

    Args:
        sort: Result ordering.
        limit: Optional count cap, ignored by ``smart_ids``.

    Returns:
        A valid six-empty-category query.
    """
    return SmartQuery(
        tuple(
            Category(name, "and", 0, 0, ())
            for name in ("media", "date", "place", "folder", "album", "path")
        ),
        sort,
        limit,
    )


def _every_file_query(sort: Sort = PATH_SORT, limit: int | None = None) -> SmartQuery:
    """Build an evaluation query every record meets (``folder1 not_empty``).

    Args:
        sort: Result ordering.
        limit: Optional count cap, ignored by ``smart_ids``.

    Returns:
        A valid query with the one folder condition.
    """
    return _condition_eval_query(3, library_builder.EVERY_FILE)._replace(sort=sort, limit=limit)


def _with_every_file(query: SmartQuery) -> SmartQuery:
    """Add the every-file folder condition, so that a media condition alone selects (T227).

    Args:
        query: A query without folder conditions.

    Returns:
        The query with ``folder1 not_empty`` ANDed in the folder category.
    """
    categories = list(query.categories)
    categories[3] = categories[3]._replace(join="and", conditions=(library_builder.EVERY_FILE,))
    return query._replace(categories=tuple(categories))


def _condition_eval_query(category_index: int, condition: Condition) -> SmartQuery:
    """Build a query with one condition in its matching category.

    Args:
        category_index: Fixed category position.
        condition: Condition under test.

    Returns:
        A path-sorted valid query.
    """
    query = _empty_eval_query()
    category = query.categories[category_index]
    categories = list(query.categories)
    categories[category_index] = category._replace(conditions=(condition,))
    return query._replace(categories=tuple(categories))


def _smart_keys(
    conn: sqlite3.Connection,
    roots: list[str],
    query: SmartQuery,
    *,
    today: str = "2024-05-10",
) -> list[str]:
    """Evaluate and translate result IDs to literal fixture identity keys.

    Args:
        conn: A library connection.
        roots: Current Source roots.
        query: Query to evaluate.
        today: Deterministic device-local date.

    Returns:
        Result identity keys in album order.
    """
    ids = smart.smart_ids(
        conn,
        roots,
        query,
        {},
        today=today,
        rng=random.Random(1),
    )
    return _keys_of(conn, ids)


def _keys_of(conn: sqlite3.Connection, ids: list[int]) -> list[str]:
    """Translate picture IDs to their identity keys, keeping the order.

    Args:
        conn: A library connection.
        ids: Picture IDs.

    Returns:
        The identity keys.
    """
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(f"SELECT id, identity_key FROM picture WHERE id IN ({marks})", ids)
    by_id = {int(picture_id): str(key) for picture_id, key in rows}
    return [by_id[picture_id] for picture_id in ids]


def test_smart_storage_module_is_available() -> None:
    """The service cannot persist definitions if the storage module is absent."""
    assert importlib.util.find_spec("picturelib.storage.smart") is not None


def test_save_and_load_round_trip_all_categories_and_storage_forms(
    library_db: sqlite3.Connection,
) -> None:
    """Losing category metadata, scalar JSON, Korean text, or public album IDs breaks editing.

    Args:
        library_db: A library connection.
    """
    target_public = library_builder.user_album(library_db, "Target")
    target_id = _album_id(library_db, target_public)
    _, album_id = _smart_album(library_db)
    query = _query(target_public)

    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, query)

    assert smart.load_smart(library_db, album_id) == query
    assert library_db.execute(
        "SELECT sort_field, sort_dir, limit_count FROM smart_album WHERE album_id = ?",
        (album_id,),
    ).fetchone() == ("random", None, 27)
    assert library_db.execute(
        "SELECT category, position, joiner, open_parens, close_parens"
        " FROM smart_category WHERE album_id = ? ORDER BY position",
        (album_id,),
    ).fetchall() == [
        ("media", 0, "and", 0, 0),
        ("date", 1, "or", 1, 0),
        ("place", 2, "and", 0, 1),
        ("folder", 3, "or", 0, 0),
        ("album", 4, "and", 0, 0),
        ("path", 5, "or", 0, 0),
    ]
    assert library_db.execute(
        "SELECT category, seq, value, ref_album_id FROM smart_condition"
        " WHERE album_id = ? ORDER BY category, seq",
        (album_id,),
    ).fetchall() == [
        ("album", 0, None, target_id),
        ("date", 0, "7", None),
        ("folder", 0, '"여행"', None),
        ("media", 0, '"image"', None),
        ("path", 0, '"/사진/旅行/写真"', None),
        ("place", 0, '" 서울 "', None),
    ]


def test_save_smart_twice_replaces_every_old_definition_row(
    library_db: sqlite3.Connection,
) -> None:
    """Appending on a second save would retain obsolete categories and conditions.

    Args:
        library_db: A library connection.
    """
    target_public = library_builder.user_album(library_db, "Target")
    _, album_id = _smart_album(library_db)
    replacement = SmartQuery(
        (
            Category("media", "and", 0, 0, ()),
            Category("date", "and", 0, 0, (Condition("added", "empty", None),)),
            Category("place", "and", 0, 0, ()),
            Category("folder", "and", 0, 0, ()),
            Category("album", "and", 0, 0, ()),
            Category("path", "and", 0, 0, ()),
        ),
        Sort("file_name", "desc"),
        None,
    )

    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, _query(target_public))
        smart.save_smart(library_db, album_id, replacement)

    assert smart.load_smart(library_db, album_id) == replacement
    assert library_db.execute(
        "SELECT count(*) FROM smart_category WHERE album_id = ?", (album_id,)
    ).fetchone() == (6,)
    assert library_db.execute(
        "SELECT field, op, value FROM smart_condition WHERE album_id = ?", (album_id,)
    ).fetchall() == [("added", "empty", "null")]


@pytest.mark.parametrize(
    "target_id",
    [pytest.param(TARGET_ID, id="unknown-user"), pytest.param("system.all-media", id="system")],
)
def test_save_smart_rejects_album_references_that_are_not_user_albums(
    library_db: sqlite3.Connection, target_id: str
) -> None:
    """An unknown or system public ID must not become a dangling or forbidden reference.

    Args:
        library_db: A library connection.
        target_id: Unknown user-shaped ID or existing system ID.
    """
    _, album_id = _smart_album(library_db)

    with db.transaction(library_db), pytest.raises(ValueError):
        smart.save_smart(library_db, album_id, _query(target_id))


def test_load_smart_returns_none_when_the_definition_row_is_absent(
    library_db: sqlite3.Connection,
) -> None:
    """A smart album without a smart_album row must be skipped without an exception.

    Args:
        library_db: A library connection.
    """
    _, album_id = _smart_album(library_db)

    assert _load_capturing_damage(library_db, album_id) is None


def test_load_smart_returns_none_when_only_four_categories_remain(
    library_db: sqlite3.Connection,
) -> None:
    """A partial fixed category set must not look like a valid edited definition.

    Args:
        library_db: A library connection.
    """
    album_id = _saved_query(library_db)
    with db.transaction(library_db):
        library_db.execute(
            "DELETE FROM smart_category WHERE album_id = ? AND category = 'folder'", (album_id,)
        )

    assert _load_capturing_damage(library_db, album_id) is None


def test_load_smart_returns_none_without_the_path_category_row(
    library_db: sqlite3.Connection,
) -> None:
    """Five category rows, the shape of version 3, are no complete v2 definition.

    Args:
        library_db: A library connection.
    """
    album_id = _saved_query(library_db)
    with db.transaction(library_db):
        library_db.execute(
            "DELETE FROM smart_category WHERE album_id = ? AND category = 'path'", (album_id,)
        )

    assert _load_capturing_damage(library_db, album_id) is None


IN_PHOTOS = Condition("items", "in", f"{ROOT}/사진")


def _in_query(sort: Sort, limit: int | None) -> SmartQuery:
    """Build a definition whose only conditions are a media type and a path ``in``.

    Args:
        sort: The sort order.
        limit: The limit.

    Returns:
        The definition.
    """
    query = _condition_eval_query(5, IN_PHOTOS)
    categories = list(query.categories)
    categories[0] = categories[0]._replace(conditions=(Condition("media_type", "is", "video"),))
    return query._replace(categories=tuple(categories), sort=sort, limit=limit)


@pytest.mark.parametrize(
    "sort", [Sort("random", None), Sort("file_name", "desc")], ids=["random", "file-name-desc"]
)
def test_in_definition_is_saved_with_its_sort_and_no_limit(
    library_db: sqlite3.Connection, sort: Sort
) -> None:
    """Only the limit means nothing beside ``in``: the sort is stored, the limit is not.

    Args:
        library_db: A library connection.
        sort: The definition's sort.
    """
    _, album_id = _smart_album(library_db)

    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, _in_query(sort, 25))

    assert library_db.execute(
        "SELECT sort_field, sort_dir, limit_count FROM smart_album WHERE album_id = ?",
        (album_id,),
    ).fetchone() == (sort.field, sort.direction, None)
    assert smart.load_smart(library_db, album_id) == _in_query(sort, None)


def test_in_definition_reads_with_the_stored_sort_and_no_limit_whatever_is_stored(
    library_db: sqlite3.Connection,
) -> None:
    """Reading ignores a stored limit beside ``in``, not the stored sort.

    Args:
        library_db: A library connection.
    """
    _, album_id = _smart_album(library_db)
    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, _in_query(Sort("taken_at", "asc"), None))
        library_db.execute(
            "UPDATE smart_album SET sort_field = 'path', sort_dir = 'desc', limit_count = 3"
            " WHERE album_id = ?",
            (album_id,),
        )

    assert smart.load_smart(library_db, album_id) == _in_query(Sort("path", "desc"), None)


def test_under_definition_keeps_its_sort_and_limit(library_db: sqlite3.Connection) -> None:
    """Only ``in`` drops a limit: ``under`` combines and is cut like any other condition.

    Args:
        library_db: A library connection.
    """
    _, album_id = _smart_album(library_db)
    query = _condition_eval_query(5, Condition("items", "under", f"{ROOT}/사진"))._replace(
        sort=Sort("path", "desc"), limit=3
    )

    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, query)

    assert smart.load_smart(library_db, album_id) == query


def test_path_under_matches_only_the_case_sensitive_folder_boundary(
    library_db: sqlite3.Connection,
) -> None:
    """A prefix-only or case-insensitive comparison would include three wrong siblings.

    Args:
        library_db: A library connection.
    """
    nested_root = f"{ROOT}/Trip"
    library_builder.add_records(
        library_db,
        library_builder.record(f"{ROOT}/Trip/direct.jpg"),
        library_builder.record(f"{ROOT}/Trip/direct.jpg", source_root=nested_root),
        library_builder.record(f"{ROOT}/Trip/deep/inside.jpg"),
        library_builder.record(f"{ROOT}/Trip2/wrong-prefix.jpg"),
        library_builder.record(f"{ROOT}/trip/wrong-case.jpg"),
        library_builder.record(f"{ROOT}/Trips/wrong-name.jpg"),
    )
    query = _condition_eval_query(5, Condition("items", "under", f"{ROOT}/Trip"))

    assert _smart_keys(library_db, [ROOT, nested_root], query) == [
        f"{ROOT}/Trip/deep/inside.jpg",
        f"{ROOT}/Trip/direct.jpg",
    ]
    assert smart.smart_count(library_db, [ROOT, nested_root], query, {}, today="2024-05-10") == 2


def test_path_under_treats_sql_wildcards_quotes_and_cjk_as_plain_nfc_text(
    library_db: sqlite3.Connection,
) -> None:
    """LIKE, interpolation, or missing NFC storage would lose or overmatch these paths.

    Args:
        library_db: A library connection.
    """
    folder = f"{ROOT}/100%_'\"/\ud55c\uae00"
    identity_key = folder + "/\uc0ac\uc9c4.jpg"
    decomposed_rel_path = unicodedata.normalize("NFD", identity_key[len(ROOT) + 1 :])
    library_builder.add(
        library_db,
        library_builder.record(identity_key, rel_path=decomposed_rel_path),
        library_builder.record(f"{ROOT}/100AX'\"/\ud55c\uae00/wrong.jpg"),
    )
    query = _condition_eval_query(5, Condition("items", "under", folder))

    assert _smart_keys(library_db, [ROOT], query) == [folder + "/\uc0ac\uc9c4.jpg"]


def test_path_under_combines_with_brackets_all_categories_media_sort_and_limit(
    library_db: sqlite3.Connection,
) -> None:
    """Flattening brackets, OR-ing media, or skipping another category admits a wrong record.

    Args:
        library_db: A library connection.
    """
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/Chosen/Deep/good.jpg", taken_at="2024-03-01 00:00:00"),
        library_builder.record(f"{ROOT}/Chosen/Deep/place.jpg", city="\uc11c\uc6b8"),
        library_builder.record(
            f"{ROOT}/Chosen/Deep/not-target.jpg", taken_at="2024-03-01 00:00:00"
        ),
        library_builder.record(
            f"{ROOT}/Chosen/Other/wrong-folder.jpg", taken_at="2024-03-01 00:00:00"
        ),
        library_builder.record(
            f"{ROOT}/Outside/Deep/wrong-path.jpg", taken_at="2024-03-01 00:00:00"
        ),
        library_builder.record(f"{ROOT}/Chosen/Deep/wrong.mp4", taken_at="2024-03-01 00:00:00"),
    )
    target_id = TARGET_ID
    query = SmartQuery(
        (
            Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
            Category("date", "and", 1, 0, (Condition("taken", "after", "2024-01-01"),)),
            Category("place", "or", 0, 1, (Condition("city", "eq", "\uc11c\uc6b8"),)),
            Category("folder", "and", 0, 0, (Condition("last_folder", "eq", "Deep"),)),
            Category("album", "and", 0, 0, (Condition("album", "in", target_id),)),
            Category("path", "and", 0, 0, (Condition("items", "under", f"{ROOT}/Chosen"),)),
        ),
        Sort("path", "desc"),
        1,
    )
    targets = {
        target_id: [
            ids[f"{ROOT}/Chosen/Deep/good.jpg"],
            ids[f"{ROOT}/Chosen/Deep/place.jpg"],
            ids[f"{ROOT}/Chosen/Other/wrong-folder.jpg"],
            ids[f"{ROOT}/Outside/Deep/wrong-path.jpg"],
            ids[f"{ROOT}/Chosen/Deep/wrong.mp4"],
        ]
    }

    found = smart.smart_ids(
        library_db,
        [ROOT],
        query,
        targets,
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert _keys_of(library_db, found) == [
        f"{ROOT}/Chosen/Deep/place.jpg",
        f"{ROOT}/Chosen/Deep/good.jpg",
    ]
    assert smart.smart_count(library_db, [ROOT], query, targets, today="2024-05-10") == 1


def test_path_in_matches_direct_pictures_only_and_keeps_media_as_an_outer_and(
    library_db: sqlite3.Connection,
) -> None:
    """Treating ``in`` as recursive or ignoring media would add the deep image and direct clip.

    Args:
        library_db: A library connection.
    """
    nested_root = f"{ROOT}/Box"
    library_builder.add_records(
        library_db,
        library_builder.record(f"{nested_root}/direct.jpg"),
        library_builder.record(f"{nested_root}/direct.jpg", source_root=nested_root),
        library_builder.record(f"{nested_root}/direct.mp4"),
        library_builder.record(f"{nested_root}/Child/deep.jpg"),
    )
    query = _condition_eval_query(5, Condition("items", "in", nested_root))
    categories = list(query.categories)
    categories[0] = categories[0]._replace(conditions=(Condition("media_type", "is", "image"),))
    query = query._replace(categories=tuple(categories))

    assert _smart_keys(library_db, [ROOT, nested_root], query) == [f"{nested_root}/direct.jpg"]
    assert smart.smart_count(library_db, [ROOT, nested_root], query, {}, today="2024-05-10") == 1


@pytest.mark.parametrize(
    "condition",
    [
        pytest.param(Condition("items", "under", f"{ROOT}/빈 폴더"), id="under"),
        pytest.param(Condition("items", "in", f"{ROOT}/빈 폴더"), id="in"),
    ],
)
def test_a_path_condition_evaluates_without_error_to_no_picture(
    library_db: sqlite3.Connection, condition: Condition
) -> None:
    """Listing and counting a path definition works (T261 evaluates it; here it selects none).

    The folder holds no picture, so the expectation stays true once T261 evaluates paths.

    Args:
        library_db: A library connection.
        condition: The path condition.
    """
    library_builder.add(library_db, library_builder.record(f"{ROOT}/A/a.jpg"))
    query = _condition_eval_query(5, condition)

    assert (
        smart.smart_ids(library_db, [ROOT], query, {}, today="2024-05-10", rng=random.Random(1))
        == []
    )
    assert smart.smart_count(library_db, [ROOT], query, {}, today="2024-05-10") == 0


def test_a_path_condition_ored_with_a_date_condition_lists_the_date_matches(
    library_db: sqlite3.Connection,
) -> None:
    """``date OR path`` compiles: the path term selects none of these pictures.

    Args:
        library_db: A library connection.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/A/new.jpg", taken_at="2024-03-01 00:00:00"),
        library_builder.record(f"{ROOT}/A/old.jpg", taken_at="2020-03-01 00:00:00"),
    )
    query = _condition_eval_query(1, Condition("taken", "after", "2024-01-01"))
    categories = list(query.categories)
    categories[5] = Category("path", "or", 0, 0, (Condition("items", "under", "/elsewhere"),))
    query = query._replace(categories=tuple(categories))

    assert query.validate() == []
    assert _smart_keys(library_db, [ROOT], query) == [f"{ROOT}/A/new.jpg"]
    assert smart.smart_count(library_db, [ROOT], query, {}, today="2024-05-10") == 1


def test_load_smart_returns_none_when_a_scalar_is_not_valid_json(
    library_db: sqlite3.Connection,
) -> None:
    """Malformed persisted JSON must be skipped rather than leaking a decoder exception.

    Args:
        library_db: A library connection.
    """
    album_id = _saved_query(library_db)
    with db.transaction(library_db):
        library_db.execute(
            "UPDATE smart_condition SET value = ? WHERE album_id = ? AND category = 'place'",
            ('"unterminated', album_id),
        )

    assert _load_capturing_damage(library_db, album_id) is None


def test_load_smart_returns_none_when_rebuilt_validation_fails(
    library_db: sqlite3.Connection,
) -> None:
    """Semantically damaged rows must not escape merely because their JSON is parseable.

    Args:
        library_db: A library connection.
    """
    album_id = _saved_query(library_db)
    with db.transaction(library_db):
        library_db.execute(
            "UPDATE smart_condition SET op = 'wrong' WHERE album_id = ? AND category = 'place'",
            (album_id,),
        )

    assert smart.load_smart(library_db, album_id) is None


def test_referencing_smart_albums_is_distinct_ascending_and_handles_empty_input(
    library_db: sqlite3.Connection,
) -> None:
    """Repeated conditions and target IDs must not duplicate or disorder affected smart albums.

    Args:
        library_db: A library connection.
    """
    first_public = library_builder.user_album(library_db, "First target")
    second_public = library_builder.user_album(library_db, "Second target")
    first_target = _album_id(library_db, first_public)
    second_target = _album_id(library_db, second_public)
    _, first_smart = _smart_album(library_db, "First smart")
    _, second_smart = _smart_album(library_db, "Second smart")
    first_query = _query(first_public)
    first_query = first_query._replace(
        categories=first_query.categories[:4]
        + (
            Category(
                "album",
                "and",
                0,
                0,
                (
                    Condition("album", "in", first_public),
                    Condition("album", "not_in", first_public),
                    Condition("album", "in", second_public),
                ),
            ),
        )
        + first_query.categories[5:]
    )
    second_query = _query(second_public)
    with db.transaction(library_db):
        smart.save_smart(library_db, second_smart, second_query)
        smart.save_smart(library_db, first_smart, first_query)

    assert smart.referencing_smart_albums(
        library_db, [second_target, first_target, second_target]
    ) == sorted([first_smart, second_smart])
    assert smart.referencing_smart_albums(library_db, []) == []


def test_cleanup_parens_writes_the_data_model_deleted_last_term_example(
    library_db: sqlite3.Connection,
) -> None:
    """Removing C from stored ``A AND (B OR C)`` must persist unbracketed ``A AND B``.

    Args:
        library_db: A library connection.
    """
    _, album_id = _smart_album(library_db)
    query = SmartQuery(
        (
            Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
            Category("date", "and", 1, 0, (Condition("taken", "after", "2024-01-01"),)),
            Category("place", "or", 0, 1, (Condition("country", "eq", "한국"),)),
            Category("folder", "and", 0, 0, ()),
            Category("album", "and", 0, 0, ()),
            Category("path", "and", 0, 0, ()),
        ),
        Sort("taken_at", "asc"),
        None,
    )
    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, query)
        library_db.execute(
            "DELETE FROM smart_condition WHERE album_id = ? AND category = 'place'",
            (album_id,),
        )
        smart.cleanup_parens(library_db, album_id)

    assert library_db.execute(
        "SELECT category, open_parens, close_parens FROM smart_category"
        " WHERE album_id = ? ORDER BY position",
        (album_id,),
    ).fetchall() == [
        ("media", 0, 0),
        ("date", 0, 0),
        ("place", 0, 0),
        ("folder", 0, 0),
        ("album", 0, 0),
        ("path", 0, 0),
    ]
    assert smart.load_smart(library_db, album_id) == query._replace(
        categories=(
            query.categories[0],
            query.categories[1]._replace(open=0),
            query.categories[2]._replace(close=0, conditions=()),
            *query.categories[3:],
        )
    )


def test_cleanup_parens_treats_an_emptied_path_category_like_the_others(
    library_db: sqlite3.Connection,
) -> None:
    """Removing the path term from stored ``A AND (B OR path)`` persists ``A AND B``.

    Args:
        library_db: A library connection.
    """
    _, album_id = _smart_album(library_db)
    query = _empty_eval_query()._replace(
        categories=(
            Category("media", "and", 0, 0, ()),
            Category("date", "and", 0, 0, (Condition("taken", "after", "2024-01-01"),)),
            Category("place", "and", 0, 0, ()),
            Category("folder", "and", 0, 0, ()),
            Category("album", "and", 1, 0, (Condition("album", "in", _target(library_db)),)),
            Category("path", "or", 0, 1, (Condition("items", "under", "/사진"),)),
        )
    )
    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, query)
        library_db.execute(
            "DELETE FROM smart_condition WHERE album_id = ? AND category = 'path'", (album_id,)
        )
        smart.cleanup_parens(library_db, album_id)

    assert library_db.execute(
        "SELECT category, open_parens, close_parens FROM smart_category"
        " WHERE album_id = ? AND category IN ('album', 'path') ORDER BY position",
        (album_id,),
    ).fetchall() == [("album", 0, 0), ("path", 0, 0)]


def _target(conn: sqlite3.Connection) -> str:
    """Create a standard album for ``album`` conditions to name.

    Args:
        conn: A library connection.

    Returns:
        Its public ID.
    """
    return library_builder.user_album(conn, "Path target")


def test_cleanup_parens_after_referenced_album_delete_cascades_the_condition(
    library_db: sqlite3.Connection,
) -> None:
    """A real album FK cascade must leave a loadable definition after stored bracket cleanup.

    Args:
        library_db: A library connection.
    """
    target_public = library_builder.user_album(library_db, "Target")
    target_id = _album_id(library_db, target_public)
    _, album_id = _smart_album(library_db)
    query = SmartQuery(
        (
            Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
            Category("date", "and", 1, 0, (Condition("added", "after", "2024-01-01"),)),
            Category("place", "and", 0, 0, ()),
            Category("folder", "and", 0, 0, ()),
            Category("album", "or", 0, 1, (Condition("album", "in", target_public),)),
            Category("path", "and", 0, 0, ()),
        ),
        Sort("path", "desc"),
        None,
    )
    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, query)
        library_db.execute("DELETE FROM album WHERE id = ?", (target_id,))
        assert library_db.execute(
            "SELECT count(*) FROM smart_condition WHERE album_id = ? AND category = 'album'",
            (album_id,),
        ).fetchone() == (0,)
        smart.cleanup_parens(library_db, album_id)

    loaded = smart.load_smart(library_db, album_id)
    assert loaded == query._replace(
        categories=(
            query.categories[0],
            query.categories[1]._replace(open=0),
            query.categories[2],
            query.categories[3],
            query.categories[4]._replace(close=0, conditions=()),
            query.categories[5],
        )
    )


# --- evaluation --------------------------------------------------------------------------------


def _scale_query(kind: str) -> SmartQuery:
    """Build one index-attracting query for the VM-step scale regression.

    Args:
        kind: ``media``, ``place-date`` or ``under``.

    Returns:
        A valid query whose every synthetic record matches.
    """
    if kind == "media":
        return _with_every_file(_condition_eval_query(0, Condition("media_type", "is", "image")))
    if kind == "under":
        return _condition_eval_query(5, Condition("items", "under", f"{ROOT}/Scale"))
    query = _empty_eval_query()
    categories = list(query.categories)
    categories[1] = categories[1]._replace(conditions=(Condition("taken", "after", "2024-01-01"),))
    categories[2] = categories[2]._replace(
        join="and", conditions=(Condition("country", "eq", "Korea"),)
    )
    return query._replace(categories=tuple(categories))


def _scale_library(size: int) -> sqlite3.Connection:
    """Create a fresh in-memory library of matching synthetic records.

    Args:
        size: Number of distinct files to insert.

    Returns:
        Open library connection at the current schema; the caller closes it.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    for step in migrations.STEPS:
        step(conn)
    conn.commit()
    library_builder.add_records(
        conn,
        *(
            library_builder.record(
                f"{ROOT}/Scale/{index}.jpg",
                country="Korea",
                taken_at="2024-05-01 00:00:00",
            )
            for index in range(size)
        ),
    )
    return conn


def _evaluation_steps(size: int, kind: str, counted: bool) -> int:
    """Measure approximate SQLite virtual-machine steps for one evaluator call.

    Args:
        size: Synthetic library size.
        kind: Scale-query kind.
        counted: Use ``smart_count`` instead of ``smart_ids``.

    Returns:
        Number of progress callbacks at 1,000 VM-step intervals.
    """
    conn = _scale_library(size)
    callbacks = [0]

    def progress() -> int:
        """Count one SQLite progress callback without interrupting execution.

        Returns:
            Zero so SQLite continues the statement.
        """
        callbacks[0] += 1
        return 0

    conn.set_progress_handler(progress, 1000)
    query = _scale_query(kind)
    if counted:
        smart.smart_count(
            conn,
            [ROOT],
            query,
            {},
            today="2024-05-10",
        )
    else:
        smart.smart_ids(
            conn,
            [ROOT],
            query,
            {},
            today="2024-05-10",
            rng=random.Random(1),
        )
    conn.set_progress_handler(None, 0)
    conn.close()
    return callbacks[0]


@pytest.mark.parametrize(
    "kind", [pytest.param("media"), pytest.param("place-date"), pytest.param("under")]
)
@pytest.mark.parametrize("counted", [pytest.param(False, id="ids"), pytest.param(True, id="count")])
def test_smart_evaluation_vm_steps_scale_linearly(kind: str, counted: bool) -> None:
    """Doubling records must not make either evaluator approach quadratic VM work.

    Args:
        kind: Index-attracting expression shape.
        counted: Whether the count evaluator is measured.
    """
    small = _evaluation_steps(500, kind, counted)
    large = _evaluation_steps(1000, kind, counted)

    assert large / small < 2.6


def test_smart_ids_of_an_every_file_condition_lists_the_library_once_per_file(
    library_db: sqlite3.Connection,
) -> None:
    """A condition every record meets lists every current file, without the definition limit.

    Args:
        library_db: A library connection.
    """
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/b.jpg"),
        library_builder.record(f"{ROOT}/a.jpg"),
    )

    result = smart.smart_ids(
        library_db,
        [ROOT],
        _every_file_query(limit=1),
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert result == [ids[f"{ROOT}/a.jpg"], ids[f"{ROOT}/b.jpg"]]


_EMPTY_DEFINITIONS = [
    pytest.param(None, id="no-conditions"),
    pytest.param("image", id="pictures-only"),
    pytest.param("video", id="videos-only"),
]


def _media_only_query(media: str | None) -> SmartQuery:
    """Build a definition with no condition but, optionally, the media type.

    Args:
        media: ``image``, ``video``, or ``None`` for no condition at all.

    Returns:
        The definition, path-sorted, without a limit.
    """
    if media is None:
        return _empty_eval_query()
    return _condition_eval_query(0, Condition("media_type", "is", media))


def _add_images_and_videos(conn: sqlite3.Connection) -> None:
    """Add two images and a video of the current Source, every one met by any condition-less rule.

    Args:
        conn: A library connection.
    """
    library_builder.add(
        conn,
        library_builder.record(f"{ROOT}/a.jpg"),
        library_builder.record(f"{ROOT}/b.jpg"),
        library_builder.record(f"{ROOT}/c.mp4"),
    )


@pytest.mark.parametrize("media", _EMPTY_DEFINITIONS)
def test_smart_ids_of_a_definition_without_conditions_is_empty(
    library_db: sqlite3.Connection, media: str | None
) -> None:
    """No date, place, folder or album condition lists nothing, not the library (T227).

    Args:
        library_db: A library connection.
        media: The media condition, if any.
    """
    _add_images_and_videos(library_db)

    assert _smart_keys(library_db, [ROOT], _media_only_query(media)) == []


@pytest.mark.parametrize("media", _EMPTY_DEFINITIONS)
def test_smart_count_of_a_definition_without_conditions_is_zero(
    library_db: sqlite3.Connection, media: str | None
) -> None:
    """The database result count of an empty definition is 0, whatever the library (T227).

    Args:
        library_db: A library connection.
        media: The media condition, if any.
    """
    _add_images_and_videos(library_db)

    count = smart.smart_count(library_db, [ROOT], _media_only_query(media), {}, today="2024-05-10")

    assert count == 0


@pytest.mark.parametrize("counted", [pytest.param(False, id="ids"), pytest.param(True, id="count")])
def test_a_definition_without_conditions_reads_no_picture_row(
    library_db: sqlite3.Connection, counted: bool
) -> None:
    """An empty definition is answered without a query over ``picture`` (T227).

    Args:
        library_db: A library connection.
        counted: Use ``smart_count`` instead of ``smart_ids``.
    """
    _add_images_and_videos(library_db)
    statements: list[str] = []
    library_db.set_trace_callback(statements.append)
    try:
        if counted:
            smart.smart_count(library_db, [ROOT], _media_only_query("image"), {}, today="x")
        else:
            smart.smart_ids(
                library_db,
                [ROOT],
                _media_only_query("image"),
                {},
                today="x",
                rng=random.Random(1),
            )
    finally:
        library_db.set_trace_callback(None)

    assert [sql for sql in statements if "picture" in sql] == []


def test_media_type_is_selects_only_the_requested_kind(
    library_db: sqlite3.Connection,
) -> None:
    """The media condition must not treat images and videos as interchangeable.

    Args:
        library_db: A library connection.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/still.jpg"),
        library_builder.record(f"{ROOT}/clip.mp4"),
    )

    assert _smart_keys(
        library_db,
        [ROOT],
        _with_every_file(_condition_eval_query(0, Condition("media_type", "is", "video"))),
    ) == [f"{ROOT}/clip.mp4"]


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        pytest.param(
            Condition("country", "eq", "  STRASSE  "),
            ["match.jpg"],
            id="eq-strip-casefold",
        ),
        pytest.param(
            Condition("country", "ne", "straße"),
            ["blank.jpg", "missing.jpg", "special.jpg"],
            id="ne-includes-null",
        ),
        pytest.param(Condition("country", "contains", "RAS"), ["match.jpg"], id="contains"),
        pytest.param(
            Condition("country", "not_contains", "ras"),
            ["blank.jpg", "missing.jpg", "special.jpg"],
            id="not-contains-includes-null",
        ),
        pytest.param(Condition("country", "starts_with", "str"), ["match.jpg"], id="starts-with"),
        pytest.param(
            Condition("country", "starts_with", "ras"),
            [],
            id="starts-with-does-not-match-the-middle",
        ),
        pytest.param(Condition("country", "empty", None), ["blank.jpg", "missing.jpg"], id="empty"),
        pytest.param(
            Condition("country", "not_empty", None),
            ["match.jpg", "special.jpg"],
            id="not-empty",
        ),
        pytest.param(Condition("country", "eq", "x%_\\y"), ["special.jpg"], id="literal-specials"),
        pytest.param(Condition("city", "eq", "서울"), ["match.jpg"], id="city-nfc-input"),
        pytest.param(
            Condition("city", "eq", unicodedata.normalize("NFD", "서울")),
            ["match.jpg"],
            id="city-nfd-input",
        ),
    ],
)
def test_place_string_operators_normalize_and_obey_no_value_rules(
    library_db: sqlite3.Connection, condition: Condition, expected: list[str]
) -> None:
    """String operators must normalize exact text and give NULL its specified truth value.

    Args:
        library_db: A library connection.
        condition: Place operation under test.
        expected: Literal matching fixture file names.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/match.jpg", country="Straße", city="서울"),
        library_builder.record(f"{ROOT}/blank.jpg", country="", city=""),
        library_builder.record(f"{ROOT}/missing.jpg", country=None, city=None),
        library_builder.record(f"{ROOT}/special.jpg", country="x%_\\y", city="Busan"),
    )

    assert _smart_keys(library_db, [ROOT], _condition_eval_query(2, condition)) == [
        f"{ROOT}/{name}" for name in expected
    ]


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        pytest.param(Condition("folder1", "eq", "p"), ["deep.jpg", "plain.jpg"], id="folder1"),
        pytest.param(Condition("folder2", "eq", "ONE"), ["deep.jpg"], id="folder2"),
        pytest.param(Condition("folder3", "eq", "two"), ["deep.jpg"], id="folder3"),
        pytest.param(Condition("folder4", "eq", "THREE"), ["deep.jpg"], id="folder4"),
        pytest.param(Condition("folder5", "eq", "four"), ["deep.jpg"], id="folder5"),
        pytest.param(Condition("last_folder", "eq", "five"), ["deep.jpg"], id="last-folder-eq"),
        pytest.param(Condition("last_folder", "ne", "five"), ["plain.jpg"], id="ne"),
        pytest.param(Condition("last_folder", "contains", "iv"), ["deep.jpg"], id="contains"),
        pytest.param(
            Condition("folder2", "not_contains", "on"), ["plain.jpg"], id="not-contains-null"
        ),
        pytest.param(Condition("last_folder", "starts_with", "fi"), ["deep.jpg"], id="starts-with"),
        pytest.param(
            Condition("last_folder", "starts_with", "ive"),
            [],
            id="starts-with-does-not-match-the-middle",
        ),
        pytest.param(Condition("folder2", "empty", None), ["plain.jpg"], id="empty"),
        pytest.param(Condition("folder2", "not_empty", None), ["deep.jpg"], id="not-empty"),
    ],
)
def test_folder_fields_and_string_operators_use_derived_levels(
    library_db: sqlite3.Connection, condition: Condition, expected: list[str]
) -> None:
    """Every folder field and operator must use its record-relative stored comparison column.

    Args:
        library_db: A library connection.
        condition: Folder operation under test.
        expected: Literal matching fixture file names.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/One/Two/Three/Four/Five/deep.jpg"),
        library_builder.record(f"{ROOT}/plain.jpg"),
    )

    assert set(_smart_keys(library_db, [ROOT], _condition_eval_query(3, condition))) == {
        f"{ROOT}/One/Two/Three/Four/Five/{name}" if name == "deep.jpg" else f"{ROOT}/{name}"
        for name in expected
    }


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        pytest.param(
            Condition("taken", "before", "2024-05-10"),
            ["older.jpg", "today-late.jpg", "yesterday.jpg"],
            id="taken-before-inclusive",
        ),
        pytest.param(
            Condition("taken", "after", "2024-05-10"),
            ["today-late.jpg", "tomorrow.jpg"],
            id="taken-after-inclusive",
        ),
        pytest.param(Condition("taken", "within_days", 1), ["today-late.jpg"], id="within-one"),
        pytest.param(
            Condition("taken", "within_days", 2),
            ["today-late.jpg", "yesterday.jpg"],
            id="within-two",
        ),
        pytest.param(Condition("taken", "empty", None), ["missing.jpg"], id="taken-empty"),
        pytest.param(
            Condition("taken", "not_empty", None),
            ["older.jpg", "today-late.jpg", "tomorrow.jpg", "yesterday.jpg"],
            id="taken-not-empty",
        ),
        pytest.param(
            Condition("added", "before", "2024-05-10"),
            ["missing.jpg", "older.jpg", "today-late.jpg", "yesterday.jpg"],
            id="added-before",
        ),
        pytest.param(
            Condition("added", "after", "2024-05-10"),
            ["today-late.jpg", "tomorrow.jpg"],
            id="added-after",
        ),
        pytest.param(Condition("added", "within_days", 1), ["today-late.jpg"], id="added-within"),
        pytest.param(Condition("added", "empty", None), [], id="added-empty"),
        pytest.param(
            Condition("added", "not_empty", None),
            ["missing.jpg", "older.jpg", "today-late.jpg", "tomorrow.jpg", "yesterday.jpg"],
            id="added-not-empty",
        ),
    ],
)
def test_date_fields_use_date_parts_inclusive_bounds_and_today_window(
    library_db: sqlite3.Connection, condition: Condition, expected: list[str]
) -> None:
    """Date operations must ignore time, include boundaries, and reject future within-day rows.

    Args:
        library_db: A library connection.
        condition: Date operation under test.
        expected: Literal matching fixture file names.
    """
    library_builder.add(
        library_db,
        library_builder.record(
            f"{ROOT}/today-late.jpg",
            taken_at="2024-05-10 23:59:59",
            added_at="2024-05-10 22:00:00",
        ),
        library_builder.record(
            f"{ROOT}/yesterday.jpg",
            taken_at="2024-05-09 08:00:00",
            added_at="2024-05-09 08:00:00",
        ),
        library_builder.record(
            f"{ROOT}/older.jpg",
            taken_at="2024-05-08 08:00:00",
            added_at="2024-05-08 08:00:00",
        ),
        library_builder.record(
            f"{ROOT}/tomorrow.jpg",
            taken_at="2024-05-11 00:00:00",
            added_at="2024-05-11 00:00:00",
        ),
        library_builder.record(
            f"{ROOT}/missing.jpg", taken_at=None, added_at="2024-05-01 00:00:00"
        ),
    )

    assert _smart_keys(
        library_db,
        [ROOT],
        _condition_eval_query(1, condition),
        today="2024-05-10",
    ) == [f"{ROOT}/{name}" for name in expected]


def _add_rep_date_library(conn: sqlite3.Connection) -> None:
    """Add three pictures whose representative date differs from both stored times (T236).

    ``이른.jpg`` was taken (05-01) before it was added (05-09): its representative date is
    05-01. ``late.jpg`` (added 05-09) and ``early.jpg`` (added 05-03) have no capture time:
    theirs is the added date. Only ``early.jpg`` has a country (대한민국).

    Args:
        conn: A library connection.
    """
    library_builder.add(
        conn,
        library_builder.record(
            f"{ROOT}/이른.jpg", taken_at="2024-05-01 10:00:00", added_at="2024-05-09 10:00:00"
        ),
        library_builder.record(f"{ROOT}/late.jpg", taken_at=None, added_at="2024-05-09 10:00:00"),
        library_builder.record(
            f"{ROOT}/early.jpg", taken_at=None, added_at="2024-05-03 10:00:00", country="대한민국"
        ),
    )


# Per condition, the matches of ``taken``, ``added`` and ``rep_date`` on ``_add_rep_date_library``
# (path order; today 2024-05-10). Every rep_date result differs from both others, so rep_date
# compiled to either stored column fails.
REP_DATE_CASES = [
    pytest.param(
        "after",
        "2024-05-05",
        ([], ["late.jpg", "이른.jpg"], ["late.jpg"]),
        id="after",
    ),
    pytest.param(
        "before",
        "2024-05-05",
        (["이른.jpg"], ["early.jpg"], ["early.jpg", "이른.jpg"]),
        id="before",
    ),
    pytest.param(
        "within_days",
        3,
        ([], ["late.jpg", "이른.jpg"], ["late.jpg"]),
        id="within-days",
    ),
]


@pytest.mark.parametrize(("op", "value", "expected"), REP_DATE_CASES)
def test_rep_date_compares_the_capture_time_or_else_the_added_time(
    library_db: sqlite3.Connection,
    op: str,
    value: object,
    expected: tuple[list[str], list[str], list[str]],
) -> None:
    """``rep_date`` is ``taken_at``, else ``added_at`` here: neither ``taken`` nor ``added`` alone.

    The records have no file time, so the representative date (PRD §7.2, T269) is the valid
    capture time, else the time added.

    Args:
        library_db: A library connection.
        op: The date operator.
        value: Its value.
        expected: Literal matches of ``taken``, ``added`` and ``rep_date``, in path order.
    """
    _add_rep_date_library(library_db)

    found = tuple(
        _smart_keys(library_db, [ROOT], _condition_eval_query(1, Condition(field, op, value)))
        for field in ("taken", "added", "rep_date")
    )

    assert found == tuple([f"{ROOT}/{name}" for name in names] for names in expected)


@pytest.mark.parametrize(
    ("op", "expected"),
    [
        pytest.param("empty", [], id="empty-is-never-true"),
        pytest.param("not_empty", ["early.jpg", "late.jpg", "이른.jpg"], id="not-empty-always"),
    ],
)
def test_rep_date_is_never_empty(
    library_db: sqlite3.Connection, op: str, expected: list[str]
) -> None:
    """Every picture has an added time, so its representative date is never missing.

    Args:
        library_db: A library connection.
        op: ``empty`` or ``not_empty``.
        expected: Literal matching file names in path order.
    """
    _add_rep_date_library(library_db)
    query = _condition_eval_query(1, Condition("rep_date", op, None))

    assert _smart_keys(library_db, [ROOT], query) == [f"{ROOT}/{name}" for name in expected]
    assert smart.smart_count(library_db, [ROOT], query, {}, today="2024-05-10") == len(expected)


def test_rep_date_or_another_date_condition_lists_the_union(
    library_db: sqlite3.Connection,
) -> None:
    """``rep_date after 05-05 OR added before 05-03``: late.jpg by the first, early.jpg by both.

    Args:
        library_db: A library connection.
    """
    _add_rep_date_library(library_db)
    query = _category_query(
        1,
        Condition("rep_date", "after", "2024-05-05"),
        Condition("added", "before", "2024-05-03", "or"),
    )

    assert _smart_keys(library_db, [ROOT], query) == [f"{ROOT}/early.jpg", f"{ROOT}/late.jpg"]
    assert smart.smart_count(library_db, [ROOT], query, {}, today="2024-05-10") == 2


def test_rep_date_and_a_place_condition_of_another_category_both_apply(
    library_db: sqlite3.Connection,
) -> None:
    """``rep_date before 05-05`` holds early.jpg and 이른.jpg; the country keeps only early.jpg.

    Args:
        library_db: A library connection.
    """
    _add_rep_date_library(library_db)
    query = _category_query(1, Condition("rep_date", "before", "2024-05-05"))
    categories = list(query.categories)
    categories[2] = categories[2]._replace(conditions=(Condition("country", "eq", "대한민국"),))
    query = query._replace(categories=tuple(categories))

    assert _smart_keys(library_db, [ROOT], query) == [f"{ROOT}/early.jpg"]


STORED_PLACE_CONDITIONS = [
    pytest.param(Condition("country", "eq", "Korea"), ["korean.jpg"], id="country-eq"),
    pytest.param(Condition("country", "ne", "Korea"), ["missing.jpg"], id="country-ne"),
    pytest.param(Condition("city", "contains", "서"), ["korean.jpg"], id="city-contains"),
    pytest.param(Condition("city", "not_contains", "서"), ["missing.jpg"], id="city-not-contains"),
    pytest.param(Condition("country", "empty", None), ["missing.jpg"], id="country-empty"),
    pytest.param(Condition("city", "not_empty", None), ["korean.jpg"], id="city-not-empty"),
]


def _add_korean_and_placeless(conn: sqlite3.Connection) -> None:
    """Add a picture with a stored country and city and one without either.

    Args:
        conn: A library connection.
    """
    library_builder.add(
        conn,
        library_builder.record(f"{ROOT}/korean.jpg", country="Korea", city="서울"),
        library_builder.record(f"{ROOT}/missing.jpg", country=None, city=None),
    )


@pytest.mark.parametrize(("condition", "expected"), STORED_PLACE_CONDITIONS)
def test_place_conditions_list_by_the_stored_values_without_a_place_switch(
    library_db: sqlite3.Connection, condition: Condition, expected: list[str]
) -> None:
    """Country and city compare the stored columns; the settings play no part (T233).

    Args:
        library_db: A library connection.
        condition: Place operation under test.
        expected: Literal matching fixture file names.
    """
    _add_korean_and_placeless(library_db)

    ids = smart.smart_ids(
        library_db,
        [ROOT],
        _condition_eval_query(2, condition),
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert _keys_of(library_db, ids) == [f"{ROOT}/{name}" for name in expected]


@pytest.mark.parametrize(("condition", "expected"), STORED_PLACE_CONDITIONS)
def test_place_conditions_count_by_the_stored_values_without_a_place_switch(
    library_db: sqlite3.Connection, condition: Condition, expected: list[str]
) -> None:
    """The count of a place condition is that of the stored values that meet it (T233).

    Args:
        library_db: A library connection.
        condition: Place operation under test.
        expected: Literal matching fixture file names.
    """
    _add_korean_and_placeless(library_db)

    count = smart.smart_count(
        library_db, [ROOT], _condition_eval_query(2, condition), {}, today="2024-05-10"
    )

    assert count == len(expected)


@pytest.mark.parametrize(
    ("operator", "targets", "expected"),
    [
        pytest.param("in", "present", ["shared.jpg"], id="in-by-file"),
        pytest.param("not_in", "present", ["other.jpg"], id="not-in-by-file"),
        pytest.param("in", "missing", [], id="missing-in-is-empty"),
        pytest.param(
            "not_in", "missing", ["shared.jpg", "other.jpg"], id="missing-not-in-is-everything"
        ),
    ],
)
def test_album_conditions_compare_files_and_define_missing_targets(
    library_db: sqlite3.Connection,
    operator: str,
    targets: str,
    expected: list[str],
) -> None:
    """Album membership must compare identity keys and give a missing target no files.

    Args:
        library_db: A library connection.
        operator: ``in`` or ``not_in``.
        targets: Whether the referenced public ID is present in the mapping.
        expected: Literal matching file names.
    """
    nested = f"{ROOT}/Nested"
    shared = f"{nested}/shared.jpg"
    outer_id, nested_id, other_id = library_builder.add_records(
        library_db,
        library_builder.record(shared, ROOT),
        library_builder.record(shared, nested),
        library_builder.record(f"{ROOT}/other.jpg"),
    )
    del outer_id, other_id
    mapping = {TARGET_ID: [nested_id]} if targets == "present" else {}
    query = _condition_eval_query(4, Condition("album", operator, TARGET_ID))

    result = smart.smart_ids(
        library_db,
        [ROOT, nested],
        query,
        mapping,
        today="2024-05-10",
        rng=random.Random(1),
    )

    marks = ", ".join("?" for _ in result)
    rows = (
        library_db.execute(
            f"SELECT id, file_name FROM picture WHERE id IN ({marks})", result
        ).fetchall()
        if result
        else []
    )
    by_id = {int(picture_id): str(name) for picture_id, name in rows}
    assert [by_id[picture_id] for picture_id in result] == expected


def test_album_target_can_hold_more_than_999_picture_ids(
    library_db: sqlite3.Connection,
) -> None:
    """A large resolved album must not exceed SQLite's legacy bound-parameter limit.

    Args:
        library_db: A library connection.
    """
    ids = library_builder.add_records(
        library_db,
        *(library_builder.record(f"{ROOT}/Large/{index}.jpg") for index in range(1100)),
    )
    query = _condition_eval_query(4, Condition("album", "in", TARGET_ID))

    result = smart.smart_ids(
        library_db,
        [ROOT],
        query,
        {TARGET_ID: ids},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert len(result) == 1100
    assert set(result) == set(ids)


def test_album_target_temp_rows_are_replaced_on_every_call(
    library_db: sqlite3.Connection,
) -> None:
    """A second evaluation must not see files from the previous target mapping.

    Args:
        library_db: A library connection.
    """
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/first.jpg"),
        library_builder.record(f"{ROOT}/second.jpg"),
    )
    query = _condition_eval_query(4, Condition("album", "in", TARGET_ID))

    first = smart.smart_ids(
        library_db,
        [ROOT],
        query,
        {TARGET_ID: [ids[f"{ROOT}/first.jpg"]]},
        today="2024-05-10",
        rng=random.Random(1),
    )
    second = smart.smart_ids(
        library_db,
        [ROOT],
        query,
        {TARGET_ID: [ids[f"{ROOT}/second.jpg"]]},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert first == [ids[f"{ROOT}/first.jpg"]]
    assert second == [ids[f"{ROOT}/second.jpg"]]


def test_repeated_album_conditions_and_combined_media_term_both_apply(
    library_db: sqlite3.Connection,
) -> None:
    """Repeated references must work and Combine must not discard the album term.

    Args:
        library_db: A library connection.
    """
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/image.jpg"),
        library_builder.record(f"{ROOT}/video.mp4"),
        library_builder.record(f"{ROOT}/outside.jpg"),
    )
    query = _empty_eval_query()
    categories = list(query.categories)
    categories[0] = categories[0]._replace(conditions=(Condition("media_type", "is", "image"),))
    categories[4] = categories[4]._replace(
        join="and",
        conditions=(
            Condition("album", "in", TARGET_ID),
            Condition("album", "in", TARGET_ID),
        ),
    )
    query = query._replace(categories=tuple(categories))
    targets = {TARGET_ID: [ids[f"{ROOT}/image.jpg"], ids[f"{ROOT}/video.mp4"]]}

    assert smart.smart_ids(
        library_db,
        [ROOT],
        query,
        targets,
        today="2024-05-10",
        rng=random.Random(1),
    ) == [ids[f"{ROOT}/image.jpg"]]
    assert (
        smart.smart_count(
            library_db,
            [ROOT],
            query,
            targets,
            today="2024-05-10",
        )
        == 1
    )


def test_nested_source_can_match_its_own_folder_levels_but_returns_representative(
    library_db: sqlite3.Connection,
) -> None:
    """A nested record may satisfy the expression while the outer record's ID is returned.

    Args:
        library_db: A library connection.
    """
    nested = f"{ROOT}/한국"
    key = f"{nested}/Match/deep.jpg"
    outer_id, nested_id = library_builder.add_records(
        library_db,
        library_builder.record(key, ROOT),
        library_builder.record(key, nested),
    )
    query = _condition_eval_query(3, Condition("folder1", "eq", "한국"))

    result = smart.smart_ids(
        library_db,
        [ROOT, nested],
        query,
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert result == [outer_id]
    assert result != [nested_id]


def test_non_current_record_neither_matches_nor_becomes_representative(
    library_db: sqlite3.Connection,
) -> None:
    """An older stale-Source row must be ignored for both matching and representative choice.

    Args:
        library_db: A library connection.
    """
    stale_root = "/old/P"
    key = f"{ROOT}/same.jpg"
    stale_id, current_id = library_builder.add_records(
        library_db,
        library_builder.record(key, stale_root, country="Only stale"),
        library_builder.record(key, ROOT, country=None),
    )

    assert (
        _smart_keys(
            library_db,
            [ROOT],
            _condition_eval_query(2, Condition("country", "eq", "Only stale")),
        )
        == []
    )
    result = smart.smart_ids(
        library_db,
        [ROOT],
        _every_file_query(),
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )
    assert result == [current_id]
    assert result != [stale_id]


def _add_sort_records(conn: sqlite3.Connection) -> dict[str, int]:
    """Insert fixed natural-name, path, timestamp, tie, and NULL sort fixtures.

    Args:
        conn: A library connection.

    Returns:
        Record IDs by identity key.
    """
    return library_builder.add(
        conn,
        library_builder.record(
            f"{ROOT}/A/2.jpg", added_at="2024-01-02 00:00:00", taken_at="2024-01-02 00:00:00"
        ),
        library_builder.record(
            f"{ROOT}/B/10.jpg", added_at="2024-01-01 00:00:00", taken_at="2024-01-01 00:00:00"
        ),
        library_builder.record(
            f"{ROOT}/C/same.jpg",
            added_at="2024-01-03 00:00:00",
            taken_at="2024-01-03 00:00:00",
        ),
        library_builder.record(
            f"{ROOT}/D/same.jpg",
            added_at="2024-01-03 00:00:00",
            taken_at="2024-01-03 00:00:00",
        ),
        library_builder.record(f"{ROOT}/E/none.jpg", added_at="2024-01-04 00:00:00", taken_at=None),
    )


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        pytest.param(
            Sort("file_name", "asc"),
            ["A/2.jpg", "B/10.jpg", "E/none.jpg", "C/same.jpg", "D/same.jpg"],
            id="file-name-asc-natural-and-path-tie",
        ),
        pytest.param(
            Sort("file_name", "desc"),
            ["C/same.jpg", "D/same.jpg", "E/none.jpg", "B/10.jpg", "A/2.jpg"],
            id="file-name-desc",
        ),
        pytest.param(
            Sort("path", "asc"),
            ["A/2.jpg", "B/10.jpg", "C/same.jpg", "D/same.jpg", "E/none.jpg"],
            id="path-asc",
        ),
        pytest.param(
            Sort("path", "desc"),
            ["E/none.jpg", "D/same.jpg", "C/same.jpg", "B/10.jpg", "A/2.jpg"],
            id="path-desc",
        ),
        pytest.param(
            Sort("added_at", "asc"),
            ["B/10.jpg", "A/2.jpg", "C/same.jpg", "D/same.jpg", "E/none.jpg"],
            id="added-asc-and-path-tie",
        ),
        pytest.param(
            Sort("added_at", "desc"),
            ["E/none.jpg", "C/same.jpg", "D/same.jpg", "A/2.jpg", "B/10.jpg"],
            id="added-desc",
        ),
        pytest.param(
            Sort("taken_at", "asc"),
            ["B/10.jpg", "A/2.jpg", "C/same.jpg", "D/same.jpg", "E/none.jpg"],
            id="taken-asc-null-last",
        ),
        pytest.param(
            Sort("taken_at", "desc"),
            ["C/same.jpg", "D/same.jpg", "A/2.jpg", "B/10.jpg", "E/none.jpg"],
            id="taken-desc-null-last",
        ),
    ],
)
def test_smart_ids_applies_each_sort_direction_null_last_and_path_ties(
    library_db: sqlite3.Connection, sort: Sort, expected: list[str]
) -> None:
    """Every SQL sort must honor direction, NULL-last, and ascending path tie-breaking.

    Args:
        library_db: A library connection.
        sort: Field and direction under test.
        expected: Literal relative paths in album order.
    """
    ids = _add_sort_records(library_db)

    result = smart.smart_ids(
        library_db,
        [ROOT],
        _every_file_query(sort),
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert result == [ids[f"{ROOT}/{relative}"] for relative in expected]


@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        pytest.param("asc", ["d.jpg", "나.jpg", "a.jpg", "b.jpg"], id="asc"),
        pytest.param("desc", ["a.jpg", "b.jpg", "나.jpg", "d.jpg"], id="desc"),
    ],
)
def test_smart_ids_sorts_by_the_representative_date_with_path_ties(
    library_db: sqlite3.Connection, direction: str, expected: list[str]
) -> None:
    """``rep_date`` orders by the taken, file or added time that represents each picture.

    a and b (a tie, a first both ways) by the capture time, d by its file time, 나 by the time it
    was added. Catches: ordering by ``taken_at`` (나 and d last) or by ``added_at`` (d newest).

    Args:
        library_db: A library connection.
        direction: The sort direction.
        expected: File names in album order.
    """
    taken = "2024-01-05 00:00:00"
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/b.jpg", added_at="2024-02-01 00:00:00", taken_at=taken),
        library_builder.record(f"{ROOT}/a.jpg", added_at="2024-02-02 00:00:00", taken_at=taken),
        library_builder.record(f"{ROOT}/나.jpg", added_at="2024-01-03 00:00:00", taken_at=None),
        library_builder.record(
            f"{ROOT}/d.jpg",
            added_at="2024-03-01 00:00:00",
            taken_at=None,
            file_mtime="2023-12-01T12:00:00Z",
        ),
    )

    result = smart.smart_ids(
        library_db,
        [ROOT],
        _every_file_query(Sort("rep_date", direction)),
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert result == [ids[f"{ROOT}/{name}"] for name in expected]


def test_random_sort_is_a_permutation_and_uses_the_callers_rng(
    library_db: sqlite3.Connection,
) -> None:
    """Random ordering must retain every ID and permit different seeded calls to differ.

    Args:
        library_db: A library connection.
    """
    ids = _add_sort_records(library_db)
    query = _every_file_query(Sort("random", None))

    first = smart.smart_ids(
        library_db,
        [ROOT],
        query,
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )
    second = smart.smart_ids(
        library_db,
        [ROOT],
        query,
        {},
        today="2024-05-10",
        rng=random.Random(2),
    )

    assert set(first) == set(ids.values())
    assert set(second) == set(ids.values())
    assert first != second


def test_smart_count_is_database_count_deduplicated_and_capped_by_limit(
    library_db: sqlite3.Connection,
) -> None:
    """Count must equal the uncapped ID result by file, then apply only the definition limit.

    Args:
        library_db: A library connection.
    """
    nested = f"{ROOT}/Nested"
    shared = f"{nested}/shared.jpg"
    library_builder.add_records(
        library_db,
        library_builder.record(shared, ROOT),
        library_builder.record(shared, nested),
        library_builder.record(f"{ROOT}/other.jpg"),
        library_builder.record(f"{ROOT}/video.mp4"),
    )
    query = _with_every_file(_condition_eval_query(0, Condition("media_type", "is", "image")))
    ids = smart.smart_ids(
        library_db,
        [ROOT, nested],
        query,
        {},
        today="2024-05-10",
        rng=random.Random(1),
    )

    assert len(ids) == 2
    assert smart.smart_count(
        library_db,
        [ROOT, nested],
        query,
        {},
        today="2024-05-10",
    ) == len(ids)
    assert (
        smart.smart_count(
            library_db,
            [ROOT, nested],
            query._replace(limit=1),
            {},
            today="2024-05-10",
        )
        == 1
    )


class _RecordingConnection:
    """Delegate SQLite calls while retaining pre-binding statement text."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        """Wrap one real library connection.

        Args:
            connection: Connection receiving every recorded call.
        """
        self.connection = connection
        self.statements: list[str] = []

    def execute(self, sql: str, parameters: Sequence[object] = ()) -> sqlite3.Cursor:
        """Record and execute one statement.

        Args:
            sql: Unexpanded SQL text supplied by production.
            parameters: Bound values supplied separately.

        Returns:
            The real SQLite cursor.
        """
        self.statements.append(sql)
        return self.connection.execute(sql, parameters)

    def executemany(self, sql: str, parameters: Iterable[Sequence[object]]) -> sqlite3.Cursor:
        """Record and execute one repeated statement.

        Args:
            sql: Unexpanded SQL text supplied by production.
            parameters: Rows of separately bound values.

        Returns:
            The real SQLite cursor.
        """
        self.statements.append(sql)
        return self.connection.executemany(sql, parameters)


def test_smart_evaluation_keeps_every_user_value_out_of_sql_text(
    library_db: sqlite3.Connection,
) -> None:
    """Hostile place, folder, date, and album values must remain bound plain data.

    Args:
        library_db: A library connection.
    """
    hostile = "x'); DROP TABLE picture; --"
    marker = "marker-Ω-stage3"
    wildcard = "%_"
    date_value = "2031-02-03"
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/hostile.jpg", country=hostile),
        library_builder.record(f"{ROOT}/marker.jpg", country=f"prefix {marker} suffix"),
        library_builder.record(f"{ROOT}/{wildcard}/wild.jpg"),
        library_builder.record(f"{ROOT}/dated.jpg", taken_at="2032-01-01 00:00:00"),
    )
    recorder = _RecordingConnection(library_db)
    connection = cast(sqlite3.Connection, recorder)
    queries = (
        _condition_eval_query(2, Condition("country", "eq", hostile)),
        _condition_eval_query(2, Condition("country", "contains", marker)),
        _condition_eval_query(2, Condition("country", "not_contains", marker)),
        _condition_eval_query(3, Condition("last_folder", "starts_with", wildcard)),
        _condition_eval_query(3, Condition("last_folder", "contains", wildcard)),
        _condition_eval_query(1, Condition("taken", "after", date_value)),
    )

    hostile_result = smart.smart_ids(
        connection,
        [ROOT],
        queries[0],
        {},
        today="2032-01-02",
        rng=random.Random(1),
    )
    for query in queries[1:]:
        smart.smart_ids(
            connection,
            [ROOT],
            query,
            {},
            today="2032-01-02",
            rng=random.Random(1),
        )
    smart.smart_ids(
        connection,
        [ROOT],
        _condition_eval_query(4, Condition("album", "in", TARGET_ID)),
        {TARGET_ID: [ids[f"{ROOT}/hostile.jpg"]]},
        today="2032-01-02",
        rng=random.Random(1),
    )

    sql = "\n".join(recorder.statements)
    assert recorder.statements
    assert all(value not in sql for value in (hostile, marker, wildcard, date_value, TARGET_ID))
    assert hostile_result == [ids[f"{ROOT}/hostile.jpg"]]
    assert library_db.execute("SELECT count(*) FROM picture").fetchone() == (4,)


# --- Per-condition joins (T234) ------------------------------------------------------------------

OTHER_ID = "9b2e4f60-1c3d-4e5f-8a7b-6c5d4e3f2a1b"


def _category_query(index: int, *conditions: Condition) -> SmartQuery:
    """Build a path-sorted query whose only conditions are in one category.

    Args:
        index: Fixed category position.
        *conditions: The category's conditions in order.

    Returns:
        A valid query.
    """
    query = _empty_eval_query()
    categories = list(query.categories)
    categories[index] = categories[index]._replace(conditions=conditions)
    return query._replace(categories=tuple(categories))


def test_save_and_load_keep_each_condition_join_in_order(library_db: sqlite3.Connection) -> None:
    """Each condition's joiner is stored in its row and read back by ``seq``.

    Args:
        library_db: A library connection.
    """
    _, album_id = _smart_album(library_db)
    query = _category_query(
        3,
        Condition("last_folder", "eq", "여행", "or"),
        Condition("last_folder", "eq", "가족", "or"),
        Condition("folder1", "not_empty", None, "and"),
    )

    with db.transaction(library_db):
        smart.save_smart(library_db, album_id, query)

    assert library_db.execute(
        "SELECT seq, value, joiner FROM smart_condition WHERE album_id = ? ORDER BY seq",
        (album_id,),
    ).fetchall() == [(0, '"여행"', "or"), (1, '"가족"', "or"), (2, "null", "and")]
    assert smart.load_smart(library_db, album_id) == query


def test_last_folder_a_or_b_lists_the_union(library_db: sqlite3.Connection) -> None:
    """``last_folder eq A OR last_folder eq B`` selects both folders (impossible before T234).

    Args:
        library_db: A library connection.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/A/a.jpg"),
        library_builder.record(f"{ROOT}/B/b.jpg"),
        library_builder.record(f"{ROOT}/C/c.jpg"),
    )
    query = _category_query(
        3, Condition("last_folder", "eq", "A"), Condition("last_folder", "eq", "B", "or")
    )

    assert _smart_keys(library_db, [ROOT], query) == [f"{ROOT}/A/a.jpg", f"{ROOT}/B/b.jpg"]
    assert smart.smart_count(library_db, [ROOT], query, {}, today="2024-05-10") == 2


@pytest.mark.parametrize(
    ("second_join", "third_join", "expected"),
    [
        pytest.param("and", "or", ["kb.jpg", "ks.jpg", "xb.jpg"], id="a-and-b-or-c"),
        pytest.param("or", "and", ["kb.jpg"], id="a-or-b-and-c"),
    ],
)
def test_condition_joins_evaluate_left_to_right_with_equal_precedence(
    library_db: sqlite3.Connection, second_join: str, third_join: str, expected: list[str]
) -> None:
    """A = country K, B = city S, C = city B: ``(A ? B) ? C`` on a hand-checked truth table.

    ks: A B; kb: A C; xs: B; xb: C; k: A.

    Args:
        library_db: A library connection.
        second_join: Join of B.
        third_join: Join of C.
        expected: Literal matching file names in path order.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/ks.jpg", country="K", city="S"),
        library_builder.record(f"{ROOT}/kb.jpg", country="K", city="B"),
        library_builder.record(f"{ROOT}/xs.jpg", country="X", city="S"),
        library_builder.record(f"{ROOT}/xb.jpg", country="X", city="B"),
        library_builder.record(f"{ROOT}/k.jpg", country="K", city=None),
    )
    query = _category_query(
        2,
        Condition("country", "eq", "K"),
        Condition("city", "eq", "S", second_join),
        Condition("city", "eq", "B", third_join),
    )

    assert _smart_keys(library_db, [ROOT], query) == [f"{ROOT}/{name}" for name in expected]


def test_album_in_x_or_album_in_y_lists_both_albums(library_db: sqlite3.Connection) -> None:
    """Two album conditions joined by ``or`` give the union of their pictures.

    Args:
        library_db: A library connection.
    """
    ids = library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/x.jpg"),
        library_builder.record(f"{ROOT}/y.jpg"),
        library_builder.record(f"{ROOT}/z.jpg"),
    )
    query = _category_query(
        4, Condition("album", "in", TARGET_ID), Condition("album", "in", OTHER_ID, "or")
    )
    targets = {TARGET_ID: [ids[f"{ROOT}/x.jpg"]], OTHER_ID: [ids[f"{ROOT}/y.jpg"]]}

    result = smart.smart_ids(
        library_db, [ROOT], query, targets, today="2024-05-10", rng=random.Random(1)
    )

    assert _keys_of(library_db, result) == [f"{ROOT}/x.jpg", f"{ROOT}/y.jpg"]


@pytest.mark.parametrize(
    ("join", "expected"),
    [
        pytest.param("and", [], id="and"),
        pytest.param("or", [f"{ROOT}/A/a.jpg", f"{ROOT}/B/b.jpg"], id="or"),
    ],
)
def test_toggling_only_a_stored_join_changes_the_saved_albums_pictures(
    library_db: sqlite3.Connection, join: str, expected: list[str]
) -> None:
    """The saved and reloaded definition evaluates by the join it was saved with.

    Args:
        library_db: A library connection.
        join: The second condition's join.
        expected: Literal matching identity keys in path order.
    """
    library_builder.add(
        library_db,
        library_builder.record(f"{ROOT}/A/a.jpg"),
        library_builder.record(f"{ROOT}/B/b.jpg"),
    )
    _, album_id = _smart_album(library_db)
    with db.transaction(library_db):
        smart.save_smart(
            library_db,
            album_id,
            _category_query(
                3, Condition("last_folder", "eq", "A"), Condition("last_folder", "eq", "B", join)
            ),
        )

    loaded = smart.load_smart(library_db, album_id)

    assert loaded is not None
    assert _smart_keys(library_db, [ROOT], loaded) == expected
