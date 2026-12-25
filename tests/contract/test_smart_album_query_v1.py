"""Contract tests for the smart-album query definition v2 (format part of tasks T112, T260).

These tests cover the JSON representation and pure validation from
``contracts/smart-album-query.md`` §1, §2, and §5. Format v2 (T260) adds the sixth category
``path``; reading a v1 definition (five categories) stays covered. The file keeps its v1 name.
Evaluation of the seven standard examples against fixed picture data is deliberately deferred to
T118, where the storage evaluator exists; path evaluation is T261.
Every expected value here is a hand-written literal from the contract.
"""

from __future__ import annotations

import json
import random
import sqlite3
from copy import deepcopy
from typing import Dict, List, Mapping, Optional, Tuple, Union, cast

import pytest
from integration import library_builder
from picturelib.domain.smart import (
    Category,
    Condition,
    SmartQuery,
    SmartQueryFormatError,
    Sort,
    ValidationError,
    ValidationLocation,
)
from picturelib.storage import smart

USER_ID = "123e4567-e89b-12d3-a456-426614174000"

CONTRACT_EXAMPLE: dict[str, object] = {
    "version": 2,
    "categories": [
        {
            "category": "media",
            "join": "and",
            "open": 0,
            "close": 0,
            "conditions": [{"field": "media_type", "op": "is", "value": "image"}],
        },
        {
            "category": "date",
            "join": "and",
            "open": 1,
            "close": 0,
            "conditions": [
                {"field": "taken", "op": "after", "value": "2024-01-01"},
                {"field": "taken", "op": "before", "value": "2024-12-31"},
            ],
        },
        {
            "category": "place",
            "join": "or",
            "open": 0,
            "close": 1,
            "conditions": [
                {
                    "field": "country",
                    "op": "eq",
                    "value": "Korea, Republic of",
                }
            ],
        },
        {
            "category": "folder",
            "join": "and",
            "open": 0,
            "close": 0,
            "conditions": [],
        },
        {
            "category": "album",
            "join": "and",
            "open": 0,
            "close": 0,
            "conditions": [{"field": "album", "op": "not_in", "value": USER_ID}],
        },
        {
            "category": "path",
            "join": "and",
            "open": 0,
            "close": 0,
            "conditions": [{"field": "items", "op": "under", "value": "/home/user/Pictures/2024"}],
        },
    ],
    "sort": {"field": "taken_at", "direction": "asc"},
    "limit": None,
}

JsonPath = Tuple[Union[str, int], ...]
CATEGORY_NAMES = ("media", "date", "place", "folder", "album", "path")
DEFAULT_SORT = Sort("taken_at", "asc")
MEDIA_IMAGE = Condition("media_type", "is", "image")
DATE_AFTER = Condition("taken", "after", "2024-01-01")


def _example() -> dict[str, object]:
    """Give one mutable copy of the literal contract example.

    Returns:
        A deep copy that one malformed-input case can change in isolation.
    """
    return deepcopy(CONTRACT_EXAMPLE)


def _mapping_at(data: dict[str, object], path: JsonPath) -> dict[str, object]:
    """Read a nested object from a test JSON value.

    Args:
        data: Root JSON object.
        path: String object keys and integer list indexes leading to the object.

    Returns:
        The nested JSON object used by a malformed-input case.
    """
    current: object = data
    for part in path:
        if isinstance(part, int):
            current = cast(List[object], current)[part]
        else:
            current = cast(Dict[str, object], current)[part]
    return cast(Dict[str, object], current)


def _empty_query(sort: Sort = DEFAULT_SORT, limit: int | None = None) -> SmartQuery:
    """Build the contract's valid default-like six-empty-category definition.

    Args:
        sort: Result ordering.
        limit: Optional result count limit.

    Returns:
        A query with the fixed categories in their required order.
    """
    return SmartQuery(
        tuple(Category(name, "and", 0, 0, ()) for name in CATEGORY_NAMES), sort, limit
    )


def _query_with_category(index: int, category: Category) -> SmartQuery:
    """Replace one category in the valid default-like definition.

    Args:
        index: Fixed category position to replace.
        category: Replacement category.

    Returns:
        A query that differs only at the requested category.
    """
    categories = list(_empty_query().categories)
    categories[index] = category
    return SmartQuery(tuple(categories), Sort("taken_at", "asc"), None)


def _condition_query(category_index: int, condition: Condition) -> SmartQuery:
    """Build a query containing exactly one condition in its matching fixed category.

    Args:
        category_index: Fixed category position receiving the condition.
        condition: Condition under test.

    Returns:
        An otherwise default-like query.
    """
    return _query_with_category(
        category_index,
        Category(CATEGORY_NAMES[category_index], "and", 0, 0, (condition,)),
    )


def test_contract_example_round_trips_with_exact_shape_and_key_order() -> None:
    """Changing a key, key order, container, scalar, or tuple conversion breaks format v2."""
    query = SmartQuery.from_json(CONTRACT_EXAMPLE)

    assert query == SmartQuery(
        (
            Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
            Category(
                "date",
                "and",
                1,
                0,
                (
                    Condition("taken", "after", "2024-01-01"),
                    Condition("taken", "before", "2024-12-31"),
                ),
            ),
            Category(
                "place",
                "or",
                0,
                1,
                (Condition("country", "eq", "Korea, Republic of"),),
            ),
            Category("folder", "and", 0, 0, ()),
            Category("album", "and", 0, 0, (Condition("album", "not_in", USER_ID),)),
            Category(
                "path", "and", 0, 0, (Condition("items", "under", "/home/user/Pictures/2024"),)
            ),
        ),
        Sort("taken_at", "asc"),
        None,
    )
    encoded = query.to_json()
    assert encoded == CONTRACT_EXAMPLE
    assert json.dumps(encoded, ensure_ascii=False) == json.dumps(
        CONTRACT_EXAMPLE, ensure_ascii=False
    )
    decoded: object = json.loads(json.dumps(encoded))
    assert SmartQuery.from_json(decoded) == query


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(None, id="null"),
        pytest.param([], id="array"),
        pytest.param("query", id="string"),
        pytest.param(1, id="number"),
    ],
)
def test_from_json_rejects_a_root_that_is_not_an_object(data: object) -> None:
    """A non-object root cannot be mistaken for a partially valid definition.

    Args:
        data: A non-object parsed JSON value.
    """
    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    "version",
    [
        pytest.param(None, id="null"),
        pytest.param(0, id="zero"),
        pytest.param(3, id="future-version"),
        pytest.param(True, id="bool-is-not-version-one"),
        pytest.param(2.0, id="float-is-not-version-two"),
        pytest.param("2", id="string"),
    ],
)
def test_from_json_requires_integer_version_one_or_two(version: object) -> None:
    """Only the integers 1 and 2 identify a format this reads; equal booleans and floats do not.

    Args:
        version: A scalar other than the integer version 1 or 2.
    """
    data = _example()
    data["version"] = version

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


def _version_1_example() -> dict[str, object]:
    """Give the contract example as a v1 definition: five categories, no ``path``.

    Returns:
        A mutable copy.
    """
    data = _example()
    data["version"] = 1
    data["categories"] = cast(List[object], data["categories"])[:5]
    return data


def test_version_1_definition_reads_as_version_2_with_an_empty_path_category() -> None:
    """A v1 definition is the same definition with ``path`` empty, written back as v2."""
    query = SmartQuery.from_json(_version_1_example())

    want = _example()
    _mapping_at(want, ("categories", 5))["conditions"] = []
    assert query.validate() == []
    assert query.categories[5] == Category("path", "and", 0, 0, ())
    assert query.to_json() == want


