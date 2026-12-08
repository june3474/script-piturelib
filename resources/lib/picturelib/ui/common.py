"""Helpers shared by the album list and the album managers (tasks T094, album-manager-ui.md §1).

- Control IDs of the windows' XML files (``resources/skins/Default/1080i``): the album list, the
  standard album manager, the poster picker, the excluded paths picker and the smart album
  manager's Check result and folder selection windows (the smart manager's own are in
  ``smart_manager``).
- Multiple selection (research R14): ``ACTION_HIGHLIGHT_ITEM``, Space (``ACTION_PAUSE`` in the
  global keymap), remote 0 (``REMOTE_0``) and the context menu entry "Select/Deselect"
  toggle the focused item. Selected items show with ``ListItem.select(True)``
  (``ListItem.IsSelected`` in the skin) and are kept in the order the user selected them.
- The count text of the lists' items, with its unit (``9,500 items``).
- The "Discard your changes?" confirmation, and the save notice with the FR-054 count of members
  left out because what they pointed at was deleted while the album was edited.
"""

from __future__ import annotations

from typing import Sequence

from ..kodi import ui, window

_TOGGLE_ENTRY = 30213
_DISCARD = 30219
_SAVED = 30220
_SAVED_WITH_DROPPED = 30221
_ITEMS = 30239
_TOGGLE_ACTIONS = (window.HIGHLIGHT_ITEM, window.PAUSE, window.REMOTE_0)

# Control IDs of the album list window, script-picturelib-albums.xml.
ALBUMS_LIST = 50
ALBUMS_NEW = 10
ALBUMS_EDIT = 11
ALBUMS_DELETE = 12
ALBUMS_CLOSE = 13
ALBUMS_SCROLLBAR = 60  # The list's scroll bar, its pagecontrol: shown only when the list overflows.

# Control IDs of the standard album manager, script-picturelib-standard.xml.
STANDARD_NAME = 20
STANDARD_POSTER = 21
STANDARD_POSTER_CHANGE = 22  # The button under the poster image: OK on the poster changes it.
STANDARD_FOLDERS_TAB = 31
STANDARD_ALBUMS_TAB = 32
STANDARD_PATH = 33
STANDARD_ADD = 34
STANDARD_REMOVE = 40
STANDARD_OK = 41
STANDARD_CANCEL = 42
STANDARD_MEMBERS = 50
STANDARD_SOURCE = 51
STANDARD_MEMBERS_SCROLLBAR = 60  # The members list's pagecontrol: shown only when it overflows.
STANDARD_SOURCE_SCROLLBAR = 61  # The source list's pagecontrol: shown only when it overflows.
# The standard album manager's window property naming the source panel's active tab, and its
# values; the skin reads it (``Window.Property(source_tab)``) to send ← and ↑ to that tab (T177).
STANDARD_TAB_PROPERTY = "source_tab"
STANDARD_TAB_FOLDERS = "folders"
STANDARD_TAB_ALBUMS = "albums"

# Control IDs of the poster picker, script-picturelib-poster.xml (T182).
POSTER_PREVIEW = 21
POSTER_CANCEL = 42
POSTER_LIST = 50
POSTER_SCROLLBAR = 60

# Control IDs of the excluded paths picker, script-picturelib-exclusions.xml (T192).
EXCLUSIONS_OK = 41
EXCLUSIONS_CANCEL = 42
EXCLUSIONS_LIST = 50
EXCLUSIONS_SCROLLBAR = 60

# Control IDs of the smart album manager's Check result window, script-picturelib-check.xml.
CHECK_HEADING = 20  # The title: the result count with its unit.
CHECK_NOTE = 23  # Under the buttons: that only the first pictures are listed, or nothing.
CHECK_OK = 41
CHECK_CANCEL = 42
CHECK_LIST = 50
CHECK_SCROLLBAR = 60

