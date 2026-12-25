"""Tests for the smart album manager's editing model (tasks T116, T121 stage 1).

The rules come from ``contracts/album-manager-ui.md`` §4, PRD §7.8 and §7.11.3 and
``contracts/smart-album-query.md``. Expected queries, labels and focus targets are hand-written
literals so the tests do not repeat the model's own logic.
"""

from __future__ import annotations

import json
from typing import Callable

import pytest
from picturelib.domain.smart import (
    Category,
    Condition,
    SmartQuery,
    Sort,
    ValidationError,
    ValidationLocation,
)
from picturelib.ui import smart_edit
from picturelib.ui.smart_edit import Focus, SmartEdit

TRIP = "123e4567-e89b-12d3-a456-426614174000"
FAMILY = "3f0c2a8e-6c2b-4f7e-9a51-2d6f1c9b7e40"


def _empty(name: str) -> Category:
    """Build a category with no conditions, the joins and brackets of a new album.

    Args:
        name: The category name.

    Returns:
        The empty category.
    """
    return Category(name, "and", 0, 0, ())


NEW_QUERY = SmartQuery(
    (
        _empty("media"),
        _empty("date"),
        _empty("place"),
        _empty("folder"),
        _empty("album"),
        _empty("path"),
    ),
    Sort("taken_at", "asc"),
    None,
)


# --- 1. state and conversion -----------------------------------------------------------------


def test_new_album_has_no_conditions_and_sorts_by_taken_time_ascending() -> None:
    """A new album is All, has no rows, joins ``and``, no brackets, taken_at asc, no limit."""
    edit = SmartEdit.new("New Album")

    assert edit.to_query() == NEW_QUERY


# The blank row a row category shows when it has no condition: first field, first operator.
# The date category's first field is the representative date, "Date" (user decision 2026-12-01).
BLANK = {
    "date": Condition("rep_date", "before", None),
    "place": Condition("country", "eq", None),
    "folder": Condition("folder1", "eq", None),
    "album": Condition("album", "in", None),
    "path": Condition("items", "under", None),
}


@pytest.mark.parametrize("category", ["date", "place", "folder", "album", "path"])
def test_a_new_album_shows_one_blank_row_in_every_row_category(category: str) -> None:
    """Every row category starts with one blank row (user decision 2026-12-01).

    Args:
        category: The row category.
    """
    edit = SmartEdit.new("A")

    assert edit.rows(category) == (BLANK[category],)
    assert edit.row_blank(category, 0) is True


def test_a_stored_category_without_conditions_opens_with_one_blank_row() -> None:
    """Place has no stored condition, so it shows a blank row; date shows its real one."""
    edit = SmartEdit.from_query("A", None, _with("date", (Condition("added", "empty", None),)))

    assert edit.rows("place") == (BLANK["place"],)
    assert edit.rows("date") == (Condition("added", "empty", None),)
    assert (edit.row_blank("place", 0), edit.row_blank("date", 0)) == (True, False)


def test_new_album_keeps_the_given_name_and_has_the_automatic_poster() -> None:
    """The default name is the one the window passes; the poster is automatic (None)."""
    edit = SmartEdit.new("새 앨범")

    assert (edit.name, edit.poster_id, edit.media) == ("새 앨범", None, smart_edit.MEDIA_ALL)


def _rows(category: str, count: int) -> tuple[Condition, ...]:
    """Build ``count`` valid conditions of one row category.

    Args:
        category: ``date``, ``place``, ``folder`` or ``album``.
        count: How many conditions.

    Returns:
        The conditions, each with a distinct value.
    """
    if category == "date":
        return tuple(Condition("taken", "within_days", n + 1) for n in range(count))
    if category == "album":
        return tuple(
            Condition("album", "in", f"{n:08d}-e89b-12d3-a456-426614174000") for n in range(count)
        )
    if category == "path":
        return tuple(Condition("items", "under", f"/사진/v{n}") for n in range(count))
    field = "city" if category == "place" else "folder1"
    return tuple(Condition(field, "eq", f"v{n}") for n in range(count))


def _with(category: str, conditions: tuple[Condition, ...]) -> SmartQuery:
    """Build the new album's definition with one category's conditions replaced.

    Args:
        category: The category name.
        conditions: Its conditions.

    Returns:
        The definition.
    """
    categories = tuple(
        c._replace(conditions=conditions) if c.category == category else c
        for c in NEW_QUERY.categories
    )
    return NEW_QUERY._replace(categories=categories)


EVERY_KIND = SmartQuery(
    (
        Category("media", "and", 0, 0, (Condition("media_type", "is", "video"),)),
        Category(
            "date",
            "and",
            3,
            0,
            (
                Condition("taken", "before", "2024-12-31"),
                Condition("taken", "after", "2024-01-01"),
                Condition("added", "within_days", 30),
                Condition("added", "empty", None),
                Condition("taken", "not_empty", None),
            ),
        ),
        Category(
            "place",
            "or",
            0,
            1,
            (
                Condition("country", "eq", "대한민국"),
                Condition("city", "ne", "서울"),
                Condition("city", "contains", "부"),
                Condition("country", "not_contains", "Japan"),
                Condition("city", "starts_with", "Gyeong"),
                Condition("country", "empty", None),
            ),
        ),
        Category(
            "folder",
            "and",
            0,
            2,
            (
                Condition("folder1", "eq", "가족"),
                Condition("folder2", "ne", "2023"),
                Condition("folder3", "contains", "trip"),
                Condition("folder4", "starts_with", "IMG"),
                Condition("folder5", "not_empty", None),
                Condition("last_folder", "not_contains", "tmp"),
            ),
        ),
        Category(
            "album",
            "or",
            0,
            0,
            (Condition("album", "in", TRIP), Condition("album", "not_in", FAMILY)),
        ),
        _empty("path"),
    ),
    Sort("file_name", "desc"),
    250,
)


def test_a_definition_with_every_kind_of_condition_round_trips_exactly() -> None:
    """Every field, operator, value form, join and bracket count comes back as opened."""
    assert EVERY_KIND.validate() == []

    edit = SmartEdit.from_query("서울 여행", 42, EVERY_KIND)

    assert edit.to_query() == EVERY_KIND
    assert (edit.name, edit.poster_id, edit.media) == ("서울 여행", 42, smart_edit.MEDIA_VIDEOS)


def test_a_stored_path_condition_opens_and_saves_unchanged() -> None:
    """Saving a v1-shaped album after opening must not drop its stored path condition."""
    date = Category("date", "and", 0, 0, (Condition("taken", "after", "2024-01-01"),))
    stored = NEW_QUERY._replace(
        categories=(
            *NEW_QUERY.categories[:1],
            date,
            *NEW_QUERY.categories[2:5],
            Category("path", "or", 0, 0, (Condition("items", "under", "/사진/여행"),)),
        )
    )

    edit = SmartEdit.from_query("경로", None, stored)

    assert edit.rows("path") == (Condition("items", "under", "/사진/여행"),)
    assert edit.to_query() == stored


def test_a_path_row_adds_removes_and_blanks_like_the_other_row_categories() -> None:
    """Path ``+`` and ``-`` must preserve the six-row model and its canonical blank row."""
    edit = SmartEdit.new("A")

    assert edit.set_value("path", 0, "/사진/가족") is True
    assert edit.add_row("path") is True
    assert edit.set_op("path", 1, "in") is True
    assert edit.set_value("path", 1, "/사진/여행") is True
    assert edit.remove_row("path", 0) is True
    assert edit.remove_row("path", 0) is True

    assert edit.rows("path") == (Condition("items", "under", None),)
    assert edit.row_blank("path", 0) is True
    assert edit.to_query() == NEW_QUERY


@pytest.mark.parametrize(
    ("path", "width", "label"),
    [
        ("", 4, ""),
        ("/a/b", 3, "…/b"),
        ("/a/b", 4, "/a/b"),
        ("가나다", 7, "가나다"),
        ("가나다", 6, "가나다"),
        ("가나다", 5, "…나다"),
        ("a가나다", 4, "…다"),
        ("a가나다", 1, "…"),
    ],
    ids=[
        "empty",
        "front-cut",
        "exact-fit",
        "hangul-fits",
        "hangul-exact-fit",
        "hangul-cut",
        "character-boundary",
        "ellipsis-only",
    ],
)
def test_path_label_keeps_the_longest_whole_character_tail_that_fits(
    path: str, width: int, label: str
) -> None:
    """Front truncation must count display columns and never split a Unicode character.

    Args:
        path: The identity-key path.
        width: Available display columns.
        label: The hand-checked visible text.
    """
    assert smart_edit.path_label(path, width) == label


