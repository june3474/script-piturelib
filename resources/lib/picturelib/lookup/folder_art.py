"""The art of the ``folder`` items of ``/v2/`` (task T276, external-lookup §8.2).

``thumb`` and ``poster`` follow the order in which Kodi picks a folder's thumbnail
(``CPictureThumbLoader::ProcessFoldersAndArchives``), which Kodi does not run for a plugin's items:

1. the folder's ``folder.jpg``, as the last scan saw it (``storage.folder_art``);
2. with at least four direct pictures, Kodi's own picture of the folder, four of them tiled
   (``paths.picturefolder_url``), which only Kodi 21 and later can load;
3. with one to three, the first direct picture;
4. the representative picture, which ``fanart`` always is; Kodi has no such step, but a folder of
   folders would else show no picture.

With Kodi's "Automatically generate thumbnails" off, only step 4 is left.

How fast a list opens is a target of the project, so nothing here reads the file system: the
library is asked for all folders of the list together, and Kodi's setting and version are read at
most once, only while a folder needs them.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Sequence

from ..domain import paths
from ..kodi import jsonrpc, log, version
from ..storage import browse, db, folder_art, readmodels
from ..storage.browse import DirectImages
from ..storage.readmodels import FolderView, LocationMode, PictureRow
from . import items

_GENERATE_THUMBS = "pictures.generatethumbs"
# From this many direct pictures on Kodi tiles four of them.
_TILED = 4
# The first Kodi version with the ``picturefolder`` image loader.
_TILING_KODI = 21


class _Folder(NamedTuple):
    """A folder to pick art for.

    Attributes:
        view: The folder.
        jpg: The name of its ``folder.jpg``, or ``None``.
        direct: Its direct pictures, or ``None``.
    """

    view: FolderView
    jpg: str | None
    direct: DirectImages | None


def _generates_thumbs() -> bool:
    """Tell whether Kodi makes folder thumbnails ("Automatically generate thumbnails").

    Returns:
        The setting; true, Kodi's default, if it cannot be read.
    """
    try:
        return bool(jsonrpc.get_setting_value(_GENERATE_THUMBS))
    except jsonrpc.RequestFailed as error:
        log.warning(f"folder art: {error}; taken as on")
        return True


def _folders(
    conn: db.Connection, roots: Mapping[str, str], views: Sequence[FolderView]
) -> list[_Folder]:
    """Read what steps 1 to 3 need.

    Args:
        conn: A library connection.
        roots: The access roots of the current Sources by identity key.
        views: The folders.

    Returns:
        The folders, in order; without anything of their own while Kodi makes no thumbnails.
    """
    if not _generates_thumbs():
        return [_Folder(view, None, None) for view in views]
    keys = [view.key for view in views]
    seen = folder_art.load(conn, keys)
    direct = browse.direct_images(conn, roots, keys)
    return [
        _Folder(view, seen[view.key].folder_jpg if view.key in seen else None, direct.get(view.key))
        for view in views
    ]


def _source_id(folder: _Folder) -> int | None:
    """Pick the picture whose path steps 1 to 3 start from.

    Args:
        folder: The folder.

    Returns:
        The first direct picture; for a ``folder.jpg`` without one, any picture or clip below the
        folder; ``None`` if the folder has no image of its own.
    """
    if folder.direct is not None:
        return folder.direct.first_id
    return None if folder.jpg is None else folder.view.recent_id


def _is_tiled(folder: _Folder) -> bool:
    """Tell whether step 2 is a folder's first match.

    Args:
        folder: The folder.

    Returns:
        Whether Kodi would tile four of its pictures.
    """
    return folder.jpg is None and folder.direct is not None and folder.direct.total >= _TILED


def _own_image(
    folder: _Folder, rows: Mapping[int, PictureRow], roots: Mapping[str, str], tiles: bool
) -> str | None:
    """Pick a folder's own image: steps 1 to 3 of the module's order.

    Args:
        folder: The folder.
        rows: The pictures by ID.
        roots: The access roots of the current Sources by identity key.
        tiles: Whether this Kodi can tile the pictures of a folder.

    Returns:
        The image; ``None`` if no step gives one.
    """
    source_id = _source_id(folder)
    if source_id is None:
        return None
    row = rows[source_id]
    path = items.folder_path(row, roots, folder.view.key)
    if folder.jpg is not None:
        return path + folder.jpg
    if _is_tiled(folder):
        return paths.picturefolder_url(path) if tiles else None
    return items.picture_path(row, roots)


def arts(
    conn: db.Connection, roots: Mapping[str, str], views: Sequence[FolderView]
) -> list[dict[str, str] | None]:
    """Give the art of folder items.

    Args:
        conn: A library connection.
        roots: The access roots of the current Sources by identity key.
        views: The folders, as the list shows them.

    Returns:
        The art of each folder, in order; ``None`` for one without a picture.
    """
    if not views:
        return []
    folders = _folders(conn, roots, views)
    tiles = any(map(_is_tiled, folders)) and version.kodi_major() >= _TILING_KODI
    wanted = {folder.view.thumb_id for folder in folders} | set(map(_source_id, folders))
    ids = [picture_id for picture_id in wanted if picture_id is not None]
    rows = {row.id: row for row in readmodels.picture_rows(conn, ids, LocationMode.OFF)}
    found: list[dict[str, str] | None] = []
    for folder in folders:
        thumb_id = folder.view.thumb_id
        shown = None if thumb_id is None else items.picture_path(rows[thumb_id], roots)
        art = items.same_art(shown)
        own = _own_image(folder, rows, roots, tiles)
        # ``fanart`` stays the representative; a folder of videos has none.
        found.append(art if own is None else {**(art or {}), "thumb": own, "poster": own})
    return found
