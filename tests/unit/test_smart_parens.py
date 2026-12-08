"""Tests for smart-album parenthesis cleanup after referenced conditions disappear."""

from __future__ import annotations

from picturelib.domain import smart
from picturelib.domain.smart import Category, Condition, tidy_parens

CONDITION = Condition("country", "eq", "한국")


def _category(name: str, open_count: int, close_count: int, *, empty: bool = False) -> Category:
    """Build one category whose non-parenthesis fields reveal accidental changes.

    Args:
        name: Category name used as a stable marker.
        open_count: Stored opening-parenthesis count.
        close_count: Stored closing-parenthesis count.
        empty: Whether the category has no remaining condition.

    Returns:
        A category with an ``or`` join and a Korean value when non-empty.
    """
    return Category(name, "or", open_count, close_count, () if empty else (CONDITION,))


def test_tidy_parens_is_available_to_the_storage_cleanup() -> None:
    """The storage layer cannot clean cascaded conditions if the pure helper is absent."""
    assert hasattr(smart, "tidy_parens")


def test_tidy_parens_clears_both_counts_on_each_empty_category() -> None:
    """Several adjacent empty categories must not retain either kind of bracket."""
    categories = (
        _category("media", 0, 0),
        _category("date", 2, 1, empty=True),
        _category("place", 1, 2, empty=True),
        _category("folder", 0, 0),
    )

    assert tidy_parens(categories) == (
        categories[0],
        categories[1]._replace(open=0, close=0),
        categories[2]._replace(open=0, close=0),
        categories[3],
    )


def test_tidy_parens_drops_only_closes_without_matching_opens() -> None:
    """A close at the top and an excess later close must be removed while matched closes stay."""
    categories = (
        _category("date", 0, 1),
        _category("place", 2, 1),
        _category("folder", 0, 2),
    )

    assert tidy_parens(categories) == (
        categories[0]._replace(close=0),
        categories[1],
        categories[2]._replace(close=1),
    )


def test_tidy_parens_drops_unmatched_opens_from_bottom_categories_first() -> None:
    """Leftover opens must be removed nearest the bottom before earlier opens are touched."""
    categories = (
        _category("date", 2, 0),
        _category("place", 1, 1),
        _category("folder", 2, 1),
    )

    assert tidy_parens(categories) == (
        categories[0]._replace(open=0),
        categories[1],
        categories[2]._replace(open=1),
    )


def test_tidy_parens_applies_the_data_model_deleted_last_term_example() -> None:
    """Deleting C from ``A AND (B OR C)`` must leave unbracketed ``A AND B``."""
    categories = (
        _category("date", 0, 0),
        _category("place", 1, 0),
        _category("folder", 0, 1, empty=True),
    )

    assert tidy_parens(categories) == (
        categories[0],
        categories[1]._replace(open=0),
        categories[2]._replace(close=0),
    )


def test_tidy_parens_leaves_a_valid_input_identical_and_is_idempotent() -> None:
    """Cleanup must not drift a valid definition or change joins, conditions, or names."""
    categories = (
        _category("media", 0, 0),
        _category("date", 1, 0),
        _category("place", 1, 0),
        _category("folder", 0, 2),
        _category("album", 0, 0, empty=True),
    )

    first = tidy_parens(categories)

    assert first == categories
    assert tidy_parens(first) == categories


def test_tidy_parens_zeroes_media_brackets_and_balances_without_them() -> None:
    """Media is outside the brackets: its stray open must not keep the date close alive."""
    categories = (
        _category("media", 1, 0),
        _category("date", 0, 1),
        _category("place", 1, 0),
        _category("folder", 0, 1),
    )

    assert tidy_parens(categories) == (
        categories[0]._replace(open=0),
        categories[1]._replace(close=0),
        categories[2],
        categories[3],
    )
