"""The "PictureLib..." context menu (tasks T062, PRD §7.3.2).

Kodi cannot ask the library whether an item is registered, so one menu item opens this choice,
which looks it up (research R20 for the menu's ``visible`` condition):

| Item | Choices |
|---|---|
| a picture file, not registered | "Add to PictureLib" |
| a registered picture | "Remove from PictureLib" |
| a Source or a folder | "Scan recursively", "Remove from PictureLib" |
| a multipath Source | the same two, on its parts in a Picture Source, as one job (T195) |
| a path in no Picture Source | a notice only |

A picture file is a path whose extension the scan registers; folders end with a separator. A
multipath Source's item has the path ``multipath://`` + each part URL-encoded and followed by
``/`` (``CMultiPathDirectory::ConstructMultiPath``); it is split as ``sources.xml`` is (research
R4), and its parts outside every Picture Source (virtual ones too) are left out. Every choice is a
write job of ``library``. Shown names come from identity keys (no credentials).

Kodi keeps showing the open list as it read it, so a choice that changed the library (its
``PictureLib.LibraryVersion`` moved) ends with ``Container.Refresh``, which re-reads the list and
drops Kodi's cached copy of it (Tier 2 bug, 2026-11-18).
"""

from __future__ import annotations

import posixpath
from typing import Callable

from ..domain import paths
from ..kodi import context, plugin, session, ui, vfs
from ..library import remove, scan, sources
from ..storage import db, pictures

_ADDON_NAME = 30000
_ADD = 30108
_REMOVE = 30109
_SCAN = 30110
_NOT_IN_SOURCE = 30111

# What each choice runs, given the paths to act on as Kodi lists them and their identity keys:
# the item alone, or the parts of a multipath Source that lie in a Picture Source.
_RUN: dict[int, Callable[[list[str], list[str]], object]] = {
    _ADD: lambda parts, keys: remove.add_picture(parts[0]),
    _REMOVE: lambda parts, keys: remove.remove_paths(keys),
    _SCAN: lambda parts, keys: scan.scan(parts),
}


def _is_picture_file(path: str) -> bool:
    """Tell a picture file from a folder by its path.

    Args:
        path: The item's path. Kodi lists folders with a trailing separator, which leaves them
            without an extension here, even a folder named ``holiday.jpg``.

    Returns:
        Whether it is a file with an image or video extension the scan registers.
    """
    extension = posixpath.splitext(path)[1].lower()
    return extension in scan.IMAGE_EXTENSIONS or extension in scan.VIDEO_EXTENSIONS


def _is_registered(key: str) -> bool:
    """Tell whether a picture is in the library (PRD §7.3.2).

    Args:
        key: Its identity key.

    Returns:
        Whether a record has that key, under any owning Source. A picture whose nested Source
        still lacks its record counts as registered; adding it creates every missing record.
    """
    conn = db.open_library()
    try:
        return bool(pictures.get_by_key(conn, key))
    finally:
        conn.close()


def _choices(path: str, key: str) -> list[int]:
    """Decide what the menu offers for an item inside a Picture Source.

    Args:
        path: The item's path. A multipath Source's path ends with ``/``, so it is a folder.
        key: Its identity key.

    Returns:
        The string IDs of the choices, in menu order.
    """
    if not _is_picture_file(path):
        return [_SCAN, _REMOVE]
    return [_REMOVE] if _is_registered(key) else [_ADD]


def run() -> None:
    """Offer the choices for the item the context menu was opened on, and run the one picked.

    A multipath Source acts on its parts that lie in a Picture Source; the notice names the first
    part when none does.
    """
    path = context.focused_path()
    if path is None:
        return
    parts = sources.split_multipath(path)
    keys = [paths.identity_key(vfs.translate(part)) for part in parts]
    roots = [root.identity_root for root in sources.load_sources().roots]
    inside = [i for i, key in enumerate(keys) if paths.containing_roots(roots, key)]
    if not inside:
        ui.notify(_NOT_IN_SOURCE, name=keys[0].rsplit("/", 1)[-1])
        return
    choices = _choices(path, keys[0])
    index = ui.select(_ADDON_NAME, [ui.tr(choice) for choice in choices])
    if index is None:
        return
    version = session.library_version()
    _RUN[choices[index]]([parts[i] for i in inside], [keys[i] for i in inside])
    if session.library_version() != version:
        plugin.run_builtin("Container.Refresh")
