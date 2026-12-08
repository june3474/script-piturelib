"""Kodi dialogs and progress windows, returning plain values (tasks T038).

- Every text shown comes from ``strings.po`` by ID (constitution VII). Messages may have
  ``{name}`` placeholders, filled from keyword arguments. Shown text goes through ``redact``
  (constitution III).
- A canceled dialog returns ``None``.
- While Kodi is shutting down no question is asked, and an answer Kodi returns then counts as
  no (cancel); progress dialogs report it as a cancel, so long jobs stop at their next safe point.
- ``progress()`` (modal, cancelable) and ``background_progress()`` follow research R15 and PRD §9.2.
  Kodi gets ``floor(done * 100 / total)`` and the skin decides how to draw it, so no text carries a
  numeric percent. A stage without a known total passes ``-1``, which hides the modal bar.
"""

from __future__ import annotations

import abc
import contextlib
import time
from typing import Callable, ClassVar, Iterator, Sequence, TypeVar, cast

import xbmc
import xbmcaddon
import xbmcgui

from ..domain.redact import redact
from . import monitor, perf

_ADDON_NAME = 30000
_ERROR = 30003
_WAITING = 30004
_WAITING_REASON = 30005
_FAILED_WITH_ACTION = 30006
_NO_CHANGES = 30435
_BROWSE_FOLDER, _BROWSE_FILE = 0, 1
_LINE_BREAK = "[CR]"
_THROTTLE_SECONDS = 0.2
_UNKNOWN = -1
_T = TypeVar("_T")

# The parts of a result notification (notify_counts), each with a {count} placeholder.
ADDED_FILES = 30430
UPDATED_FILES = 30431
EXCLUDED_FILES = 30432
FAILED_ITEMS = 30433
DELETED_RECORDS = 30434

# The buttons of yes_no_custom, as Kodi numbers them (xbmcgui.Dialog.yesnocustom).
NO, YES, CUSTOM = 0, 1, 2
# Kodi's control IDs of those buttons, for ``defaultbutton``: CONTROL_NO_BUTTON,
# CONTROL_YES_BUTTON and CONTROL_CUSTOM_BUTTON in xbmc/dialogs/GUIDialogBoxBase.h. Python exports
# only the first two (DLG_YESNO_NO_BTN, DLG_YESNO_YES_BTN), so the custom one is the literal 12.
_CUSTOM_BUTTON = 12
_BUTTON_CONTROLS = {
    NO: xbmcgui.DLG_YESNO_NO_BTN,
    YES: xbmcgui.DLG_YESNO_YES_BTN,
    CUSTOM: _CUSTOM_BUTTON,
}


def tr(string_id: int) -> str:
    """Return a string of the addon's ``strings.po`` in the GUI language.

    Args:
        string_id: The string ID.

    Returns:
        The string.
    """
    return xbmcaddon.Addon().getLocalizedString(string_id)


def _text(message_id: int, fields: dict[str, object]) -> str:
    """Build the text to show: the string with its placeholders filled, credentials hidden.

    Args:
        message_id: The string ID.
        fields: Values for the string's ``{name}`` placeholders.

    Returns:
        The text.
    """
    return redact(tr(message_id).format(**fields))


def notify(message_id: int, *, time_ms: int = 0, **fields: object) -> None:
    """Show a short notification titled with the addon name.

    Args:
        message_id: The message string ID.
        time_ms: How long Kodi shows it, in milliseconds; ``0`` is Kodi's default (5 s).
        **fields: Values for the message's placeholders (not ``time_ms``).
    """
    message = _text(message_id, fields)
    xbmcgui.Dialog().notification(tr(_ADDON_NAME), message, time=time_ms)


