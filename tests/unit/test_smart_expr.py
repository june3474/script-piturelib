"""Tests for smart-album category tokens and expression trees (task T113).

The rules come from ``contracts/smart-album-query.md`` §3. Expected token streams and trees
are hand-written so the tests do not repeat the production parser.
"""

from __future__ import annotations

from typing import cast

import pytest
from picturelib.domain.smart import (
    All,
    Category,
    Combine,
    Condition,
    SmartQuery,
    Sort,
    Term,
    ValidationError,
    ValidationLocation,
    tokens,
)

MEDIA = Condition("media_type", "is", "image")
DATE = Condition("taken", "after", "2024-01-01")
PLACE = Condition("country", "eq", "Korea")
FOLDER = Condition("folder1", "contains", "Trip")
ALBUM = Condition("album", "in", "123e4567-e89b-12d3-a456-426614174000")


def _query(*categories: Category) -> SmartQuery:
    """Build a query whose result ordering is irrelevant to expression tests.

    Args:
        *categories: Categories in query order.

    Returns:
        A smart query with the given categories.
    """
    return SmartQuery(categories, Sort("taken_at", "asc"), None)


def test_tokens_ignore_the_join_of_the_first_category_with_conditions() -> None:
    """A leading empty category cannot make the first real term start with an operator."""
    condition = Condition("taken", "after", "2024-01-01")
    query = SmartQuery(
        (
            Category("media", "and", 0, 0, ()),
            Category("date", "or", 1, 1, (condition,)),
            Category("place", "and", 0, 0, ()),
            Category("folder", "and", 0, 0, ()),
            Category("album", "and", 0, 0, ()),
            Category("path", "and", 0, 0, ()),
        ),
        Sort("taken_at", "asc"),
        None,
    )

    assert tokens(query) == ("(", Term("date", (condition,)), ")")


def test_tokens_skip_media_and_an_empty_middle_category() -> None:
    """Media is the outer AND, never a token; a category after an empty one keeps its own join."""
    query = _query(
        Category("media", "and", 0, 0, (MEDIA,)),
        Category("date", "or", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "or", 1, 0, (FOLDER,)),
        Category("album", "and", 0, 1, (ALBUM,)),
        Category("path", "and", 0, 0, ()),
    )

    assert tokens(query) == (
        Term("date", (DATE,)),
        "or",
        "(",
        Term("folder", (FOLDER,)),
        "and",
        Term("album", (ALBUM,)),
        ")",
    )


def test_tokens_are_empty_when_every_category_is_empty() -> None:
    """No category conditions must produce no stray joins or parentheses."""
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "or", 0, 0, ()),
        Category("place", "and", 0, 0, ()),
        Category("folder", "or", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert tokens(query) == ()


def test_build_expr_with_no_conditions_is_all() -> None:
    """An empty definition must not become a false or missing expression.

    ``All`` no longer means the library for a smart album (T227): such a definition is empty,
    and the storage layer answers it without compiling ``All``.
    """
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, ()),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == All()


def _only(index: int, condition: Condition | None) -> SmartQuery:
    """Build a query with at most one condition, in the category at ``index``.

    Args:
        index: The category position (0 media, 1 date, 2 place, 3 folder, 4 album, 5 path).
        condition: Its one condition, or ``None`` for a query without conditions.

    Returns:
        The query.
    """
    names = ("media", "date", "place", "folder", "album", "path")
    return _query(
        *(
            Category(name, "and", 0, 0, (condition,) if position == index and condition else ())
            for position, name in enumerate(names)
        )
    )


@pytest.mark.parametrize(
    ("query", "want"),
    [
        pytest.param(_only(0, None), True, id="no-conditions"),
        pytest.param(_only(0, MEDIA), True, id="pictures-only"),
        pytest.param(_only(0, Condition("media_type", "is", "video")), True, id="videos-only"),
        pytest.param(_only(1, DATE), False, id="date"),
        pytest.param(_only(2, PLACE), False, id="place"),
        pytest.param(_only(3, FOLDER), False, id="folder"),
        pytest.param(_only(4, ALBUM), False, id="album"),
        pytest.param(
            _query(
                Category("media", "and", 0, 0, (MEDIA,)),
                Category("date", "and", 0, 0, ()),
                Category("place", "and", 0, 0, ()),
                Category("folder", "or", 0, 0, (FOLDER,)),
                Category("album", "and", 0, 0, ()),
                Category("path", "and", 0, 0, ()),
            ),
            False,
            id="media-and-folder",
        ),
    ],
)
def test_is_empty_definition_needs_a_date_place_folder_or_album_condition(
    query: SmartQuery, want: bool
) -> None:
    """Only a date, place, folder or album condition makes an album select anything (T227).

    Args:
        query: The definition.
        want: Whether it is an empty definition.
    """
    assert query.is_empty_definition() is want