def test_version_1_definition_with_six_categories_is_rejected() -> None:
    """v1 has exactly five categories; a ``path`` category in a v1 definition is malformed."""
    data = _example()
    data["version"] = 1

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


def test_from_json_requires_the_version_key() -> None:
    """A versionless object must not be assigned the current format implicitly."""
    data = _example()
    del data["version"]

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    ("path", "key"),
    [
        pytest.param((), "limit", id="root"),
        pytest.param(("categories", 0), "join", id="category"),
        pytest.param(("categories", 0, "conditions", 0), "op", id="condition"),
        pytest.param(("sort",), "direction", id="sort"),
    ],
)
def test_from_json_rejects_a_missing_key_in_every_object_shape(path: JsonPath, key: str) -> None:
    """Every v1 object must contain exactly its required fields.

    Args:
        path: Path to one kind of v1 object.
        key: Required key removed from that object.
    """
    data = _example()
    del _mapping_at(data, path)[key]

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    "path",
    [
        pytest.param((), id="root"),
        pytest.param(("categories", 0), id="category"),
        pytest.param(("categories", 0, "conditions", 0), id="condition"),
        pytest.param(("sort",), id="sort"),
    ],
)
def test_from_json_rejects_an_unknown_key_in_every_object_shape(path: JsonPath) -> None:
    """Unknown fields must not disappear during a read-write round trip.

    Args:
        path: Path to one kind of v1 object.
    """
    data = _example()
    _mapping_at(data, path)["unexpected"] = "lost"

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    "categories",
    [
        pytest.param(None, id="null"),
        pytest.param({}, id="object"),
        pytest.param("six", id="string"),
        pytest.param([], id="zero-categories"),
        pytest.param([{}, {}, {}, {}, {}], id="five-categories"),
        pytest.param([{}, {}, {}, {}, {}, {}, {}], id="seven-categories"),
        pytest.param([0, {}, {}, {}, {}, {}], id="category-is-not-object"),
    ],
)
def test_from_json_requires_a_list_of_six_category_objects(categories: object) -> None:
    """The fixed v2 category container must have exactly six object entries.

    Args:
        categories: A wrong container, count, or entry type.
    """
    data = _example()
    data["categories"] = categories

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    "conditions",
    [
        pytest.param(None, id="null"),
        pytest.param({}, id="object"),
        pytest.param("condition", id="string"),
        pytest.param([0], id="entry-is-not-object"),
    ],
)
def test_from_json_requires_conditions_to_be_a_list_of_objects(conditions: object) -> None:
    """A category's condition container and every entry must have the v1 object shape.

    Args:
        conditions: A wrong container or non-object entry.
    """
    data = _example()
    _mapping_at(data, ("categories", 0))["conditions"] = conditions

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    "sort",
    [
        pytest.param(None, id="null"),
        pytest.param([], id="array"),
        pytest.param("taken_at", id="string"),
    ],
)
def test_from_json_requires_sort_to_be_an_object(sort: object) -> None:
    """A non-object sort cannot supply the field and direction controls.

    Args:
        sort: A wrong sort container.
    """
    data = _example()
    data["sort"] = sort

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    ("path", "key"),
    [
        pytest.param(("categories", 0), "category", id="category"),
        pytest.param(("categories", 0), "join", id="join"),
        pytest.param(("categories", 0, "conditions", 0), "field", id="condition-field"),
        pytest.param(("categories", 0, "conditions", 0), "op", id="condition-op"),
        pytest.param(("categories", 1, "conditions", 1), "join", id="condition-join"),
        pytest.param(("sort",), "field", id="sort-field"),
    ],
)
def test_from_json_rejects_non_string_identifiers(path: JsonPath, key: str) -> None:
    """Identifier controls with another scalar type cannot fit their value objects.

    Args:
        path: Path to the object containing the identifier.
        key: Identifier changed to an integer.
    """
    data = _example()
    _mapping_at(data, path)[key] = 7

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    "value",
    [pytest.param([], id="array"), pytest.param({}, id="object")],
)
def test_from_json_rejects_a_condition_value_container(value: object) -> None:
    """Only JSON scalars can be retained as a condition value for validation.

    Args:
        value: An array or object in the condition value slot.
    """
    data = _example()
    _mapping_at(data, ("categories", 0, "conditions", 0))["value"] = value

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


@pytest.mark.parametrize(
    ("path", "key"),
    [
        pytest.param(("categories", 0), "open", id="open"),
        pytest.param(("categories", 0), "close", id="close"),
        pytest.param(("sort",), "direction", id="sort-direction"),
        pytest.param((), "limit", id="limit"),
    ],
)
def test_from_json_rejects_a_container_in_another_scalar_slot(path: JsonPath, key: str) -> None:
    """Lists and objects cannot be retained in any scalar value-object slot.

    Args:
        path: Path to the object containing the scalar slot.
        key: Scalar slot changed to a list.
    """
    data = _example()
    _mapping_at(data, path)[key] = []

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


def _date_conditions_json(data: dict[str, object]) -> list[dict[str, object]]:
    """Give the date category's condition objects of a test JSON value.

    Args:
        data: Root JSON object.

    Returns:
        The mutable condition objects of ``categories[1]``.
    """
    return cast(List[Dict[str, object]], _mapping_at(data, ("categories", 1))["conditions"])


def test_condition_join_or_round_trips_and_is_written_only_when_not_and() -> None:
    """``conditions[].join`` is optional: ``or`` is read and written, ``and`` stays implicit."""
    data = _example()
    _date_conditions_json(data)[1]["join"] = "or"

    query = SmartQuery.from_json(data)

    assert query.categories[1].conditions == (
        Condition("taken", "after", "2024-01-01", "and"),
        Condition("taken", "before", "2024-12-31", "or"),
    )
    assert query.to_json() == data
    assert json.dumps(query.to_json(), ensure_ascii=False) == json.dumps(data, ensure_ascii=False)
    assert list(_date_conditions_json(query.to_json())[1]) == [
        "field",
        "op",
        "value",
        "join",
    ]


def test_rep_date_condition_round_trips_through_json_and_validates() -> None:
    """A representative-date condition reads, validates and writes back unchanged (T236, v1)."""
    data = _example()
    _date_conditions_json(data)[1] = {
        "field": "rep_date",
        "op": "within_days",
        "value": 30,
        "join": "or",
    }

    query = SmartQuery.from_json(data)

    assert query.categories[1].conditions[1] == Condition("rep_date", "within_days", 30, "or")
    assert query.validate() == []
    assert query.to_json() == data
    assert json.loads(json.dumps(query.to_json(), ensure_ascii=False)) == data


def test_condition_join_on_the_first_condition_is_kept() -> None:
    """The first condition's join is ignored in evaluation but must survive a round trip."""
    data = _example()
    _date_conditions_json(data)[0]["join"] = "or"

    query = SmartQuery.from_json(data)

    assert query.categories[1].conditions[0].join == "or"
    assert query.to_json() == data


def test_explicit_condition_join_and_is_read_and_left_out_on_export() -> None:
    """An explicit ``"join": "and"`` means the default, so the export equals the old file."""
    data = _example()
    for condition in _date_conditions_json(data):
        condition["join"] = "and"

    query = SmartQuery.from_json(data)

    assert query == SmartQuery.from_json(CONTRACT_EXAMPLE)
    assert query.to_json() == CONTRACT_EXAMPLE