def test_a_pictures_definition_with_random_order_round_trips_exactly() -> None:
    """``media_type is image`` opens as Pictures; random keeps its ``None`` direction."""
    query = _with("media", (Condition("media_type", "is", "image"),))._replace(
        sort=Sort("random", None), limit=1
    )

    edit = SmartEdit.from_query("Pictures", None, query)

    assert edit.media == smart_edit.MEDIA_PICTURES
    assert edit.to_query() == query


def test_korean_text_survives_a_utf8_json_round_trip_through_the_model() -> None:
    """Korean names and values written as UTF-8 JSON read back unchanged, without mojibake."""
    edit = SmartEdit.from_query("가족 앨범", None, EVERY_KIND)
    encoded = json.dumps(edit.to_query().to_json(), ensure_ascii=False).encode("utf-8")

    decoded = SmartQuery.from_json(json.loads(encoded.decode("utf-8")))

    assert "대한민국".encode() in encoded
    assert SmartEdit.from_query("가족 앨범", None, decoded).to_query() == EVERY_KIND


def test_six_rows_in_every_row_category_open() -> None:
    """Six conditions is the UI cap, so each row category opens with all six."""
    for category in ("date", "place", "folder", "album", "path"):
        query = _with(category, _rows(category, 6))

        assert SmartEdit.from_query("Six", None, query).to_query() == query, category


def test_seven_rows_in_any_row_category_are_refused_with_the_category() -> None:
    """Opening seven conditions raises instead of silently cutting one on save."""
    for category in ("date", "place", "folder", "album"):
        query = _with(category, _rows(category, 7))

        with pytest.raises(smart_edit.TooManyRows) as raised:
            SmartEdit.from_query("Seven", None, query)

        assert raised.value.category == category


def test_the_constructor_refuses_seven_rows_too() -> None:
    """No way of opening an edit cuts conditions silently, not only ``from_query``."""
    with pytest.raises(smart_edit.TooManyRows) as raised:
        SmartEdit("Seven", None, _with("folder", _rows("folder", 7)))

    assert raised.value.category == "folder"


def test_two_media_conditions_are_refused_with_the_media_category() -> None:
    """The media radio holds one choice, so a second media condition is not dropped silently."""
    query = _with(
        "media",
        (Condition("media_type", "is", "image"), Condition("media_type", "is", "video")),
    )

    with pytest.raises(smart_edit.TooManyRows) as raised:
        SmartEdit.from_query("Two", None, query)

    assert raised.value.category == "media"


# --- 2. brackets ---------------------------------------------------------------------------


DATED = _with("date", (Condition("taken", "after", "2024-01-01"),))


def test_open_bracket_label_shows_one_bracket_for_none_and_otherwise_one_per_count() -> None:
    """None still shows one ``(`` (the window colors it as off); then one per count."""
    labels = [smart_edit.open_label(count) for count in range(4)]

    assert labels == ["(", "(", "((", "((("]


def test_close_bracket_label_shows_one_bracket_for_none_and_otherwise_one_per_count() -> None:
    """None still shows one ``)`` (the window colors it as off); then one per count."""
    labels = [smart_edit.close_label(count) for count in range(4)]

    assert labels == [")", ")", "))", ")))"]


def test_open_bracket_cycles_from_zero_to_three_and_wraps_to_zero() -> None:
    """Each press adds one up to three; the fourth press goes back to none."""
    edit = SmartEdit.from_query("A", None, DATED)
    counts = []
    for _ in range(5):
        assert edit.press_open("date") is True
        counts.append(edit.open_count("date"))

    assert counts == [1, 2, 3, 0, 1]


def test_close_bracket_cycles_from_zero_to_three_and_wraps_to_zero() -> None:
    """Each press adds one up to three; the fourth press goes back to none."""
    edit = SmartEdit.from_query("A", None, DATED)
    counts = []
    for _ in range(5):
        assert edit.press_close("date") is True
        counts.append(edit.close_count("date"))

    assert counts == [1, 2, 3, 0, 1]


def test_brackets_of_a_category_without_conditions_are_disabled_and_stay_zero() -> None:
    """A press on an empty category's brackets is refused and changes nothing."""
    edit = SmartEdit.from_query("A", None, DATED)

    assert edit.brackets_enabled("place") is False
    assert (edit.press_open("place"), edit.press_close("place")) == (False, False)
    assert (edit.open_count("place"), edit.close_count("place")) == (0, 0)
    assert edit.to_query() == DATED


def test_brackets_of_a_category_with_conditions_are_enabled() -> None:
    """The category with a row has working brackets."""
    edit = SmartEdit.from_query("A", None, DATED)

    assert edit.brackets_enabled("date") is True


PICTURES = _with("media", (Condition("media_type", "is", "image"),))


def test_media_has_no_brackets_even_with_pictures_chosen() -> None:
    """Media is the outer AND (2026-12-01): its bracket presses are refused and stay 0."""
    edit = SmartEdit.from_query("A", None, PICTURES)

    assert edit.brackets_enabled("media") is False
    assert (edit.press_open("media"), edit.press_close("media")) == (False, False)
    assert (edit.open_count("media"), edit.close_count("media")) == (0, 0)
    assert edit.to_query() == PICTURES


def test_stored_media_join_and_brackets_open_as_and_without_brackets() -> None:
    """A media ``or`` with brackets (invalid now) opens as ``and``, 0, 0 and saves so."""
    stored = PICTURES._replace(
        categories=(PICTURES.categories[0]._replace(join="or", open=1, close=2),)
        + PICTURES.categories[1:]
    )

    edit = SmartEdit.from_query("A", None, stored)

    assert (edit.join("media"), edit.open_count("media"), edit.close_count("media")) == (
        "and",
        0,
        0,
    )
    assert edit.to_query() == PICTURES


def test_normalizing_the_stored_media_category_is_no_change() -> None:
    """Opening an old media ``or`` with brackets and cancelling asks nothing."""
    stored = PICTURES._replace(
        categories=(PICTURES.categories[0]._replace(join="or", open=1, close=1),)
        + PICTURES.categories[1:]
    )

    assert SmartEdit.from_query("A", None, stored).changed() is False


# --- 3. AND/OR joins ---------------------------------------------------------------------------


FOLDER_AND_ALBUM = SmartQuery(
    (
        _empty("media"),
        _empty("date"),
        _empty("place"),
        Category("folder", "and", 0, 0, (Condition("folder1", "eq", "Trip"),)),
        Category("album", "and", 0, 0, (Condition("album", "in", TRIP),)),
        _empty("path"),
    ),
    Sort("taken_at", "asc"),
    None,
)


def test_join_press_toggles_between_and_and_or() -> None:
    """OK on a join with conditions below it switches and, or, and again."""
    edit = SmartEdit.from_query("A", None, FOLDER_AND_ALBUM)
    joins = []
    for _ in range(3):
        assert edit.press_join("album") is True
        joins.append(edit.join("album"))

    assert joins == ["or", "and", "or"]


def test_join_of_a_category_without_conditions_is_disabled() -> None:
    """The join above an empty category is refused and keeps its value."""
    edit = SmartEdit.from_query("A", None, FOLDER_AND_ALBUM)

    assert (edit.join_enabled("date"), edit.press_join("date")) == (False, False)
    assert edit.join("date") == "and"
    assert edit.join_enabled("album") is True


def test_media_has_no_join_button() -> None:
    """Media is the top category, so there is no join above it even with Pictures chosen."""
    edit = SmartEdit.from_query(
        "A", None, _with("media", (Condition("media_type", "is", "image"),))
    )

    assert (edit.join_enabled("media"), edit.press_join("media")) == (False, False)
    assert edit.join("media") == "and"


