"""Smart-album query value objects, validation, and expression trees (query format v2).

This module is pure domain logic. It represents already-parsed JSON, validates the query contract,
and turns the category terms into an expression tree for the later storage layer to compile.

The media category is an independent outer AND (user decision 2026-12-01): the result is
``media AND (date, place, folder, album and path by their joins and brackets)``. Its join is
fixed to ``and`` and its bracket counts to 0; the other categories take 0 to 3 brackets each.
Format v2 (2026-12-07) adds the sixth category ``path``; a v1 definition reads with it empty.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, NamedTuple, Optional, Sequence, Union, cast

from . import names, paths

_ROOT_KEYS = ("version", "categories", "sort", "limit")
_CATEGORY_KEYS = ("category", "join", "open", "close", "conditions")
_CONDITION_KEYS = ("field", "op", "value")
_OPTIONAL_CONDITION_KEYS = ("join",)
_SORT_KEYS = ("field", "direction")
_CATEGORY_NAMES = ("media", "date", "place", "folder", "album", "path")
# The categories of each format version; a v1 definition gets an empty ``path`` (2026-12-07).
_VERSION_CATEGORIES = {1: 5, 2: 6}
_VERSION = 2
_FIELDS = {
    "media": ("media_type",),
    "date": ("rep_date", "taken", "added"),
    "place": ("country", "city"),
    "folder": ("folder1", "folder2", "folder3", "folder4", "folder5", "last_folder"),
    "album": ("album",),
    "path": ("items",),
}
_OPS = {
    "media": ("is",),
    "date": ("before", "after", "within_days", "empty", "not_empty"),
    "place": ("eq", "ne", "contains", "not_contains", "starts_with", "empty", "not_empty"),
    "folder": (
        "eq",
        "ne",
        "contains",
        "not_contains",
        "starts_with",
        "empty",
        "not_empty",
    ),
    "album": ("in", "not_in"),
    "path": ("under", "in"),
}
# The most conditions a category holds; the others have no limit here.
_MAX_CONDITIONS = {"media": 1, "folder": 6, "path": 6}
_MAX_PATH = 2000
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
# ``rep_date`` is the representative date (PRD §7.2), which every picture has; the check of
# ``smart_album.sort_field`` (storage/schema.py) must accept the same fields.
_SORT_FIELDS = ("file_name", "path", "rep_date", "added_at", "taken_at", "random")


class SmartQueryFormatError(ValueError):
    """An error in the JSON shape that cannot be represented as a smart query."""


class Condition(NamedTuple):
    """One field/operator/value condition inside a smart-album category.

    ``join`` combines the condition with the result of the category's earlier conditions
    (2026-12-01); the first condition's join is kept but ignored.
    """

    field: str
    op: str
    value: object
    join: str = "and"


class Category(NamedTuple):
    """One of the six ordered smart-album categories and its conditions."""

    category: str
    join: str
    open: int
    close: int
    conditions: tuple[Condition, ...]


class Sort(NamedTuple):
    """The result ordering of a smart query."""

    field: str
    direction: str | None


class ValidationLocation(NamedTuple):
    """The query control to focus for a validation error."""

    category: int | None
    condition: int | None
    part: str


class ValidationError(NamedTuple):
    """A machine-readable smart-query validation problem."""

    location: ValidationLocation
    code: str


class All(NamedTuple):
    """No condition at all: the expression when no category has a condition.

    It does not mean the whole library: a definition without date, place, folder, album or path
    conditions is an empty smart album (T227, :meth:`SmartQuery.is_empty_definition`).
    """


class Term(NamedTuple):
    """The ordered, ANDed conditions of one category."""

    category: str
    conditions: tuple[Condition, ...]


class Combine(NamedTuple):
    """Two expressions combined by an equal-precedence Boolean operator."""

    op: str
    left: Expr
    right: Expr


Expr = Union[All, Term, Combine]
Token = Union[str, Term]


class SmartQuery(NamedTuple):
    """An immutable smart-album query definition in contract format v2."""

    categories: tuple[Category, ...]
    sort: Sort
    limit: int | None

    @classmethod
    def from_json(cls, data: object) -> SmartQuery:
        """Build a query from an already-parsed JSON value.

        A version 1 definition, which has five categories, gets an empty ``path`` category
        appended (2026-12-07).

        Args:
            data: The already-parsed JSON value.

        Returns:
            The represented smart query.

        Raises:
            SmartQueryFormatError: The JSON shape cannot represent a query.
        """
        root = _json_object(data, "$", _ROOT_KEYS)
        version = root["version"]
        if type(version) is not int or version not in _VERSION_CATEGORIES:
            raise SmartQueryFormatError("$.version: expected integer 1 or 2")
        category_values = _json_list(root["categories"], "$.categories")
        if len(category_values) != _VERSION_CATEGORIES[version]:
            raise SmartQueryFormatError(
                f"$.categories: expected {_VERSION_CATEGORIES[version]} objects"
            )
        categories = tuple(
            _parse_category(value, f"$.categories[{index}]")
            for index, value in enumerate(category_values)
        )
        if version == 1:
            categories += (Category("path", "and", 0, 0, ()),)
        sort_value = _json_object(root["sort"], "$.sort", _SORT_KEYS)
        return cls(
            categories,
            Sort(
                _json_string(sort_value["field"], "$.sort.field"),
                cast(
                    Optional[str],
                    _json_scalar(sort_value["direction"], "$.sort.direction"),
                ),
            ),
            cast(Optional[int], _json_scalar(root["limit"], "$.limit")),
        )

    def to_json(self) -> dict[str, object]:
        """Build the JSON-compatible version 2 object for this query.

        Returns:
            Plain dictionaries, lists, and scalar values in contract key order.
        """
        categories: list[object] = []
        for category in self.categories:
            conditions: list[object] = [_condition_json(c) for c in category.conditions]
            categories.append(
                {
                    "category": category.category,
                    "join": category.join,
                    "open": category.open,
                    "close": category.close,
                    "conditions": conditions,
                }
            )
        return {
            "version": _VERSION,
            "categories": categories,
            "sort": {"field": self.sort.field, "direction": self.sort.direction},
            "limit": self.limit,
        }

    def validate(self) -> list[ValidationError]:
        """Report all semantic problems in deterministic control order.

        Returns:
            The query's validation problems, or an empty list when valid.
        """
        errors: list[ValidationError] = []
        if len(self.categories) != len(_CATEGORY_NAMES):
            errors.append(
                ValidationError(ValidationLocation(None, None, "structure"), "wrong_category_count")
            )
        parenthesis_error = _parenthesis_error(self.categories)
        for index, category in enumerate(self.categories):
            expected = _CATEGORY_NAMES[index] if index < len(_CATEGORY_NAMES) else None
            errors.extend(_validate_category_shape(category, index, expected, parenthesis_error))
        errors.extend(_path_in_errors(self.categories))
        errors.extend(_validate_sort(self.sort))
        if self.limit is not None and not _integer_between(self.limit, 1, 10000):
            errors.append(ValidationError(ValidationLocation(None, None, "limit"), "bad_limit"))
        return errors

    def is_empty_definition(self) -> bool:
        """Tell whether the definition selects nothing: an empty smart album (T227).

        Only a date, place, folder, album or path condition selects pictures; the media type
        alone does not (user decision 2026-11-29). Such a definition is still valid: it loads,
        shows nothing and counts 0; saving one is refused.

        Returns:
            True when no category but ``media`` has a condition.
        """
        return not any(
            category.conditions for category in self.categories if category.category != "media"
        )

    def without_path_in_limit(self) -> SmartQuery:
        """Give the definition without the limit an ``in`` path condition leaves unused.

        A limit means nothing beside ``in`` (smart-album-query §3 rule 7), because such an album
        shows a folder's items: it is read and stored as no limit. The sort stays, because it
        orders the album's pictures.

        Returns:
            The definition with no limit if it holds an ``in`` path condition; else the
            definition unchanged.
        """
        if not _path_in_positions(self.categories):
            return self
        return self._replace(limit=None)

    def build_expr(self) -> Expr:
        """Build the contract's expression tree: media AND (date, place, folder, album, path).

        Each category's conditions are first combined by their own joins, left to right; the
        date, place, folder, album and path results then form the left-associative expression
        of their category joins and brackets; a media condition is ANDed outside it, on the left
        (user decisions 2026-12-01).

        Returns:
            The expression tree: the media term alone without other terms, or :class:`All` when
            every category is empty. ``All`` no longer means the library for a smart album:
            check :meth:`is_empty_definition` first.

        Raises:
            ValueError: The parentheses around non-empty categories are unbalanced.
        """
        media = next((c for c in self.categories if _is_media(c) and c.conditions), None)
        stream = tokens(self)
        expression: Expr = All()
        if stream:
            expression, _ = _parse_group(stream, 0, False)
        if media is None:
            return expression
        term = Term(media.category, media.conditions)
        return term if isinstance(expression, All) else Combine("and", term, expression)


def _condition_json(condition: Condition) -> dict[str, object]:
    """Build one condition's JSON object, writing ``join`` only when it is not ``and``.

    Args:
        condition: The condition.

    Returns:
        The object in contract key order; a definition without ``or`` joins exports unchanged.
    """
    result: dict[str, object] = {
        "field": condition.field,
        "op": condition.op,
        "value": condition.value,
    }
    if condition.join != "and":
        result["join"] = condition.join
    return result


def _json_object(
    value: object, path: str, keys: tuple[str, ...], optional: tuple[str, ...] = ()
) -> dict[str, object]:
    """Require one JSON object with exactly the given keys, plus any of the optional ones.

    Args:
        value: Candidate parsed JSON value.
        path: Human-readable JSON path for a format exception.
        keys: The required key set.
        optional: Keys that may also be present.

    Returns:
        The typed JSON object.

    Raises:
        SmartQueryFormatError: The value is not an object or its keys differ.
    """
    if not isinstance(value, dict):
        raise SmartQueryFormatError(f"{path}: expected object")
    result = cast(Dict[object, object], value)
    if set(result) - set(optional) != set(keys):
        raise SmartQueryFormatError(f"{path}: expected keys {', '.join(keys)}")
    return cast(Dict[str, object], result)


def _json_list(value: object, path: str) -> list[object]:
    """Require one parsed JSON array.

    Args:
        value: Candidate parsed JSON value.
        path: Human-readable JSON path for a format exception.

    Returns:
        The typed JSON array.

    Raises:
        SmartQueryFormatError: The value is not an array.
    """
    if not isinstance(value, list):
        raise SmartQueryFormatError(f"{path}: expected array")
    return cast(List[object], value)


def _json_scalar(value: object, path: str) -> object:
    """Require a null, string, integer, float, or Boolean JSON scalar.

    Args:
        value: Candidate parsed JSON value.
        path: Human-readable JSON path for a format exception.

    Returns:
        The scalar unchanged, including its exact Python type.

    Raises:
        SmartQueryFormatError: The value is an array, object, or non-JSON object.
    """
    if value is not None and type(value) not in (str, int, float, bool):
        raise SmartQueryFormatError(f"{path}: expected scalar")
    return value


def _json_string(value: object, path: str) -> str:
    """Require one parsed JSON string.

    Args:
        value: Candidate parsed JSON value.
        path: Human-readable JSON path for a format exception.

    Returns:
        The string.

    Raises:
        SmartQueryFormatError: The value is not a string.
    """
    if not isinstance(value, str):
        raise SmartQueryFormatError(f"{path}: expected string")
    return value


def _parse_condition(value: object, path: str) -> Condition:
    """Parse one condition after checking only its representational shape.

    Args:
        value: Candidate condition object.
        path: Human-readable JSON path for a format exception.

    Returns:
        The condition with its scalar value retained unchanged.

    Raises:
        SmartQueryFormatError: The condition cannot fit the value object.
    """
    condition = _json_object(value, path, _CONDITION_KEYS, _OPTIONAL_CONDITION_KEYS)
    return Condition(
        _json_string(condition["field"], f"{path}.field"),
        _json_string(condition["op"], f"{path}.op"),
        _json_scalar(condition["value"], f"{path}.value"),
        _json_string(condition.get("join", "and"), f"{path}.join"),
    )


def _parse_category(value: object, path: str) -> Category:
    """Parse one category after checking only its representational shape.

    Args:
        value: Candidate category object.
        path: Human-readable JSON path for a format exception.

    Returns:
        The category with tuples for its conditions.

    Raises:
        SmartQueryFormatError: The category cannot fit the value object.
    """
    category = _json_object(value, path, _CATEGORY_KEYS)
    condition_values = _json_list(category["conditions"], f"{path}.conditions")
    conditions = tuple(
        _parse_condition(condition, f"{path}.conditions[{index}]")
        for index, condition in enumerate(condition_values)
    )
    return Category(
        _json_string(category["category"], f"{path}.category"),
        _json_string(category["join"], f"{path}.join"),
        cast(int, _json_scalar(category["open"], f"{path}.open")),
        cast(int, _json_scalar(category["close"], f"{path}.close")),
        conditions,
    )


def _token_count(value: object) -> int:
    """Give a usable token count while leaving invalid scalar reporting to validation.

    Args:
        value: Candidate open or close count.

    Returns:
        A non-negative, non-Boolean integer unchanged, otherwise zero.
    """
    return value if type(value) is int and value >= 0 else 0


def tokens(query: SmartQuery) -> tuple[Token, ...]:
    """Build the contract §3 token stream for the query's non-empty categories but media.

    Media is no token: it is ANDed outside the expression (user decision 2026-12-01).

    Args:
        query: The smart query.

    Returns:
        Parentheses, operators, and category terms in contract order.
    """
    result: list[Token] = []
    for category in query.categories:
        if not category.conditions or _is_media(category):
            continue
        if result:
            result.append(category.join)
        result.extend("(" for _ in range(_token_count(category.open)))
        result.append(Term(category.category, category.conditions))
        result.extend(")" for _ in range(_token_count(category.close)))
    return tuple(result)


def _fold_conditions(term: Term) -> Expr:
    """Combine a category's conditions by their own joins, left to right (contract §3 rule 1).

    Args:
        term: The category term holding all its conditions.

    Returns:
        The term unchanged when every condition after the first joins with ``and``; otherwise
        the left-associative chain of one-condition terms. The first condition's join is ignored.
    """
    first, *rest = term.conditions
    if all(condition.join == "and" for condition in rest):
        return term
    expression: Expr = Term(term.category, (first,))
    for condition in rest:
        expression = Combine(condition.join, expression, Term(term.category, (condition,)))
    return expression


def _parse_group(stream: tuple[Token, ...], start: int, nested: bool) -> tuple[Expr, int]:
    """Parse one left-associative parenthesis group from a token stream.

    Args:
        stream: The complete category token stream.
        start: Index of the first token in this group.
        nested: Whether this group must end at a closing parenthesis.

    Returns:
        The group's expression and the index after its closing parenthesis, or the stream end for
        the outer group.

    Raises:
        ValueError: A close has no open, or the group has no closing parenthesis.
    """
    expression: Expr | None = None
    operator: str | None = None
    index = start
    while index < len(stream):
        token = stream[index]
        index += 1
        if token == ")":
            if not nested or expression is None:
                raise ValueError("unbalanced parentheses")
            return expression, index
        if token == "(":
            value, index = _parse_group(stream, index, True)
        elif isinstance(token, Term):
            value = _fold_conditions(token)
        else:
            operator = token
            continue
        if expression is None:
            expression = value
        else:
            expression = Combine(operator or "", expression, value)
            operator = None
    if nested or expression is None:
        raise ValueError("unbalanced parentheses")
    return expression, index


def _valid_paren_count(value: object) -> bool:
    """Tell whether a value is a non-Boolean integer parenthesis count from zero through three.

    Args:
        value: Candidate count.

    Returns:
        True only for integers in the inclusive contract range.
    """
    return type(value) is int and 0 <= value <= 3


def _is_media(category: Category) -> bool:
    """Tell whether a category is the media category, the outer AND outside the expression.

    Args:
        category: A category.

    Returns:
        True for ``media``, whose join is fixed to ``and`` and whose brackets to 0.
    """
    return category.category == "media"


def _valid_category_count(category: Category, value: object) -> bool:
    """Tell whether a value is an allowed bracket count of a category.

    Args:
        category: The category holding the count.
        value: Candidate open or close count.

    Returns:
        For media only an integer 0; for the others any count from zero through three.
    """
    if _is_media(category):
        return type(value) is int and value == 0
    return _valid_paren_count(value)


def _validate_category_parens(
    category: Category,
    index: int,
    balance_error: ValidationError | None,
) -> list[ValidationError]:
    """Validate both count controls and attach the query-wide balance error in control order.

    Args:
        category: Category whose controls are checked.
        index: Fixed category position.
        balance_error: Query-wide prefix or unmatched-open error, if any.

    Returns:
        Parenthesis errors for this category in open-then-close order; one error at most for a
        media count, which has no bracket at all.
    """
    errors: list[ValidationError] = []
    for part, value in (("open", category.open), ("close", category.close)):
        location = ValidationLocation(index, None, part)
        if not _valid_category_count(category, value):
            errors.append(ValidationError(location, "bad_paren_count"))
        if not category.conditions and value != 0 and not _is_media(category):
            errors.append(ValidationError(location, "empty_category_parens"))
        if balance_error is not None and balance_error.location == location:
            errors.append(balance_error)
    return errors


def _valid_date(value: object) -> bool:
    """Tell whether a value is one real calendar date in exact ASCII YYYY-MM-DD form.

    Args:
        value: Candidate condition value.

    Returns:
        True only for an exact date supported by Python 3.8 semantics.
    """
    if not isinstance(value, str):
        return False
    match = _DATE.fullmatch(value)
    if match is None:
        return False
    try:
        date(*(int(part) for part in match.groups()))
    except ValueError:
        return False
    return True


def _integer_between(value: object, minimum: int, maximum: int) -> bool:
    """Tell whether a value is a non-Boolean integer in an inclusive range.

    Args:
        value: Candidate integer.
        minimum: Inclusive lower boundary.
        maximum: Inclusive upper boundary.

    Returns:
        True only for an integer within both boundaries.
    """
    return type(value) is int and minimum <= value <= maximum


def _valid_text(value: object) -> bool:
    """Tell whether a value has stripped character length from one through 100.

    Args:
        value: Candidate text condition value.

    Returns:
        True for a string whose stripped length is in the inclusive contract range.
    """
    return isinstance(value, str) and 1 <= len(value.strip()) <= 100


def _valid_condition_value(category: str, op: str, value: object) -> bool:
    """Validate the scalar form selected by a known category and operator.

    Args:
        category: Fixed category name.
        op: Operator already known to be allowed for the category.
        value: Candidate condition value.

    Returns:
        True when the value has the operator's required type, range, and format.
    """
    if op in ("empty", "not_empty"):
        return value is None
    if category == "media":
        return isinstance(value, str) and value in ("image", "video")
    if category == "date":
        if op in ("before", "after"):
            return _valid_date(value)
        return _integer_between(value, 1, 36500)
    if category in ("place", "folder"):
        return _valid_text(value)
    if category == "path":
        return _valid_path(value)
    return isinstance(value, str) and names.is_user_id(value)


def _valid_path(value: object) -> bool:
    """Tell whether a value is a folder's identity key of 1 to 2000 characters (PRD §7.8).

    Args:
        value: Candidate path condition value.

    Returns:
        True for a string whose stripped length is in range and that ``paths.identity_key``
        leaves unchanged: no credentials, lower-case scheme and host, single separators, no
        trailing separator, NFC.
    """
    return (
        isinstance(value, str)
        and 1 <= len(value.strip()) <= _MAX_PATH
        and paths.identity_key(value) == value
    )


def _validate_condition(
    category: str, category_index: int, condition_index: int, condition: Condition
) -> list[ValidationError]:
    """Validate one condition's join, then its field, operator and value.

    Args:
        category: Fixed category name at this query position.
        category_index: Fixed category position.
        condition_index: Condition position within the category.
        condition: Condition to validate.

    Returns:
        A ``bad_join`` error if the join is not allowed, then zero or one error for the field,
        operator and value; later controls cannot be interpreted after an earlier mismatch.
    """
    joins = ("and",) if category == "media" else ("and", "or")
    errors: list[ValidationError] = []
    if condition.join not in joins:
        errors.append(
            ValidationError(ValidationLocation(category_index, condition_index, "join"), "bad_join")
        )
    return errors + _validate_condition_controls(
        category, category_index, condition_index, condition
    )


def _validate_condition_controls(
    category: str, category_index: int, condition_index: int, condition: Condition
) -> list[ValidationError]:
    """Validate one condition's field, then operator, then value.

    Args:
        category: Fixed category name at this query position.
        category_index: Fixed category position.
        condition_index: Condition position within the category.
        condition: Condition to validate.

    Returns:
        Zero or one error; later controls cannot be interpreted after an earlier mismatch.
    """
    if condition.field not in _FIELDS[category]:
        return [
            ValidationError(
                ValidationLocation(category_index, condition_index, "field"), "unknown_field"
            )
        ]
    if condition.op not in _OPS[category]:
        return [
            ValidationError(ValidationLocation(category_index, condition_index, "op"), "unknown_op")
        ]
    if not _valid_condition_value(category, condition.op, condition.value):
        return [
            ValidationError(
                ValidationLocation(category_index, condition_index, "value"), "bad_value"
            )
        ]
    return []


def _validate_sort(sort: Sort) -> list[ValidationError]:
    """Validate the sort field and its field-dependent direction.

    Args:
        sort: Query sort definition.

    Returns:
        A sort-field error, a direction error, or no error.
    """
    if sort.field not in _SORT_FIELDS:
        return [ValidationError(ValidationLocation(None, None, "sort_field"), "unknown_field")]
    direction_valid = (
        sort.direction is None
        if sort.field == "random"
        else isinstance(sort.direction, str) and sort.direction in ("asc", "desc")
    )
    if not direction_valid:
        return [ValidationError(ValidationLocation(None, None, "sort_direction"), "bad_direction")]
    return []


def _validate_category_shape(
    category: Category,
    index: int,
    expected: str | None,
    balance_error: ValidationError | None,
) -> list[ValidationError]:
    """Validate one category's name, join, brackets, and row-count limit.

    Args:
        category: Category at this fixed position.
        index: Fixed category position.
        expected: Required category name, or None beyond the six fixed positions.
        balance_error: Query-wide prefix or unmatched-open error, if any.

    Returns:
        Category-level errors in UI control order.
    """
    errors: list[ValidationError] = []
    if expected is not None and category.category != expected:
        errors.append(
            ValidationError(ValidationLocation(index, None, "category"), "wrong_category")
        )
    joins = ("and",) if _is_media(category) else ("and", "or")
    if category.join not in joins:
        errors.append(ValidationError(ValidationLocation(index, None, "join"), "bad_join"))
    errors.extend(_validate_category_parens(category, index, balance_error))
    if len(category.conditions) > _MAX_CONDITIONS.get(category.category, len(category.conditions)):
        errors.append(
            ValidationError(ValidationLocation(index, None, "conditions"), "too_many_conditions")
        )
    if expected is not None:
        for condition_index, condition in enumerate(category.conditions):
            errors.extend(_validate_condition(expected, index, condition_index, condition))
    return errors


def _path_in_positions(categories: Sequence[Category]) -> list[tuple[int, int]]:
    """Find the ``in`` conditions of the path category.

    Args:
        categories: Categories in query order.

    Returns:
        ``(category position, condition position)`` of each, in control order.
    """
    return [
        (index, condition_index)
        for index, category in enumerate(categories)
        if category.category == "path"
        for condition_index, condition in enumerate(category.conditions)
        if condition.op == "in"
    ]


def _path_in_errors(categories: Sequence[Category]) -> list[ValidationError]:
    """Report each ``in`` path condition that is not the definition's only condition.

    Contract §3 rule 7: any other condition, in another category or another row of the path
    category, breaks it; a media condition does not count (user decision 2026-12-07).

    Args:
        categories: Categories in query order.

    Returns:
        One ``path_in_not_alone`` error at the operator of each such ``in`` row, in row order.
    """
    counted = sum(len(category.conditions) for category in categories if not _is_media(category))
    if counted <= 1:
        return []
    return [
        ValidationError(ValidationLocation(index, condition, "op"), "path_in_not_alone")
        for index, condition in _path_in_positions(categories)
    ]


def _parenthesis_error(categories: tuple[Category, ...]) -> ValidationError | None:
    """Find the first prefix error or earliest unmatched open among non-empty categories.

    Args:
        categories: Categories in query order.

    Returns:
        The one balance error required by the contract, or None when balanced. Invalid bracket
        scalar values are left to their own validation and are not scanned; neither is media,
        which is outside the bracketed expression.
    """
    opens: list[int] = []
    for index, category in enumerate(categories):
        if not category.conditions or _is_media(category):
            continue
        if not _valid_paren_count(category.open) or not _valid_paren_count(category.close):
            continue
        opens.extend(index for _ in range(category.open))
        if category.close > len(opens):
            return ValidationError(ValidationLocation(index, None, "close"), "unbalanced_parens")
        if category.close:
            del opens[-category.close :]
    if opens:
        return ValidationError(ValidationLocation(opens[0], None, "open"), "unbalanced_parens")
    return None


def tidy_parens(categories: Sequence[Category]) -> tuple[Category, ...]:
    """Clean parentheses after smart-album conditions have disappeared.

    Args:
        categories: Stored categories in fixed order.

    Returns:
        The categories with only their parenthesis counts potentially changed; media, outside
        the bracketed expression, always with none.
    """
    cleaned = [
        category._replace(open=0, close=0)
        if not category.conditions or _is_media(category)
        else category
        for category in categories
    ]
    opens: list[int] = []
    for index, category in enumerate(cleaned):
        opens.extend(index for _ in range(category.open))
        kept_closes = min(category.close, len(opens))
        if kept_closes != category.close:
            cleaned[index] = category._replace(close=kept_closes)
        if kept_closes:
            del opens[-kept_closes:]
    for index in reversed(opens):
        category = cleaned[index]
        cleaned[index] = category._replace(open=category.open - 1)
    return tuple(cleaned)
