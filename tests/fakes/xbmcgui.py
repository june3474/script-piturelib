"""Fake ``xbmcgui`` (Kodi 20 Nexus) backed by ``fakekodi`` (tasks T009).

- Dialogs that ask the user something take their answer from ``fakekodi.state.dialog_script``;
  a call the script does not expect fails the test. ``ok`` and ``notification`` only record.
- Progress dialogs record what they show after each ``update`` (research R15).
- ``WindowXMLDialog`` does not read XML: controls come from ``fakekodi.state.window_layouts`` and
  ``doModal`` delivers ``fakekodi.state.window_events`` until the window closes.
- Kodi's main loop (T179): a ``ListItem`` call that takes Kodi's GUI lock runs a main-loop pass
  (:func:`_main_loop_pass`), in which a shown window whose focused list is empty loses the focus.

Attributes named ``fake_*`` exist only for tests to inspect; real Kodi has no such attribute.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Sequence, TypeVar, cast

import fakekodi
import xbmc
from fakekodi import DialogCall, ProgressRecord, ProgressUpdate

# Action IDs from Kodi's xbmc/input/actions/ActionIDs.h (research R14, album-manager-ui.md §1).
ACTION_MOVE_UP = 3
ACTION_MOVE_DOWN = 4
ACTION_PAGE_UP = 5
ACTION_PAGE_DOWN = 6
ACTION_SELECT_ITEM = 7
ACTION_HIGHLIGHT_ITEM = 8
ACTION_PREVIOUS_MENU = 10
ACTION_PAUSE = 12
# Kodi's ActionIDs.h names the number keys REMOTE_0..REMOTE_9, without the ACTION_ prefix.
REMOTE_0 = 58
REMOTE_1 = 59
REMOTE_2 = 60
REMOTE_3 = 61
REMOTE_4 = 62
REMOTE_5 = 63
REMOTE_6 = 64
REMOTE_7 = 65
REMOTE_8 = 66
REMOTE_9 = 67
ACTION_NAV_BACK = 92
ACTION_CONTEXT_MENU = 117

DLG_YESNO_NO_BTN = 10
DLG_YESNO_YES_BTN = 11
INPUT_ALPHANUM = 0

_T = TypeVar("_T")


def getCurrentWindowId() -> int:
    """Return the active window's ID (Kodi: the top of the window history, never a dialog).

    Returns:
        ``fakekodi.state.window_id``.
    """
    return fakekodi.state.window_id


class Window:
    """A Kodi window, for reading and writing its properties."""

    def __init__(self, existingWindowId: int = -1, /) -> None:
        """Attach to an existing window, such as the home window (10000), or a new one.

        Positional only: Kodi ignores keyword arguments here (``python:nokwds``), so
        ``Window(existingWindowId=10000)`` would silently make a new window.

        Args:
            existingWindowId: The window ID; ``-1`` for a new window.
        """
        self._window_id = existingWindowId
        self._own_properties: dict[str, str] = {}

    def _properties(self) -> dict[str, str]:
        """Find this window's property store.

        Returns:
            The properties of the existing window in Kodi, or this new window's own.
        """
        if self._window_id == -1:
            return self._own_properties
        return fakekodi.state.window_properties.setdefault(self._window_id, {})

    def getProperty(self, key: str) -> str:
        """Read a property. Keys are case-insensitive.

        Args:
            key: The property name.

        Returns:
            The value, or an empty string.
        """
        return self._properties().get(key.lower(), "")

    def setProperty(self, key: str, value: str) -> None:
        """Set a property. Keys are case-insensitive.

        Args:
            key: The property name.
            value: The value.
        """
        self._properties()[key.lower()] = value

    def clearProperty(self, key: str) -> None:
        """Remove a property. Keys are case-insensitive.

        Args:
            key: The property name.
        """
        self._properties().pop(key.lower(), None)

    def clearProperties(self) -> None:
        """Remove every property of the window."""
        self._properties().clear()


def _next_response(method: str, args: dict[str, object]) -> object:
    """Record a dialog call and take its scripted response.

    Args:
        method: The ``Dialog`` method name.
        args: The call's arguments by Kodi parameter name.

    Returns:
        The scripted response.

    Raises:
        AssertionError: If no response is scripted, or the next one is for another method.
    """
    fakekodi.state.dialog_calls.append(DialogCall(method, args))
    if not fakekodi.state.dialog_script:
        raise AssertionError(f"unexpected Dialog.{method}({args}): no scripted response")
    expected, response = fakekodi.state.dialog_script.popleft()
    if expected != method:
        raise AssertionError(f"Dialog.{method}({args}) called, but the script expects {expected}")
    return response


def _respond(method: str, args: dict[str, object], kind: type[_T]) -> _T:
    """Record a dialog call and take its scripted response of a given type.

    Args:
        method: The ``Dialog`` method name.
        args: The call's arguments by Kodi parameter name.
        kind: The type the real method returns.

    Returns:
        The scripted response.

    Raises:
        TypeError: If the scripted response has another type.
    """
    response = _next_response(method, args)
    if not isinstance(response, kind) or (isinstance(response, bool) and kind is not bool):
        raise TypeError(f"scripted Dialog.{method} response {response!r} is not {kind.__name__}")
    return response


class Dialog:
    """Kodi's standard dialogs."""

    def ok(self, heading: str, message: str) -> bool:
        """Show a message. Recorded only; the user always confirms.

        Args:
            heading: The title.
            message: The text.

        Returns:
            ``True``.
        """
        fakekodi.state.dialog_calls.append(
            DialogCall("ok", {"heading": heading, "message": message})
        )
        return True

    def yesno(
        self,
        heading: str,
        message: str,
        nolabel: str = "",
        yeslabel: str = "",
        autoclose: int = 0,
        defaultbutton: int = DLG_YESNO_NO_BTN,
    ) -> bool:
        """Ask a yes/no question.

        Args:
            heading: The title.
            message: The question.
            nolabel: The "no" button label.
            yeslabel: The "yes" button label.
            autoclose: Milliseconds before the dialog closes itself; ``0`` never.
            defaultbutton: The initially focused button.

        Returns:
            The scripted answer.
        """
        args: dict[str, object] = {
            "heading": heading,
            "message": message,
            "nolabel": nolabel,
            "yeslabel": yeslabel,
            "autoclose": autoclose,
            "defaultbutton": defaultbutton,
        }
        return _respond("yesno", args, bool)

    def yesnocustom(
        self,
        heading: str,
        message: str,
        customlabel: str,
        nolabel: str = "",
        yeslabel: str = "",
        autoclose: int = 0,
        defaultbutton: int = DLG_YESNO_NO_BTN,
    ) -> int:
        """Ask a question with a third, custom button (Kodi 19+).

        Args:
            heading: The title.
            message: The question.
            customlabel: The custom button label.
            nolabel: The "no" button label.
            yeslabel: The "yes" button label.
            autoclose: Milliseconds before the dialog closes itself; ``0`` never.
            defaultbutton: The initially focused button.

        Returns:
            The scripted answer: ``-1`` cancelled, ``0`` no, ``1`` yes, ``2`` custom.

        Raises:
            ValueError: If the scripted answer is none of those.
        """
        args: dict[str, object] = {
            "heading": heading,
            "message": message,
            "customlabel": customlabel,
            "nolabel": nolabel,
            "yeslabel": yeslabel,
            "autoclose": autoclose,
            "defaultbutton": defaultbutton,
        }
        answer = _respond("yesnocustom", args, int)
        if answer not in (-1, 0, 1, 2):
            raise ValueError(f"Kodi's yesnocustom never returns {answer}")
        return answer

    def select(
        self,
        heading: str,
        list: list[str],
        autoclose: int = 0,
        preselect: int = -1,
        useDetails: bool = False,
    ) -> int:
        """Let the user pick one entry.

        Args:
            heading: The title.
            list: The entries.
            autoclose: Milliseconds before the dialog closes itself; ``0`` never.
            preselect: The initially selected index.
            useDetails: Whether entries are ``ListItem`` details.

        Returns:
            The scripted index; ``-1`` for cancel.
        """
        args: dict[str, object] = {
            "heading": heading,
            "list": list,
            "autoclose": autoclose,
            "preselect": preselect,
            "useDetails": useDetails,
        }
        return _respond("select", args, int)

    def multiselect(
        self,
        heading: str,
        options: list[str],
        autoclose: int = 0,
        preselect: list[int] | None = None,
        useDetails: bool = False,
    ) -> list[int] | None:
        """Let the user pick several entries.

        Args:
            heading: The title.
            options: The entries.
            autoclose: Milliseconds before the dialog closes itself; ``0`` never.
            preselect: The initially selected indexes.
            useDetails: Whether entries are ``ListItem`` details.

        Returns:
            The scripted indexes, or ``None`` for cancel.

        Raises:
            TypeError: If the scripted response is neither ``None`` nor a list of indexes.
        """
        args: dict[str, object] = {
            "heading": heading,
            "options": options,
            "autoclose": autoclose,
            "preselect": preselect,
            "useDetails": useDetails,
        }
        response = _next_response("multiselect", args)
        if response is None:
            return None
        if not isinstance(response, list) or not all(isinstance(i, int) for i in response):
            raise TypeError(f"scripted Dialog.multiselect response {response!r} is not a list")
        return cast("list[int]", response)

    def input(
        self,
        heading: str,
        defaultt: str = "",
        type: int = INPUT_ALPHANUM,
        option: int = 0,
        autoclose: int = 0,
    ) -> str:
        """Let the user type text.

        Args:
            heading: The title.
            defaultt: The initial text.
            type: The keyboard type.
            option: Keyboard options.
            autoclose: Milliseconds before the dialog closes itself; ``0`` never.

        Returns:
            The scripted text; empty for cancel.
        """
        args: dict[str, object] = {
            "heading": heading,
            "defaultt": defaultt,
            "type": type,
            "option": option,
            "autoclose": autoclose,
        }
        return _respond("input", args, str)

    def browse(
        self,
        type: int,
        heading: str,
        shares: str,
        mask: str = "",
        useThumbs: bool = False,
        treatAsFolder: bool = False,
        defaultt: str = "",
        enableMultiple: bool = False,
    ) -> str | list[str]:
        """Let the user pick a folder (type 0) or a file (type 1).

        Args:
            type: ``0`` folder, ``1`` file, ``2`` image.
            heading: The title.
            shares: Which sources to offer, such as ``"files"``.
            mask: File extensions to show, such as ``".json"``.
            useThumbs: Whether to show thumbnails.
            treatAsFolder: Whether to browse into archives and playlists.
            defaultt: The initial path.
            enableMultiple: Whether several files can be picked.

        Returns:
            The scripted path; ``defaultt`` for cancel in Kodi.
        """
        args: dict[str, object] = {
            "type": type,
            "heading": heading,
            "shares": shares,
            "mask": mask,
            "useThumbs": useThumbs,
            "treatAsFolder": treatAsFolder,
            "defaultt": defaultt,
            "enableMultiple": enableMultiple,
        }
        return _respond("browse", args, str)

    def notification(
        self, heading: str, message: str, icon: str = "", time: int = 0, sound: bool = True
    ) -> None:
        """Show a toast. Recorded only.

        Args:
            heading: The title.
            message: The text.
            icon: The icon.
            time: Milliseconds to show it.
            sound: Whether to play the notification sound.
        """
        args: dict[str, object] = {
            "heading": heading,
            "message": message,
            "icon": icon,
            "time": time,
            "sound": sound,
        }
        fakekodi.state.dialog_calls.append(DialogCall("notification", args))

    def contextmenu(self, list: list[str]) -> int:
        """Show a context menu.

        Args:
            list: The entries.

        Returns:
            The scripted index; ``-1`` for cancel.
        """
        return _respond("contextmenu", {"list": list}, int)


