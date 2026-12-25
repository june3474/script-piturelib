"""Tests for the smart-album ``path`` category in the domain (task T260, smart-album-query v2).

The rules come from ``contracts/smart-album-query.md`` §1, §2 and §3 rule 7 and PRD §7.8: the
sixth category ``path`` (field ``items``, operators ``under`` and ``in``, a folder's identity key
of 1-2000 characters, at most six conditions), the ``in`` condition that must stand alone
(``path_in_not_alone``; a media condition does not count), JSON v2 and the reading of v1, and the
bracket limit of three that every grouping of the five expression categories fits.
Expected values are hand-written literals.
"""

from __future__ import annotations

import itertools
import unicodedata
from typing import Dict, Iterator, List, Sequence, Tuple, Union, cast

import pytest
from picturelib.domain.smart import (
    All,
    Category,
    Combine,
    Condition,
    Expr,
    SmartQuery,
    SmartQueryFormatError,
    Sort,
    Term,
    ValidationError,
    ValidationLocation,
    tidy_parens,
)

NAMES = ("media", "date", "place", "folder", "album", "path")
PATH = 5
MEDIA = Condition("media_type", "is", "video")
DATE = Condition("taken", "after", "2024-01-01")
PLACE = Condition("country", "eq", "Korea")
FOLDER = Condition("folder1", "contains", "Trip")
ALBUM = Condition("album", "in", "123e4567-e89b-12d3-a456-426614174000")
UNDER = Condition("items", "under", "/home/user/Pictures/2024")
IN = Condition("items", "in", "/home/user/Pictures/2024")
DEFAULT_SORT = Sort("taken_at", "asc")


def _query(
    conditions: dict[str, Sequence[Condition]],
    sort: Sort = DEFAULT_SORT,
    limit: int | None = None,
) -> SmartQuery:
    """Build a six-category definition joined by AND, without brackets.

    Args:
        conditions: The conditions of each category that has any, by category name.
        sort: The sort order.
        limit: The limit.

    Returns:
        The definition.
    """
    return SmartQuery(
        tuple(Category(name, "and", 0, 0, tuple(conditions.get(name, ()))) for name in NAMES),
        sort,
        limit,
    )


def _error(category: int | None, condition: int | None, part: str, code: str) -> ValidationError:
    """Build one expected validation error.

    Args:
        category: The category position.
        condition: The condition position.
        part: The control part.
        code: The error code.

    Returns:
        The error.
    """
    return ValidationError(ValidationLocation(category, condition, part), code)


# --- field, operators, value ---------------------------------------------------------------------


@pytest.mark.parametrize("op", ["under", "in"])
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("/home/user/Pictures/2024", id="local"),
        pytest.param("smb://nas/photos/2024", id="smb"),
        pytest.param("C:/Photos", id="windows"),
        pytest.param("/사진/여행 2024", id="korean"),
        pytest.param("/写真/旅行", id="japanese-chinese"),
        pytest.param("/a/" + "x" * 1997, id="2000-characters"),
    ],
)
def test_validate_accepts_a_folder_identity_key_for_each_operator(op: str, value: str) -> None:
    """``under`` and ``in`` take a folder's identity key of up to 2000 characters, CJK included.

    Args:
        op: The operator.
        value: The folder's identity key.
    """
    assert _query({"path": [Condition("items", op, value)]}).validate() == []


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="blank"),
        pytest.param(None, id="null"),
        pytest.param(5, id="integer"),
        pytest.param("/a/" + "x" * 1998, id="2001-characters"),
        pytest.param("smb://user:secret@nas/photos", id="credentials"),
        pytest.param("smb://user@nas/photos", id="user-only"),
        pytest.param("/home/user/Pictures/", id="trailing-separator"),
        pytest.param("/home//user", id="double-separator"),
        pytest.param("SMB://NAS/photos", id="upper-case-scheme-and-host"),
        pytest.param(unicodedata.normalize("NFD", "/사진"), id="nfd"),
    ],
)
def test_validate_rejects_a_value_that_is_no_folder_identity_key(value: object) -> None:
    """Too short or long, credentials, or any form ``identity_key`` would change is ``bad_value``.

    Args:
        value: The candidate value.
    """
    query = _query({"path": [Condition("items", "under", value)]})

    assert query.validate() == [_error(PATH, 0, "value", "bad_value")]