# Control IDs of the smart album manager's folder selection window, script-picturelib-folder.xml
# (T263b). Its title is fixed in the XML.
FOLDER_LOCATION = 21  # Under the title: "Picture Sources", or the open folder's path.
FOLDER_SELECT = 41  # Picks the open folder; disabled at the Source list.
FOLDER_CANCEL = 42
FOLDER_LIST = 50
FOLDER_SCROLLBAR = 60

# Control IDs of the date input window, script-picturelib-date.xml (T238).
DATE_HEADING = 20  # The title: the field's name and the format, "Date taken (YYYY-MM-DD)".
DATE_LINE = 21  # The date, its active block in the accent colour.
DATE_DIGIT = 100  # The digit buttons are DATE_DIGIT + 0 to DATE_DIGIT + 9.
DATE_PREVIOUS = 110
DATE_NEXT = 111
DATE_BACKSPACE = 40
DATE_OK = 41
DATE_CANCEL = 42


def is_toggle(action_id: int) -> bool:
    """Tell whether an action toggles the selection of the focused item.

    Args:
        action_id: The action's ID.

    Returns:
        True for ``ACTION_HIGHLIGHT_ITEM``, ``ACTION_PAUSE`` and ``REMOTE_0``.
    """
    return action_id in _TOGGLE_ACTIONS


def count_text(count: int) -> str:
    """Give a count of items as the lists show it, with its unit (T175).

    "items", since a folder or an album can hold video clips too.

    Args:
        count: The count.

    Returns:
        Such as ``9,500 items``: thousands separated, localized.
    """
    return ui.tr(_ITEMS).format(count=f"{count:,}")


def ask_menu_toggle() -> bool:
    """Show the context menu with "Select/Deselect".

    Returns:
        Whether the user picked it.
    """
    return ui.context_menu([_TOGGLE_ENTRY]) == 0


class Selection:
    """The selected items of one list, by position, in the order they were selected."""

    def __init__(self) -> None:
        """Start with nothing selected."""
        self._positions: list[int] = []

    def toggle(self, control: window.ControlList) -> None:
        """Select the focused item, or deselect it if it is selected.

        Args:
            control: The list.
        """
        position = control.getSelectedPosition()
        if position < 0:
            return
        selected = position not in self._positions
        if selected:
            self._positions.append(position)
        else:
            self._positions.remove(position)
        control.getListItem(position).select(selected)

    def positions(self) -> list[int]:
        """Give the selected positions.

        Returns:
            The positions, in the order selected.
        """
        return list(self._positions)

    def targets(self, control: window.ControlList) -> list[int]:
        """Give the items a command acts on.

        Args:
            control: The list.

        Returns:
            The selected positions in the order selected; else the focused one; none if empty.
        """
        if self._positions:
            return list(self._positions)
        position = control.getSelectedPosition()
        return [position] if position >= 0 else []

    def clear(self, control: window.ControlList) -> None:
        """Deselect every item. Call it before the list is refilled.

        Args:
            control: The list, still with the items selected.
        """
        for position in self._positions:
            control.getListItem(position).select(False)
        self._positions = []

    def restore(self, control: window.ControlList, positions: Sequence[int]) -> None:
        """Select items of a refilled list, after :meth:`clear` and the refill (T178).

        Args:
            control: The list, refilled.
            positions: The positions to select, in the order they count as selected.
        """
        self._positions = list(positions)
        for position in self._positions:
            control.getListItem(position).select(True)


def confirm_discard() -> bool:
    """Ask "Discard your changes?".

    Returns:
        Whether the user answered yes.
    """
    return ui.yes_no(_DISCARD)


def notify_saved(dropped: int) -> None:
    """Say the album was saved, and how many members were left out (FR-054).

    Args:
        dropped: Members left out because what they pointed at was deleted during the edit.
    """
    if dropped:
        ui.notify(_SAVED_WITH_DROPPED, count=dropped)
    else:
        ui.notify(_SAVED)