class DialogProgress:
    """The modal progress dialog. Records what it shows after each ``update``."""

    def __init__(self) -> None:
        """Create the dialog object; ``create`` shows it."""
        self._record: ProgressRecord | None = None
        self._message = ""

    def _shown(self) -> ProgressRecord:
        """Return the record of the shown dialog.

        Returns:
            The record.

        Raises:
            RuntimeError: If ``create`` was not called.
        """
        if self._record is None:
            raise RuntimeError("DialogProgress used before create()")
        return self._record

    def create(self, heading: str, message: str = "") -> None:
        """Show the dialog.

        Args:
            heading: The title.
            message: The text.
        """
        self._record = ProgressRecord("modal", heading, message)
        self._message = message
        fakekodi.state.progress.append(self._record)

    def update(self, percent: int, message: str = "") -> None:
        """Change the bar and text. A percent outside 0-100 hides the bar.

        Args:
            percent: The percentage.
            message: The new text; empty keeps the old one.
        """
        record = self._shown()
        if message:
            self._message = message
        shown = percent if 0 <= percent <= 100 else None
        record.updates.append(ProgressUpdate(shown, record.heading, self._message))

    def iscanceled(self) -> bool:
        """Tell whether the user canceled, by ``fakekodi.state.cancel_progress_when``.

        Returns:
            Whether the dialog was canceled; stays true once true.
        """
        record = self._shown()
        rule = fakekodi.state.cancel_progress_when
        if not record.canceled and rule is not None and rule(record.updates):
            record.canceled = True
        return record.canceled

    def close(self) -> None:
        """Close the dialog."""
        self._shown().closed = True