@pytest.mark.parametrize("field", ["path", "folder1", "Items"])
def test_validate_rejects_a_path_field_other_than_items(field: str) -> None:
    """The one field of ``path`` is ``items``.

    Args:
        field: A field that is not ``items``.
    """
    query = _query({"path": [Condition(field, "under", "/a")]})

    assert query.validate() == [_error(PATH, 0, "field", "unknown_field")]


@pytest.mark.parametrize("op", ["not_under", "eq", "not_in", "Under"])
def test_validate_rejects_a_path_operator_other_than_under_and_in(op: str) -> None:
    """There is no negative path operator (PRD §7.8).

    Args:
        op: An operator that is neither ``under`` nor ``in``.
    """
    query = _query({"path": [Condition("items", op, "/a")]})

    assert query.validate() == [_error(PATH, 0, "op", "unknown_op")]


def test_validate_rejects_items_outside_the_path_category() -> None:
    """``items`` is no folder field."""
    query = _query({"folder": [Condition("items", "under", "/a")]})

    assert query.validate() == [_error(3, 0, "field", "unknown_field")]


def test_validate_accepts_six_path_conditions_and_rejects_seven() -> None:
    """A category holds at most six path rows, as the folder category."""
    six = [Condition("items", "under", f"/a/{n}", "or") for n in range(6)]
    seven = [*six, Condition("items", "under", "/a/7", "or")]

    assert _query({"path": six}).validate() == []
    assert _query({"path": seven}).validate() == [
        _error(PATH, None, "conditions", "too_many_conditions")
    ]


# --- in: the only condition (rule 7) -------------------------------------------------------------


@pytest.mark.parametrize(
    "conditions",
    [
        pytest.param({"path": [IN]}, id="alone"),
        pytest.param({"media": [MEDIA], "path": [IN]}, id="with-media"),
        pytest.param({"date": [DATE], "path": [UNDER]}, id="under-with-date"),
        pytest.param({"path": [UNDER, Condition("items", "under", "/b", "or")]}, id="two-unders"),
    ],
)
def test_validate_accepts_in_alone_or_with_media_and_under_with_others(
    conditions: dict[str, Sequence[Condition]],
) -> None:
    """``in`` may stand with a media condition only; ``under`` combines with anything.

    Args:
        conditions: The definition's conditions.
    """
    assert _query(conditions).validate() == []


@pytest.mark.parametrize(
    ("other", "condition"),
    [
        pytest.param("date", DATE, id="date"),
        pytest.param("place", PLACE, id="place"),
        pytest.param("folder", FOLDER, id="folder"),
        pytest.param("album", ALBUM, id="album"),
    ],
)
def test_validate_rejects_in_with_a_condition_of_another_category(
    other: str, condition: Condition
) -> None:
    """A date, place, folder or album condition beside ``in`` is ``path_in_not_alone`` at its op.

    Args:
        other: The other category.
        condition: Its condition.
    """
    query = _query({other: [condition], "media": [MEDIA], "path": [IN]})

    assert query.validate() == [_error(PATH, 0, "op", "path_in_not_alone")]


def test_validate_rejects_in_with_another_path_row_at_the_in_row() -> None:
    """Another row of the path category counts too; the error is at the ``in`` row."""
    query = _query({"path": [UNDER, IN]})

    assert query.validate() == [_error(PATH, 1, "op", "path_in_not_alone")]


def test_validate_reports_every_in_row_that_is_not_alone() -> None:
    """Two ``in`` rows exclude each other: each is reported, in row order."""
    query = _query({"path": [IN, Condition("items", "in", "/b")]})

    assert query.validate() == [
        _error(PATH, 0, "op", "path_in_not_alone"),
        _error(PATH, 1, "op", "path_in_not_alone"),
    ]


