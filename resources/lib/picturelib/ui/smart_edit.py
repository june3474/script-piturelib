"""The editing model of the smart album manager (tasks T121, album-manager-ui.md §4, PRD §7.11.3).

A pure model of one smart album as edited: no Kodi and no library access. The window drives it
and passes in what it reads elsewhere (the album names). Categories are named as in the query
(``media``, ``date``, ``place``, ``folder``, ``album``, ``path``); a row is the domain's
``Condition``.
Every setter returns whether it changed anything; a refused press or the same value again is no
change.

- :meth:`SmartEdit.new` gives a new album (All, no conditions, joins ``and``, no brackets, taken
  time ascending, no limit); :meth:`SmartEdit.from_query` and :meth:`SmartEdit.to_query` convert
  to and from ``SmartQuery``. The UI shows at most ``MAX_ROWS`` rows in a category (a UI limit;
  user decision 2026-11-28): a stored definition with more, or with two media conditions,
  raises :class:`TooManyRows` instead of being cut on save.
- Media is a radio: Pictures is ``media_type is image``, Videos ``media_type is video``, All no
  condition. It is ANDed outside the expression of the other four (user decision 2026-12-01), so
  it has no join and no brackets: its presses are refused, :meth:`SmartEdit.to_query` always
  writes ``and``, 0, 0, and :meth:`SmartEdit.from_query` reads a stored media category so.
- The other five categories hold rows ``[field][operator][value]`` and always show at least one:
  a category without conditions shows a blank row. A row is blank when its operator takes a
  value (see :func:`value_kind`) and none is given; :meth:`SmartEdit.row_blank` tells. Blank rows
  are left out of :meth:`SmartEdit.to_query`; ``empty`` and ``not_empty`` rows are conditions.
  ``+`` appends a blank row (first field and operator); ``-`` on the only row puts that blank row
  in its place, unless the row is that blank already. A new operator whose value input differs
  clears the value.
- Bracket buttons count 0 to ``MAX_PARENS`` (3) and wrap; join buttons switch ``and``/``or``.
  Both are disabled in a category without conditions (blank rows do not count), whose brackets
  go back to 0 whenever a row change leaves it none. Date, the first category of the expression,
  has no join button. The join of the first of date, place, folder and album with conditions
  counts for nothing in the expression; it is kept as stored and switches like any other.
- A row's AND/OR (T235, every row but the last) joins it with the next row: it shows and
  switches the next row's ``Condition.join`` (:meth:`SmartEdit.row_join`,
  :meth:`SmartEdit.press_row_join`). A join belongs to its row: edits of the row keep it, ``+``
  appends a row joined by ``and``, ``-`` leaves the following rows theirs, and a blank row's join
  is left out with the row.
- Place is edited as the other categories whatever the location settings (user 2026-12-01):
  the library may hold places from earlier scans.
- A path row has fixed field ``items``, operators ``under`` and ``in``, and an identity-key folder
  value. While a non-blank ``in`` row exists, sort and limit are unavailable and :meth:`to_query`
  writes their defaults; the edit retains the user's choices and restores them after ``in`` goes.
- Random sorting has no direction; leaving it sorts ascending. The limit is stored as typed.
- The stage is ``CHECK`` until :meth:`SmartEdit.mark_checked` (the result window's OK), then
  ``SAVE`` until a value other than the poster changes: the name, or the definition (an edit of
  blank rows only leaves it as it is, user 2026-12-01). :meth:`SmartEdit.changed` compares
  name, poster and definition (blank rows left out) with how the edit began, for "Discard your
  changes?".
- :meth:`SmartEdit.check_target` (or :func:`check_target`, which knows no blank rows) and
  :meth:`SmartEdit.cycle_target` give the control a failed check focuses; ``NAME_FOCUS`` is that
  of a name error.
- :func:`path_label` front-truncates a path by display columns so its last folders remain visible.
"""