class DialogProgressBG:
    """The background progress dialog. Records what it shows after each ``update``."""

    def __init__(self) -> None:
        """Create the dialog object; ``create`` shows it."""
        self._record: ProgressRecord | None = None
        self._percent = 0
        self._heading = ""
        self._message = ""

    def _shown(self) -> ProgressRecord:
        """Return the record of the shown dialog.

        Returns:
            The record.

        Raises:
            RuntimeError: If ``create`` was not called.
        """
        if self._record is None:
            raise RuntimeError("DialogProgressBG used before create()")
        return self._record

    def create(self, heading: str, message: str = "") -> None:
        """Show the dialog.

        Args:
            heading: The title.
            message: The text.
        """
        self._record = ProgressRecord("background", heading, message)
        self._heading, self._message = heading, message
        fakekodi.state.progress.append(self._record)

    def update(self, percent: int = 0, heading: str = "", message: str = "") -> None:
        """Change the bar and texts. Out-of-range percents and empty texts change nothing.

        Args:
            percent: The percentage.
            heading: The new title; empty keeps the old one.
            message: The new text; empty keeps the old one.
        """
        record = self._shown()
        if 0 <= percent <= 100:
            self._percent = percent
        self._heading = heading or self._heading
        self._message = message or self._message
        record.updates.append(ProgressUpdate(self._percent, self._heading, self._message))

    def isFinished(self) -> bool:
        """Tell whether the dialog was closed.

        Returns:
            Whether ``close`` was called.
        """
        return self._shown().closed

    def close(self) -> None:
        """Close the dialog."""
        self._shown().closed = True


