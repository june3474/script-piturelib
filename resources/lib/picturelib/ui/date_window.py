"""The date input window (task T238, album-manager-ui.md §4 "날짜 입력 창").

- :func:`pick` opens ``script-picturelib-date.xml`` modally. Kodi's own date input (``INPUT_DATE``)
  is fixed to day/month/year with ``/``, so the add-on draws its own in Kodi's regional short date
  format (:mod:`.date_format`), which the caller reads and passes, so that what opens the window
  shows its dates as the window does (T240); the typing rules are :class:`.date_entry.DateEntry`'s.
- The title is the field's name and the format, ``Date taken (YYYY-MM-DD)``; the date line shows
  the date in that format, the active block in the skin's accent colour (Kodi labels read
  ``[COLOR]`` tags), and is drawn again after every change.
- Digits come from the digit buttons and from the number keys (``REMOTE_0``-``REMOTE_9``); the
  keyboard's Backspace arrives as Back with its button code and deletes, the window staying open.
  OK gives the date (a half-typed block finished); Cancel, the remote's Back and Esc give none.
- The focus starts on OK: Kodi's Enter is Select, which presses the focused button, so a keyboard
  user types digits and confirms with Enter.
- The same window enters a number, the day count of "In the last N days" and the smart album's
  limit (T241): :func:`pick_number`, the typing rules :class:`.number_entry.NumberEntry`'s. The
  title is the heading alone (no format) and, a number being one block, ``<`` and ``>`` are
  hidden; Kodi moves the focus past a hidden control along that control's own navigation
  (``CGUIWindow::OnMove``), so the skin's moves still work.
"""

from __future__ import annotations

from typing import Callable, Protocol, cast

from ..kodi import window
from . import common
from .date_entry import DateEntry
from .date_format import DateFormat
from .number_entry import NumberEntry

XML_FILE = "script-picturelib-date.xml"

# The skin's accent colour, as on a focused button.
_ACTIVE = "[COLOR FF12B2E7]{}[/COLOR]"


class Entry(Protocol):
    """What the window needs from the value being entered: a date or a number."""

    @property
    def template(self) -> str | None:
        """The format shown in the title; ``None`` for a number, one block without a format."""

    @property
    def value(self) -> str | None:
        """What OK gives: the date or the number as text; ``None`` for nothing."""

    def segments(self) -> list[tuple[str, bool]]:
        """Return the line as ``(text, active)`` pairs in display order.

        Returns:
            The pairs.
        """

    def press_digit(self, digit: int) -> None:
        """Type a digit.

        Args:
            digit: 0 to 9.
        """

    def previous(self) -> None:
        """Make the previous block active."""

    def next(self) -> None:
        """Make the next block active."""

    def backspace(self) -> None:
        """Drop the last typed digit."""


class DateWindow(window.Dialog):
    """The date input window.

    Attributes:
        chosen: The entry's value after OK (the date, ``YYYY-MM-DD``, or the number as text);
            ``None`` after Cancel or Back. Read after the window closes.
    """

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        *,
        heading: str,
        entry: Entry,
    ) -> None:
        """Create the window; it is filled as it opens.

        Args:
            xmlFilename: The XML file name.
            scriptPath: The addon path.
            defaultSkin: The skin folder.
            defaultRes: The resolution folder.
            heading: The field's name, or the title of a number.
            entry: The date or the number being entered.
        """
        super().__init__(xmlFilename, scriptPath, defaultSkin, defaultRes)
        self._heading = heading
        self._entry = entry
        self.chosen: str | None = None

    def onInit(self) -> None:
        """Show the title and the line, hide ``<`` and ``>`` for a number; focus OK."""
        template = self._entry.template
        if template is None:
            self._label(common.DATE_HEADING).setLabel(self._heading)
            for control_id in (common.DATE_PREVIOUS, common.DATE_NEXT):
                self.getControl(control_id).setVisible(False)
        else:
            self._label(common.DATE_HEADING).setLabel(f"{self._heading} ({template})")
        self._paint()
        self.setFocusId(common.DATE_OK)

    def onClick(self, controlId: int) -> None:
        """Type a digit, move, delete, or close with the date (OK) or without (Cancel).

        Args:
            controlId: The clicked control.
        """
        edits: dict[int, Callable[[], None]] = {
            common.DATE_PREVIOUS: self._entry.previous,
            common.DATE_NEXT: self._entry.next,
            common.DATE_BACKSPACE: self._entry.backspace,
        }
        if common.DATE_DIGIT <= controlId <= common.DATE_DIGIT + 9:
            self._entry.press_digit(controlId - common.DATE_DIGIT)
        elif controlId in edits:
            edits[controlId]()
        elif controlId == common.DATE_OK:
            self.chosen = self._entry.value
            self.close()
            return
        elif controlId == common.DATE_CANCEL:
            self.close()
            return
        self._paint()

    def onAction(self, action: window.Action) -> None:
        """Type a number key's digit, delete on the keyboard's Backspace, else act as Kodi does.

        Back without Backspace's code (the remote) and Esc close the window without a date.

        Args:
            action: The action.
        """
        action_id = action.getId()
        if action_id in window.REMOTE_DIGITS:
            self._entry.press_digit(window.REMOTE_DIGITS.index(action_id))
        elif action_id == window.NAV_BACK and action.getButtonCode() == window.BACKSPACE_KEY:
            self._entry.backspace()
        else:
            super().onAction(action)
            return
        self._paint()

    def _paint(self) -> None:
        """Show the date line, the active block in the accent colour."""
        shown = "".join(
            _ACTIVE.format(text) if active else text for text, active in self._entry.segments()
        )
        self._label(common.DATE_LINE).setLabel(shown)

    def _label(self, control_id: int) -> window.ControlLabel:
        """Give a label control.

        Args:
            control_id: The control.

        Returns:
            The control.
        """
        return cast(window.ControlLabel, self.getControl(control_id))


def pick(heading: str, current: str | None, today: str, fmt: DateFormat) -> str | None:
    """Let the user enter a date in the date window, modally.

    Args:
        heading: The field's name.
        current: The date to start on, ``YYYY-MM-DD``, or ``None`` (then today).
        today: Today's device-local date, ``YYYY-MM-DD``.
        fmt: The regional format, as the caller read it from Kodi.

    Returns:
        The date, ``YYYY-MM-DD``; ``None`` if the user cancelled.
    """
    entry = DateEntry(fmt, current, today)
    return window.show(DateWindow, XML_FILE, heading=heading, entry=entry).chosen


def pick_number(heading: str, current: int | None) -> int | None:
    """Let the user enter a number (a day count, a limit) in the date window, modally.

    Args:
        heading: The title, shown as it is.
        current: The number to start on, or ``None`` (the line is then empty).

    Returns:
        The number, unchecked; ``None`` if the user cancelled, or gave OK on an empty line.
    """
    entry = NumberEntry(current)
    chosen = window.show(DateWindow, XML_FILE, heading=heading, entry=entry).chosen
    return None if chosen is None else int(chosen)
