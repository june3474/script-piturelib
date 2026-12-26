"""Directory items of the external lookup contract (tasks T076, T276, external-lookup §4, §8).

``/v1/`` and ``/v2/`` share these builders: an item's URL is of the version that was asked, and
``picturelib.added_at`` is on the pictures of ``/v1/`` only (§8.1). :data:`VERSION` is the version
the add-on's own screens open.

- Folder items (album node, album, folder, last folder, year, city) carry ``picturelib.kind`` and
  ``picturelib.count``, plus the kind's own properties. Their ``thumb``, ``poster`` and ``fanart``
  art is the path of the representative picture the caller picked; the ``folder`` items of ``/v2/``
  get theirs from :mod:`.folder_art`.
- :func:`node_url` is the list an album node opens (PRD §7.6.1): ``/v2/albums?id=<public id>``
  for all seven nodes, as for an album. The album list window opens the same URLs.
- Picture items are labelled with the file name in NFC (the path keeps the disk spelling). The
  path is the picture's access path now, built from the current Source root, with credentials
  removed (PRD §7.2, §9.4). Every lookup query is filtered by the current Source roots, so a row's
  root is always one of them. Images use their own path as ``thumb``, ``poster`` and ``fanart``;
  video clips have no art. Only images carry the resolution and the time taken for
  ``InfoTagPicture``: Kodi takes any item with a picture info tag for a picture and would open a
  clip as a slide instead of playing it. ``picturelib.date`` and ``picturelib.year`` give the
  representative date (the valid ``taken_at``, else the earlier of the valid ``file_mtime`` in
  local time and ``added_at``; PRD §7.2, T269) as ``YYYY-MM-DD`` and ``YYYY``.
  ``picturelib.folder1`` to ``picturelib.folder5`` give the first five folder levels counted from
  the row's Source root (``folder1`` is the root folder itself), as stored; all five are always set,
  ``""`` for a level that does not exist, and deeper levels are not exposed.
  Images and video clips carry the stored file size, if known, for Kodi's picture info window
  (T252), and the representative date with its time as the item's own date, for Kodi's sorts by
  size and by date; folder items have neither.
- Location properties are set when the row has the value; :func:`readmodels.picture_rows` has
  already hidden what the location settings hide.
"""

from __future__ import annotations

import unicodedata
from typing import Mapping
from urllib.parse import quote, urlencode

from ..domain import paths
from ..kodi.plugin import Item
from ..library import album_nodes
from ..storage.readmodels import PictureRow

_PLUGIN = "plugin://script.picturelib/"
V1, V2 = "v1", "v2"
# The version the add-on's own screens open (external-lookup §8).
VERSION = V2
BASE = f"{_PLUGIN}{VERSION}/"
_PREFIX = "picturelib."


def lookup_url(route: str, version: str = VERSION, **params: str) -> str:
    """Build the URL of a lookup path.

    Args:
        route: The route below the version, such as ``"folders"``; empty for the version's root.
        version: :data:`V1` or :data:`V2`. A list passes the version it was asked with, so that
            browsing never moves to the other one.
        **params: Query parameters, percent-encoded as UTF-8.

    Returns:
        ``plugin://script.picturelib/<version>/<route>?<query>``.
    """
    query = urlencode(params, quote_via=quote)
    return f"{_PLUGIN}{version}/{route}" + ("?" + query if query else "")


def node_url(node: str, version: str = VERSION) -> str:
    """Build the URL of the list an album node opens.

    Args:
        node: The node, such as ``"all"`` or ``"years"``.
        version: As in :func:`lookup_url`.

    Returns:
        ``/<version>/albums?id=<the node's public ID>``.
    """
    return lookup_url("albums", version, id=album_nodes.public_id(node))


def picture_path(row: PictureRow, roots: Mapping[str, str]) -> str:
    """Give the path a picture is opened with, without credentials.

    Args:
        row: The picture, from a query filtered by the current Source roots.
        roots: The access roots of the current Sources by identity key.

    Returns:
        The current access path of the picture, credentials removed.

    Raises:
        KeyError: If the row's Source root is not in ``roots`` (a query missed the filter).
    """
    access_root = roots[row.source_root]
    return paths.strip_credentials(paths.access_path(access_root, row.rel_path))


def folder_path(row: PictureRow, roots: Mapping[str, str], folder_key: str) -> str:
    """Give the path a folder is opened with, from a picture below it, without credentials.

    A folder key is NFC, and its disk notation (NFD, upper and lower case) is only known from the
    path of a picture. The picture's own Source may lie below the folder, so the segments are cut
    from the whole access path, not from the path below the root.

    Args:
        row: A picture below the folder at any depth, from a query filtered by the current Source
            roots, so a restricted Source never gives the path.
        roots: The access roots of the current Sources by identity key.
        folder_key: The folder's identity key.

    Returns:
        The folder, ending with its separator.
    """
    levels = row.identity_key.count("/", len(folder_key))
    return paths.folder_above(picture_path(row, roots), levels)