@pytest.mark.parametrize("join", [pytest.param([], id="array"), pytest.param(None, id="null")])
def test_from_json_rejects_a_condition_join_that_is_not_a_string(join: object) -> None:
    """A present condition join is an identifier like the category join.

    Args:
        join: A non-string condition join.
    """
    data = _example()
    _date_conditions_json(data)[0]["join"] = join

    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(data)


def _date_query(*conditions: Condition) -> SmartQuery:
    """Build a valid default-like query whose date category holds the given conditions.

    Args:
        *conditions: Date conditions in order.

    Returns:
        The query.
    """
    return _query_with_category(1, Category("date", "and", 0, 0, conditions))


@pytest.mark.parametrize("index", [0, 1], ids=["first", "second"])
@pytest.mark.parametrize("join", [pytest.param("xor", id="unknown"), pytest.param("OR", id="case")])
def test_validate_rejects_a_condition_join_other_than_lowercase_and_or(
    join: str, index: int
) -> None:
    """A bad condition join is ``bad_join`` at that condition, even on the ignored first one.

    Args:
        join: Invalid join spelling.
        index: Position of the condition carrying it.
    """
    conditions = [DATE_AFTER, Condition("taken", "before", "2024-12-31")]
    conditions[index] = conditions[index]._replace(join=join)

    assert _date_query(*conditions).validate() == [
        ValidationError(ValidationLocation(1, index, "join"), "bad_join")
    ]


@pytest.mark.parametrize("join", [pytest.param("and", id="and"), pytest.param("or", id="or")])
def test_validate_accepts_each_condition_join(join: str) -> None:
    """Both lowercase joins are accepted on the first and on a later condition.

    Args:
        join: One allowed join.
    """
    query = _date_query(
        DATE_AFTER._replace(join=join), Condition("taken", "before", "2024-12-31", join)
    )

    assert query.validate() == []


@pytest.mark.parametrize("join", [pytest.param("or", id="or"), pytest.param("xor", id="xor")])
def test_validate_fixes_the_media_condition_join_to_and(join: str) -> None:
    """Media is outside the expression: its condition's join is fixed to ``and``.

    Args:
        join: A join other than ``and``.
    """
    query = _query_with_category(
        0, Category("media", "and", 0, 0, (MEDIA_IMAGE._replace(join=join),))
    )

    assert query.validate() == [ValidationError(ValidationLocation(0, 0, "join"), "bad_join")]


def test_validate_reports_a_condition_join_before_the_condition_value() -> None:
    """The join control comes before the row's own controls in validation order."""
    query = _date_query(Condition("taken", "after", "2024-13-01", "xor"))

    assert query.validate() == [
        ValidationError(ValidationLocation(1, 0, "join"), "bad_join"),
        ValidationError(ValidationLocation(1, 0, "value"), "bad_value"),
    ]


def test_default_like_definition_is_valid() -> None:
    """Six empty ordered categories, taken ascending, and no limit must need no correction."""
    assert _empty_query().validate() == []


def test_value_objects_are_immutable_and_nested_sequences_are_tuples() -> None:
    """A caller must not mutate a query or smuggle mutable category/condition lists into it."""
    query = SmartQuery.from_json(CONTRACT_EXAMPLE)

    assert isinstance(query.categories, tuple)
    assert isinstance(query.categories[0].conditions, tuple)
    with pytest.raises(AttributeError):
        query.limit = 7  # type: ignore[misc]
    with pytest.raises(AttributeError):
        query.categories[0].join = "or"  # type: ignore[misc]


@pytest.mark.parametrize("count", [pytest.param(5, id="five"), pytest.param(7, id="seven")])
def test_validate_requires_exactly_six_categories(count: int) -> None:
    """A manually built query with a missing or extra category must fail at the structure.

    Args:
        count: Number of otherwise ordered categories retained or constructed.
    """
    categories = tuple(
        Category(CATEGORY_NAMES[index] if index < 6 else "path", "and", 0, 0, ())
        for index in range(count)
    )
    query = SmartQuery(categories, Sort("taken_at", "asc"), None)

    assert query.validate()[0] == ValidationError(
        ValidationLocation(None, None, "structure"), "wrong_category_count"
    )


def test_validate_reports_every_category_moved_out_of_fixed_order() -> None:
    """Swapping two named category rows must focus both positions instead of only one."""
    categories = list(_empty_query().categories)
    categories[1], categories[2] = categories[2], categories[1]
    query = SmartQuery(tuple(categories), Sort("taken_at", "asc"), None)

    assert query.validate() == [
        ValidationError(ValidationLocation(1, None, "category"), "wrong_category"),
        ValidationError(ValidationLocation(2, None, "category"), "wrong_category"),
    ]


@pytest.mark.parametrize(
    "join", [pytest.param("xor", id="unknown"), pytest.param("AND", id="case")]
)
def test_validate_rejects_a_join_other_than_lowercase_and_or(join: str) -> None:
    """An unsupported or differently cased join must not reach expression compilation.

    Args:
        join: Invalid join spelling.
    """
    query = _query_with_category(1, Category("date", join, 0, 0, ()))

    assert query.validate() == [ValidationError(ValidationLocation(1, None, "join"), "bad_join")]


@pytest.mark.parametrize("join", [pytest.param("and", id="and"), pytest.param("or", id="or")])
def test_validate_accepts_each_join(join: str) -> None:
    """Both lowercase contract joins are accepted, even on date, the ignored first category.

    Args:
        join: One allowed join.
    """
    query = _query_with_category(1, Category("date", join, 0, 0, (DATE_AFTER,)))

    assert query.validate() == []


@pytest.mark.parametrize("conditions", [(MEDIA_IMAGE,), ()], ids=["pictures", "all"])
@pytest.mark.parametrize("join", [pytest.param("or", id="or"), pytest.param("xor", id="xor")])
def test_validate_fixes_the_media_join_to_and(join: str, conditions: tuple[Condition, ...]) -> None:
    """Media is an outer AND (user decision 2026-12-01): any other join is one bad join.

    Args:
        join: A join other than ``and``.
        conditions: The media category's conditions.
    """
    query = _query_with_category(0, Category("media", join, 0, 0, conditions))

    assert query.validate() == [ValidationError(ValidationLocation(0, None, "join"), "bad_join")]


@pytest.mark.parametrize("conditions", [(MEDIA_IMAGE,), ()], ids=["pictures", "all"])
@pytest.mark.parametrize(
    ("part", "value"),
    [
        pytest.param("open", 1, id="open-one"),
        pytest.param("open", 3, id="open-three"),
        pytest.param("open", 1.5, id="open-float"),
        pytest.param("close", 1, id="close-one"),
        pytest.param("close", True, id="close-bool"),
    ],
)
def test_validate_fixes_the_media_brackets_to_zero(
    part: str, value: object, conditions: tuple[Condition, ...]
) -> None:
    """Media takes no bracket: any count but 0 is one bad count, not a balance error too.

    Args:
        part: ``open`` or ``close``.
        value: A count other than integer 0.
        conditions: The media category's conditions.
    """
    open_count = cast(int, value) if part == "open" else 0
    close_count = cast(int, value) if part == "close" else 0
    query = _query_with_category(0, Category("media", "and", open_count, close_count, conditions))

    assert query.validate() == [
        ValidationError(ValidationLocation(0, None, part), "bad_paren_count")
    ]