def test_join_of_the_first_category_with_conditions_keeps_its_stored_value_and_toggles() -> None:
    """The contract ignores the first category's join but keeps it in the JSON, so the model too."""
    query = _with("place", (Condition("city", "eq", "서울"),))
    query = query._replace(
        categories=(*query.categories[:2], query.categories[2]._replace(join="or"))
        + query.categories[3:]
    )
    edit = SmartEdit.from_query("A", None, query)

    assert edit.to_query().categories[2].join == "or"
    assert (edit.press_join("place"), edit.join("place")) == (True, "and")


def test_date_has_no_join_button_and_keeps_its_stored_join() -> None:
    """Date is the first expression category: no AND/OR button, its stored join ignored."""
    query = DATED._replace(
        categories=(
            DATED.categories[0],
            DATED.categories[1]._replace(join="or"),
            *DATED.categories[2:],
        )
    )
    edit = SmartEdit.from_query("A", None, query)

    assert (edit.join_enabled("date"), edit.press_join("date")) == (False, False)
    assert edit.to_query() == query


# --- 3b. AND/OR between the rows of a category (T235) ------------------------------------------

# Three folder conditions: A, then B joined by OR, then C joined by AND; A's own join is "or",
# stored but counting for nothing (the first condition's).
A = Condition("folder1", "eq", "가족", "or")
B = Condition("folder2", "eq", "2024", "or")
C = Condition("last_folder", "contains", "여행")
ABC = _with("folder", (A, B, C))


def test_a_rows_and_or_shows_the_join_of_the_next_row() -> None:
    """The button after row k combines rows k and k + 1: it shows the stored join of row k + 1."""
    edit = SmartEdit.from_query("A", None, ABC)

    assert [edit.row_join("folder", i) for i in range(2)] == ["or", "and"]


@pytest.mark.parametrize(
    ("conditions", "last"), [((A, B, C), 2), ((B,), 0)], ids=["third-of-three", "only"]
)
def test_the_last_row_has_no_next_row_and_gives_and(
    conditions: tuple[Condition, ...], last: int
) -> None:
    """The last row shows its close bracket, not a join: ``row_join`` is total and gives ``and``.

    ``and`` is what a row ``+`` appends would join with; the last row's own join (B's ``or``) is
    the button above it, not this one.

    Args:
        conditions: The folder conditions.
        last: The last row's position.
    """
    edit = SmartEdit.from_query("A", None, _with("folder", conditions))

    assert edit.row_join("folder", last) == "and"


def test_pressing_a_rows_and_or_toggles_the_next_rows_join() -> None:
    """Row 0's press turns B's join from or to and and back; A and C keep theirs."""
    edit = SmartEdit.from_query("A", None, ABC)
    folder: list[tuple[Condition, ...]] = []

    for _ in range(2):
        assert edit.press_row_join("folder", 0) is True
        folder.append(edit.to_query().categories[3].conditions)

    assert folder == [(A, B._replace(join="and"), C), (A, B, C)]


def test_pressing_the_middle_rows_and_or_toggles_the_third_rows_join() -> None:
    """Row 1's press switches C, the row after it, to or; rows 0 and 1 stay as stored."""
    edit = SmartEdit.from_query("A", None, ABC)

    assert edit.press_row_join("folder", 1) is True

    assert edit.rows("folder") == (A, B, C._replace(join="or"))
    assert edit.row_join("folder", 1) == "or"


def test_pressing_the_last_rows_and_or_is_refused() -> None:
    """The last row has no next row: its (hidden) AND/OR presses nothing and keeps Save."""
    edit = SmartEdit.from_query("A", None, ABC)
    edit.mark_checked()

    assert edit.press_row_join("folder", 2) is False

    assert (edit.rows("folder"), edit.stage) == ((A, B, C), smart_edit.SAVE)


@pytest.mark.parametrize(
    ("change", "row"),
    [
        (lambda e: e.set_value("folder", 1, "서울"), Condition("folder2", "eq", "서울", "or")),
        (
            lambda e: e.set_op("folder", 1, "contains"),
            Condition("folder2", "contains", "2024", "or"),
        ),
        (lambda e: e.set_op("folder", 1, "empty"), Condition("folder2", "empty", None, "or")),
        (lambda e: e.set_field("folder", 1, "folder5"), Condition("folder5", "eq", "2024", "or")),
    ],
    ids=["value", "operator", "operator-without-value", "field"],
)
def test_editing_a_row_keeps_its_join(change: Callable[[SmartEdit], bool], row: Condition) -> None:
    """A row's field, operator and value are edited in place: its join to the row above stays.

    Args:
        change: The edit of row 1 (B, joined by or).
        row: Row 1 after it.
    """
    edit = SmartEdit.from_query("A", None, ABC)

    assert change(edit) is True

    assert edit.rows("folder") == (A, row, C)


def test_plus_appends_a_row_joined_by_and() -> None:
    """The row ``+`` appends joins with ``and``: the former last row now shows AND."""
    edit = SmartEdit.from_query("A", None, _with("folder", (A, B)))

    edit.add_row("folder")

    assert [edit.row_join("folder", i) for i in range(3)] == ["or", "and", "and"]


def test_removing_a_row_leaves_the_following_rows_their_own_joins() -> None:
    """A join belongs to the row after it: A AND B OR C without B is A OR C."""
    b = Condition("folder2", "eq", "2024")
    c = Condition("last_folder", "contains", "여행", "or")
    edit = SmartEdit.from_query("A", None, _with("folder", (A, b, c)))

    assert edit.remove_row("folder", 1) is True

    assert edit.rows("folder") == (A, c)
    assert edit.row_join("folder", 0) == "or"


def test_minus_on_the_only_row_joined_by_or_gives_the_blank_row_joined_by_and() -> None:
    """``-`` on the only row puts the canonical blank row in its place, whose join is ``and``."""
    edit = SmartEdit.from_query("A", None, _with("folder", (B,)))

    assert edit.remove_row("folder", 0) is True

    assert edit.rows("folder") == (Condition("folder1", "eq", None, "and"),)


def test_blank_rows_and_their_joins_are_left_out_and_the_others_keep_theirs() -> None:
    """Rows A, a blank row, C: the definition holds A and C, C with the join its button set."""
    edit = SmartEdit.new("A")
    edit.set_value("folder", 0, "가족")
    edit.add_row("folder")
    edit.add_row("folder")
    edit.set_field("folder", 2, "last_folder")
    edit.set_op("folder", 2, "contains")
    edit.set_value("folder", 2, "여행")

    assert edit.press_row_join("folder", 1) is True

    assert edit.to_query().categories[3].conditions == (
        Condition("folder1", "eq", "가족"),
        Condition("last_folder", "contains", "여행", "or"),
    )


def test_a_stored_join_round_trips_through_the_rows() -> None:
    """Opening and saving a definition with mixed row joins gives it back as stored."""
    assert SmartEdit.from_query("A", None, ABC).to_query() == ABC


# --- 4. condition rows -----------------------------------------------------------------------


def test_each_row_category_offers_the_contract_fields_in_order() -> None:
    """The field lists of smart-album-query §2; the first is what a new row starts with."""
    assert smart_edit.fields("date") == ("rep_date", "taken", "added")
    assert smart_edit.fields("place") == ("country", "city")
    assert smart_edit.fields("folder") == (
        "folder1",
        "folder2",
        "folder3",
        "folder4",
        "folder5",
        "last_folder",
    )
    assert smart_edit.fields("album") == ("album",)


def test_each_row_category_offers_the_contract_operators_in_order() -> None:
    """The operator lists of smart-album-query §2."""
    text_ops = ("eq", "ne", "contains", "not_contains", "starts_with", "empty", "not_empty")

    assert smart_edit.operators("date") == ("before", "after", "within_days", "empty", "not_empty")
    assert smart_edit.operators("place") == text_ops
    assert smart_edit.operators("folder") == text_ops
    assert smart_edit.operators("album") == ("in", "not_in")