def notify_counts(
    parts: Sequence[tuple[int, int]],
    *,
    prefix_id: int | None = None,
    say_no_changes: bool = True,
    time_ms: int = 0,
) -> None:
    """Show a result notification listing only the counts that are not 0 (user, 2026-11-27).

    The parts are joined by ", " in the given order. Without a prefix the first part opens the
    sentence, so its first letter is capitalized (the part strings are lower case).

    Args:
        parts: ``(string ID with a {count} placeholder, count)`` per part, in display order.
        prefix_id: The string put before the parts and a space, if any.
        say_no_changes: Whether every count being 0 shows "No changes" (after the prefix);
            otherwise the prefix stands alone.
        time_ms: How long Kodi shows it, in milliseconds; ``0`` is Kodi's default (5 s).
    """
    shown = [tr(part_id).format(count=count) for part_id, count in parts if count]
    body = ", ".join(shown) if shown or not say_no_changes else tr(_NO_CHANGES)
    if prefix_id is None:
        message = body[:1].upper() + body[1:]
    else:
        message = f"{tr(prefix_id)} {body}".rstrip()
    xbmcgui.Dialog().notification(tr(_ADDON_NAME), message, time=time_ms)


def ok(message_id: int, **fields: object) -> None:
    """Show a message the user confirms.

    Args:
        message_id: The message string ID.
        **fields: Values for the message's placeholders.
    """
    xbmcgui.Dialog().ok(tr(_ADDON_NAME), _text(message_id, fields))


def ok_lines(lines: Sequence[str]) -> None:
    """Show a message of several lines the user confirms, Kodi's ``[CR]`` between them.

    Args:
        lines: The lines, each a ``strings.po`` text already filled in; credentials are hidden.
    """
    xbmcgui.Dialog().ok(tr(_ADDON_NAME), redact(_LINE_BREAK.join(lines)))


def _ask(show: Callable[[], _T]) -> _T | None:
    """Show a question unless Kodi is shutting down; an answer given while it shuts down is none.

    Kodi closes its dialogs as it shuts down, and a closed question can return "yes" that nobody
    gave (Tier 2, 2026-11-27). The first check also creates the interpreter's monitor before the
    question opens, so Kodi's abort reaches it.

    Args:
        show: Shows the question and returns Kodi's answer.

    Returns:
        Kodi's answer; ``None`` if Kodi is shutting down, before or after the question.
    """
    if monitor.aborted():
        return None
    answer = show()
    return None if monitor.aborted() else answer


def yes_no(message_id: int, *, autoclose: int = 0, **fields: object) -> bool:
    """Ask a yes/no question; while Kodi is shutting down, nothing is asked and the answer is no.

    Args:
        message_id: The question string ID.
        autoclose: Milliseconds after which the dialog closes itself answering no; ``0`` never.
        **fields: Values for the question's placeholders (not ``autoclose``).

    Returns:
        Whether the user answered yes, Kodi not shutting down.
    """
    message = _text(message_id, fields)
    return bool(_ask(lambda: xbmcgui.Dialog().yesno(tr(_ADDON_NAME), message, autoclose=autoclose)))


def yes_no_custom(
    message_id: int,
    custom_id: int,
    *,
    no_id: int,
    yes_id: int,
    focus: int = NO,
    **fields: object,
) -> int | None:
    """Ask a question with a third button; it never closes by itself.

    While Kodi is shutting down, nothing is asked and the answer is cancel: "no" is not safe,
    since some callers act on it.

    Args:
        message_id: The question string ID.
        custom_id: The third button's label string ID.
        no_id: The "no" button's label string ID.
        yes_id: The "yes" button's label string ID.
        focus: The button focused at first: :data:`NO` (the default), :data:`YES` or
            :data:`CUSTOM`.
        **fields: Values for the question's placeholders (not ``focus``).

    Returns:
        :data:`NO`, :data:`YES` or :data:`CUSTOM`; ``None`` if canceled (back) or Kodi is
        shutting down.
    """
    answer = _ask(
        lambda: xbmcgui.Dialog().yesnocustom(
            tr(_ADDON_NAME),
            _text(message_id, fields),
            tr(custom_id),
            tr(no_id),
            tr(yes_id),
            defaultbutton=_BUTTON_CONTROLS[focus],
        )
    )
    return answer if answer is not None and answer >= 0 else None