def same_art(path: str | None) -> dict[str, str] | None:
    """Give the art of an item shown by one picture.

    Args:
        path: The picture's path, or ``None``.

    Returns:
        The path as ``thumb``, ``poster`` and ``fanart``; ``None`` without a picture.
    """
    return None if path is None else {"thumb": path, "poster": path, "fanart": path}


def entry_point(label: str, route: str, version: str) -> Item:
    """Build an entry point folder of a version's root.

    Args:
        label: The localised name.
        route: The route it opens.
        version: As in :func:`lookup_url`.

    Returns:
        The folder item.
    """
    return Item(label, lookup_url(route, version), is_folder=True)


def folder_item(
    label: str, url: str, kind: str, count: int, art: dict[str, str] | None, **extra: str
) -> Item:
    """Build a folder item.

    Args:
        label: The shown name.
        url: The URL it opens.
        kind: ``node``, ``album``, ``folder``, ``lastfolder``, ``year`` or ``city``.
        count: The registered picture count (database, before the validity check); for a node,
            the number of entries it lists.
        art: Its art by type; ``None`` leaves it out.
        **extra: More ``picturelib.*`` properties, without the prefix.

    Returns:
        The folder item.
    """
    properties = {"picturelib.kind": kind, "picturelib.count": str(count)}
    properties.update((_PREFIX + name, value) for name, value in extra.items())
    return Item(label, url, is_folder=True, art=art, properties=properties)


def _location(row: PictureRow) -> dict[str, str]:
    """Give the location properties a row has.

    Args:
        row: The picture, location columns already hidden as the settings ask.

    Returns:
        ``country``, ``city``, and ``latitude``/``longitude`` with six decimals, if set.
    """
    found: dict[str, str] = {}
    for name, text in (("country", row.country), ("city", row.city)):
        if text is not None:
            found[_PREFIX + name] = text
    for name, value in (("latitude", row.latitude), ("longitude", row.longitude)):
        if value is not None:
            found[_PREFIX + name] = f"{value:.6f}"
    return found


def _picture_properties(row: PictureRow, version: str) -> dict[str, str]:
    """Give the ``picturelib.*`` properties of a picture.

    Args:
        row: The picture.
        version: The version asked for.

    Returns:
        The properties; unknown values are left out, except the five folder levels, which are
        always set (``""`` where a level does not exist).
    """
    properties = {
        "picturelib.media_type": row.media_type,
        "picturelib.date": row.rep_date[:10],
        "picturelib.year": row.rep_date[:4],
        "picturelib.last_folder": row.last_folder,
    }
    # ``/v2/`` does not have it (§8.1); ``/v1/`` keeps what it promised.
    if version == V1:
        properties["picturelib.added_at"] = row.added_at
    # The contract exposes the first five folder levels counted from the listed record's Source
    # root as folder1-folder5 (external-lookup §4, 1.3.0), passed as stored like last_folder. All
    # five are always set so a consumer never has to tell a missing property from an empty one: a
    # level the picture does not reach (None in the row) or an empty one becomes "".
    levels = (row.folder1, row.folder2, row.folder3, row.folder4, row.folder5)
    for level, name in enumerate(levels, start=1):
        properties[f"picturelib.folder{level}"] = name or ""
    if row.taken_at is not None:
        properties["picturelib.taken_at"] = row.taken_at
    properties.update(_location(row))
    return properties


def _resolution(row: PictureRow) -> tuple[int, int] | None:
    """Give a picture's size for ``InfoTagPicture``.

    Args:
        row: The picture.

    Returns:
        Width and height, or ``None`` unless both are known.
    """
    if row.width is None or row.height is None:
        return None
    return row.width, row.height


def picture_item(row: PictureRow, roots: Mapping[str, str], version: str = VERSION) -> Item:
    """Build a picture item.

    Args:
        row: The picture.
        roots: The access roots of the current Sources by identity key.
        version: The version asked for.

    Returns:
        The picture item.

    Raises:
        KeyError: If the row's Source root is not in ``roots`` (see :func:`picture_path`).
    """
    path = picture_path(row, roots)
    is_image = row.media_type == "image"
    return Item(
        unicodedata.normalize("NFC", row.file_name),
        path,
        art=same_art(path) if is_image else None,
        properties=_picture_properties(row, version),
        # Either value makes :mod:`..kodi.plugin` create the picture info tag, and with one Kodi no
        # longer sees a video (``CFileItem::IsVideo``): it shows a clip as a slide, not plays it.
        # So a clip gets neither; its time taken is still in ``picturelib.taken_at``.
        resolution=_resolution(row) if is_image else None,
        taken_at=row.taken_at if is_image else None,
        size=row.file_size,
        # Not ``taken_at``: every picture has a representative date, so Kodi can place each one.
        date=row.rep_date,
    )