def test_validate_reports_path_in_not_alone_after_the_path_rows_and_before_the_sort() -> None:
    """The error keeps control order: path row values first, then it, then sort and limit."""
    query = _query(
        {"date": [DATE], "path": [Condition("items", "under", ""), IN]},
        Sort("unknown", "asc"),
        0,
    )

    assert query.validate() == [
        _error(PATH, 0, "value", "bad_value"),
        _error(PATH, 1, "op", "path_in_not_alone"),
        _error(None, None, "sort_field", "unknown_field"),
        _error(None, None, "limit", "bad_limit"),
    ]


# --- the empty definition (rule 5) ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("conditions", "want"),
    [
        pytest.param({"path": [UNDER]}, False, id="under"),
        pytest.param({"path": [IN]}, False, id="in"),
        pytest.param({"media": [MEDIA], "path": [IN]}, False, id="in-with-media"),
        pytest.param({"media": [MEDIA]}, True, id="media-alone"),
        pytest.param({}, True, id="nothing"),
    ],
)
def test_a_path_condition_makes_the_definition_not_empty(
    conditions: dict[str, Sequence[Condition]], want: bool
) -> None:
    """A path condition selects pictures; the media type alone does not.

    Args:
        conditions: The definition's conditions.
        want: Whether the definition is empty.
    """
    assert _query(conditions).is_empty_definition() is want


# --- sort and limit of an in definition ----------------------------------------------------------


@pytest.mark.parametrize(
    "sort", [Sort("random", None), Sort("file_name", "desc")], ids=["random", "file-name-desc"]
)
def test_in_definition_keeps_its_sort_and_loses_its_limit(sort: Sort) -> None:
    """The pictures of an ``in`` album follow its sort; only the limit means nothing beside ``in``.

    Args:
        sort: The definition's sort.
    """
    query = _query({"media": [MEDIA], "path": [IN]}, sort, 25)

    assert query.without_path_in_limit() == _query({"media": [MEDIA], "path": [IN]}, sort)


@pytest.mark.parametrize(
    "conditions",
    [pytest.param({"path": [UNDER]}, id="under"), pytest.param({"date": [DATE]}, id="date")],
)
def test_other_definitions_keep_their_sort_and_limit(
    conditions: dict[str, Sequence[Condition]],
) -> None:
    """Only ``in`` drops a limit.

    Args:
        conditions: The definition's conditions.
    """
    query = _query(conditions, Sort("path", "desc"), 25)

    assert query.without_path_in_limit() == query


# --- JSON v2 and v1 ------------------------------------------------------------------------------


def _category_json(name: str, conditions: list[dict[str, object]]) -> dict[str, object]:
    """Build one category object joined by AND, without brackets.

    Args:
        name: The category name.
        conditions: Its condition objects.

    Returns:
        The JSON object.
    """
    return {"category": name, "join": "and", "open": 0, "close": 0, "conditions": conditions}


def _json(version: object, names: Sequence[str]) -> dict[str, object]:
    """Build a definition object with a date condition and the given categories.

    Args:
        version: The ``version`` value.
        names: The categories, in order.

    Returns:
        The JSON object.
    """
    date: list[dict[str, object]] = [{"field": "taken", "op": "after", "value": "2024-01-01"}]
    return {
        "version": version,
        "categories": [_category_json(n, date if n == "date" else []) for n in names],
        "sort": {"field": "taken_at", "direction": "asc"},
        "limit": None,
    }


def test_version_1_definition_reads_with_an_empty_path_category_appended() -> None:
    """A v1 definition (five categories) is the same definition with ``path`` empty."""
    query = SmartQuery.from_json(_json(1, NAMES[:5]))

    assert query == _query({"date": [DATE]})
    assert query.validate() == []


def test_version_1_definition_is_written_as_version_2_with_six_categories() -> None:
    """Writing is always v2: the empty ``path`` category is written too."""
    assert SmartQuery.from_json(_json(1, NAMES[:5])).to_json() == _json(2, NAMES)


def test_path_condition_round_trips_through_json_v2() -> None:
    """A v2 definition with a path condition reads and writes back unchanged, CJK included."""
    data = _json(2, NAMES)
    path = cast(List[Dict[str, object]], data["categories"])[PATH]
    path["conditions"] = [{"field": "items", "op": "under", "value": "/사진/旅行/写真"}]

    query = SmartQuery.from_json(data)

    assert query.categories[PATH].conditions == (Condition("items", "under", "/사진/旅行/写真"),)
    assert query.to_json() == data