def test_every_operator_has_the_value_input_of_its_value_form() -> None:
    """Date text, an integer, free text, an album, or no value input at all."""
    kinds = {
        ("date", "before"): smart_edit.VALUE_DATE,
        ("date", "after"): smart_edit.VALUE_DATE,
        ("date", "within_days"): smart_edit.VALUE_DAYS,
        ("date", "empty"): smart_edit.VALUE_NONE,
        ("date", "not_empty"): smart_edit.VALUE_NONE,
        ("place", "eq"): smart_edit.VALUE_TEXT,
        ("place", "ne"): smart_edit.VALUE_TEXT,
        ("place", "contains"): smart_edit.VALUE_TEXT,
        ("place", "not_contains"): smart_edit.VALUE_TEXT,
        ("place", "starts_with"): smart_edit.VALUE_TEXT,
        ("place", "empty"): smart_edit.VALUE_NONE,
        ("place", "not_empty"): smart_edit.VALUE_NONE,
        ("folder", "eq"): smart_edit.VALUE_TEXT,
        ("folder", "starts_with"): smart_edit.VALUE_TEXT,
        ("folder", "empty"): smart_edit.VALUE_NONE,
        ("folder", "not_empty"): smart_edit.VALUE_NONE,
        ("album", "in"): smart_edit.VALUE_ALBUM,
        ("album", "not_in"): smart_edit.VALUE_ALBUM,
        ("path", "under"): smart_edit.VALUE_PATH,
        ("path", "in"): smart_edit.VALUE_PATH,
    }

    assert {key: smart_edit.value_kind(*key) for key in kinds} == kinds


@pytest.mark.parametrize("category", ["date", "place", "folder", "album", "path"])
def test_a_new_row_is_blank_with_the_first_field_and_operator(category: str) -> None:
    """``+`` appends the category's first field and first operator, with the value empty.

    Args:
        category: The row category.
    """
    edit = SmartEdit.new("A")

    assert edit.add_row(category) is True

    assert edit.rows(category) == (BLANK[category], BLANK[category])
    assert edit.row_blank(category, 1) is True


def test_blank_rows_are_left_out_of_the_definition() -> None:
    """Only the typed row is a condition; the blank rows around it are not saved."""
    edit = SmartEdit.new("A")
    edit.add_row("folder")
    edit.add_row("folder")
    edit.set_value("folder", 1, "Trip")

    assert edit.to_query() == _with("folder", (Condition("folder1", "eq", "Trip"),))


def test_a_row_without_a_value_input_is_a_real_condition() -> None:
    """``empty`` takes no value, so its row is no blank row and is saved."""
    edit = SmartEdit.new("A")

    edit.set_op("date", 0, "empty")

    assert edit.row_blank("date", 0) is False
    assert edit.to_query() == _with("date", (Condition("rep_date", "empty", None),))


def test_a_blank_row_does_not_enable_the_brackets_or_the_join() -> None:
    """A category with only blank rows has no condition: its buttons stay disabled."""
    edit = SmartEdit.new("A")
    edit.add_row("place")

    assert (edit.brackets_enabled("place"), edit.join_enabled("place")) == (False, False)
    assert (edit.press_open("place"), edit.press_join("place")) == (False, False)


def test_a_new_album_adds_rows_up_to_six_shown_counting_the_blank_one() -> None:
    """The blank row is shown, so five more fit and the sixth press is refused."""
    edit = SmartEdit.new("A")

    added = [edit.add_row("date") for _ in range(6)]

    assert added == [True] * 5 + [False]
    assert len(edit.rows("date")) == 6


def test_rows_are_appended_at_the_end() -> None:
    """A second row comes after the first."""
    edit = SmartEdit.from_query("A", None, DATED)

    edit.add_row("date")

    assert edit.rows("date") == (
        Condition("taken", "after", "2024-01-01"),
        Condition("rep_date", "before", None),
    )


def test_the_sixth_row_is_added_and_the_seventh_refused_in_every_row_category() -> None:
    """``+`` works up to six rows, then is disabled and refuses."""
    for category in ("date", "place", "folder", "album", "path"):
        edit = SmartEdit.from_query("A", None, _with(category, _rows(category, 5)))

        assert edit.can_add_row(category) is True, category
        assert edit.add_row(category) is True, category
        assert edit.can_add_row(category) is False, category
        assert edit.add_row(category) is False, category
        assert len(edit.rows(category)) == 6, category


def test_media_takes_no_rows() -> None:
    """Media is the radio, never rows."""
    edit = SmartEdit.new("A")

    assert (edit.can_add_row("media"), edit.add_row("media")) == (False, False)
    assert edit.to_query() == NEW_QUERY


def test_remove_row_takes_out_that_row_only() -> None:
    """``-`` on the first album row leaves the second."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    assert edit.remove_row("album", 0) is True

    assert edit.rows("album") == (Condition("album", "not_in", FAMILY),)


def test_removing_the_only_row_leaves_a_blank_row() -> None:
    """``-`` on the only row takes its condition out but keeps a blank row to type into."""
    edit = SmartEdit.from_query("A", None, _with("date", (Condition("added", "within_days", 3),)))

    assert edit.remove_row("date", 0) is True

    assert edit.rows("date") == (BLANK["date"],)
    assert edit.to_query() == NEW_QUERY


def test_removing_the_only_blank_row_changes_nothing() -> None:
    """``-`` on a lone blank row is refused, so it keeps the Save stage."""
    edit = SmartEdit.new("A")
    edit.mark_checked()

    assert edit.remove_row("date", 0) is False

    assert (edit.rows("date"), edit.stage) == ((BLANK["date"],), smart_edit.SAVE)


@pytest.mark.parametrize(
    ("category", "change", "blank"),
    [
        ("date", lambda e: e.set_field("date", 0, "added"), Condition("rep_date", "before", None)),
        ("place", lambda e: e.set_op("place", 0, "contains"), Condition("country", "eq", None)),
        (
            "folder",
            lambda e: e.set_field("folder", 0, "last_folder") and e.set_op("folder", 0, "ne"),
            Condition("folder1", "eq", None),
        ),
        ("album", lambda e: e.set_op("album", 0, "not_in"), Condition("album", "in", None)),
    ],
    ids=["field", "operator", "both", "album-operator"],
)
def test_removing_a_changed_blank_only_row_puts_back_the_first_field_and_operator(
    category: str, change: Callable[[SmartEdit], bool], blank: Condition
) -> None:
    """``-`` on a lone blank row whose field or operator was changed resets it to the new row.

    Args:
        category: The row category.
        change: What the user changed on the blank row first.
        blank: The category's new row, written out.
    """
    edit = SmartEdit.new("A")
    assert change(edit) is True

    assert edit.remove_row(category, 0) is True

    assert edit.rows(category) == (blank,)


def test_removing_the_last_real_row_beside_a_blank_one_resets_the_brackets() -> None:
    """A blank row left over is no condition, so the brackets go back to zero."""
    query = _with("date", (Condition("taken", "after", "2024-01-01"),))
    query = query._replace(
        categories=(
            query.categories[0],
            query.categories[1]._replace(open=1, close=1),
            *query.categories[2:],
        )
    )
    edit = SmartEdit.from_query("A", None, query)
    edit.add_row("date")

    edit.remove_row("date", 0)

    assert (edit.open_count("date"), edit.close_count("date")) == (0, 0)


def test_an_operator_blanking_the_only_real_row_resets_the_brackets() -> None:
    """A date row switched to ``within_days`` loses its date and is blank: no brackets left."""
    query = DATED._replace(
        categories=(
            DATED.categories[0],
            DATED.categories[1]._replace(open=2, close=2),
            *DATED.categories[2:],
        )
    )
    edit = SmartEdit.from_query("A", None, query)

    assert edit.set_op("date", 0, "within_days") is True

    assert (edit.open_count("date"), edit.close_count("date")) == (0, 0)


def test_removing_the_last_row_resets_that_categorys_brackets() -> None:
    """An emptied category has its brackets forced back to zero; others keep theirs."""
    query = _with("date", (Condition("taken", "after", "2024-01-01"),))
    query = query._replace(
        categories=(
            query.categories[0],
            query.categories[1]._replace(open=2, close=1),
            *query.categories[2:4],
            Category("album", "and", 0, 1, (Condition("album", "in", TRIP),)),
            _empty("path"),
        )
    )
    edit = SmartEdit.from_query("A", None, query)

    edit.remove_row("date", 0)

    assert (edit.open_count("date"), edit.close_count("date")) == (0, 0)
    assert edit.close_count("album") == 1


def test_removing_a_row_that_is_not_the_last_keeps_the_brackets() -> None:
    """While a condition remains the brackets stay as set."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    edit.remove_row("date", 4)

    assert (edit.open_count("date"), edit.close_count("date")) == (3, 0)