def test_validate_accepts_a_definition_without_conditions() -> None:
    """A stored empty definition must still load: failing validation would mark it damaged."""
    assert _only(0, MEDIA).validate() == []
    assert _only(0, None).validate() == []


def test_term_keeps_conditions_in_definition_order() -> None:
    """Reordering conditions would change stable storage and later SQL parameter order."""
    first = Condition("taken", "after", "2024-01-01")
    second = Condition("added", "before", "2024-12-31")
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "or", 0, 0, (first, second)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Term("date", (first, second))


@pytest.mark.parametrize(
    ("second_join", "third_join", "want"),
    [
        pytest.param(
            "or",
            "and",
            Combine(
                "and",
                Combine("or", Term("date", (DATE,)), Term("place", (PLACE,))),
                Term("folder", (FOLDER,)),
            ),
            id="a-or-b-and-c",
        ),
        pytest.param(
            "and",
            "or",
            Combine(
                "or",
                Combine("and", Term("date", (DATE,)), Term("place", (PLACE,))),
                Term("folder", (FOLDER,)),
            ),
            id="a-and-b-or-c",
        ),
    ],
)
def test_build_expr_gives_and_or_equal_precedence_left_to_right(
    second_join: str, third_join: str, want: Combine
) -> None:
    """Giving AND conventional precedence would build the wrong category expression.

    Args:
        second_join: Operator between A (date) and B (place).
        third_join: Operator between B and C (folder).
        want: The hand-written left-associated tree.
    """
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "or", 0, 0, (DATE,)),
        Category("place", second_join, 0, 0, (PLACE,)),
        Category("folder", third_join, 0, 0, (FOLDER,)),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == want


def test_build_expr_single_parenthesized_group() -> None:
    """The standard A AND (B OR C) group must evaluate before its outer AND."""
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "or", 0, 0, (DATE,)),
        Category("place", "and", 1, 0, (PLACE,)),
        Category("folder", "or", 0, 1, (FOLDER,)),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine(
        "and",
        Term("date", (DATE,)),
        Combine("or", Term("place", (PLACE,)), Term("folder", (FOLDER,))),
    )


def test_build_expr_nested_parenthesized_group() -> None:
    """The standard A AND (B OR (C AND D)) shape must close innermost first."""
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "or", 0, 0, (DATE,)),
        Category("place", "and", 1, 0, (PLACE,)),
        Category("folder", "or", 1, 0, (FOLDER,)),
        Category("album", "and", 0, 2, (ALBUM,)),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine(
        "and",
        Term("date", (DATE,)),
        Combine(
            "or",
            Term("place", (PLACE,)),
            Combine("and", Term("folder", (FOLDER,)), Term("album", (ALBUM,))),
        ),
    )


def test_build_expr_skips_an_empty_category_between_terms() -> None:
    """An empty category must not consume or replace the next non-empty category's join."""
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "or", 0, 0, (FOLDER,)),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine("or", Term("date", (DATE,)), Term("folder", (FOLDER,)))