def _main_loop_pass() -> None:
    """Run a pass of Kodi's main loop, as one may run before a GUI-locked call goes on (T179).

    ``XBMCAddonUtils::GuiLock`` (``legacy/AddonUtils.cpp``), taken by every ``ListItem`` method
    the fake has (``legacy/ListItem.cpp``, Kodi 20.5 and 21.3) unless the item is offscreen, waits
    for ``CApplication::LockFrameMoveGuard``; the main thread opens it once per pass, in
    ``CApplication::FrameMove``. A pass dispatches the GUI messages Python queued
    (``CApplication::Process``) and processes every shown window (``CGUIWindowManager::Process``
    -> ``CGUIWindow::DoProcess``). The fake's controls change at once, so the pass sees what the
    earlier calls queued; it runs at every such call, the worst case.
    """
    for window in fakekodi.state.windows:
        if window._open:
            window._process()


def _leading_int(text: str) -> int:
    """Read a number as C's ``strtol`` and ``atoi`` do.

    Args:
        text: The text.

    Returns:
        The number the text starts with; 0 if it starts with none.
    """
    found = re.match(r"\s*[+-]?[0-9]+", text)
    return int(found.group()) if found else 0


def _date_time(*parts: int) -> str | None:
    """Build a date-time as Kodi's ``CDateTime`` accepts it.

    Args:
        *parts: Year, month, day and optionally hour, minute and second.

    Returns:
        ``YYYY-MM-DD HH:MM:SS``; ``None`` for no real time or one before 1601, where Kodi's
        ``FILETIME`` starts.
    """
    try:
        made = datetime(*parts)  # type: ignore[arg-type]
    except ValueError:
        return None
    return None if made.year < 1601 else made.strftime("%Y-%m-%d %H:%M:%S")


def _read_date_time(text: str) -> str | None:
    """Read a date-time text as ``ListItem::setDateTimeRaw`` does (20.5 and 21.3).

    A text of exactly 10 characters is DD.MM.YYYY. Any other goes to
    ``CDateTime::SetFromW3CDateTime``, which reads a time only after a ``T``.

    Args:
        text: The text.

    Returns:
        ``YYYY-MM-DD HH:MM:SS``, or ``None`` if it gives no valid date-time.

    Raises:
        NotImplementedError: For a time zone, which Kodi converts to local time.
    """
    if len(text) == 10:
        return _date_time(_leading_int(text[-4:]), _leading_int(text[3:7]), _leading_int(text[:2]))
    date, _, time = text.partition("T")
    if re.search("[-+Z]", time):
        raise NotImplementedError(f"fake ListItem.setDateTime does not model the zone of {text!r}")
    month, day = (date[5:7], date[8:10]) if len(date) >= 10 else ("1", "1")
    hour, minute = (time[:2], time[3:5]) if len(time) >= 5 else ("0", "0")
    second = time[6:8] if len(time) >= 8 else "0"
    return _date_time(
        *(_leading_int(part) for part in (date[:4], month, day, hour, minute, second))
    )


