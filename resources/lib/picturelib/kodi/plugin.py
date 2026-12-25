"""Plugin directory output, its window and builtin commands (tasks T039, external-lookup §4).

Callers describe items as plain :class:`Item` values; this module builds the ``ListItem``. Paths
are used as given: the external lookup removes credentials before, while the internal slideshow
list keeps them on purpose (research R13, constitution III).
"""

from __future__ import annotations

import sys
from typing import Mapping, NamedTuple, Sequence

import xbmc
import xbmcgui
import xbmcplugin


class Item(NamedTuple):
    """One entry of a plugin directory.

    Attributes:
        label: The shown name.
        path: The URL Kodi opens for the item (also the ``ListItem`` path).
        is_folder: Whether Kodi lists the item's URL as a folder.
        art: Art type to image path, such as ``{"thumb": ...}``.
        properties: Item properties, such as ``picturelib.media_type``.
        resolution: Picture width and height, set on ``InfoTagPicture``.
        taken_at: When the picture was taken, ``YYYY-MM-DD HH:MM:SS`` local time.
        size: The file size in bytes, shown as "File size" in Kodi's picture info window and
            read by its sort by size.
        date: The item's own date, ``YYYY-MM-DD HH:MM:SS`` local time, which Kodi's sort by
            date reads (:func:`add_sort_methods`).
    """

    label: str
    path: str
    is_folder: bool = False
    art: Mapping[str, str] | None = None
    properties: Mapping[str, str] | None = None
    resolution: tuple[int, int] | None = None
    taken_at: str | None = None
    size: int | None = None
    date: str | None = None


# What Kodi's "Sort by" offers for a list with pictures. Kodi selects the first one unless the user
# chose another for the path (``CGUIViewStateFromItems``), so unsorted, the add-on's own order, is
# first. The sort by date reads :attr:`Item.date`; the one by date taken cannot be offered:
# ``CPluginDirectory::AddSortMethod`` ignores it (21.3).
_SORT_METHODS = (
    xbmcplugin.SORT_METHOD_UNSORTED,
    xbmcplugin.SORT_METHOD_LABEL,
    xbmcplugin.SORT_METHOD_FULLPATH,
    xbmcplugin.SORT_METHOD_SIZE,
    xbmcplugin.SORT_METHOD_DATE,
)
# The item's label. Kodi's default mask here is ``%T``, a title these items do not have; ``%L`` is
# what it uses for a plugin that offers no sort method, so the names look the same either way.
_LABEL_MASK = "%L"


class Listing(NamedTuple):
    """A plugin directory's entries and whether Kodi may save it.

    Attributes:
        items: The entries, in display order.
        cache_to_disc: Whether Kodi may save the directory when it took long to list
            (``endOfDirectory``'s ``cacheToDisc``); a saved one is shown instead of asking again.
    """

    items: list[Item]
    cache_to_disc: bool


def handle() -> int:
    """Return the handle Kodi gave this plugin invocation.

    Returns:
        ``sys.argv[1]`` as a number.
    """
    return int(sys.argv[1])


def _set_picture_info(listitem: xbmcgui.ListItem, item: Item) -> None:
    """Fill the item's ``InfoTagPicture`` (Kodi 20) with the size and the time taken, if known.

    Args:
        listitem: The list item.
        item: The entry with the values; ``None`` values are left unset.
    """
    if item.resolution is not None:
        listitem.getPictureInfoTag().setResolution(*item.resolution)
    if item.taken_at is not None:
        # Kodi parses W3C date-times (CDateTime::SetFromW3CDateTime); without "T" it keeps the date.
        listitem.getPictureInfoTag().setDateTimeTaken(item.taken_at.replace(" ", "T"))