def test_validate_balances_brackets_without_the_media_category() -> None:
    """A media open cannot match a date close: media is outside the bracketed expression."""
    categories = list(_empty_query().categories)
    categories[0] = Category("media", "and", 1, 0, (MEDIA_IMAGE,))
    categories[1] = Category("date", "and", 0, 1, (DATE_AFTER,))
    query = SmartQuery(tuple(categories), DEFAULT_SORT, None)

    assert query.validate() == [
        ValidationError(ValidationLocation(0, None, "open"), "bad_paren_count"),
        ValidationError(ValidationLocation(1, None, "close"), "unbalanced_parens"),
    ]


@pytest.mark.parametrize(
    "count",
    [pytest.param(0, id="zero"), pytest.param(1, id="one"), pytest.param(3, id="three")],
)
def test_validate_accepts_parenthesis_count_boundaries(count: int) -> None:
    """Each integer count from the lower boundary through three can form a balanced group.

    Args:
        count: Allowed open and close count.
    """
    query = _query_with_category(
        1,
        Category("date", "and", count, count, (Condition("taken", "after", "2024-01-01"),)),
    )

    assert query.validate() == []


@pytest.mark.parametrize(
    ("part", "value"),
    [
        pytest.param("open", -1, id="open-minus-one"),
        pytest.param("open", 4, id="open-four"),
        pytest.param("open", True, id="open-bool"),
        pytest.param("close", -1, id="close-minus-one"),
        pytest.param("close", 4, id="close-four"),
        pytest.param("close", False, id="close-bool"),
    ],
)
def test_validate_rejects_parenthesis_counts_outside_integer_zero_to_three(
    part: str, value: object
) -> None:
    """Negative, four, and Boolean bracket counts must focus the exact bad control.

    Args:
        part: ``open`` or ``close``.
        value: Invalid scalar in that slot.
    """
    open_count = cast(int, value) if part == "open" else 0
    close_count = cast(int, value) if part == "close" else 0
    query = _query_with_category(
        1,
        Category(
            "date",
            "and",
            open_count,
            close_count,
            (Condition("taken", "after", "2024-01-01"),),
        ),
    )

    assert query.validate() == [
        ValidationError(ValidationLocation(1, None, part), "bad_paren_count")
    ]


def test_validate_accepts_one_media_condition_and_rejects_two() -> None:
    """The media radio choice must not become two contradictory stored conditions."""
    condition = Condition("media_type", "is", "image")
    one = _query_with_category(0, Category("media", "and", 0, 0, (condition,)))
    two = _query_with_category(0, Category("media", "and", 0, 0, (condition, condition)))

    assert one.validate() == []
    assert two.validate() == [
        ValidationError(ValidationLocation(0, None, "conditions"), "too_many_conditions")
    ]


def test_validate_accepts_six_folder_conditions_and_rejects_seven() -> None:
    """The folder row limit is inclusive at six and rejects the seventh row."""
    condition = Condition("folder1", "eq", "Trip")
    six = _query_with_category(3, Category("folder", "and", 0, 0, (condition,) * 6))
    seven = _query_with_category(3, Category("folder", "and", 0, 0, (condition,) * 7))

    assert six.validate() == []
    assert seven.validate() == [
        ValidationError(ValidationLocation(3, None, "conditions"), "too_many_conditions")
    ]


@pytest.mark.parametrize(
    ("category_index", "condition"),
    [
        pytest.param(0, Condition("media_type", "is", "image"), id="media-type"),
        pytest.param(1, Condition("taken", "before", "2024-01-01"), id="taken"),
        pytest.param(1, Condition("added", "after", "2024-01-01"), id="added"),
        pytest.param(1, Condition("rep_date", "after", "2024-01-01"), id="rep-date"),
        pytest.param(2, Condition("country", "eq", "Korea"), id="country"),
        pytest.param(2, Condition("city", "eq", "Seoul"), id="city"),
        pytest.param(3, Condition("folder1", "eq", "one"), id="folder1"),
        pytest.param(3, Condition("folder2", "eq", "two"), id="folder2"),
        pytest.param(3, Condition("folder3", "eq", "three"), id="folder3"),
        pytest.param(3, Condition("folder4", "eq", "four"), id="folder4"),
        pytest.param(3, Condition("folder5", "eq", "five"), id="folder5"),
        pytest.param(3, Condition("last_folder", "eq", "last"), id="last-folder"),
        pytest.param(4, Condition("album", "in", USER_ID), id="album"),
    ],
)
def test_validate_accepts_every_field_in_its_own_category(
    category_index: int, condition: Condition
) -> None:
    """Dropping or moving any named v1 field must make its representative query fail.

    Args:
        category_index: Fixed category that owns the field.
        condition: Valid representative condition for that field.
    """
    assert _condition_query(category_index, condition).validate() == []


@pytest.mark.parametrize(
    ("category_index", "condition"),
    [
        pytest.param(0, Condition("media_type", "is", "image"), id="media-image"),
        pytest.param(0, Condition("media_type", "is", "video"), id="media-video"),
        pytest.param(1, Condition("taken", "before", "2024-02-29"), id="date-before"),
        pytest.param(1, Condition("taken", "after", "2024-02-29"), id="date-after"),
        pytest.param(1, Condition("taken", "within_days", 1), id="date-within-one"),
        pytest.param(1, Condition("taken", "within_days", 36500), id="date-within-36500"),
        pytest.param(1, Condition("taken", "empty", None), id="date-empty"),
        pytest.param(1, Condition("taken", "not_empty", None), id="date-not-empty"),
        pytest.param(1, Condition("rep_date", "before", "2024-02-29"), id="rep-date-before"),
        pytest.param(1, Condition("rep_date", "after", "2024-02-29"), id="rep-date-after"),
        pytest.param(1, Condition("rep_date", "within_days", 1), id="rep-date-within-one"),
        pytest.param(1, Condition("rep_date", "within_days", 36500), id="rep-date-within-36500"),
        pytest.param(1, Condition("rep_date", "empty", None), id="rep-date-empty"),
        pytest.param(1, Condition("rep_date", "not_empty", None), id="rep-date-not-empty"),
        pytest.param(2, Condition("country", "eq", "서울"), id="place-eq-korean"),
        pytest.param(2, Condition("country", "ne", "서울"), id="place-ne"),
        pytest.param(2, Condition("country", "contains", "서울"), id="place-contains"),
        pytest.param(2, Condition("country", "not_contains", "서울"), id="place-not-contains"),
        pytest.param(2, Condition("country", "starts_with", "서울"), id="place-starts-with"),
        pytest.param(2, Condition("country", "empty", None), id="place-empty"),
        pytest.param(2, Condition("country", "not_empty", None), id="place-not-empty"),
        pytest.param(3, Condition("folder1", "eq", "Trip"), id="folder-eq"),
        pytest.param(3, Condition("folder1", "ne", "Trip"), id="folder-ne"),
        pytest.param(3, Condition("folder1", "contains", "Trip"), id="folder-contains"),
        pytest.param(3, Condition("folder1", "not_contains", "Trip"), id="folder-not-contains"),
        pytest.param(3, Condition("folder1", "starts_with", "Trip"), id="folder-starts-with"),
        pytest.param(3, Condition("folder1", "empty", None), id="folder-empty"),
        pytest.param(3, Condition("folder1", "not_empty", None), id="folder-not-empty"),
        pytest.param(4, Condition("album", "in", USER_ID), id="album-in"),
        pytest.param(4, Condition("album", "not_in", USER_ID), id="album-not-in"),
    ],
)
def test_validate_accepts_every_operator_with_its_value_form(
    category_index: int, condition: Condition
) -> None:
    """Every v1 operator must accept its independently specified scalar form.

    Args:
        category_index: Fixed category that owns the operator.
        condition: Valid operator and representative boundary value.
    """
    assert _condition_query(category_index, condition).validate() == []