class ListItem:
    """An item for lists and plugin directories.

    Each method but the constructor runs :func:`_main_loop_pass` first unless the item is
    offscreen, as each takes Kodi's GUI lock.
    """

    def __init__(
        self, label: str = "", label2: str = "", path: str = "", offscreen: bool = False
    ) -> None:
        """Create an item.

        Args:
            label: The main label.
            label2: The second label.
            path: The item path.
            offscreen: Whether the item is created outside the GUI thread: its methods then take
                no GUI lock (``GuiLock(languageHook, m_offscreen)``).
        """
        self._offscreen = offscreen
        self._label, self._label2, self._path = label, label2, path
        self._art: dict[str, str] = {}
        self._properties: dict[str, str] = {}
        self._selected = False
        self._picture_tag: xbmc.InfoTagPicture | None = None
        self.fake_has_picture_info = False
        self.fake_size = 0
        self.fake_date_time: str | None = None

    def _gui_lock(self) -> None:
        """Take Kodi's GUI lock for a call, unless offscreen: count it and run a main-loop pass."""
        if not self._offscreen:
            fakekodi.state.gui_lock_calls += 1
            _main_loop_pass()

    def getLabel(self) -> str:
        """Return the main label.

        Returns:
            The label.
        """
        self._gui_lock()
        return self._label

    def setLabel(self, label: str) -> None:
        """Set the main label.

        Args:
            label: The label.
        """
        self._gui_lock()
        self._label = label

    def getLabel2(self) -> str:
        """Return the second label.

        Returns:
            The label.
        """
        self._gui_lock()
        return self._label2

    def setLabel2(self, label: str) -> None:
        """Set the second label.

        Args:
            label: The label.
        """
        self._gui_lock()
        self._label2 = label

    def getPath(self) -> str:
        """Return the item path.

        Returns:
            The path.
        """
        self._gui_lock()
        return self._path

    def setPath(self, path: str) -> None:
        """Set the item path.

        Args:
            path: The path.
        """
        self._gui_lock()
        self._path = path

    def setArt(self, dictionary: dict[str, str]) -> None:
        """Add or replace art; other art types stay.

        Args:
            dictionary: Art type to image path.
        """
        self._gui_lock()
        self._art.update(dictionary)

    def getArt(self, key: str) -> str:
        """Return one art image.

        Args:
            key: The art type, such as ``"thumb"``.

        Returns:
            The image path, or an empty string.
        """
        self._gui_lock()
        return self._art.get(key, "")

    def setProperty(self, key: str, value: str) -> None:
        """Set a property. Keys are case-insensitive.

        Args:
            key: The property name.
            value: The value.
        """
        self._gui_lock()
        self._properties[key.lower()] = value

    def getProperty(self, key: str) -> str:
        """Read a property. Keys are case-insensitive.

        Args:
            key: The property name.

        Returns:
            The value, or an empty string.
        """
        self._gui_lock()
        return self._properties.get(key.lower(), "")

    def select(self, selected: bool) -> None:
        """Mark the item selected or not (``ListItem.IsSelected`` in skins).

        Args:
            selected: Whether the item is selected.
        """
        self._gui_lock()
        self._selected = selected

    def isSelected(self) -> bool:
        """Tell whether the item is selected.

        Returns:
            Whether it is selected.
        """
        self._gui_lock()
        return self._selected

    def getPictureInfoTag(self) -> xbmc.InfoTagPicture:
        """Return the item's picture info (``xbmc.InfoTagPicture``), created on first use.

        Once the tag exists, whatever it holds, Kodi takes the item for a picture, never a video
        (``CFileItem::IsPicture``, ``CFileItem::IsVideo``). ``fake_has_picture_info`` tells whether
        it exists: a test that a video item has none cannot call this method, which creates it.

        Returns:
            The same tag on every call.
        """
        self._gui_lock()
        if self._picture_tag is None:
            self._picture_tag = xbmc.InfoTagPicture()
            self.fake_has_picture_info = True
        return self._picture_tag

    def setInfo(self, type: str, infoLabels: dict[str, str]) -> None:
        """Set info labels; only the picture size is modelled (T252).

        Kodi (``ListItem::setInfo``, 20.5 and 21.3) compares ``type`` without case and lower-cases
        the keys. For ``"pictures"``, ``"size"`` sets the item's ``m_dwSize`` from the text with
        ``strtoll``, which keeps no error, so the fake takes only a decimal string of a
        non-negative integer. Only ``exif:*`` keys create a picture info tag, so the size alone
        leaves a video item a video. ``fake_size`` holds the size, 0 until set as in Kodi.

        Args:
            type: The info type.
            infoLabels: Key to value.

        Raises:
            NotImplementedError: For another type or key, which the fake does not model.
            ValueError: For a size that is not a decimal string of a non-negative integer.
        """
        self._gui_lock()
        if type.lower() != "pictures":
            raise NotImplementedError(f"fake ListItem.setInfo does not model type {type!r}")
        for key, value in infoLabels.items():
            if key.lower() != "size":
                raise NotImplementedError(f"fake ListItem.setInfo does not model key {key!r}")
            if not isinstance(value, str) or not value.isascii() or not value.isdigit():
                raise ValueError(f"size {value!r} is not a decimal string of a byte count")
            self.fake_size = int(value)

    def setDateTime(self, dateTime: str) -> None:
        """Set the item's date-time (``m_dateTime``), which Kodi's sort by date reads.

        ``fake_date_time`` holds it as ``YYYY-MM-DD HH:MM:SS``, ``None`` while it is not valid.

        Args:
            dateTime: The text, read as :func:`_read_date_time` says.
        """
        self._gui_lock()
        self.fake_date_time = _read_date_time(dateTime)