def select(heading_id: int, options: Sequence[str], preselect: int = -1) -> int | None:
    """Let the user pick one entry.

    Args:
        heading_id: The heading string ID.
        options: The entries.
        preselect: The index selected at first; ``-1`` for none.

    Returns:
        The picked index, or ``None`` if canceled.
    """
    index = xbmcgui.Dialog().select(tr(heading_id), list(options), preselect=preselect)
    return index if index >= 0 else None


def context_menu(entry_ids: Sequence[int]) -> int | None:
    """Show a context menu.

    Args:
        entry_ids: The string IDs of the entries.

    Returns:
        The picked index, or ``None`` if canceled (back).
    """
    index = xbmcgui.Dialog().contextmenu([tr(entry_id) for entry_id in entry_ids])
    return index if index >= 0 else None


def text_input(heading_id: int, default: str = "") -> str | None:
    """Let the user type text.

    Args:
        heading_id: The heading string ID.
        default: The text shown at first.

    Returns:
        The text, or ``None`` if canceled or left empty (Kodi returns ``""`` for both).
    """
    return xbmcgui.Dialog().input(tr(heading_id), defaultt=default) or None


def regional_date_format() -> str:
    """Return Kodi's regional short date format, for ``ui.date_format.parse``.

    Kodi gives it in two ways (``xbmc.getRegion``, ``ModuleXbmc.cpp``):

    - Kodi 21 ``dateshortraw``: Kodi's own format, such as ``DD/MM/YYYY`` or ``D. M. YYYY``.
      Its ``dateshort`` is today's date formatted, not a format.
    - Kodi 20 has no ``dateshortraw`` (``""``); its ``dateshort`` is the format turned into
      strftime style, such as ``%d/%m/%Y`` or ``%-d-mmm-YY``.

    Returns:
        The format, or ``""`` if Kodi gives neither (a ``dateshort`` without ``%`` is a date).
    """
    raw = xbmc.getRegion("dateshortraw")
    if raw:
        return raw
    strftime = xbmc.getRegion("dateshort")
    return strftime if "%" in strftime else ""


def _browse(kind: int, heading_id: int, mask: str = "") -> str | None:
    """Open Kodi's file browser over the file sources.

    Args:
        kind: ``0`` to pick a folder, ``1`` to pick a file.
        heading_id: The heading string ID.
        mask: File extensions to show, such as ``".json"``.

    Returns:
        The picked path, or ``None`` if canceled (Kodi returns the empty default).
    """
    # A single path: enableMultiple is off.
    path = cast(str, xbmcgui.Dialog().browse(kind, tr(heading_id), "files", mask))
    return path or None


def browse_folder(heading_id: int) -> str | None:
    """Let the user pick a folder, such as an export target.

    Args:
        heading_id: The heading string ID.

    Returns:
        The folder path, or ``None`` if canceled.
    """
    return _browse(_BROWSE_FOLDER, heading_id)


def browse_file(heading_id: int, mask: str) -> str | None:
    """Let the user pick a file, such as an export to import.

    Args:
        heading_id: The heading string ID.
        mask: Kodi's extension filter, such as ``".json"`` (``|`` between several).

    Returns:
        The file path, or ``None`` if canceled.
    """
    return _browse(_BROWSE_FILE, heading_id, mask)


def error_with_action(job_label: str, reason: str, action_id: int) -> None:
    """Show a failure with what failed, why, and what the user can do (spec FR-052).

    Args:
        job_label: The failed job, as shown to the user.
        reason: Why it failed; credentials in it are hidden.
        action_id: The string ID of what the user can do, such as retrying.
    """
    message = tr(_FAILED_WITH_ACTION).format(job=job_label, reason=reason, action=tr(action_id))
    xbmcgui.Dialog().ok(tr(_ERROR), redact(message))


