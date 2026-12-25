"""Fake ``xbmcplugin`` (Kodi 20 Nexus): every call is recorded in ``fakekodi`` (tasks T012)."""

from __future__ import annotations

import fakekodi
from fakekodi import PluginCall
from xbmcgui import ListItem

# The values of Kodi's enum SORT_METHOD (xbmc/SortFileItem.h, the same in 20.5 and 21.3).
SORT_METHOD_LABEL = 1
SORT_METHOD_DATE = 3
SORT_METHOD_SIZE = 4
SORT_METHOD_FULLPATH = 35
SORT_METHOD_UNSORTED = 40


def _record(function: str, args: dict[str, object]) -> None:
    """Record one plugin call.

    Args:
        function: The function name.
        args: The arguments by Kodi parameter name.
    """
    fakekodi.state.plugin_calls.append(PluginCall(function, args))


def addDirectoryItem(
    handle: int, url: str, listitem: ListItem, isFolder: bool = False, totalItems: int = 0
) -> bool:
    """Add one item to the plugin directory.

    Args:
        handle: The plugin handle.
        url: The item URL.
        listitem: The item.
        isFolder: Whether the item is a folder.
        totalItems: The expected total, for the progress bar.

    Returns:
        ``True``.
    """
    args: dict[str, object] = {
        "handle": handle,
        "url": url,
        "listitem": listitem,
        "isFolder": isFolder,
        "totalItems": totalItems,
    }
    _record("addDirectoryItem", args)
    return True


def addDirectoryItems(
    handle: int, items: list[tuple[str, ListItem, bool]], totalItems: int = 0
) -> bool:
    """Add several items to the plugin directory.

    Args:
        handle: The plugin handle.
        items: ``(url, listitem, isFolder)`` per item.
        totalItems: The expected total, for the progress bar.

    Returns:
        ``True``.
    """
    _record("addDirectoryItems", {"handle": handle, "items": items, "totalItems": totalItems})
    return True


def endOfDirectory(
    handle: int, succeeded: bool = True, updateListing: bool = False, cacheToDisc: bool = True
) -> None:
    """Finish the plugin directory.

    Args:
        handle: The plugin handle.
        succeeded: Whether the listing worked.
        updateListing: Whether to replace the current listing in history.
        cacheToDisc: Whether Kodi may cache the listing.
    """
    args: dict[str, object] = {
        "handle": handle,
        "succeeded": succeeded,
        "updateListing": updateListing,
        "cacheToDisc": cacheToDisc,
    }
    _record("endOfDirectory", args)


def setContent(handle: int, content: str) -> None:
    """Set the directory's content type.

    Args:
        handle: The plugin handle.
        content: The content type, such as ``"images"``.
    """
    _record("setContent", {"handle": handle, "content": content})


def setPluginCategory(handle: int, category: str) -> None:
    """Set the directory's category label.

    Args:
        handle: The plugin handle.
        category: The label.
    """
    _record("setPluginCategory", {"handle": handle, "category": category})


def addSortMethod(handle: int, sortMethod: int, labelMask: str = "", label2Mask: str = "") -> None:
    """Offer a sort method for the directory.

    Args:
        handle: The plugin handle.
        sortMethod: A ``SORT_METHOD_*`` value.
        labelMask: The label format.
        label2Mask: The second label format.
    """
    args: dict[str, object] = {
        "handle": handle,
        "sortMethod": sortMethod,
        "labelMask": labelMask,
        "label2Mask": label2Mask,
    }
    _record("addSortMethod", args)