from __future__ import annotations

from typing import NamedTuple, Sequence

from ..domain import names
from ..domain.smart import Category, Condition, SmartQuery, Sort, ValidationError

CATEGORIES = ("media", "date", "place", "folder", "album", "path")
# The categories with an AND/OR button: media is outside the expression, date is its first.
_JOIN_CATEGORIES = ("place", "folder", "album", "path")
# The UI shows at most this many condition rows in a category (a UI limit; user, 2026-11-28).
MAX_ROWS = 6

# A bracket button's count goes 0, 1, ..., MAX_PARENS, then back to 0 (PRD §7.8).
MAX_PARENS = 3

# The fields and operators of the row categories, first ones first (smart-album-query §2); the
# first is the default a new row takes (the date's is the representative date, T239).
_TEXT_OPS = ("eq", "ne", "contains", "not_contains", "starts_with", "empty", "not_empty")
_FIELDS = {
    "date": ("rep_date", "taken", "added"),
    "place": ("country", "city"),
    "folder": ("folder1", "folder2", "folder3", "folder4", "folder5", "last_folder"),
    "album": ("album",),
    "path": ("items",),
}
_OPS = {
    "date": ("before", "after", "within_days", "empty", "not_empty"),
    "place": _TEXT_OPS,
    "folder": _TEXT_OPS,
    "album": ("in", "not_in"),
    "path": ("under", "in"),
}

# What a row's value input is, by operator.
VALUE_DATE = "date"
VALUE_DAYS = "days"
VALUE_TEXT = "text"
VALUE_ALBUM = "album"
VALUE_PATH = "path"
VALUE_NONE = "none"

SORT_FIELDS = ("file_name", "path", "added_at", "taken_at", "random")

# The stage of the Check/Save button (album-manager-ui §4).
CHECK = "check"
SAVE = "save"

# The kinds of control a failed check focuses (album-manager-ui §4 "검증 실패").
FOCUS_NAME = "name"
FOCUS_MEDIA = "media"
FOCUS_BRACKET_OPEN = "bracket-open"
FOCUS_BRACKET_CLOSE = "bracket-close"
FOCUS_JOIN = "join"
FOCUS_ROW_FIELD = "row-field"
FOCUS_ROW_OPERATOR = "row-operator"
FOCUS_ROW_VALUE = "row-value"
FOCUS_ROW_ADD = "row-add"
FOCUS_SORT_FIELD = "sort-field"
FOCUS_SORT_DIRECTION = "sort-direction"
FOCUS_LIMIT = "limit"
# By ``ValidationLocation.part``: the parts of the whole query, of a row, of a category.
_QUERY_PARTS = {
    "sort_field": FOCUS_SORT_FIELD,
    "sort_direction": FOCUS_SORT_DIRECTION,
    "limit": FOCUS_LIMIT,
}
_ROW_PARTS = {"field": FOCUS_ROW_FIELD, "op": FOCUS_ROW_OPERATOR, "value": FOCUS_ROW_VALUE}
_CATEGORY_PARTS = {
    "join": FOCUS_JOIN,
    "open": FOCUS_BRACKET_OPEN,
    "close": FOCUS_BRACKET_CLOSE,
    "conditions": FOCUS_ROW_ADD,
}

MEDIA_ALL = "all"
MEDIA_PICTURES = "pictures"
MEDIA_VIDEOS = "videos"
_MEDIA_VALUES = {MEDIA_PICTURES: "image", MEDIA_VIDEOS: "video"}

_NEW_QUERY = SmartQuery(
    tuple(Category(name, "and", 0, 0, ()) for name in CATEGORIES),
    Sort("taken_at", "asc"),
    None,
)


def fields(category: str) -> tuple[str, ...]:
    """Give the fields a row category offers.

    Args:
        category: ``date``, ``place``, ``folder``, ``album`` or ``path``.

    Returns:
        The fields in the order the field list shows them; a new row takes the first.
    """
    return _FIELDS[category]