class Action:
    """A user action delivered to ``onAction``."""

    def __init__(self) -> None:
        """Create an action with Kodi's default ID, ``-1``.

        Kodi's ``Action()`` takes no arguments; Kodi itself builds actions with an ID (from a
        ``CAction``, hidden from Python), as ``fakekodi.press`` and ``fakekodi.key`` do.
        """
        self._id = -1
        self._button_code = 0

    def getId(self) -> int:
        """Return the action ID.

        Returns:
            One of the ``ACTION_*`` constants.
        """
        return self._id

    def getButtonCode(self) -> int:
        """Return the code of the button or key that caused the action.

        Returns:
            The code; 0 if none.
        """
        return self._button_code


class Control:
    """A control. Python cannot create a plain ``Control``: Kodi's constructor is protected.

    Controls of an XML window are built by the window, as Kodi builds them for ``getControl``,
    without the Python constructor; Python code creates a subclass with its position arguments.
    """

    def __init__(self) -> None:
        """Refuse to create the control, as Kodi does (it gives ``Control`` no ``tp_new``).

        Raises:
            TypeError: Always.
        """
        raise TypeError("cannot create 'xbmcgui.Control' instances")

    def _setup(self) -> None:
        """Give a new control its initial state; the window that owns it sets its ID."""
        self._id = 0
        self.fake_enabled = True
        self.fake_visible = True

    def getId(self) -> int:
        """Return the control ID.

        Returns:
            The ID from the window layout.
        """
        return self._id

    def _can_focus(self) -> bool:
        """Tell whether the control can take the focus (``CGUIControl::CanFocus``; T179).

        Returns:
            True: the fake does not model hidden or disabled controls refusing it.
        """
        return True

    def setEnabled(self, enabled: bool) -> None:
        """Enable or disable the control.

        Args:
            enabled: Whether the control is enabled.
        """
        self.fake_enabled = enabled

    def setVisible(self, visible: bool) -> None:
        """Show or hide the control.

        Args:
            visible: Whether the control is visible.
        """
        self.fake_visible = visible


class _LabelSetter(Control):
    """A control whose label can be set.

    Kodi 21.3's ``ControlButton::setLabel`` and ``ControlRadioButton::setLabel``
    (xbmc/interfaces/legacy/Control.cpp, lines 256 and 648) take a label only if it is not empty
    (``if (!label.empty()) strText = label;``, the same for ``label2``) and show the text kept:
    ``setLabel("")`` leaves the old text. ``ControlLabel::setLabel`` sets it always.

    Attributes:
        _KEEPS_TEXT_ON_EMPTY: Whether ``setLabel("")`` keeps the text: True for buttons and radio
            buttons, False for labels. The fake keeps no ``label2``.
    """

    _KEEPS_TEXT_ON_EMPTY = True

    def __init__(self, x: int, y: int, width: int, height: int, label: str) -> None:
        """Create the control with Kodi's required arguments; the position is ignored.

        Args:
            x: The left edge.
            y: The top edge.
            width: The width.
            height: The height.
            label: The label.
        """
        self._setup()
        self._label = label

    def _setup(self) -> None:
        """Give a new control an empty label."""
        super()._setup()
        self._label = ""

    def setLabel(
        self,
        label: str = "",
        font: str | None = None,
        textColor: str | None = None,
        disabledColor: str | None = None,
        shadowColor: str | None = None,
        focusedColor: str | None = None,
        label2: str = "",
    ) -> None:
        """Set the label; an empty one keeps a button's text; styling arguments are ignored.

        Args:
            label: The label.
            font: The font.
            textColor: The text colour.
            disabledColor: The disabled colour.
            shadowColor: The shadow colour.
            focusedColor: The focused colour.
            label2: The second label.
        """
        if label or not self._KEEPS_TEXT_ON_EMPTY:
            self._label = label