@pytest.mark.parametrize(
    ("category_index", "condition"),
    [
        pytest.param(0, Condition("taken", "after", "2024-01-01"), id="date-in-media"),
        pytest.param(1, Condition("country", "eq", "Korea"), id="place-in-date"),
        pytest.param(2, Condition("folder1", "eq", "Trip"), id="folder-in-place"),
        pytest.param(3, Condition("city", "eq", "Seoul"), id="place-in-folder"),
        pytest.param(4, Condition("media_type", "is", "image"), id="media-in-album"),
        pytest.param(2, Condition("planet", "eq", "Earth"), id="unknown-everywhere"),
        pytest.param(2, Condition("rep_date", "eq", "Seoul"), id="rep-date-in-place"),
        pytest.param(1, Condition("repdate", "after", "2024-01-01"), id="misspelt-rep-date"),
        pytest.param(1, Condition("Rep_date", "after", "2024-01-01"), id="rep-date-wrong-case"),
    ],
)
def test_validate_rejects_unknown_and_cross_category_fields(
    category_index: int, condition: Condition
) -> None:
    """A known field in the wrong row is as invalid as an entirely unknown field.

    Args:
        category_index: Fixed category receiving the wrong field.
        condition: Condition with the wrong field.
    """
    assert _condition_query(category_index, condition).validate() == [
        ValidationError(ValidationLocation(category_index, 0, "field"), "unknown_field")
    ]


@pytest.mark.parametrize(
    ("category_index", "condition"),
    [
        pytest.param(0, Condition("media_type", "eq", "image"), id="media"),
        pytest.param(1, Condition("taken", "eq", "2024-01-01"), id="date"),
        pytest.param(1, Condition("rep_date", "contains", "2024"), id="rep-date"),
        pytest.param(2, Condition("country", "before", "Korea"), id="place"),
        pytest.param(3, Condition("folder1", "within_days", 7), id="folder"),
        pytest.param(4, Condition("album", "contains", USER_ID), id="album"),
    ],
)
def test_validate_rejects_an_operator_that_does_not_fit_the_field(
    category_index: int, condition: Condition
) -> None:
    """An operator borrowed from another field family must focus the operator control.

    Args:
        category_index: Fixed category receiving the wrong operator.
        condition: Condition with a valid field and mismatched operator.
    """
    assert _condition_query(category_index, condition).validate() == [
        ValidationError(ValidationLocation(category_index, 0, "op"), "unknown_op")
    ]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("photo", id="unknown-string"),
        pytest.param("Image", id="case-sensitive"),
        pytest.param(" image ", id="whitespace-not-stripped"),
        pytest.param(1, id="integer"),
        pytest.param(True, id="bool"),
        pytest.param(None, id="null"),
    ],
)
def test_validate_rejects_a_media_type_other_than_exact_image_or_video(value: object) -> None:
    """Media type must be one of the two exact strings and never a coerced scalar.

    Args:
        value: Invalid media type scalar.
    """
    query = _condition_query(0, Condition("media_type", "is", value))

    assert query.validate() == [ValidationError(ValidationLocation(0, 0, "value"), "bad_value")]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("2024-02-30", id="not-a-calendar-date"),
        pytest.param("2024-1-1", id="not-zero-padded"),
        pytest.param("２０２４-01-01", id="full-width-digits"),
        pytest.param("2024-01-01T00:00:00", id="datetime"),
        pytest.param(" 2024-01-01 ", id="outer-space"),
        pytest.param(20240101, id="integer"),
        pytest.param(True, id="bool"),
        pytest.param(None, id="null"),
    ],
)
@pytest.mark.parametrize("field", ["taken", "rep_date"])
def test_validate_rejects_a_non_ascii_exact_or_impossible_calendar_date(
    field: str, value: object
) -> None:
    """Date parsing must enforce ASCII YYYY-MM-DD and real calendar days on Python 3.8.

    Args:
        field: The date field; the representative date takes the same values (T236).
        value: Invalid date scalar or spelling.
    """
    query = _condition_query(1, Condition(field, "before", value))

    assert query.validate() == [ValidationError(ValidationLocation(1, 0, "value"), "bad_value")]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(0, id="zero"),
        pytest.param(36501, id="max-plus-one"),
        pytest.param(-1, id="negative"),
        pytest.param(True, id="bool"),
        pytest.param(1.0, id="float"),
        pytest.param("1", id="string"),
        pytest.param(None, id="null"),
    ],
)
@pytest.mark.parametrize("field", ["taken", "rep_date"])
def test_validate_rejects_within_days_outside_integer_one_to_36500(
    field: str, value: object
) -> None:
    """Within-days must reject both numeric boundaries outside the range and non-integers.

    Args:
        field: The date field; the representative date takes the same values (T236).
        value: Invalid within-days scalar.
    """
    query = _condition_query(1, Condition(field, "within_days", value))

    assert query.validate() == [ValidationError(ValidationLocation(1, 0, "value"), "bad_value")]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param(" \t ", id="whitespace-only"),
        pytest.param("a" * 101, id="stripped-101"),
        pytest.param(" " + "a" * 101 + " ", id="padded-stripped-101"),
        pytest.param(1, id="integer"),
        pytest.param(True, id="bool"),
        pytest.param(None, id="null"),
    ],
)
def test_validate_rejects_text_outside_stripped_length_one_to_100(value: object) -> None:
    """Text operators must reject blank, overlong, and non-string values.

    Args:
        value: Invalid text comparison scalar.
    """
    query = _condition_query(2, Condition("city", "contains", value))

    assert query.validate() == [ValidationError(ValidationLocation(2, 0, "value"), "bad_value")]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("a", id="one"),
        pytest.param("a" * 100, id="one-hundred"),
        pytest.param("대한민국", id="korean"),
        pytest.param("  대한민국  ", id="padded-korean-retained"),
        pytest.param(" " + "a" * 100, id="leading-padded-one-hundred"),
        pytest.param("a" * 100 + "\t", id="trailing-padded-one-hundred"),
        pytest.param("  " + "가" * 100 + "  ", id="both-padded-korean-one-hundred"),
    ],
)
def test_validate_accepts_text_boundaries_and_does_not_modify_padded_korean(
    value: str,
) -> None:
    """Text length uses stripping only for counting; the stored Unicode value stays unchanged.

    Args:
        value: Valid boundary, Korean, or padded Korean text.
    """
    condition = Condition("city", "contains", value)
    query = _condition_query(2, condition)

    assert query.validate() == []
    assert query.categories[2].conditions[0].value == value