@pytest.mark.parametrize(
    ("version", "names"),
    [
        pytest.param(1, NAMES, id="v1-with-six"),
        pytest.param(2, NAMES[:5], id="v2-with-five"),
        pytest.param(3, NAMES, id="v3"),
        pytest.param(0, NAMES[:5], id="v0"),
    ],
)
def test_from_json_rejects_a_category_count_that_does_not_fit_the_version(
    version: int, names: Sequence[str]
) -> None:
    """v1 has five categories, v2 six; any other version is unknown.

    Args:
        version: The ``version`` value.
        names: The categories given.
    """
    with pytest.raises(SmartQueryFormatError):
        SmartQuery.from_json(_json(version, names))


def test_validate_requires_path_as_the_sixth_category() -> None:
    """Five categories, or ``path`` elsewhere, break the fixed v2 order."""
    five = _query({})._replace(categories=_query({}).categories[:5])
    swapped = _query({})._replace(
        categories=tuple(Category(n, "and", 0, 0, ()) for n in (*NAMES[:4], "path", "album"))
    )

    assert five.validate() == [_error(None, None, "structure", "wrong_category_count")]
    assert swapped.validate() == [
        _error(4, None, "category", "wrong_category"),
        _error(5, None, "category", "wrong_category"),
    ]


# --- brackets ------------------------------------------------------------------------------------


def test_path_joins_the_expression_with_its_join_and_brackets() -> None:
    """``date AND (album OR path)``: path takes the join and the closing bracket."""
    categories = (
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 1, 0, (ALBUM,)),
        Category("path", "or", 0, 1, (UNDER,)),
    )
    query = SmartQuery(categories, DEFAULT_SORT, None)

    assert query.validate() == []
    assert query.build_expr() == Combine(
        "and",
        Term("date", (DATE,)),
        Combine("or", Term("album", (ALBUM,)), Term("path", (UNDER,))),
    )


def test_tidy_parens_treats_an_emptied_path_category_like_the_others() -> None:
    """``date AND (album OR path)`` with path emptied is ``date AND album``."""
    categories = (
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 1, 0, (ALBUM,)),
        Category("path", "or", 0, 1, ()),
    )

    cleaned = tidy_parens(categories)

    assert [(c.open, c.close) for c in cleaned] == [(0, 0)] * 6


def test_path_closing_bracket_is_balanced_against_the_others() -> None:
    """A path close without an open is ``unbalanced_parens`` at the path close."""
    query = _query({"date": [DATE], "path": [UNDER]})
    categories = list(query.categories)
    categories[PATH] = categories[PATH]._replace(close=1)

    assert query._replace(categories=tuple(categories)).validate() == [
        _error(PATH, None, "close", "unbalanced_parens")
    ]


# A grouping: a category name, or (operator, left, right).
Tree = Union[str, Tuple[str, "Tree", "Tree"]]


def _trees(leaves: Sequence[str]) -> Iterator[Tree]:
    """Give every binary AND/OR tree over the leaves, in their order.

    Args:
        leaves: The category names, in query order.

    Yields:
        Each tree once: every split point, every operator, every subtree on both sides.
    """
    if len(leaves) == 1:
        yield leaves[0]
        return
    for split in range(1, len(leaves)):
        for left in _trees(leaves[:split]):
            for right in _trees(leaves[split:]):
                for op in ("and", "or"):
                    yield (op, left, right)


def _leftmost(tree: Tree) -> str:
    """Give the first leaf of a tree.

    Args:
        tree: The tree.

    Returns:
        Its leftmost category.
    """
    return tree if isinstance(tree, str) else _leftmost(tree[1])


def _rightmost(tree: Tree) -> str:
    """Give the last leaf of a tree.

    Args:
        tree: The tree.

    Returns:
        Its rightmost category.
    """
    return tree if isinstance(tree, str) else _rightmost(tree[2])