class Progress(abc.ABC):
    """Progress of a long job in stages, shared by the modal and the background dialog.

    A stage has a name and, if known, a total. ``advance`` counts items done. Updates are sent when
    the percent changes, or 0.2 s after the last one sent; a new stage is always sent. Every update
    after the first logs the time since the previous one (``progress.update``, ``kodi.perf``).

    Attributes:
        shows_notes: Whether the dialog shows a :meth:`note`; only the modal dialog does.
    """

    shows_notes: ClassVar[bool] = False

    def __init__(self) -> None:
        """Start with no stage, no note and no part."""
        self._note: str | None = None
        self._part: str | None = None
        self._stage = ""
        self._total: int | None = None
        self._unit: str | None = None
        self._done = 0
        self._sent_percent = _UNKNOWN
        self._sent_at = 0.0
        self._shown_at: float | None = None

    def note(self, message_id: int) -> None:
        """Keep a fixed text above the stage for the rest of this dialog; sends no update itself.

        Args:
            message_id: The text's string ID.
        """
        self._note = tr(message_id)

    def part(self, label_id: int) -> None:
        """Name the part of a job in parts; the background dialog heads the next stages with it.

        Args:
            label_id: The part label's string ID, such as ``1/2 Scan``.
        """
        self._part = tr(label_id)

    def stage(self, name_id: int, total: int | None = None, unit_id: int | None = None) -> None:
        """Start a stage and show it at once, its count at zero.

        Args:
            name_id: The stage name string ID.
            total: How many items the stage processes; ``None`` if not known in advance.
            unit_id: The string ID of what the stage counts, with a ``{count}`` placeholder such as
                ``{count} files``; ``None`` shows the bare count.
        """
        self._stage, self._total, self._done = tr(name_id), total, 0
        self._unit = None if unit_id is None else tr(unit_id)
        self._send(None)

    def advance(self, n: int = 1, detail: str | None = None) -> None:
        """Count items done in the current stage.

        Args:
            n: How many items were done.
            detail: The current folder (modal dialog only); credentials in it are hidden.
        """
        self._done += n
        unchanged = self._percent() == self._sent_percent
        if unchanged and time.time() - self._sent_at < _THROTTLE_SECONDS:
            return
        self._send(detail)

    def cancelled(self) -> bool:
        """Tell whether the job must stop: Kodi is shutting down. Only the modal dialog adds cancel.

        Returns:
            Whether Kodi is shutting down.
        """
        return monitor.aborted()

    def _percent(self) -> int:
        """Compute the bar value of the current stage.

        Returns:
            ``floor(done * 100 / total)``; ``100`` for an empty stage; ``-1`` without a total.
        """
        if self._total is None:
            return _UNKNOWN
        if self._total == 0:
            return 100
        return self._done * 100 // self._total

    def _counts(self) -> str:
        """Format the count of the current stage.

        Returns:
            ``1,234 / 2,900``, or ``1,234`` without a total, put in the stage unit if it has one
            (``1,234 / 2,900 files``).
        """
        counts = f"{self._done:,}"
        if self._total is not None:
            counts += f" / {self._total:,}"
        return counts if self._unit is None else self._unit.format(count=counts)

    def _send(self, detail: str | None) -> None:
        """Send the current state to the dialog and remember what was sent.

        Args:
            detail: The current folder, or ``None``.
        """
        now = time.time()
        if self._shown_at is not None:
            perf.log("progress.update", (now - self._shown_at) * 1000)
        self._shown_at = now
        self._sent_percent, self._sent_at = self._percent(), now
        self._show(self._sent_percent, detail)

    @abc.abstractmethod
    def _show(self, percent: int, detail: str | None) -> None:
        """Update the dialog.

        Args:
            percent: The bar value, ``-1`` to hide or keep it.
            detail: The current folder, or ``None``.
        """