@pytest.mark.parametrize(
    ("category_index", "condition"),
    [
        pytest.param(1, Condition("taken", "empty", ""), id="date-empty-string"),
        pytest.param(1, Condition("taken", "not_empty", 0), id="date-not-empty-zero"),
        pytest.param(1, Condition("rep_date", "empty", ""), id="rep-date-empty-string"),
        pytest.param(1, Condition("rep_date", "not_empty", 0), id="rep-date-not-empty-zero"),
        pytest.param(2, Condition("country", "empty", ""), id="place-empty-string"),
        pytest.param(3, Condition("folder1", "not_empty", False), id="folder-not-empty-bool"),
    ],
)
def test_validate_requires_null_for_empty_operators(
    category_index: int, condition: Condition
) -> None:
    """Empty and not-empty carry no value, even when another scalar looks empty.

    Args:
        category_index: Fixed category receiving the condition.
        condition: Empty operator with a non-null scalar.
    """
    assert _condition_query(category_index, condition).validate() == [
        ValidationError(ValidationLocation(category_index, 0, "value"), "bad_value")
    ]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("system.recent", id="system-id"),
        pytest.param("123E4567-E89B-12D3-A456-426614174000", id="uppercase-uuid"),
        pytest.param("123e4567e89b12d3a456426614174000", id="unhyphenated"),
        pytest.param("", id="empty"),
        pytest.param(7, id="integer"),
        pytest.param(True, id="bool"),
        pytest.param(None, id="null"),
    ],
)
def test_validate_requires_a_lowercase_user_album_id(value: object) -> None:
    """Album references reject system IDs, uppercase UUIDs, and non-string scalars.

    Args:
        value: Invalid album reference scalar.
    """
    query = _condition_query(4, Condition("album", "in", value))

    assert query.validate() == [ValidationError(ValidationLocation(4, 0, "value"), "bad_value")]


@pytest.mark.parametrize(
    ("field", "direction"),
    [
        pytest.param("file_name", "asc", id="file-name-asc"),
        pytest.param("file_name", "desc", id="file-name-desc"),
        pytest.param("path", "asc", id="path-asc"),
        pytest.param("path", "desc", id="path-desc"),
        pytest.param("rep_date", "asc", id="date-asc"),
        pytest.param("rep_date", "desc", id="date-desc"),
        pytest.param("added_at", "asc", id="added-asc"),
        pytest.param("added_at", "desc", id="added-desc"),
        pytest.param("taken_at", "asc", id="taken-asc"),
        pytest.param("taken_at", "desc", id="taken-desc"),
        pytest.param("random", None, id="random-null"),
    ],
)
def test_validate_accepts_every_sort_field_and_direction(field: str, direction: str | None) -> None:
    """Each sortable field must accept exactly the directions in contract §5.

    Args:
        field: Allowed sort field.
        direction: Allowed direction or null for random.
    """
    assert _empty_query(Sort(field, direction)).validate() == []


@pytest.mark.parametrize(
    "field", [pytest.param("name", id="unknown"), pytest.param("Taken_at", id="case")]
)
def test_validate_rejects_an_unknown_sort_field(field: str) -> None:
    """An unknown or differently cased sort field must focus the sort-field control.

    Args:
        field: Invalid sort field spelling.
    """
    query = _empty_query(Sort(field, "asc"))

    assert query.validate() == [
        ValidationError(ValidationLocation(None, None, "sort_field"), "unknown_field")
    ]


@pytest.mark.parametrize(
    ("field", "direction"),
    [
        pytest.param("taken_at", None, id="ordered-null"),
        pytest.param("taken_at", "up", id="ordered-unknown"),
        pytest.param("taken_at", "ASC", id="ordered-case"),
        pytest.param("random", "asc", id="random-asc"),
        pytest.param("random", "desc", id="random-desc"),
        pytest.param("random", 0, id="random-integer"),
        pytest.param("path", True, id="ordered-bool"),
    ],
)
def test_validate_rejects_a_direction_that_does_not_fit_the_sort_field(
    field: str, direction: object
) -> None:
    """Ordered sorts need asc/desc and random needs null, without scalar coercion.

    Args:
        field: A known ordered or random field.
        direction: Direction invalid for that field.
    """
    query = _empty_query(Sort(field, cast(Optional[str], direction)))

    assert query.validate() == [
        ValidationError(ValidationLocation(None, None, "sort_direction"), "bad_direction")
    ]


@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(None, id="unlimited"),
        pytest.param(1, id="one"),
        pytest.param(10000, id="ten-thousand"),
    ],
)
def test_validate_accepts_limit_boundaries(limit: int | None) -> None:
    """The count limit is optional and inclusive from one through 10,000.

    Args:
        limit: Allowed limit boundary or null.
    """
    assert _empty_query(limit=limit).validate() == []


@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(0, id="zero"),
        pytest.param(10001, id="max-plus-one"),
        pytest.param(-1, id="negative"),
        pytest.param(True, id="bool"),
        pytest.param(1.0, id="float"),
        pytest.param("1", id="string"),
    ],
)
def test_validate_rejects_limit_outside_integer_one_to_10000(limit: object) -> None:
    """The limit must reject both outside boundaries and non-integer scalar lookalikes.

    Args:
        limit: Invalid limit scalar.
    """
    query = _empty_query(limit=cast(Optional[int], limit))

    assert query.validate() == [
        ValidationError(ValidationLocation(None, None, "limit"), "bad_limit")
    ]


def test_from_json_retains_invalid_scalars_and_validate_reports_all_in_control_order() -> None:
    """Semantic scalar mistakes survive parsing and all report category, sort, then limit order."""
    data = _example()
    media = _mapping_at(data, ("categories", 0))
    media["open"] = True
    condition = _mapping_at(data, ("categories", 0, "conditions", 0))
    condition["value"] = False
    _mapping_at(data, ("sort",))["direction"] = 7
    data["limit"] = 1.5

    query = SmartQuery.from_json(data)

    assert query.to_json() == data
    assert query.validate() == [
        ValidationError(ValidationLocation(0, None, "open"), "bad_paren_count"),
        ValidationError(ValidationLocation(0, 0, "value"), "bad_value"),
        ValidationError(ValidationLocation(None, None, "sort_direction"), "bad_direction"),
        ValidationError(ValidationLocation(None, None, "limit"), "bad_limit"),
    ]


def test_validate_reports_many_category_condition_sort_and_limit_errors_in_order() -> None:
    """Validation must not stop early and must keep deterministic UI control order."""
    media_conditions = (
        Condition("taken", "after", "2024-01-01"),
        Condition("media_type", "is", "photo"),
    )
    folder_condition = Condition("folder1", "eq", "Trip")
    query = SmartQuery(
        (
            Category("media", "xor", 0, 0, media_conditions),
            Category("date", "and", 0, 0, (Condition("taken", "eq", "2024-01-01"),)),
            Category("place", "and", 0, 0, ()),
            Category("folder", "and", 0, 0, (folder_condition,) * 7),
            Category("album", "and", 0, 0, (Condition("album", "in", "system.recent"),)),
            Category("path", "and", 0, 0, ()),
        ),
        Sort("path", cast(Optional[str], False)),
        0,
    )

    assert query.validate() == [
        ValidationError(ValidationLocation(0, None, "join"), "bad_join"),
        ValidationError(ValidationLocation(0, None, "conditions"), "too_many_conditions"),
        ValidationError(ValidationLocation(0, 0, "field"), "unknown_field"),
        ValidationError(ValidationLocation(0, 1, "value"), "bad_value"),
        ValidationError(ValidationLocation(1, 0, "op"), "unknown_op"),
        ValidationError(ValidationLocation(3, None, "conditions"), "too_many_conditions"),
        ValidationError(ValidationLocation(4, 0, "value"), "bad_value"),
        ValidationError(ValidationLocation(None, None, "sort_direction"), "bad_direction"),
        ValidationError(ValidationLocation(None, None, "limit"), "bad_limit"),
    ]


# --- §7 fixed-data evaluation examples ---------------------------------------------------------