def test_empty_and_not_empty_clear_the_value() -> None:
    """Choosing a no-value operator drops the typed value."""
    for op in ("empty", "not_empty"):
        edit = SmartEdit.from_query("A", None, DATED)

        assert edit.set_op("date", 0, op) is True

        assert edit.rows("date") == (Condition("taken", op, None),)


def test_a_row_with_a_no_value_operator_refuses_a_value() -> None:
    """There is no value input, so nothing can be typed into it."""
    edit = SmartEdit.from_query("A", None, _with("place", (Condition("city", "empty", None),)))

    assert edit.set_value("place", 0, "Seoul") is False
    assert edit.rows("place") == (Condition("city", "empty", None),)


def test_an_operator_of_the_same_value_form_keeps_the_value() -> None:
    """``after`` to ``before`` keeps the date; ``eq`` to ``contains`` keeps the text."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    edit.set_op("date", 1, "before")
    edit.set_op("place", 0, "contains")

    assert edit.rows("date")[1] == Condition("taken", "before", "2024-01-01")
    assert edit.rows("place")[0] == Condition("country", "contains", "대한민국")


def test_an_operator_of_another_value_form_clears_the_value() -> None:
    """A date does not fit ``within_days``, nor a day count a date."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    edit.set_op("date", 0, "within_days")
    edit.set_op("date", 2, "after")

    assert edit.rows("date")[0] == Condition("taken", "within_days", None)
    assert edit.rows("date")[2] == Condition("added", "after", None)


def test_changing_the_field_keeps_the_operator_and_the_value() -> None:
    """All fields of a category share the operators and value forms (smart-album-query §2)."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    assert edit.set_field("date", 0, "added") is True
    assert edit.set_field("folder", 0, "last_folder") is True

    assert edit.rows("date")[0] == Condition("added", "before", "2024-12-31")
    assert edit.rows("folder")[0] == Condition("last_folder", "eq", "가족")


def test_changing_the_field_to_rep_date_keeps_the_operator_value_and_join() -> None:
    """The representative date takes the date operators and values as is (T236)."""
    query = _with(
        "date",
        (
            Condition("taken", "after", "2024-01-01"),
            Condition("added", "within_days", 30, "or"),
        ),
    )
    edit = SmartEdit.from_query("A", None, query)

    assert edit.set_field("date", 1, "rep_date") is True

    assert edit.to_query() == _with(
        "date",
        (
            Condition("taken", "after", "2024-01-01"),
            Condition("rep_date", "within_days", 30, "or"),
        ),
    )
    assert edit.to_query().validate() == []


def test_a_stored_rep_date_condition_opens_with_that_field() -> None:
    """A stored ``rep_date`` row opens as it is and is not taken for a blank row (T236)."""
    query = _with("date", (Condition("rep_date", "not_empty", None),))

    edit = SmartEdit.from_query("A", None, query)

    assert edit.rows("date") == (Condition("rep_date", "not_empty", None),)
    assert edit.row_blank("date", 0) is False
    assert edit.to_query() == query
    assert edit.changed() is False


def test_a_new_albums_blank_date_row_is_the_date_before_without_a_value() -> None:
    """The date category's default field is the representative date (T239)."""
    edit = SmartEdit.new("A")

    assert edit.rows("date") == (Condition("rep_date", "before", None),)


def test_plus_adds_a_date_row_with_the_date_field() -> None:
    """``+`` after a stored ``taken`` row appends ``rep_date`` / ``before`` / no value (T239)."""
    edit = SmartEdit.from_query("A", None, DATED)

    assert edit.add_row("date") is True

    assert edit.rows("date")[1] == Condition("rep_date", "before", None)


def test_minus_on_a_lone_changed_date_row_puts_back_the_date_field() -> None:
    """A lone row made ``taken`` / ``after`` / a date is reset to the default row (T239)."""
    edit = SmartEdit.new("A")
    edit.set_field("date", 0, "taken")
    edit.set_op("date", 0, "after")
    edit.set_value("date", 0, "2024-03-05")

    assert edit.remove_row("date", 0) is True

    assert edit.rows("date") == (Condition("rep_date", "before", None),)


def test_a_stored_taken_condition_keeps_its_field() -> None:
    """A stored album carries its field: a ``taken`` row is not turned into the default."""
    edit = SmartEdit.from_query("A", None, DATED)

    assert edit.rows("date") == (Condition("taken", "after", "2024-01-01"),)
    assert edit.changed() is False


def test_set_value_stores_the_value_as_given() -> None:
    """Text, a day count and an album ID are stored as the window gives them."""
    edit = SmartEdit.new("A")
    edit.set_op("date", 0, "within_days")

    assert edit.set_value("folder", 0, "여행 사진") is True
    assert edit.set_value("date", 0, 7) is True
    assert edit.set_value("album", 0, TRIP) is True

    assert edit.rows("folder") == (Condition("folder1", "eq", "여행 사진"),)
    assert edit.rows("date") == (Condition("rep_date", "within_days", 7),)
    assert edit.rows("album") == (Condition("album", "in", TRIP),)


# --- 5. media ----------------------------------------------------------------------------------


def test_pictures_and_videos_are_one_media_type_condition() -> None:
    """Pictures is ``media_type is image``, Videos ``media_type is video``."""
    edit = SmartEdit.new("A")

    assert edit.set_media(smart_edit.MEDIA_PICTURES) is True
    pictures = edit.to_query().categories[0].conditions
    assert edit.set_media(smart_edit.MEDIA_VIDEOS) is True
    videos = edit.to_query().categories[0].conditions

    assert pictures == (Condition("media_type", "is", "image"),)
    assert videos == (Condition("media_type", "is", "video"),)
    assert edit.media == smart_edit.MEDIA_VIDEOS


def test_all_media_has_no_condition() -> None:
    """Back to All, the media category is empty."""
    edit = SmartEdit.from_query("A", None, PICTURES)

    assert edit.set_media(smart_edit.MEDIA_ALL) is True

    assert edit.to_query() == NEW_QUERY


def test_choosing_the_current_media_changes_nothing() -> None:
    """The radio already on All reports no change."""
    edit = SmartEdit.new("A")

    assert edit.set_media(smart_edit.MEDIA_ALL) is False


# --- 6. place -------------------------------------------------------------------------------------

PLACED = _with("place", (Condition("city", "eq", "서울"), Condition("country", "ne", "Japan")))


def test_place_is_edited_as_the_other_categories() -> None:
    """No setting disables place (user 2026-12-01): rows, brackets and join all work."""
    edit = SmartEdit.from_query("A", None, PLACED)

    done = [
        edit.add_row("place"),
        edit.remove_row("place", 0),
        edit.set_field("place", 0, "city"),
        edit.set_op("place", 0, "contains"),
        edit.set_value("place", 0, "부산"),
        edit.press_open("place"),
        edit.press_close("place"),
        edit.press_join("place"),
    ]

    assert done == [True] * 8


# --- 7. sort and limit -----------------------------------------------------------------------


def test_every_offered_sort_field_gives_a_valid_definition() -> None:
    """The six fields of PRD §7.8, each with the direction the model gives it, validate."""
    results = {}
    for field in smart_edit.SORT_FIELDS:
        edit = SmartEdit.new("A")
        edit.set_sort_field(field)
        results[field] = edit.to_query().validate()

    assert results == {
        "file_name": [],
        "path": [],
        "rep_date": [],
        "added_at": [],
        "taken_at": [],
        "random": [],
    }


def test_random_has_no_direction_and_disables_the_direction_button() -> None:
    """Random takes ``None``; the direction button is refused."""
    edit = SmartEdit.new("A")

    assert edit.set_sort_field("random") is True

    assert (edit.sort_field, edit.sort_direction) == ("random", None)
    assert (edit.direction_enabled, edit.toggle_direction()) == (False, False)
    assert edit.to_query().sort == Sort("random", None)


def test_another_field_after_random_sorts_ascending() -> None:
    """Leaving random gives the direction button back, on ascending."""
    edit = SmartEdit.from_query("A", None, NEW_QUERY._replace(sort=Sort("random", None)))

    edit.set_sort_field("path")

    assert edit.to_query().sort == Sort("path", "asc")
    assert edit.direction_enabled is True