class _ModalProgress(Progress):
    """Progress in ``DialogProgress``: the note if any, then the stage, then counts and folder."""

    shows_notes = True

    def __init__(self, dialog: xbmcgui.DialogProgress) -> None:
        """Wrap a created dialog.

        Args:
            dialog: The shown dialog.
        """
        super().__init__()
        self._dialog = dialog

    def _show(self, percent: int, detail: str | None) -> None:
        """Update the dialog.

        Args:
            percent: The bar value, ``-1`` to hide the bar.
            detail: The current folder, or ``None``.
        """
        counts = f"{self._counts()} - {detail}" if detail else self._counts()
        text = f"{self._stage}\n{counts}"
        if self._note is not None:
            text = f"{self._note}\n{text}"
        self._dialog.update(percent, redact(text))

    def cancelled(self) -> bool:
        """Tell whether the user pressed cancel or Kodi is shutting down.

        Returns:
            Whether the job must stop.
        """
        return self._dialog.iscanceled() or super().cancelled()


class _BackgroundProgress(Progress):
    """Progress in ``DialogProgressBG``: heading ``PictureLib: <stage>``, text the counts only.

    A job in parts heads its stages ``PictureLib: <part> — <stage>``. The dialog has no room for
    another line, so a note is not shown.
    """

    def __init__(self, dialog: xbmcgui.DialogProgressBG) -> None:
        """Wrap a created dialog.

        Args:
            dialog: The shown dialog.
        """
        super().__init__()
        self._dialog = dialog

    def _show(self, percent: int, detail: str | None) -> None:
        """Update the dialog; the folder is not shown.

        Args:
            percent: The bar value; ``-1`` keeps the previous one (Kodi ignores it).
            detail: The current folder, ignored.
        """
        stage = self._stage if self._part is None else f"{self._part} — {self._stage}"
        heading = f"{tr(_ADDON_NAME)}: {stage}"
        self._dialog.update(percent, heading=heading, message=self._counts())


@contextlib.contextmanager
def progress() -> Iterator[Progress]:
    """Show the modal, cancelable progress dialog for a job the user started.

    Yields:
        The progress to report to; the dialog closes when the block ends.
    """
    dialog = xbmcgui.DialogProgress()
    dialog.create(tr(_ADDON_NAME))
    try:
        yield _ModalProgress(dialog)
    finally:
        dialog.close()


class Waiting:
    """The "Waiting" window of a write job queued behind another one (research R3)."""

    def __init__(self, dialog: xbmcgui.DialogProgress) -> None:
        """Wrap a created dialog.

        Args:
            dialog: The shown dialog.
        """
        self._dialog = dialog

    def cancelled(self) -> bool:
        """Tell whether the user pressed cancel.

        Returns:
            Whether the user canceled.
        """
        return self._dialog.iscanceled()


@contextlib.contextmanager
def waiting() -> Iterator[Waiting]:
    """Show the modal, cancelable "Waiting" window: its title and why the job waits.

    How long the wait lasts is unknown, so the bar is hidden (research R15).

    Yields:
        The window, to check for cancel; it closes when the block ends.
    """
    dialog = xbmcgui.DialogProgress()
    dialog.create(tr(_WAITING))
    try:
        dialog.update(_UNKNOWN, tr(_WAITING_REASON))
        yield Waiting(dialog)
    finally:
        dialog.close()


@contextlib.contextmanager
def background_progress() -> Iterator[Progress]:
    """Show the background progress dialog, for jobs the service runs.

    Yields:
        The progress to report to; the dialog closes when the block ends.
    """
    dialog = xbmcgui.DialogProgressBG()
    dialog.create(tr(_ADDON_NAME))
    try:
        yield _BackgroundProgress(dialog)
    finally:
        dialog.close()