class _LabelControl(_LabelSetter):
    """A control whose label can be set and read."""

    def getLabel(self) -> str:
        """Return the label.

        Returns:
            The label.
        """
        return self._label


class ControlButton(_LabelControl):
    """A button."""


class ControlLabel(_LabelControl):
    """A text label: ``setLabel("")`` empties it."""

    _KEEPS_TEXT_ON_EMPTY = False


class ControlRadioButton(_LabelSetter):
    """A toggle button. Kodi gives it ``setLabel`` but no ``getLabel``."""

    def _setup(self) -> None:
        """Give a new toggle an empty label, turned off."""
        super()._setup()
        self._selected = False

    def setSelected(self, selected: bool) -> None:
        """Turn the toggle on or off.

        Args:
            selected: Whether it is on.
        """
        self._selected = selected

    def isSelected(self) -> bool:
        """Tell whether the toggle is on.

        Returns:
            Whether it is on.
        """
        return self._selected


class ControlFadeLabel(Control):
    """A label that cycles through its labels, scrolling each that is too wide (T175).

    Kodi gives it no ``setLabel`` or ``getLabel``: Python adds labels and removes them all.
    """

    def __init__(self, x: int, y: int, width: int, height: int) -> None:
        """Create the control with Kodi's required arguments; the position is ignored.

        Args:
            x: The left edge.
            y: The top edge.
            width: The width.
            height: The height.
        """
        self._setup()

    def _setup(self) -> None:
        """Give a new fade label no labels."""
        super()._setup()
        self.fake_labels: list[str] = []

    def addLabel(self, label: str) -> None:
        """Add a label to cycle through.

        Args:
            label: The label.
        """
        self.fake_labels.append(label)

    def reset(self) -> None:
        """Remove every label."""
        self.fake_labels = []


class ControlImage(Control):
    """An image."""

    def __init__(self, x: int, y: int, width: int, height: int, filename: str) -> None:
        """Create the control with Kodi's required arguments; the position is ignored.

        Args:
            x: The left edge.
            y: The top edge.
            width: The width.
            height: The height.
            filename: The image path.
        """
        self._setup()
        self.fake_image = filename

    def _setup(self) -> None:
        """Give a new image control no image."""
        super()._setup()
        self.fake_image = ""

    def setImage(self, imageFilename: str, useCache: bool = True) -> None:
        """Show an image.

        Args:
            imageFilename: The image path.
            useCache: Whether Kodi may cache the texture.
        """
        self.fake_image = imageFilename


class ControlList(Control):
    """A list of ``ListItem`` with one selected position."""

    def __init__(self, x: int, y: int, width: int, height: int) -> None:
        """Create the list with Kodi's required arguments; the position is ignored.

        Args:
            x: The left edge.
            y: The top edge.
            width: The width.
            height: The height.
        """
        self._setup()

    def _setup(self) -> None:
        """Give a new list no items."""
        super()._setup()
        self._items: list[ListItem] = []
        self._position = -1

    def addItem(self, item: str | ListItem, sendMessage: bool = True) -> None:
        """Append an item; the first item becomes selected.

        Args:
            item: A label or an item.
            sendMessage: Whether Kodi refreshes the list at once.
        """
        self._items.append(ListItem(item) if isinstance(item, str) else item)
        if self._position == -1:
            self._position = 0

    def addItems(self, items: Sequence[str | ListItem]) -> None:
        """Append items in one call: Kodi posts one ``GUI_MSG_LABEL_BIND`` for all (T179).

        ``ControlList::addItems`` (``legacy/Control.cpp``, Kodi 20.5 and 21.3) adds each item
        without a message, then sends the whole list once.

        Args:
            items: Labels or items.
        """
        for item in items:
            self.addItem(item, False)

    def reset(self) -> None:
        """Remove every item."""
        self._items = []
        self._position = -1

    def size(self) -> int:
        """Return the number of items.

        Returns:
            The number of items.
        """
        return len(self._items)

    def _can_focus(self) -> bool:
        """Tell whether the list can take the focus (``CGUIBaseContainer::CanFocus``; T179).

        Returns:
            Whether it has items.
        """
        return bool(self._items)

    def getListItem(self, index: int) -> ListItem:
        """Return the item at a position.

        Args:
            index: The position.

        Returns:
            The item.

        Raises:
            RuntimeError: If the position is out of range.
        """
        if not 0 <= index < len(self._items):
            raise RuntimeError(f"Index out of range: {index}")
        return self._items[index]

    def selectItem(self, item: int) -> None:
        """Move the selection.

        Args:
            item: The position to select.
        """
        self._position = item

    def getSelectedPosition(self) -> int:
        """Return the selected position.

        Returns:
            The position, or ``-1`` for an empty list.
        """
        return self._position

    def getSelectedItem(self) -> ListItem | None:
        """Return the selected item.

        Returns:
            The item, or ``None`` for an empty list.
        """
        return self._items[self._position] if self._items else None


