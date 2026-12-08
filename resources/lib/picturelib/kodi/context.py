"""The item a context menu script was started for (tasks T062, research R20).

Kodi runs a ``kodi.context.item`` script with the item the menu was opened on as an
``xbmcgui.ListItem`` in ``sys.listitem`` (``CContextItemAddonInvoker``). Its path is the item's
path as the window lists it, credentials included for an SMB Source written with them.
"""

from __future__ import annotations

import sys


def focused_path() -> str | None:
    """Give the path of the item the context menu was opened on.

    Returns:
        The path; ``None`` when the script was not started from a context menu.
    """
    item = getattr(sys, "listitem", None)
    return None if item is None else str(item.getPath())


def focused_property(key: str) -> str:
    """Give a property of the item the context menu was opened on.

    Args:
        key: The property name, such as ``picturelib.kind``; Kodi ignores its case.

    Returns:
        The value; empty when the item lacks it or the script was not started from a context menu.
    """
    item = getattr(sys, "listitem", None)
    return "" if item is None else str(item.getProperty(key))