def _brackets(tree: Tree, opens: dict[str, int], closes: dict[str, int]) -> None:
    """Count the brackets a left-to-right reading needs: one pair around each right subtree.

    AND and OR have equal precedence and group from the left, so a left subtree needs none; a
    right subtree that is not a single category needs one pair around it.

    Args:
        tree: The tree.
        opens: Open brackets by category, updated.
        closes: Close brackets by category, updated.
    """
    if isinstance(tree, str):
        return
    _, left, right = tree
    if not isinstance(right, str):
        opens[_leftmost(right)] += 1
        closes[_rightmost(right)] += 1
    _brackets(left, opens, closes)
    _brackets(right, opens, closes)


def _joins(tree: Tree) -> list[str]:
    """Give the operators between the leaves, left to right.

    Args:
        tree: The tree.

    Returns:
        One operator per gap between neighbouring categories.
    """
    if isinstance(tree, str):
        return []
    return [*_joins(tree[1]), tree[0], *_joins(tree[2])]


def _truth(tree: Tree | Expr, values: dict[str, bool]) -> bool:
    """Evaluate a grouping or a domain expression for given category truth values.

    Args:
        tree: A test tree, or a ``Term``/``Combine`` of the domain.
        values: The truth value of each category's term.

    Returns:
        The result, AND and OR as usual.
    """
    if isinstance(tree, str):
        return values[tree]
    if isinstance(tree, Term):
        return values[tree.category]
    if isinstance(tree, All):
        raise AssertionError(tree)
    if isinstance(tree, Combine):
        parts: tuple[str, Tree | Expr, Tree | Expr] = (tree.op, tree.left, tree.right)
    else:
        parts = tree
    op, left, right = parts
    if op == "and":
        return _truth(left, values) and _truth(right, values)
    return _truth(left, values) or _truth(right, values)


def _query_for(tree: Tree, leaves: Sequence[str]) -> SmartQuery:
    """Build the definition that writes a grouping with joins and bracket counts.

    Args:
        tree: The grouping.
        leaves: Its categories, in query order.

    Returns:
        Six categories: one AND-free condition in each leaf, the others empty.
    """
    opens = {name: 0 for name in NAMES}
    closes = {name: 0 for name in NAMES}
    _brackets(tree, opens, closes)
    joins = dict(zip(leaves[1:], _joins(tree)))
    condition = {"date": DATE, "place": PLACE, "folder": FOLDER, "album": ALBUM, "path": UNDER}
    return SmartQuery(
        tuple(
            Category(
                name,
                joins.get(name, "and"),
                opens[name],
                closes[name],
                (condition[name],) if name in leaves else (),
            )
            for name in NAMES
        ),
        DEFAULT_SORT,
        None,
    )


def test_every_grouping_of_the_five_expression_categories_fits_three_brackets() -> None:
    """Every AND/OR grouping of any of date, place, folder, album and path is expressible.

    All 529 trees over every non-empty subset of the five categories (224 for all five) are
    written as a definition with at most three brackets per category, pass validation, and
    evaluate like the tree for each of the 32 truth assignments.
    """
    expression = NAMES[1:]
    checked = 0
    for size in range(1, 6):
        for leaves in itertools.combinations(expression, size):
            for tree in _trees(leaves):
                query = _query_for(tree, leaves)
                assert all(0 <= c.open <= 3 and 0 <= c.close <= 3 for c in query.categories)
                assert query.validate() == [], tree
                built = query.build_expr()
                assert not isinstance(built, All)
                for bits in itertools.product((False, True), repeat=5):
                    values = dict(zip(expression, bits))
                    assert _truth(built, values) == _truth(tree, values), tree
                checked += 1
    assert checked == 529


def test_the_right_nested_grouping_of_five_needs_all_three_closing_brackets() -> None:
    """``date AND (place AND (folder AND (album AND path)))``: path closes three groups."""
    tree: Tree = ("and", "date", ("and", "place", ("and", "folder", ("and", "album", "path"))))

    query = _query_for(tree, NAMES[1:])

    assert [(c.open, c.close) for c in query.categories] == [
        (0, 0),
        (0, 0),
        (1, 0),
        (1, 0),
        (1, 0),
        (0, 3),
    ]