class WindowXMLDialog(Window):
    """A dialog window from an addon skin XML file."""

    def __init__(
        self,
        xmlFilename: str,
        scriptPath: str,
        defaultSkin: str = "Default",
        defaultRes: str = "720p",
        /,
    ) -> None:
        """Create the window with fresh controls from ``fakekodi.state.window_layouts``.

        Positional only: Kodi ignores keyword arguments here (``python:nokwds``).

        Args:
            xmlFilename: The XML file name, such as ``"script-picturelib-albums.xml"``.
            scriptPath: The addon path.
            defaultSkin: The skin folder to fall back to.
            defaultRes: The resolution folder to fall back to.
        """
        super().__init__()
        self._xml = xmlFilename
        self._controls: dict[int, Control] = {}
        for control_id, kind in fakekodi.state.window_layouts.get(xmlFilename, {}).items():
            control = kind.__new__(kind)  # As Kodi builds it: no Python constructor.
            control._setup()
            control._id = control_id
            self._controls[control_id] = control
        self._focus: int | None = None
        self._open = False
        fakekodi.state.windows.append(self)

    def doModal(self) -> None:
        """Show the window: ``onInit``, then scripted input until ``close``.

        Raises:
            AssertionError: If the window is still open when the scripted input runs out.
        """
        self._open = True
        self.onInit()
        while self._open:
            if not fakekodi.state.window_events:
                raise AssertionError(f"{self._xml} is still open but no scripted input is left")
            fakekodi.state.window_events.popleft()(self)

    def close(self) -> None:
        """Close the window, ending ``doModal``."""
        self._open = False

    def getControl(self, iControlId: int) -> Control:
        """Return a control.

        Args:
            iControlId: The control ID.

        Returns:
            The control.

        Raises:
            RuntimeError: If the window has no such control.
        """
        if iControlId not in self._controls:
            raise RuntimeError(f"Non-Existent Control {iControlId}")
        return self._controls[iControlId]

    def setFocusId(self, iControlId: int) -> None:
        """Focus a control.

        Args:
            iControlId: The control ID.
        """
        self._focus = iControlId

    def getFocusId(self) -> int:
        """Return the focused control.

        Returns:
            The control ID.

        Raises:
            RuntimeError: If no control has focus.
        """
        if self._focus is None:
            raise RuntimeError("No control in this window has focus")
        return self._focus

    def _focus_default(self) -> None:
        """Send the focus to the default control, as Kodi's ``GUI_MSG_SETFOCUS`` does (T179).

        ``CGUIWindow::OnMessage`` ignores it for control 0 (no ``<defaultcontrol>``); otherwise
        it unfocuses the focused control, and the default control takes the focus if it can
        (``CGUIControl::OnMessage``; else Kodi logs "has been asked to focus, but it can't").
        """
        default = fakekodi.state.window_default_controls.get(self._xml, 0)
        if not default:
            return
        control = self._controls.get(default)
        self._focus = default if control is not None and control._can_focus() else None

    def _process(self) -> None:
        """Process the shown window in a main-loop pass (``CGUIWindow::DoProcess``; T179).

        A focused control that cannot take the focus, such as an empty list, sends it to the
        default control.
        """
        focused = self._controls.get(self._focus) if self._focus is not None else None
        if focused is not None and not focused._can_focus():
            self._focus_default()

    def _ok_key(self) -> None:
        """Handle OK from a keyboard or remote (``ACTION_SELECT_ITEM``) as Kodi does (T179).

        ``CGUIWindow::OnAction`` gives it to the focused control, which turns it into a click
        (``onClick``); with no control focused it only focuses the default control. Then
        ``WindowXML::OnAction`` calls Python's ``onAction`` either way.
        """
        if self._focus is None:
            self._focus_default()
        else:
            self.onClick(self._focus)
        action = Action()
        action._id = ACTION_SELECT_ITEM
        self.onAction(action)

    def onInit(self) -> None:
        """Handle the window opening. Does nothing unless overridden."""

    def onAction(self, action: Action) -> None:
        """Handle an action. By default back and previous-menu close the window, as in Kodi.

        Args:
            action: The action.
        """
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()

    def onClick(self, controlId: int) -> None:
        """Handle a click. Does nothing unless overridden.

        Args:
            controlId: The clicked control.
        """