NO_ALBUM = Category("album", "and", 0, 0, ())
NO_PATH = Category("path", "and", 0, 0, ())


def _evaluation_query(
    media: Category,
    date_category: Category,
    place: Category,
    folder: Category,
    album: Category = NO_ALBUM,
) -> SmartQuery:
    """Build a contract evaluation query from the first five categories, ``path`` empty.

    Args:
        media: Media category, ANDed outside the expression.
        date_category: Date category A.
        place: Place category B.
        folder: Folder category C.
        album: Album category D; empty unless given.

    Returns:
        A path-sorted query.
    """
    return SmartQuery(
        (media, date_category, place, folder, album, NO_PATH), Sort("path", "asc"), None
    )


def _contract_categories() -> tuple[Category, Category, Category, Category, Category]:
    """Give the standard examples their media term and their A, B, C, and D terms.

    Returns:
        Media image, date-after (A), country-X (B), folder-Group (C), and in-album (D)
        categories, all joined by ``and`` without brackets.
    """
    return (
        Category("media", "and", 0, 0, (Condition("media_type", "is", "image"),)),
        Category("date", "and", 0, 0, (Condition("taken", "after", "2024-01-01"),)),
        Category("place", "and", 0, 0, (Condition("country", "eq", "X"),)),
        Category("folder", "and", 0, 0, (Condition("last_folder", "eq", "Group"),)),
        Category("album", "and", 0, 0, (Condition("album", "in", USER_ID),)),
    )


def _contract_data(conn: sqlite3.Connection) -> dict[str, list[int]]:
    """Insert fixed records with hand-selected A/B/C/D truth combinations.

    A is taken after 2024-01-01, B country X, C last folder Group, D in album ``USER_ID``:
    alpha.jpg C; beta.mp4 A B; gamma.jpg A C D; delta.mp4 B C; none.jpg A D; epsilon.mp4 D.

    Args:
        conn: A library connection.

    Returns:
        The album targets of D for :func:`_evaluated_keys`.
    """
    root = library_builder.ROOT
    ids = library_builder.add(
        conn,
        library_builder.record(f"{root}/Group/alpha.jpg", taken_at="2023-01-01 00:00:00"),
        library_builder.record(
            f"{root}/Other/beta.mp4", taken_at="2024-02-01 00:00:00", country="X"
        ),
        library_builder.record(f"{root}/Group/gamma.jpg", taken_at="2024-05-10 23:59:59"),
        library_builder.record(
            f"{root}/Group/delta.mp4", taken_at="2023-01-01 00:00:00", country="X"
        ),
        library_builder.record(f"{root}/Other/none.jpg", taken_at="2024-05-10 00:00:00"),
        library_builder.record(f"{root}/Other/epsilon.mp4", taken_at="2023-01-01 00:00:00"),
    )
    members = ("Group/gamma.jpg", "Other/none.jpg", "Other/epsilon.mp4")
    return {USER_ID: [ids[f"{root}/{member}"] for member in members]}


def _evaluated_keys(
    conn: sqlite3.Connection,
    query: SmartQuery,
    targets: dict[str, list[int]] | None = None,
) -> list[str]:
    """Evaluate a standard example and translate its IDs to ordered fixture keys.

    Args:
        conn: A library connection containing the fixed data.
        query: Contract example definition.
        targets: The album targets of ``album`` conditions, if any.

    Returns:
        Matching identity keys in album order.
    """
    ids = smart.smart_ids(
        conn,
        [library_builder.ROOT],
        query,
        targets or {},
        today="2024-05-10",
        rng=random.Random(1),
    )
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(f"SELECT id, identity_key FROM picture WHERE id IN ({marks})", ids)
    keys = {int(picture_id): str(key) for picture_id, key in rows}
    return [keys[picture_id] for picture_id in ids]


NO_MEDIA = Category("media", "and", 0, 0, ())


def test_standard_example_without_brackets_is_left_associative(
    library_db: sqlite3.Connection,
) -> None:
    """``A OR B AND C`` must evaluate as ``(A OR B) AND C``, not as ``A OR (B AND C)``.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    _, date_category, place, folder, _ = _contract_categories()
    query = _evaluation_query(
        NO_MEDIA, date_category, place._replace(join="or"), folder._replace(join="and")
    )

    assert _evaluated_keys(library_db, query) == [
        f"{library_builder.ROOT}/Group/delta.mp4",
        f"{library_builder.ROOT}/Group/gamma.jpg",
    ]


def test_standard_example_single_group_obeys_parentheses(
    library_db: sqlite3.Connection,
) -> None:
    """``A AND (B OR C)`` must evaluate its inner group first.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    _, date_category, place, folder, _ = _contract_categories()
    query = _evaluation_query(
        NO_MEDIA,
        date_category,
        place._replace(join="and", open=1),
        folder._replace(join="or", close=1),
    )

    assert _evaluated_keys(library_db, query) == [
        f"{library_builder.ROOT}/Group/gamma.jpg",
        f"{library_builder.ROOT}/Other/beta.mp4",
    ]


def test_standard_example_nested_group_obeys_inner_parentheses(
    library_db: sqlite3.Connection,
) -> None:
    """``A AND (B OR (C AND D))`` must preserve both nested groups.

    Args:
        library_db: A library connection.
    """
    targets = _contract_data(library_db)
    _, date_category, place, folder, album = _contract_categories()
    query = _evaluation_query(
        NO_MEDIA,
        date_category,
        place._replace(join="and", open=1),
        folder._replace(join="or", open=1),
        album._replace(join="and", close=2),
    )

    assert _evaluated_keys(library_db, query, targets) == [
        f"{library_builder.ROOT}/Group/gamma.jpg",
        f"{library_builder.ROOT}/Other/beta.mp4",
    ]


def test_standard_example_skips_an_empty_middle_category(
    library_db: sqlite3.Connection,
) -> None:
    """An empty B must be skipped and C's join must combine A directly with C.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    _, date_category, place, folder, _ = _contract_categories()
    query = _evaluation_query(
        NO_MEDIA, date_category, place._replace(conditions=()), folder._replace(join="or")
    )

    assert _evaluated_keys(library_db, query) == [
        f"{library_builder.ROOT}/Group/alpha.jpg",
        f"{library_builder.ROOT}/Group/delta.mp4",
        f"{library_builder.ROOT}/Group/gamma.jpg",
        f"{library_builder.ROOT}/Other/beta.mp4",
        f"{library_builder.ROOT}/Other/none.jpg",
    ]


def test_standard_example_ands_media_outside_the_or_of_the_others(
    library_db: sqlite3.Connection,
) -> None:
    """Videos with ``A OR B`` are ``videos AND (A OR B)`` (user decision 2026-12-01).

    ``kappa.jpg`` (an image with country X) would come in as ``(videos AND A) OR B``, and
    gamma/none (images taken after 2024) as ``A OR (B AND videos)``.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    library_builder.add(
        library_db,
        library_builder.record(
            f"{library_builder.ROOT}/Other/kappa.jpg", taken_at="2023-01-01 00:00:00", country="X"
        ),
    )
    media, date_category, place, folder, _ = _contract_categories()
    query = _evaluation_query(
        media._replace(conditions=(Condition("media_type", "is", "video"),)),
        date_category,
        place._replace(join="or"),
        folder._replace(conditions=()),
    )

    assert _evaluated_keys(library_db, query) == [
        f"{library_builder.ROOT}/Group/delta.mp4",
        f"{library_builder.ROOT}/Other/beta.mp4",
    ]