def operators(category: str) -> tuple[str, ...]:
    """Give the operators a row category offers; every field of a category has the same ones.

    Args:
        category: ``date``, ``place``, ``folder``, ``album`` or ``path``.

    Returns:
        The operators in the order the operator list shows them; a new row takes the first.
    """
    return _OPS[category]


def value_kind(category: str, op: str) -> str:
    """Give the value input of an operator.

    Args:
        category: The row category.
        op: The operator.

    Returns:
        ``VALUE_NONE`` for ``empty`` and ``not_empty``; else ``VALUE_DATE`` or ``VALUE_DAYS``
        (``within_days``) for dates, ``VALUE_ALBUM`` for albums, ``VALUE_TEXT`` otherwise.
    """
    if op in ("empty", "not_empty"):
        return VALUE_NONE
    if category == "date":
        return VALUE_DAYS if op == "within_days" else VALUE_DATE
    if category == "album":
        return VALUE_ALBUM
    if category == "path":
        return VALUE_PATH
    return VALUE_TEXT


def path_label(path: str, max_width: int) -> str:
    """Keep a path's end visible within a display-column width.

    Args:
        path: The identity-key folder path.
        max_width: Available display columns.

    Returns:
        The whole path if it fits; otherwise an ellipsis and the longest character-boundary
        tail that fits after it. An empty path, or a non-positive width, is empty.
    """
    if not path or max_width <= 0:
        return ""
    if names.display_width(path) <= max_width:
        return path
    room = max_width - 1
    start = 0
    while start < len(path) and names.display_width(path[start:]) > room:
        start += 1
    return "…" + path[start:]


def _blank_row(category: str) -> Condition:
    """Give the blank row of a row category: the first field and operator, no value.

    Args:
        category: ``date``, ``place``, ``folder`` or ``album``.

    Returns:
        The row ``+`` appends and a category without conditions shows.
    """
    return Condition(_FIELDS[category][0], _OPS[category][0], None)


def _is_blank(category: str, row: Condition) -> bool:
    """Tell whether a row is blank: its operator takes a value and none is given yet.

    Args:
        category: The row category.
        row: The row.

    Returns:
        True for a row left out of the definition; ``empty``/``not_empty`` rows are never blank.
    """
    return value_kind(category, row.op) != VALUE_NONE and row.value is None


def open_label(count: int) -> str:
    """Give the label of an open bracket button.

    Args:
        count: The open bracket count.

    Returns:
        ``(`` repeated by the count (``((`` for two); one ``(`` for none, which the window
        colors as off.
    """
    return "(" * max(1, count)


def close_label(count: int) -> str:
    """Give the label of a close bracket button.

    Args:
        count: The close bracket count.

    Returns:
        ``)`` repeated by the count (``))`` for two); one ``)`` for none, which the window
        colors as off.
    """
    return ")" * max(1, count)


class Focus(NamedTuple):
    """The control a window focuses to show a failed check.

    Attributes:
        kind: One of the ``FOCUS_*`` kinds.
        category: The category name, or ``None`` for the name, sort and limit controls.
        row: The condition row's position for a row control, else ``None``.
    """

    kind: str
    category: str | None
    row: int | None


# Where an empty, too wide or duplicate name is shown.
NAME_FOCUS = Focus(FOCUS_NAME, None, None)


def _category_focus(category: str, part: str, row: int | None) -> Focus:
    """Give the control of a category-level or row-level error.

    Args:
        category: The category name.
        part: The location part.
        row: The condition position, if any.

    Returns:
        The media radio for any media error; for a part without its own control (such as the
        join of date, which has no join button), the category's first control (its open
        bracket).
    """
    if category == "media":
        return Focus(FOCUS_MEDIA, category, None)
    if part in _ROW_PARTS and row is not None:
        return Focus(_ROW_PARTS[part], category, row)
    if part in _CATEGORY_PARTS and (part != "join" or category in _JOIN_CATEGORIES):
        return Focus(_CATEGORY_PARTS[part], category, None)
    return Focus(FOCUS_BRACKET_OPEN, category, None)