def test_changing_between_ordered_fields_keeps_the_direction() -> None:
    """Descending by file name stays descending by added time."""
    edit = SmartEdit.from_query("A", None, NEW_QUERY._replace(sort=Sort("file_name", "desc")))

    edit.set_sort_field("added_at")

    assert edit.to_query().sort == Sort("added_at", "desc")


def test_the_direction_button_toggles_ascending_and_descending() -> None:
    """Each press flips the direction."""
    edit = SmartEdit.new("A")
    directions = []
    for _ in range(2):
        assert edit.toggle_direction() is True
        directions.append(edit.sort_direction)

    assert directions == ["desc", "asc"]


def test_choosing_the_current_sort_field_changes_nothing() -> None:
    """Taken time again reports no change and keeps the direction."""
    edit = SmartEdit.from_query("A", None, NEW_QUERY._replace(sort=Sort("taken_at", "desc")))

    assert edit.set_sort_field("taken_at") is False
    assert edit.sort_direction == "desc"


def test_the_limit_is_stored_as_the_numeric_input_gives_it() -> None:
    """An int is the limit, ``None`` (an empty input) no limit."""
    edit = SmartEdit.new("A")

    assert edit.set_limit(250) is True
    assert (edit.limit, edit.to_query().limit) == (250, 250)
    assert edit.set_limit(None) is True
    assert edit.to_query().limit is None


def test_an_out_of_range_limit_is_stored_for_validation_to_report() -> None:
    """0 and 10001 are kept; the check reports them, the model does not refuse them."""
    for limit in (0, 10001):
        edit = SmartEdit.new("A")

        assert edit.set_limit(limit) is True

        assert edit.to_query().limit == limit


def test_the_same_limit_changes_nothing() -> None:
    """Typing the limit already set reports no change."""
    edit = SmartEdit.new("A")

    assert edit.set_limit(None) is False


def test_path_in_keeps_the_sort_and_disables_the_limit_and_writes_none() -> None:
    """An active ``in`` row writes the user's sort and no limit despite the limit remembered."""
    edit = SmartEdit.from_query(
        "A", None, NEW_QUERY._replace(sort=Sort("file_name", "desc"), limit=250)
    )

    edit.set_op("path", 0, "in")
    edit.set_value("path", 0, "/사진/여행")

    assert edit.path_in_active() is True
    assert (edit.direction_enabled, edit.limit_enabled()) == (True, False)
    assert edit.to_query() == _with("path", (Condition("items", "in", "/사진/여행"),))._replace(
        sort=Sort("file_name", "desc")
    )
    assert (edit.sort_field, edit.sort_direction, edit.limit) == ("file_name", "desc", 250)


def test_leaving_path_in_restores_the_remembered_limit_and_keeps_the_sort() -> None:
    """Switching back to ``under`` must reveal the limit unused while ``in`` was active."""
    edit = SmartEdit.from_query("A", None, NEW_QUERY._replace(sort=Sort("path", "desc"), limit=17))
    edit.set_op("path", 0, "in")
    edit.set_value("path", 0, "/사진/여행")

    assert edit.set_op("path", 0, "under") is True

    assert edit.path_in_active() is False
    assert (edit.direction_enabled, edit.limit_enabled()) == (True, True)
    assert edit.to_query() == _with("path", (Condition("items", "under", "/사진/여행"),))._replace(
        sort=Sort("path", "desc"), limit=17
    )


def _path_in_edit() -> SmartEdit:
    """Open an album sorted by file name descending, limit 250, then make its path row ``in``.

    Returns:
        The edit with one non-blank ``in`` row.
    """
    edit = SmartEdit.from_query(
        "A", None, NEW_QUERY._replace(sort=Sort("file_name", "desc"), limit=250)
    )
    edit.set_op("path", 0, "in")
    edit.set_value("path", 0, "/사진/여행")
    return edit


@pytest.mark.parametrize(
    ("press", "want"),
    [
        (lambda edit: edit.set_sort_field("random"), Sort("random", None)),
        (lambda edit: edit.set_sort_field("path"), Sort("path", "desc")),
        (lambda edit: edit.toggle_direction(), Sort("file_name", "asc")),
    ],
    ids=["random", "path", "direction"],
)
def test_sort_edits_are_taken_while_path_in_is_active(
    press: Callable[[SmartEdit], bool], want: Sort
) -> None:
    """The sort of an ``in`` album is edited and written like that of any other album.

    Args:
        press: The sort edit.
        want: The sort written after it.
    """
    edit = _path_in_edit()

    assert press(edit) is True
    assert edit.to_query().sort == want


def test_limit_edits_are_refused_while_path_in_is_active() -> None:
    """The disabled limit changes nothing: the remembered one comes back intact."""
    edit = _path_in_edit()

    assert edit.set_limit(5) is False
    edit.set_op("path", 0, "under")
    assert edit.limit == 250


def test_other_edits_still_report_a_change_while_path_in_is_active() -> None:
    """The name, media and joins are not sort or limit: their setters say they changed."""
    edit = _path_in_edit()

    assert edit.set_name("새 이름") is True
    assert edit.set_media(smart_edit.MEDIA_PICTURES) is True
    assert edit.press_join("path") is True
    assert edit.name == "새 이름"


def test_making_a_path_row_in_and_back_leaves_the_album_unchanged() -> None:
    """The remembered sort and limit make the round trip no change for "Discard your changes?"."""
    stored = _with("path", (Condition("items", "under", "/사진/여행"),))._replace(
        sort=Sort("path", "desc"), limit=17
    )
    edit = SmartEdit.from_query("A", None, stored)

    edit.set_op("path", 0, "in")
    assert edit.changed() is True
    edit.set_op("path", 0, "under")
    assert edit.changed() is False


def test_media_is_not_counted_against_a_path_in_condition() -> None:
    """Pictures or Videos may accompany the single ``in`` condition without invalidating it."""
    edit = SmartEdit.new("A")
    edit.set_media(smart_edit.MEDIA_VIDEOS)
    edit.set_op("path", 0, "in")
    edit.set_value("path", 0, "/사진")

    assert edit.to_query().validate() == []


def test_path_in_beside_another_condition_is_reported_at_its_operator() -> None:
    """The domain refusal must land on the visible ``in`` row's operator, past a blank row."""
    edit = SmartEdit.new("A")
    edit.set_value("date", 0, "2024-01-01")
    edit.add_row("path")
    edit.set_op("path", 1, "in")
    edit.set_value("path", 1, "/사진/여행")

    errors = edit.to_query().validate()

    assert errors == [ValidationError(ValidationLocation(5, 0, "op"), "path_in_not_alone")]
    assert edit.check_target(errors) == Focus(smart_edit.FOCUS_ROW_OPERATOR, "path", 1)


# --- 8. the Check -> Save stage ----------------------------------------------------------------


def _checked() -> SmartEdit:
    """Open the every-kind album (poster 42) and pass its check.

    Returns:
        The edit in the ``SAVE`` stage.
    """
    edit = SmartEdit.from_query("서울 여행", 42, EVERY_KIND)
    edit.mark_checked()
    return edit


def test_a_new_album_starts_in_the_check_stage() -> None:
    """The button reads Check until the result window's OK."""
    assert SmartEdit.new("A").stage == smart_edit.CHECK


def test_an_album_opened_for_editing_starts_in_the_check_stage() -> None:
    """A stored album is checked again before it is saved."""
    assert SmartEdit.from_query("A", None, EVERY_KIND).stage == smart_edit.CHECK


def test_the_result_windows_ok_moves_to_the_save_stage() -> None:
    """``mark_checked`` turns the button into Save."""
    edit = SmartEdit.new("A")

    edit.mark_checked()

    assert edit.stage == smart_edit.SAVE


CHANGES: list[tuple[str, Callable[[SmartEdit], bool]]] = [
    ("name", lambda e: e.set_name("부산 여행")),
    ("media", lambda e: e.set_media(smart_edit.MEDIA_PICTURES)),
    ("remove_row", lambda e: e.remove_row("album", 1)),
    ("row_field", lambda e: e.set_field("date", 0, "added")),
    ("row_operator", lambda e: e.set_op("place", 0, "ne")),
    ("row_value", lambda e: e.set_value("place", 0, "부산")),
    ("join", lambda e: e.press_join("album")),
    ("row_join", lambda e: e.press_row_join("album", 0)),
    ("open_bracket", lambda e: e.press_open("place")),
    ("close_bracket", lambda e: e.press_close("album")),
    ("sort_field", lambda e: e.set_sort_field("path")),
    ("sort_direction", lambda e: e.toggle_direction()),
    ("limit", lambda e: e.set_limit(10)),
]