def _set_size(listitem: xbmcgui.ListItem, item: Item) -> None:
    """Give the item its file size, if known (T252).

    The picture info window shows the item's ``m_dwSize``; ``setInfo("pictures", {"size": ...})``
    is the only Python way to set it. Kodi reads the value as text with ``strtoll``
    (``ListItem::setInfo``), so it gets the decimal text. Only ``exif:*`` keys create a picture
    info tag, so the size alone leaves a video item a video.

    Args:
        listitem: The list item.
        item: The entry; ``None`` leaves Kodi's 0.
    """
    if item.size is not None:
        listitem.setInfo("pictures", {"size": str(item.size)})


def _set_date(listitem: xbmcgui.ListItem, item: Item) -> None:
    """Give the item its own date-time, if known, for Kodi's sort by date.

    This is ``CFileItem::m_dateTime``, apart from the time taken in the picture info.

    Args:
        listitem: The list item.
        item: The entry; ``None`` leaves the item without a date.
    """
    if item.date is not None:
        # "T" as in W3C date-times: without it Kodi (ListItem::setDateTimeRaw) drops the time.
        listitem.setDateTime(item.date.replace(" ", "T"))


def list_item(item: Item) -> xbmcgui.ListItem:
    """Build the ``ListItem`` of an entry.

    Args:
        item: The entry.

    Returns:
        The list item with label, path, art, properties, picture info, size and date.
    """
    listitem = xbmcgui.ListItem(label=item.label, path=item.path, offscreen=True)
    if item.art:
        listitem.setArt(dict(item.art))
    for key, value in (item.properties or {}).items():
        listitem.setProperty(key, value)
    _set_picture_info(listitem, item)
    _set_size(listitem, item)
    _set_date(listitem, item)
    return listitem


def add_items(items: Sequence[Item]) -> None:
    """Add entries to this invocation's directory.

    Args:
        items: The entries, in display order.
    """
    entries = [(item.path, list_item(item), item.is_folder) for item in items]
    xbmcplugin.addDirectoryItems(handle(), entries, len(entries))


def add_sort_methods() -> None:
    """Let the user sort this invocation's directory in Kodi: :data:`_SORT_METHODS`.

    The second label's mask stays Kodi's: the size or date when sorted by it.
    """
    for method in _SORT_METHODS:
        xbmcplugin.addSortMethod(handle(), method, labelMask=_LABEL_MASK)


def set_content(content: str) -> None:
    """Set the directory's content type.

    Args:
        content: The type, such as ``"images"``.
    """
    xbmcplugin.setContent(handle(), content)


def set_category(category: str) -> None:
    """Set the directory's category, shown after the add-on's name (``Container.PluginCategory``).

    Kodi labels a plugin directory with the add-on's name (``Container.FolderName``); skins such
    as Estuary show the category after it in their title. Set it before :func:`end`.

    Args:
        category: The category, such as an album's name.
    """
    xbmcplugin.setPluginCategory(handle(), category)


def end(succeeded: bool, cache_to_disc: bool = True) -> None:
    """Finish this invocation's directory.

    Args:
        succeeded: Whether the listing worked; ``False`` makes Kodi report a failure.
        cache_to_disc: Whether Kodi may save the directory if it took over a second to list
            (``CGUIMediaWindow::GetDirectory``); it then shows the saved one without asking.
    """
    xbmcplugin.endOfDirectory(handle(), succeeded=succeeded, cacheToDisc=cache_to_disc)


def opened_in_media_window() -> bool:
    """Tell whether the active window is a media window, such as Pictures (``Window.IsMedia``).

    The Home window, where skin widgets load plugin directories, is not one. Kodi answers under its
    GUI lock, which the render thread holds for each frame, so the call may wait up to a frame
    (about 10-20 ms): ask it last, after the cheaper checks.

    Returns:
        True while a media window is active.
    """
    return bool(xbmc.getCondVisibility("Window.IsMedia"))


def run_builtin(command: str) -> None:
    """Run a Kodi builtin command, such as ``SlideShow(...)``.

    Args:
        command: The builtin with its arguments.
    """
    xbmc.executebuiltin(command)