def check_target(errors: Sequence[ValidationError]) -> Focus:
    """Give the control to focus for a failed check: that of the first error.

    Args:
        errors: The errors of ``SmartQuery.validate`` or ``SmartQueryInvalid.errors``, in
            control order.

    Returns:
        The control of the first error. Total: no error, an unknown part or category index
        gives the name input at the top of the window.
    """
    if not errors:
        return NAME_FOCUS
    location = errors[0].location
    if location.part in _QUERY_PARTS:
        return Focus(_QUERY_PARTS[location.part], None, None)
    index = location.category
    if index is None or not 0 <= index < len(CATEGORIES):
        return NAME_FOCUS
    return _category_focus(CATEGORIES[index], location.part, location.condition)


class TooManyRows(ValueError):
    """A definition has more conditions in a category than the manager can show.

    Attributes:
        category: The category name.
    """

    def __init__(self, category: str) -> None:
        """Keep the category.

        Args:
            category: The category name.
        """
        super().__init__(category)
        self.category = category


class SmartEdit:
    """One smart album as edited."""

    def __init__(self, name: str, poster_id: int | None, query: SmartQuery) -> None:
        """Start the edit from a definition.

        Args:
            name: The album name.
            poster_id: The designated poster, or ``None`` for the first picture.
            query: The definition.

        Raises:
            TooManyRows: A category has more conditions than the manager shows (media: one,
                the others: ``MAX_ROWS``), rather than cutting some on save.
        """
        for category in query.categories:
            cap = 1 if category.category == "media" else MAX_ROWS
            if len(category.conditions) > cap:
                raise TooManyRows(category.category)
        self._name = name
        self._poster_id = poster_id
        media = query.categories[0].conditions
        self._media = MEDIA_ALL
        if media:
            self._media = MEDIA_VIDEOS if media[0].value == "video" else MEDIA_PICTURES
        self._rows = {
            c.category: list(c.conditions) or [_blank_row(c.category)]
            for c in query.categories[1:]
            if c.category in CATEGORIES
        }
        self._joins = {c.category: c.join for c in query.categories}
        self._opens = {c.category: c.open for c in query.categories}
        self._closes = {c.category: c.close for c in query.categories}
        # Media is the outer AND: no join, no brackets (user decision 2026-12-01).
        self._joins["media"] = "and"
        self._opens["media"] = self._closes["media"] = 0
        self._sort = query.sort
        self._limit = query.limit
        self._stage = CHECK
        self._initial = self._state()

    @classmethod
    def new(cls, default_name: str) -> SmartEdit:
        """Start the edit of a new album.

        Args:
            default_name: The localized default name.

        Returns:
            The edit: All, no conditions, joins ``and``, no brackets, taken_at ascending.
        """
        return cls(default_name, None, _NEW_QUERY)

    @classmethod
    def from_query(cls, name: str, poster_id: int | None, query: SmartQuery) -> SmartEdit:
        """Start the edit of a stored album.

        Args:
            name: Its name.
            poster_id: Its designated poster, or ``None`` for the first picture.
            query: Its definition, the six categories in their fixed order.

        Returns:
            The edit.

        Raises:
            TooManyRows: A category has more conditions than the manager shows (media: one,
                the others: ``MAX_ROWS``), rather than cutting some on save.
        """
        return cls(name, poster_id, query)

    @property
    def name(self) -> str:
        """The name as typed."""
        return self._name

    @property
    def poster_id(self) -> int | None:
        """The designated poster, or ``None`` for the first picture."""
        return self._poster_id

    @property
    def media(self) -> str:
        """The media choice: ``MEDIA_ALL``, ``MEDIA_PICTURES`` or ``MEDIA_VIDEOS``."""
        return self._media

    @property
    def stage(self) -> str:
        """``CHECK``, or ``SAVE`` once checked while neither name nor definition changed since."""
        return self._stage

    def mark_checked(self) -> None:
        """Move to the ``SAVE`` stage, after the Check result window's OK."""
        self._stage = SAVE

    def _touch(self) -> bool:
        """Record that a value other than the poster changed: it needs a new check.

        Returns:
            True, for the setter to return.
        """
        self._stage = CHECK
        return True

    def _rows_changed(self, before: SmartQuery) -> bool:
        """Record a row change: it needs a new check only if the definition changed.

        Blank rows are left out of the definition, so adding, removing or editing one keeps the
        ``SAVE`` stage.

        Args:
            before: The definition before the row change.

        Returns:
            True, for the row setter to return: the window shows the rows anyway.
        """
        if self.to_query() != before:
            self._stage = CHECK
        return True

    def set_name(self, name: str) -> bool:
        """Change the name as typed; its rules are checked on Check and on Save.

        Args:
            name: The name.

        Returns:
            True if the name changed.
        """
        if name == self._name:
            return False
        self._name = name
        return self._touch()

    def set_poster(self, poster_id: int | None) -> bool:
        """Designate the poster; this keeps the ``SAVE`` stage, as the result is the same.

        Args:
            poster_id: The poster picture, or ``None`` for the first picture.

        Returns:
            True if the poster changed.
        """
        if poster_id == self._poster_id:
            return False
        self._poster_id = poster_id
        return True

    def _conditions(self, category: str) -> tuple[Condition, ...]:
        """Give a category's conditions as a save would write them.

        Args:
            category: The category name.

        Returns:
            The conditions in row order, blank rows left out; the media choice as zero or one
            condition.
        """
        if category == "media":
            value = _MEDIA_VALUES.get(self._media)
            return () if value is None else (Condition("media_type", "is", value),)
        return tuple(row for row in self._rows[category] if not _is_blank(category, row))

    def to_query(self) -> SmartQuery:
        """Build the definition as edited.

        Returns:
            The smart query, unvalidated. A path ``in`` condition writes the contract's default
            order and no limit while retaining the user's choices in this edit.
        """
        categories = tuple(
            Category(
                name,
                self._joins[name],
                self._opens[name],
                self._closes[name],
                self._conditions(name),
            )
            for name in CATEGORIES
        )
        return SmartQuery(categories, self._sort, self._limit).without_path_in_order()

    def _has_conditions(self, category: str) -> bool:
        """Tell whether a category has a condition.

        Args:
            category: The category name.

        Returns:
            True for a row category with a row that is not blank, or media other than All.
        """
        return bool(self._conditions(category))

    def brackets_enabled(self, category: str) -> bool:
        """Tell whether a category's bracket buttons work.

        Args:
            category: The category name.

        Returns:
            True if the category has a condition; never for media, which has no brackets.
        """
        return category != "media" and self._has_conditions(category)

    def open_count(self, category: str) -> int:
        """Give a category's open bracket count.

        Args:
            category: The category name.

        Returns:
            The count, 0 to ``MAX_PARENS``.
        """
        return self._opens[category]

    def close_count(self, category: str) -> int:
        """Give a category's close bracket count.

        Args:
            category: The category name.

        Returns:
            The count, 0 to ``MAX_PARENS``.
        """
        return self._closes[category]

    def _press(self, counts: dict[str, int], category: str) -> bool:
        """Advance one bracket count by a press.

        Args:
            counts: The open or the close counts.
            category: The category name.

        Returns:
            False if the brackets are disabled, else True.
        """
        if not self.brackets_enabled(category):
            return False
        counts[category] = (counts[category] + 1) % (MAX_PARENS + 1)
        return self._touch()

    def press_open(self, category: str) -> bool:
        """Press a category's open bracket button: 0, 1, 2, 3, then 0 again.

        Args:
            category: The category name.

        Returns:
            False if the brackets are disabled, else True.
        """
        return self._press(self._opens, category)

    def press_close(self, category: str) -> bool:
        """Press a category's close bracket button: 0, 1, 2, 3, then 0 again.

        Args:
            category: The category name.

        Returns:
            False if the brackets are disabled, else True.
        """
        return self._press(self._closes, category)

    def join(self, category: str) -> str:
        """Give the join between a category and those above it.

        Args:
            category: The category name.

        Returns:
            ``and`` or ``or``.
        """
        return self._joins[category]

    def join_enabled(self, category: str) -> bool:
        """Tell whether a category's join button works.

        Args:
            category: The category name.

        Returns:
            True for place, folder, album and path while the category has a condition; never for
            media (outside the expression) or date (first, nothing above).
        """
        return category in _JOIN_CATEGORIES and self.brackets_enabled(category)

    def press_join(self, category: str) -> bool:
        """Press a category's join button: ``and`` and ``or`` in turn.

        Args:
            category: The category name.

        Returns:
            False if the join button is disabled, else True.
        """
        if not self.join_enabled(category):
            return False
        self._joins[category] = "or" if self._joins[category] == "and" else "and"
        return self._touch()

    def rows(self, category: str) -> tuple[Condition, ...]:
        """Give a row category's displayed rows, blank ones included.

        Args:
            category: ``date``, ``place``, ``folder`` or ``album``.

        Returns:
            The rows in order, at least one; a value not typed yet is ``None``.
        """
        return tuple(self._rows[category])

    def row_blank(self, category: str, index: int) -> bool:
        """Tell whether a displayed row is blank, so it is left out of the definition.

        Args:
            category: ``date``, ``place``, ``folder`` or ``album``.
            index: The row's displayed position.

        Returns:
            True if its operator takes a value and none is given yet.
        """
        return _is_blank(category, self._rows[category][index])

    def _rows_editable(self, category: str) -> bool:
        """Tell whether a category's rows can be edited.

        Args:
            category: The category name.

        Returns:
            True for a row category: date, place, folder and album, not media.
        """
        return category in _FIELDS

    def can_add_row(self, category: str) -> bool:
        """Tell whether a category's ``+`` button works.

        Args:
            category: The category name.

        Returns:
            True for a row category showing fewer than ``MAX_ROWS`` rows, blank ones included.
        """
        return self._rows_editable(category) and len(self._rows[category]) < MAX_ROWS

    def add_row(self, category: str) -> bool:
        """Append a blank row: the category's first field and operator and no value.

        Args:
            category: The category name.

        Returns:
            False if ``+`` is disabled, else True.
        """
        if not self.can_add_row(category):
            return False
        before = self.to_query()
        self._rows[category].append(_blank_row(category))
        return self._rows_changed(before)

    def remove_row(self, category: str, index: int) -> bool:
        """Take out a row; the only row is replaced by the new row's blank instead.

        Args:
            category: The category name.
            index: The row's displayed position.

        Returns:
            False if the category's rows cannot be edited, or the row is the only one and the
            new row's blank already (first field and operator, no value); else True.
        """
        rows = self._rows[category]
        if not self._rows_editable(category):
            return False
        before = self.to_query()
        if len(rows) > 1:
            del rows[index]
        elif rows[0] != _blank_row(category):
            rows[0] = _blank_row(category)
        else:
            return False
        self._settle_brackets(category)
        return self._rows_changed(before)

    def _settle_brackets(self, category: str) -> None:
        """Put a category's brackets back to zero once no real condition is left in it.

        Args:
            category: The row category whose rows changed.
        """
        if not self._has_conditions(category):
            self._opens[category] = self._closes[category] = 0

    def _replace_row(self, category: str, index: int, row: Condition) -> bool:
        """Put an edited row in place of the old one.

        Args:
            category: The category name.
            index: The row's displayed position.
            row: The row as edited.

        Returns:
            True if the row changed; False if it is the same or the rows cannot be edited.
        """
        if not self._rows_editable(category) or self._rows[category][index] == row:
            return False
        before = self.to_query()
        self._rows[category][index] = row
        self._settle_brackets(category)
        return self._rows_changed(before)

    def set_field(self, category: str, index: int, field: str) -> bool:
        """Change a row's field; its operator and value stay, as every field has the same ones.

        Args:
            category: The category name.
            index: The row's position.
            field: The new field.

        Returns:
            True if the row changed.
        """
        row = self._rows[category][index]
        return self._replace_row(category, index, row._replace(field=field))

    def set_op(self, category: str, index: int, op: str) -> bool:
        """Change a row's operator, clearing a value the new operator's input does not take.

        Args:
            category: The category name.
            index: The row's position.
            op: The new operator.

        Returns:
            True if the row changed.
        """
        row = self._rows[category][index]
        same_form = value_kind(category, op) == value_kind(category, row.op)
        value = row.value if same_form else None
        return self._replace_row(category, index, row._replace(op=op, value=value))

    def set_value(self, category: str, index: int, value: object) -> bool:
        """Change a row's value as the window's input gives it.

        Args:
            category: The category name.
            index: The row's position.
            value: The value: text, a date as ``YYYY-MM-DD``, a day count or an album ID.

        Returns:
            True if the row changed; False for an operator without a value input.
        """
        row = self._rows[category][index]
        if value_kind(category, row.op) == VALUE_NONE:
            return False
        return self._replace_row(category, index, row._replace(value=value))

    def row_join(self, category: str, index: int) -> str:
        """Give the join a row's AND/OR button shows: that of the next row, which it joins.

        Args:
            category: ``date``, ``place``, ``folder`` or ``album``.
            index: The row's displayed position.

        Returns:
            The next row's ``and`` or ``or``; ``and`` for the last row, which has no next row
            (it shows its close bracket instead): the join of a row ``+`` would append.
        """
        rows = self._rows[category]
        return rows[index + 1].join if index + 1 < len(rows) else "and"

    def press_row_join(self, category: str, index: int) -> bool:
        """Press a row's AND/OR button: the next row's join switches ``and``/``or``.

        Only a change of the definition needs a new check: the join of a blank row is left out
        with the row, so switching it keeps the ``SAVE`` stage.

        Args:
            category: ``date``, ``place``, ``folder`` or ``album``.
            index: The row's displayed position.

        Returns:
            False for the last row, which has no next row; else True.
        """
        rows = self._rows[category]
        if index + 1 >= len(rows):
            return False
        following = rows[index + 1]
        join = "or" if following.join == "and" else "and"
        return self._replace_row(category, index + 1, following._replace(join=join))

    def set_media(self, media: str) -> bool:
        """Choose the media radio.

        Args:
            media: ``MEDIA_ALL``, ``MEDIA_PICTURES`` or ``MEDIA_VIDEOS``.

        Returns:
            True if the choice changed.
        """
        if media == self._media:
            return False
        self._media = media
        return self._touch()

    @property
    def sort_field(self) -> str:
        """The sort field, one of ``SORT_FIELDS``."""
        return self._sort.field

    @property
    def sort_direction(self) -> str | None:
        """``asc`` or ``desc``; ``None`` for random."""
        return self._sort.direction

    @property
    def direction_enabled(self) -> bool:
        """Whether the direction button works: not for random or a path ``in`` condition."""
        return self.sort_enabled() and self._sort.field != "random"

    def path_in_active(self) -> bool:
        """Tell whether the edited definition has a non-blank path ``in`` condition.

        Returns:
            True while a path ``in`` condition is part of the definition.
        """
        return any(condition.op == "in" for condition in self._conditions("path"))

    def sort_enabled(self) -> bool:
        """Tell whether the sort field may be edited.

        Returns:
            False while a path ``in`` condition makes ordering unused; otherwise True.
        """
        return not self.path_in_active()

    def limit_enabled(self) -> bool:
        """Tell whether the limit may be edited.

        Returns:
            False while a path ``in`` condition makes the limit unused; otherwise True.
        """
        return not self.path_in_active()

    def set_sort_field(self, field: str) -> bool:
        """Choose the sort field: random has no direction, and leaving it sorts ascending.

        Args:
            field: One of ``SORT_FIELDS``.

        Returns:
            True if the field changed; False while a path ``in`` condition disables the sort.
        """
        if field == self._sort.field or not self.sort_enabled():
            return False
        if field == "random":
            direction: str | None = None
        else:
            direction = self._sort.direction or "asc"
        self._sort = Sort(field, direction)
        return self._touch()

    def toggle_direction(self) -> bool:
        """Press the direction button: ascending and descending in turn.

        Returns:
            False for random, which has no direction, else True.
        """
        if not self.direction_enabled:
            return False
        direction = "desc" if self._sort.direction == "asc" else "asc"
        self._sort = self._sort._replace(direction=direction)
        return self._touch()

    @property
    def limit(self) -> int | None:
        """The limit as typed, or ``None`` for no limit."""
        return self._limit

    def set_limit(self, limit: int | None) -> bool:
        """Set the limit as the date window's number entry gives it; the check owns its range.

        Args:
            limit: The number, or ``None`` for an empty input.

        Returns:
            True if the limit changed; False while a path ``in`` condition disables the limit.
        """
        if limit == self._limit or not self.limit_enabled():
            return False
        self._limit = limit
        return self._touch()

    def _state(self) -> tuple[str, int | None, SmartQuery]:
        """Capture what a save would write.

        Returns:
            The name, the poster and the definition.
        """
        return self._name, self._poster_id, self.to_query()

    def changed(self) -> bool:
        """Tell whether anything differs from how the window opened, for "Discard your changes?".

        Returns:
            True if the name, the poster or the definition differ.
        """
        return self._state() != self._initial

    def _real_rows(self, category: str) -> list[int]:
        """Give the displayed positions of a row category's rows that are not blank.

        Args:
            category: ``date``, ``place``, ``folder``, ``album`` or ``path``.

        Returns:
            The positions in order; the n-th is that of the n-th condition of :meth:`to_query`.
        """
        return [i for i, row in enumerate(self._rows[category]) if not _is_blank(category, row)]

    def check_target(self, errors: Sequence[ValidationError]) -> Focus:
        """Give the control to focus for a failed check of this edit's definition.

        Like :func:`check_target`, but a row error's condition index, counted among the
        conditions :meth:`to_query` gives (blank rows left out), becomes the displayed row.

        Args:
            errors: The errors of ``SmartQuery.validate`` or ``SmartQueryInvalid.errors``, in
                control order.

        Returns:
            The control of the first error; total, an index beyond the conditions is kept.
        """
        focus = check_target(errors)
        if focus.row is None or focus.category not in self._rows:
            return focus
        real = self._real_rows(focus.category)
        return focus._replace(row=real[focus.row] if focus.row < len(real) else focus.row)

    def cycle_target(self, album_id: str | None) -> Focus:
        """Give the control to focus when saving would make an album depend on itself.

        Args:
            album_id: The public ID of the album after this one in the cycle, if known.

        Returns:
            The value of the first album row naming that album, else of the first album row
            that is not blank, else of the shown blank row.
        """
        rows = self._rows["album"]
        real = self._real_rows("album")
        first = real[0] if real else 0
        index = next((i for i in real if rows[i].value == album_id), first)
        return Focus(FOCUS_ROW_VALUE, "album", index)