def test_standard_example_old_media_or_date_json_is_media_and_date(
    library_db: sqlite3.Connection,
) -> None:
    """A stored ``media OR date`` (date's join ``or``) selects pictures taken after 2024 only.

    The old reading would add alpha.jpg, an image taken in 2023, and beta.mp4, a video.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    data = _example()
    data["categories"] = [
        {
            "category": "media",
            "join": "and",
            "open": 0,
            "close": 0,
            "conditions": [{"field": "media_type", "op": "is", "value": "image"}],
        },
        {
            "category": "date",
            "join": "or",
            "open": 0,
            "close": 0,
            "conditions": [{"field": "taken", "op": "after", "value": "2024-01-01"}],
        },
        *(
            {"category": name, "join": "and", "open": 0, "close": 0, "conditions": []}
            for name in ("place", "folder", "album", "path")
        ),
    ]
    data["sort"] = {"field": "path", "direction": "asc"}
    query = SmartQuery.from_json(data)

    assert query.validate() == []
    assert _evaluated_keys(library_db, query) == [
        f"{library_builder.ROOT}/Group/gamma.jpg",
        f"{library_builder.ROOT}/Other/none.jpg",
    ]


@pytest.mark.parametrize("with_media", [False, True], ids=["no-conditions", "media-alone"])
def test_definition_without_date_place_folder_or_album_conditions_selects_nothing(
    library_db: sqlite3.Connection, with_media: bool
) -> None:
    """§3 rule 5 as reversed by the user (T227): no conditions, or the media type alone, is empty.

    Args:
        library_db: A library connection.
        with_media: Whether the media category holds its image condition.
    """
    _contract_data(library_db)
    media, date_category, place, folder, _ = _contract_categories()
    query = _evaluation_query(
        media if with_media else media._replace(conditions=()),
        date_category._replace(conditions=()),
        place._replace(conditions=()),
        folder._replace(conditions=()),
    )

    assert _evaluated_keys(library_db, query) == []


def test_standard_example_rejects_bracket_mismatch_before_evaluation() -> None:
    """A close before an open must fail validation and therefore never be saved or evaluated."""
    media, date_category, place, folder, album = _contract_categories()
    query = _evaluation_query(
        media, date_category._replace(close=1), place, folder._replace(open=1), album
    )

    assert query.validate() == [
        ValidationError(ValidationLocation(1, None, "close"), "unbalanced_parens"),
    ]


def test_standard_example_no_value_field_obeys_positive_and_negative_rules(
    library_db: sqlite3.Connection,
) -> None:
    """Country ``ne X`` includes missing values while ``eq X`` excludes them.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    media, date_category, place, folder, _ = _contract_categories()
    base = _evaluation_query(
        media._replace(conditions=()),
        date_category._replace(conditions=()),
        place,
        folder._replace(conditions=()),
    )

    assert _evaluated_keys(library_db, base) == [
        f"{library_builder.ROOT}/Group/delta.mp4",
        f"{library_builder.ROOT}/Other/beta.mp4",
    ]
    negative = base._replace(
        categories=base.categories[:2]
        + (place._replace(conditions=(Condition("country", "ne", "X"),)),)
        + base.categories[3:]
    )
    assert _evaluated_keys(library_db, negative) == [
        f"{library_builder.ROOT}/Group/alpha.jpg",
        f"{library_builder.ROOT}/Group/gamma.jpg",
        f"{library_builder.ROOT}/Other/epsilon.mp4",
        f"{library_builder.ROOT}/Other/none.jpg",
    ]


def test_standard_example_date_boundaries_include_the_day_and_today_only(
    library_db: sqlite3.Connection,
) -> None:
    """After, before, and one-day windows must all include 2024-05-10 itself.

    Args:
        library_db: A library connection.
    """
    _contract_data(library_db)
    media, date_category, place, folder, _ = _contract_categories()
    empty = (
        media._replace(conditions=()),
        date_category,
        place._replace(conditions=()),
        folder._replace(conditions=()),
    )
    expected = [
        f"{library_builder.ROOT}/Group/gamma.jpg",
        f"{library_builder.ROOT}/Other/none.jpg",
    ]

    assert (
        _evaluated_keys(
            library_db,
            _evaluation_query(*empty)._replace(
                categories=(
                    empty[0],
                    empty[1]._replace(
                        conditions=(
                            Condition("taken", "after", "2024-05-10"),
                            Condition("taken", "before", "2024-05-10"),
                        )
                    ),
                    empty[2],
                    empty[3],
                    Category("album", "and", 0, 0, ()),
                )
            ),
        )
        == expected
    )
    assert (
        _evaluated_keys(
            library_db,
            _evaluation_query(
                empty[0],
                empty[1]._replace(conditions=(Condition("taken", "within_days", 1),)),
                empty[2],
                empty[3],
            ),
        )
        == expected
    )


# --- §7 path examples: validation, JSON and storage (evaluation is T261) -------------------------

PATH_UNDER = Condition("items", "under", "/home/user/Pictures/2024")
PATH_IN = Condition("items", "in", "/home/user/Pictures/2024")
PATH_EXAMPLES: dict[str, dict[str, tuple[Condition, ...]]] = {
    "under": {"date": (DATE_AFTER,), "path": (PATH_UNDER,)},
    "in-alone": {"path": (PATH_IN,)},
    "in-with-media": {"media": (Condition("media_type", "is", "video"),), "path": (PATH_IN,)},
}


def _path_example(conditions: Mapping[str, tuple[Condition, ...]]) -> SmartQuery:
    """Build a §7 path example: the given conditions, categories joined by AND.

    Args:
        conditions: The conditions by category name.

    Returns:
        The definition, sorted by taken time ascending, no limit.
    """
    return SmartQuery(
        tuple(Category(name, "and", 0, 0, conditions.get(name, ())) for name in CATEGORY_NAMES),
        DEFAULT_SORT,
        None,
    )


@pytest.mark.parametrize("name", list(PATH_EXAMPLES))
def test_standard_path_example_is_valid_and_round_trips_through_json_and_storage(
    library_db: sqlite3.Connection, name: str
) -> None:
    """``path under`` with a date, ``in`` alone and ``in`` with a media type are stored as given.

    Args:
        library_db: A library connection.
        name: The example.
    """
    query = _path_example(PATH_EXAMPLES[name])
    public_id = library_builder.smart_album(library_db, f"경로 {name}", query)
    (album_id,) = library_db.execute(
        "SELECT id FROM album WHERE public_id = ?", (public_id,)
    ).fetchone()

    assert query.validate() == []
    assert SmartQuery.from_json(json.loads(json.dumps(query.to_json()))) == query
    assert smart.load_smart(library_db, int(album_id)) == query


@pytest.mark.parametrize(
    ("conditions", "row"),
    [
        pytest.param(
            {"place": (Condition("country", "eq", "X"),), "path": (PATH_IN,)}, 0, id="place"
        ),
        pytest.param({"path": (PATH_UNDER, PATH_IN)}, 1, id="another-path-row"),
    ],
)
def test_standard_path_example_in_mixed_is_rejected_at_the_in_row(
    conditions: dict[str, tuple[Condition, ...]], row: int
) -> None:
    """``in`` beside another category's condition or another path row is ``path_in_not_alone``.

    Args:
        conditions: The conditions by category name.
        row: The position of the ``in`` row.
    """
    assert _path_example(conditions).validate() == [
        ValidationError(ValidationLocation(5, row, "op"), "path_in_not_alone")
    ]