def test_build_expr_ands_media_outside_the_or_of_the_others() -> None:
    """``media AND (date OR place)``: media never joins the left-to-right chain (2026-12-01)."""
    query = _query(
        Category("media", "and", 0, 0, (MEDIA,)),
        Category("date", "and", 0, 0, (DATE,)),
        Category("place", "or", 0, 0, (PLACE,)),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine(
        "and",
        Term("media", (MEDIA,)),
        Combine("or", Term("date", (DATE,)), Term("place", (PLACE,))),
    )


def test_build_expr_ignores_a_join_stored_after_media() -> None:
    """An old ``media OR date`` definition (date's join ``or``) is now ``media AND date``."""
    query = _query(
        Category("media", "and", 0, 0, (MEDIA,)),
        Category("date", "or", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine("and", Term("media", (MEDIA,)), Term("date", (DATE,)))


def test_build_expr_of_media_alone_is_its_term() -> None:
    """Media without another term is not combined with a missing expression."""
    query = _query(
        Category("media", "and", 0, 0, (MEDIA,)),
        Category("date", "or", 0, 0, ()),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Term("media", (MEDIA,))


def test_build_expr_ignores_media_brackets() -> None:
    """Media brackets (invalid since 2026-12-01) are no tokens, so they cannot unbalance."""
    query = _query(
        Category("media", "and", 1, 0, (MEDIA,)),
        Category("date", "and", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine("and", Term("media", (MEDIA,)), Term("date", (DATE,)))


@pytest.mark.parametrize(
    ("categories", "location"),
    [
        pytest.param(
            (
                Category("media", "and", 0, 0, (MEDIA,)),
                Category("date", "and", 0, 1, (DATE,)),
                Category("place", "and", 1, 0, (PLACE,)),
                Category("folder", "and", 0, 0, ()),
                Category("album", "and", 0, 0, ()),
                Category("path", "and", 0, 0, ()),
            ),
            ValidationLocation(1, None, "close"),
            id="close-before-open-even-when-final-sum-is-zero",
        ),
        pytest.param(
            (
                Category("media", "and", 0, 0, (MEDIA,)),
                Category("date", "and", 1, 0, (DATE,)),
                Category("place", "and", 1, 1, (PLACE,)),
                Category("folder", "and", 0, 0, ()),
                Category("album", "and", 0, 0, ()),
                Category("path", "and", 0, 0, ()),
            ),
            ValidationLocation(1, None, "open"),
            id="open-left-over-is-reported-where-the-earliest-unclosed-open-was-added",
        ),
        pytest.param(
            (
                Category("media", "and", 0, 0, (MEDIA,)),
                Category("date", "and", 0, 0, (DATE,)),
                Category("place", "and", 0, 1, (PLACE,)),
                Category("folder", "and", 0, 0, ()),
                Category("album", "and", 0, 0, ()),
                Category("path", "and", 0, 0, ()),
            ),
            ValidationLocation(2, None, "close"),
            id="final-sum-has-an-extra-close",
        ),
    ],
)
def test_validate_reports_unbalanced_parentheses_at_the_responsible_category(
    categories: tuple[Category, ...], location: ValidationLocation
) -> None:
    """A prefix or final balance error must focus the close or unmatched open that caused it.

    Args:
        categories: Categories containing one form of bracket imbalance.
        location: The exact control that must receive focus.
    """
    query = _query(*categories)

    assert query.validate() == [ValidationError(location, "unbalanced_parens")]


def test_validate_rejects_each_parenthesis_control_on_an_empty_category() -> None:
    """Parentheses on an empty category must not silently affect neighboring terms."""
    query = _query(
        Category("media", "and", 0, 0, (MEDIA,)),
        Category("date", "and", 1, 1, ()),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.validate() == [
        ValidationError(ValidationLocation(1, None, "open"), "empty_category_parens"),
        ValidationError(ValidationLocation(1, None, "close"), "empty_category_parens"),
    ]


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(
            _query(
                Category("media", "and", 0, 0, (MEDIA,)),
                Category("date", "and", 0, 1, (DATE,)),
                Category("place", "and", 0, 0, ()),
                Category("folder", "and", 0, 0, ()),
                Category("album", "and", 0, 0, ()),
                Category("path", "and", 0, 0, ()),
            ),
            id="close-before-open",
        ),
        pytest.param(
            _query(
                Category("media", "and", 0, 0, (MEDIA,)),
                Category("date", "and", 1, 0, (DATE,)),
                Category("place", "and", 0, 0, ()),
                Category("folder", "and", 0, 0, ()),
                Category("album", "and", 0, 0, ()),
                Category("path", "and", 0, 0, ()),
            ),
            id="open-left-over",
        ),
    ],
)
def test_build_expr_raises_for_unbalanced_parentheses(query: SmartQuery) -> None:
    """An unbalanced stream must not produce a plausible but wrong expression.

    Args:
        query: A query with a leading close or trailing open.
    """
    with pytest.raises(ValueError, match="unbalanced parentheses"):
        query.build_expr()


def test_build_expr_ignores_an_invalid_non_integer_parenthesis_count() -> None:
    """Callers validating later must not get an unrelated TypeError from expression building."""
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "and", cast(int, 1.5), 0, (DATE,)),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Term("date", (DATE,))


# --- Per-condition joins inside one category (T234, contract §3 rule 1) -------------------------

DATE_A = Condition("taken", "after", "2024-01-01")
DATE_B = Condition("added", "after", "2024-02-01")
DATE_C = Condition("taken", "before", "2024-12-31")
PLACE_B = Condition("city", "eq", "Seoul")


def _dates(*conditions: Condition) -> SmartQuery:
    """Build a query whose only conditions are the given date conditions.

    Args:
        *conditions: The date category's conditions in order.

    Returns:
        The query.
    """
    return _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, conditions),
        Category("place", "and", 0, 0, ()),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )


def test_build_expr_keeps_one_term_when_every_later_condition_joins_with_and() -> None:
    """The all-AND category stays the single term it always was; the first join is ignored."""
    first = DATE_A._replace(join="or")
    second = DATE_B._replace(join="and")

    assert _dates(first, second).build_expr() == Term("date", (first, second))


def test_build_expr_ors_a_condition_with_the_previous_one() -> None:
    """``A OR B`` in one category must be a union, not the intersection of one AND term."""
    second = DATE_B._replace(join="or")

    assert _dates(DATE_A, second).build_expr() == Combine(
        "or", Term("date", (DATE_A,)), Term("date", (second,))
    )


def test_build_expr_ignores_the_first_condition_join_when_a_later_one_is_or() -> None:
    """A first condition's ``or`` has nothing to its left: it must not start the chain."""
    first = DATE_A._replace(join="or")
    second = DATE_B._replace(join="or")

    assert _dates(first, second).build_expr() == Combine(
        "or", Term("date", (first,)), Term("date", (second,))
    )


@pytest.mark.parametrize(
    ("second_join", "third_join", "want_inner", "want_outer"),
    [
        pytest.param("and", "or", "and", "or", id="a-and-b-or-c"),
        pytest.param("or", "and", "or", "and", id="a-or-b-and-c"),
    ],
)
def test_build_expr_folds_condition_joins_left_to_right_with_equal_precedence(
    second_join: str, third_join: str, want_inner: str, want_outer: str
) -> None:
    """``A AND B OR C`` is ``(A AND B) OR C`` and ``A OR B AND C`` is ``(A OR B) AND C``.

    Args:
        second_join: Join of B.
        third_join: Join of C.
        want_inner: The hand-derived operator of ``(A ? B)``.
        want_outer: The hand-derived operator joining C.
    """
    second = DATE_B._replace(join=second_join)
    third = DATE_C._replace(join=third_join)

    assert _dates(DATE_A, second, third).build_expr() == Combine(
        want_outer,
        Combine(want_inner, Term("date", (DATE_A,)), Term("date", (second,))),
        Term("date", (third,)),
    )


def test_build_expr_combines_a_folded_category_as_one_unit() -> None:
    """``date AND (place1 OR place2)``: the category join must not enter the condition chain."""
    second = PLACE_B._replace(join="or")
    query = _query(
        Category("media", "and", 0, 0, ()),
        Category("date", "and", 0, 0, (DATE,)),
        Category("place", "and", 0, 0, (PLACE, second)),
        Category("folder", "and", 0, 0, ()),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine(
        "and",
        Term("date", (DATE,)),
        Combine("or", Term("place", (PLACE,)), Term("place", (second,))),
    )


def test_build_expr_puts_a_folded_category_inside_its_brackets() -> None:
    """``(date1 OR date2) AND (place OR folder)`` with media ANDed outside it."""
    second = DATE_B._replace(join="or")
    query = _query(
        Category("media", "and", 0, 0, (MEDIA,)),
        Category("date", "and", 0, 0, (DATE_A, second)),
        Category("place", "and", 1, 0, (PLACE,)),
        Category("folder", "or", 0, 1, (FOLDER,)),
        Category("album", "and", 0, 0, ()),
        Category("path", "and", 0, 0, ()),
    )

    assert query.build_expr() == Combine(
        "and",
        Term("media", (MEDIA,)),
        Combine(
            "and",
            Combine("or", Term("date", (DATE_A,)), Term("date", (second,))),
            Combine("or", Term("place", (PLACE,)), Term("folder", (FOLDER,))),
        ),
    )


def test_tokens_keep_a_folded_category_as_one_term_of_its_conditions() -> None:
    """Bracket and join validation see one term per category, whatever its condition joins."""
    second = DATE_B._replace(join="or")

    assert tokens(_dates(DATE_A, second)) == (Term("date", (DATE_A, second)),)
