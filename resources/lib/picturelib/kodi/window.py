"""The addon's own skin windows (tasks T094, album-manager-ui.md §1, research R14).

- Every management window is an ``xbmcgui.WindowXMLDialog`` over an XML file of the addon's
  ``resources/skins/Default/1080i`` folder, opened modally with :func:`show`.
- The action IDs the windows react to are named here, so the ``ui`` layer never imports
  ``xbmcgui`` (plan.md "Structure Decision").
- Kodi's active window (:func:`current_window_id`, :func:`is_active`) and the folder its media
  window shows (:func:`folder_path`) let a script follow a window it opened with a builtin.
- :func:`media_path` gives the absolute path of an image the addon ships in its skin's ``media``
  folder: Kodi resolves bare texture names in the addon's XML there, but not list item art.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, TypeVar, cast

import xbmc
import xbmcaddon
import xbmcgui

# The actions of album-manager-ui.md §1 (Kodi's ActionIDs.h).
HIGHLIGHT_ITEM = xbmcgui.ACTION_HIGHLIGHT_ITEM
PAUSE = xbmcgui.ACTION_PAUSE
REMOTE_0 = xbmcgui.REMOTE_0
# The number keys 0-9 by digit: Kodi's default keymap (<global><keyboard>) sends the keyboard's
# top-row and keypad digits as Number0-Number9, these actions (date window, T238).
REMOTE_DIGITS = (
    xbmcgui.REMOTE_0,
    xbmcgui.REMOTE_1,
    xbmcgui.REMOTE_2,
    xbmcgui.REMOTE_3,
    xbmcgui.REMOTE_4,
    xbmcgui.REMOTE_5,
    xbmcgui.REMOTE_6,
    xbmcgui.REMOTE_7,
    xbmcgui.REMOTE_8,
    xbmcgui.REMOTE_9,
)
CONTEXT_MENU = xbmcgui.ACTION_CONTEXT_MENU
NAV_BACK = xbmcgui.ACTION_NAV_BACK
PREVIOUS_MENU = xbmcgui.ACTION_PREVIOUS_MENU
# The button code (``Action.getButtonCode``) of the keyboard's Delete key, without modifiers:
# KEY_VKEY 0xF000 | XBMCVK_DELETE 0x87 (Kodi 20.5 input/Key.h, input/XBMC_vkeys.h; 21.3 the same in
# input/keyboard/). Kodi's keymaps map Delete only in some of its own windows, not in ``global``,
# so a script window gets it as ACTION_NONE with this code (research R14 addendum, 2026-11-19).
DELETE_KEY = 0xF087
# The button code of the keyboard's Backspace: KEY_VKEY 0xF000 | XBMCVK_BACK 0x08 (input/Key.h,
# input/XBMC_vkeys.h; 21.3 in input/keyboard/). Kodi's default keymap maps it to Back in
# ``global``, and an action a keymap made carries its key's code (``CAction(actionID, name, key)``
# in input/actions/Action.cpp), so ACTION_NAV_BACK with this code is Backspace, not the remote's
# Back (research R14 "Tier 2 셋째 결과", 2026-12-01).
BACKSPACE_KEY = 0xF008
# Kodi's Pictures window ID (xbmc/guilib/WindowIDs.h WINDOW_PICTURES).
PICTURES = 10002

Action = xbmcgui.Action
ControlButton = xbmcgui.ControlButton
ControlFadeLabel = xbmcgui.ControlFadeLabel
ControlImage = xbmcgui.ControlImage
ControlLabel = xbmcgui.ControlLabel
ControlList = xbmcgui.ControlList
ControlRadioButton = xbmcgui.ControlRadioButton
ListItem = xbmcgui.ListItem

_SKIN = "Default"
_RESOLUTION = "1080i"


class Dialog(xbmcgui.WindowXMLDialog):
    """A management window. Back closes it, as in Kodi."""

    def list_control(self, control_id: int) -> ControlList:
        """Give one of the window's list controls.

        Args:
            control_id: The list's control ID in the XML.

        Returns:
            The list.
        """
        return cast(xbmcgui.ControlList, self.getControl(control_id))


_D = TypeVar("_D", bound=Dialog)


def _addon_path() -> str:
    """Give the addon's install folder.

    Returns:
        Its absolute path.
    """
    return xbmcaddon.Addon().getAddonInfo("path")


def media_path(name: str) -> str:
    """Give the absolute path of an image in the addon's ``resources/skins/Default/media``.

    Args:
        name: The image file name.

    Returns:
        Its absolute path, for list item art.
    """
    return os.path.join(_addon_path(), "resources", "skins", _SKIN, "media", name)


def current_window_id() -> int:
    """Give the ID of the window Kodi shows (dialogs over it do not count).

    Returns:
        The window ID.
    """
    return xbmcgui.getCurrentWindowId()


def is_active(name: str) -> bool:
    """Tell whether a Kodi window is active (``Window.IsActive``).

    Args:
        name: The window's name in Kodi, such as ``"pictures"``.

    Returns:
        Whether it is active.
    """
    return bool(xbmc.getCondVisibility(f"Window.IsActive({name})"))


def folder_path() -> str:
    """Give the folder Kodi's active media window shows (``Container.FolderPath``).

    Returns:
        Its path or URL, without user details; empty if none.
    """
    return xbmc.getInfoLabel("Container.FolderPath")


def show(window_class: type[_D], xml_file: str, **options: Any) -> _D:
    """Open a window modally; return when it closes.

    Args:
        window_class: The window class.
        xml_file: Its XML file name in ``resources/skins/Default/1080i``.
        **options: Keyword arguments of the window class, after Kodi's own.

    Returns:
        The closed window, to read what the user did.
    """
    shown = window_class(xml_file, _addon_path(), _SKIN, _RESOLUTION, **options)
    shown.doModal()
    return shown


def list_item(
    label: str,
    label2: str = "",
    art: Mapping[str, str] | None = None,
    properties: Mapping[str, str] | None = None,
    *,
    offscreen: bool = False,
) -> ListItem:
    """Build an item of a window list.

    Args:
        label: The main label.
        label2: The second label.
        art: Art type to image path, such as ``{"thumb": path}``.
        properties: Item properties, read by the skin as ``ListItem.Property(<name>)``.
        offscreen: Build it without Kodi's GUI lock (Kodi 20 and 21 ``ListItem(offscreen=True)``):
            the art and properties then cost no GUI-locked call each, which may wait for a frame;
            for items built before they are added to a list (T182).

    Returns:
        The item.
    """
    item = xbmcgui.ListItem(label, label2, offscreen=offscreen)
    item.setArt(dict(art or {}))
    for name, value in (properties or {}).items():
        item.setProperty(name, value)
    return item