@pytest.mark.parametrize("change", [c for _, c in CHANGES], ids=[n for n, _ in CHANGES])
def test_a_change_after_the_check_goes_back_to_the_check_stage(
    change: Callable[[SmartEdit], bool],
) -> None:
    """Any value but the poster changed in the Save stage needs a new check."""
    edit = _checked()

    assert change(edit) is True

    assert edit.stage == smart_edit.CHECK


def _checked_blank() -> SmartEdit:
    """Open a new album with two blank date rows and pass its check.

    Returns:
        The edit in the ``SAVE`` stage, every category showing blank rows only.
    """
    edit = SmartEdit.new("A")
    edit.add_row("date")
    edit.mark_checked()
    return edit


# Edits of blank rows: the window shows them, but the definition (blank rows left out) stays.
BLANK_ROW_EDITS: list[tuple[str, Callable[[SmartEdit], bool]]] = [
    ("add_row", lambda e: e.add_row("place")),
    ("remove_blank_row", lambda e: e.remove_row("date", 1)),
    ("blank_row_field", lambda e: e.set_field("date", 0, "added")),
    ("blank_row_operator", lambda e: e.set_op("folder", 0, "contains")),
    ("blank_row_days", lambda e: e.set_op("date", 1, "within_days")),
    ("blank_row_join", lambda e: e.press_row_join("date", 0)),
    (
        "reset_changed_only_row",
        lambda e: e.set_field("folder", 0, "folder2") and e.remove_row("folder", 0),
    ),
]


@pytest.mark.parametrize(
    "change", [c for _, c in BLANK_ROW_EDITS], ids=[n for n, _ in BLANK_ROW_EDITS]
)
def test_an_edit_of_blank_rows_only_keeps_the_save_stage(
    change: Callable[[SmartEdit], bool],
) -> None:
    """A blank row is no condition: editing one changes no result, so it needs no new check.

    The edit still reports a change, for the window to show it.

    Args:
        change: The edit.
    """
    edit = _checked_blank()

    assert change(edit) is True

    assert edit.stage == smart_edit.SAVE


@pytest.mark.parametrize(
    "change",
    [
        lambda e: e.set_op("date", 0, "empty"),
        lambda e: e.set_value("date", 0, "2024-01-01"),
    ],
    ids=["no-value-operator", "value"],
)
def test_a_blank_row_turned_into_a_condition_goes_back_to_the_check_stage(
    change: Callable[[SmartEdit], bool],
) -> None:
    """An operator without a value, or a value typed, makes the blank row a condition.

    Args:
        change: The edit.
    """
    edit = _checked_blank()

    assert change(edit) is True

    assert edit.stage == smart_edit.CHECK


def test_changing_only_the_poster_keeps_the_save_stage() -> None:
    """The poster does not change the result, so it needs no new check."""
    edit = _checked()

    assert edit.set_poster(7) is True

    assert (edit.poster_id, edit.stage) == (7, smart_edit.SAVE)


def test_choosing_the_automatic_poster_keeps_the_save_stage() -> None:
    """Back to "Auto (first picture)" is a poster change too."""
    edit = _checked()

    assert edit.set_poster(None) is True

    assert (edit.poster_id, edit.stage) == (None, smart_edit.SAVE)


NO_CHANGES: list[tuple[str, Callable[[SmartEdit], bool]]] = [
    ("same_name", lambda e: e.set_name("서울 여행")),
    ("same_poster", lambda e: e.set_poster(42)),
    ("same_media", lambda e: e.set_media(smart_edit.MEDIA_VIDEOS)),
    ("same_field", lambda e: e.set_field("date", 0, "taken")),
    ("same_operator", lambda e: e.set_op("date", 0, "before")),
    ("same_value", lambda e: e.set_value("date", 0, "2024-12-31")),
    ("same_sort_field", lambda e: e.set_sort_field("file_name")),
    ("same_limit", lambda e: e.set_limit(250)),
    ("seventh_row", lambda e: e.add_row("folder")),
    ("value_without_input", lambda e: e.set_value("date", 3, "2024-01-01")),
    ("media_join", lambda e: e.press_join("media")),
]


@pytest.mark.parametrize("change", [c for _, c in NO_CHANGES], ids=[n for n, _ in NO_CHANGES])
def test_a_setter_that_changes_nothing_keeps_the_save_stage(
    change: Callable[[SmartEdit], bool],
) -> None:
    """The same value again, or a refused press, is no change and needs no new check."""
    edit = _checked()

    assert change(edit) is False

    assert edit.stage == smart_edit.SAVE


def test_a_refused_press_on_an_empty_category_keeps_the_save_stage() -> None:
    """Brackets of a category without conditions are disabled, so pressing is no change."""
    edit = SmartEdit.new("A")
    edit.mark_checked()

    edit.press_open("date")
    edit.press_close("album")
    edit.press_join("folder")

    assert edit.stage == smart_edit.SAVE


def test_a_refused_direction_press_on_random_keeps_the_save_stage() -> None:
    """Random has no direction, so the press is no change."""
    edit = SmartEdit.from_query("A", None, NEW_QUERY._replace(sort=Sort("random", None)))
    edit.mark_checked()

    edit.toggle_direction()

    assert edit.stage == smart_edit.SAVE


# --- 9. change detection -----------------------------------------------------------------------


def test_a_fresh_edit_has_no_changes() -> None:
    """Cancel right after opening asks nothing, new or stored."""
    assert SmartEdit.new("A").changed() is False
    assert SmartEdit.from_query("A", 42, EVERY_KIND).changed() is False


@pytest.mark.parametrize("change", [c for _, c in CHANGES], ids=[n for n, _ in CHANGES])
def test_every_value_change_counts_as_a_change(change: Callable[[SmartEdit], bool]) -> None:
    """Each value but the poster, changed, makes Cancel ask "Discard your changes?"."""
    edit = SmartEdit.from_query("서울 여행", 42, EVERY_KIND)

    change(edit)

    assert edit.changed() is True


def test_a_poster_change_counts_as_a_change() -> None:
    """The poster keeps the Save stage but is still a change to discard."""
    edit = SmartEdit.from_query("A", 42, EVERY_KIND)

    edit.set_poster(None)

    assert edit.changed() is True


def test_a_change_undone_is_no_change() -> None:
    """A name typed back and a join pressed twice compare equal to how the window opened."""
    edit = SmartEdit.from_query("서울 여행", 42, EVERY_KIND)

    edit.set_name("부산")
    edit.set_name("서울 여행")
    edit.press_join("album")
    edit.press_join("album")

    assert edit.changed() is False


def test_adding_and_removing_a_blank_row_is_no_change() -> None:
    """Blank rows are not saved, so they never make Cancel ask "Discard your changes?"."""
    edit = SmartEdit.new("A")

    edit.add_row("date")
    added = edit.changed()
    edit.remove_row("date", 1)

    assert (added, edit.changed()) == (False, False)


def test_checking_is_no_change() -> None:
    """Passing the check changes no value."""
    edit = SmartEdit.from_query("A", None, PLACED)

    edit.mark_checked()

    assert edit.changed() is False


# --- 10. validation error to focus -----------------------------------------------------------

NAME = Focus(smart_edit.FOCUS_NAME, None, None)


def _error(category: int | None, condition: int | None, part: str) -> ValidationError:
    """Build one validation error at a location; the code does not matter for focus.

    Args:
        category: The category index, or ``None``.
        condition: The condition index, or ``None``.
        part: The location part.

    Returns:
        The error.
    """
    return ValidationError(ValidationLocation(category, condition, part), "bad")


FOCUS_CASES = [
    ("row_field", _error(2, 1, "field"), Focus(smart_edit.FOCUS_ROW_FIELD, "place", 1)),
    ("row_operator", _error(3, 0, "op"), Focus(smart_edit.FOCUS_ROW_OPERATOR, "folder", 0)),
    ("row_value", _error(4, 1, "value"), Focus(smart_edit.FOCUS_ROW_VALUE, "album", 1)),
    ("date_value", _error(1, 5, "value"), Focus(smart_edit.FOCUS_ROW_VALUE, "date", 5)),
    ("join", _error(2, None, "join"), Focus(smart_edit.FOCUS_JOIN, "place", None)),
    ("open", _error(1, None, "open"), Focus(smart_edit.FOCUS_BRACKET_OPEN, "date", None)),
    ("close", _error(4, None, "close"), Focus(smart_edit.FOCUS_BRACKET_CLOSE, "album", None)),
    ("media_open", _error(0, None, "open"), Focus(smart_edit.FOCUS_MEDIA, "media", None)),
    ("media_close", _error(0, None, "close"), Focus(smart_edit.FOCUS_MEDIA, "media", None)),
    ("conditions", _error(3, None, "conditions"), Focus(smart_edit.FOCUS_ROW_ADD, "folder", None)),
    ("media_value", _error(0, 0, "value"), Focus(smart_edit.FOCUS_MEDIA, "media", None)),
    ("media_field", _error(0, 0, "field"), Focus(smart_edit.FOCUS_MEDIA, "media", None)),
    ("media_op", _error(0, 0, "op"), Focus(smart_edit.FOCUS_MEDIA, "media", None)),
    (
        "media_conditions",
        _error(0, None, "conditions"),
        Focus(smart_edit.FOCUS_MEDIA, "media", None),
    ),
    (
        "sort_field",
        _error(None, None, "sort_field"),
        Focus(smart_edit.FOCUS_SORT_FIELD, None, None),
    ),
    (
        "sort_direction",
        _error(None, None, "sort_direction"),
        Focus(smart_edit.FOCUS_SORT_DIRECTION, None, None),
    ),
    ("limit", _error(None, None, "limit"), Focus(smart_edit.FOCUS_LIMIT, None, None)),
    # No control of its own: the category's first control, else the name at the top.
    ("category", _error(2, None, "category"), Focus(smart_edit.FOCUS_BRACKET_OPEN, "place", None)),
    ("media_join", _error(0, None, "join"), Focus(smart_edit.FOCUS_MEDIA, "media", None)),
    ("date_join", _error(1, None, "join"), Focus(smart_edit.FOCUS_BRACKET_OPEN, "date", None)),
    (
        "row_without_index",
        _error(1, None, "value"),
        Focus(smart_edit.FOCUS_BRACKET_OPEN, "date", None),
    ),
    ("structure", _error(None, None, "structure"), NAME),
    ("unknown_part", _error(None, None, "bogus"), NAME),
    (
        "unknown_category_part",
        _error(3, 0, "bogus"),
        Focus(smart_edit.FOCUS_BRACKET_OPEN, "folder", None),
    ),
    ("path_value", _error(5, 2, "value"), Focus(smart_edit.FOCUS_ROW_VALUE, "path", 2)),
    ("path_join", _error(5, None, "join"), Focus(smart_edit.FOCUS_JOIN, "path", None)),
    ("category_out_of_range", _error(9, 0, "field"), NAME),
]


@pytest.mark.parametrize(
    ("error", "focus"), [(e, f) for _, e, f in FOCUS_CASES], ids=[n for n, _, _ in FOCUS_CASES]
)
def test_a_validation_error_focuses_its_control(error: ValidationError, focus: Focus) -> None:
    """Every location part the domain gives maps to the control to focus, totally."""
    assert smart_edit.check_target([error]) == focus


@pytest.mark.parametrize(
    "media", [None, "pictures", "videos"], ids=["new-album", "pictures-only", "videos-only"]
)
def test_a_definition_without_conditions_focuses_the_date_add_button(media: str | None) -> None:
    """The refusal of an empty definition (T227) lands on the date category's ``+``.

    The service locates ``no_conditions`` at the date category's conditions; a new album, and one
    with only a media choice, is such a definition.

    Args:
        media: The media radio chosen, if any.
    """
    edit = SmartEdit.new("A")
    if media is not None:
        edit.set_media(media)
    refusal = ValidationError(ValidationLocation(1, None, "conditions"), "no_conditions")

    assert edit.to_query().is_empty_definition() is True
    assert smart_edit.check_target([refusal]) == Focus(smart_edit.FOCUS_ROW_ADD, "date", None)


def test_only_the_first_error_is_focused() -> None:
    """Errors come in control order; the window moves to the first."""
    errors = [_error(None, None, "limit"), _error(2, 0, "field")]

    assert smart_edit.check_target(errors) == Focus(smart_edit.FOCUS_LIMIT, None, None)


def test_no_error_falls_back_to_the_name() -> None:
    """An empty list does not raise."""
    assert smart_edit.check_target([]) == NAME


def test_the_name_focus_is_for_name_errors() -> None:
    """An empty, too wide or duplicate name moves to the name input."""
    assert smart_edit.NAME_FOCUS == NAME


@pytest.mark.parametrize(
    ("error", "focus"), [(e, f) for _, e, f in FOCUS_CASES], ids=[n for n, _, _ in FOCUS_CASES]
)
def test_the_edit_focuses_like_the_module_without_blank_rows(
    error: ValidationError, focus: Focus
) -> None:
    """With no blank row shown, a condition index is the displayed row index.

    Args:
        error: One validation error.
        focus: The control it focuses.
    """
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    assert edit.check_target([error]) == focus


def test_an_error_after_a_blank_row_focuses_its_displayed_row() -> None:
    """The domain counts conditions without blank rows; the window shows them, one row later."""
    edit = SmartEdit.new("A")
    edit.add_row("folder")
    edit.add_row("folder")
    edit.set_value("folder", 1, "Trip")
    edit.set_value("folder", 2, " ")

    errors = edit.to_query().validate()

    assert errors == [ValidationError(ValidationLocation(3, 1, "value"), "bad_value")]
    assert edit.check_target(errors) == Focus(smart_edit.FOCUS_ROW_VALUE, "folder", 2)


@pytest.mark.parametrize("part", ["join", "open", "close", "value"])
def test_the_edit_focuses_the_media_radio_for_any_media_error(part: str) -> None:
    """Media has no join or bracket buttons left, so every media error lands on its radio.

    Args:
        part: The location part of the media error.
    """
    edit = SmartEdit.from_query("A", None, PICTURES)

    assert edit.check_target([_error(0, None, part)]) == Focus(
        smart_edit.FOCUS_MEDIA, "media", None
    )


def test_an_unmatched_open_bracket_focuses_that_bracket() -> None:
    """The domain's real unbalanced-bracket error lands on the open bracket button."""
    edit = SmartEdit.from_query("A", None, DATED)
    edit.press_open("date")

    target = smart_edit.check_target(edit.to_query().validate())

    assert target == Focus(smart_edit.FOCUS_BRACKET_OPEN, "date", None)


def test_a_cycle_focuses_the_album_row_that_names_the_next_album() -> None:
    """The window passes the ID of the album after the edited one in the cycle."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    assert edit.cycle_target(FAMILY) == Focus(smart_edit.FOCUS_ROW_VALUE, "album", 1)


def test_a_cycle_through_an_unknown_album_focuses_the_first_album_row() -> None:
    """Without a matching row (or an ID) the first album row is the place to look."""
    edit = SmartEdit.from_query("A", None, EVERY_KIND)

    assert edit.cycle_target(None) == Focus(smart_edit.FOCUS_ROW_VALUE, "album", 0)


def test_a_cycle_focuses_the_first_real_album_row_past_a_blank_one() -> None:
    """A blank album row names no album: neither an unknown ID nor ``None`` lands on it."""
    edit = SmartEdit.new("A")
    edit.add_row("album")
    edit.set_value("album", 1, TRIP)

    targets = [edit.cycle_target(FAMILY), edit.cycle_target(None), edit.cycle_target(TRIP)]

    assert targets == [Focus(smart_edit.FOCUS_ROW_VALUE, "album", 1)] * 3


def test_a_cycle_without_a_real_album_row_focuses_the_shown_row() -> None:
    """Total: with only the blank row shown, its value input is the target."""
    assert SmartEdit.new("A").cycle_target(TRIP) == Focus(smart_edit.FOCUS_ROW_VALUE, "album", 0)
