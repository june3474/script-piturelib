"""The internal plug-in lists, outside the external lookup contract (tasks T107, research R13).

:func:`handle` answers ``/internal/`` requests; the router fails the listing for ``None``.

- ``/internal/slideshow?token=<token>`` lists the pictures of a slideshow's token file
  (``slideshow.playlist``) in the file's order, the only ``/internal/`` route. A missing, malformed
  or unknown token is ``None``.
- Kodi's slideshow sorts its items by label (PoC S2, S3), so each label is the item's place in the
  list, zero-padded, then the file name in NFC: :func:`label`.
- An item's path is the file's access path now, built from its owning Source root as Kodi defines
  it, credentials included: Kodi opens the file with it (PRD §9.4). The list is never shown to
  anything but Kodi's slideshow, no ``/v1/`` list links to it, and the token is not logged.
- An item carries the stored file size, if known, for the slideshow's info window (T252).
- IDs whose record is gone since the token was written, records of a Source no longer in
  ``sources.xml``, records owned by a restricted root (``library.sources.restricted_roots``, read
  again here: a Source can be locked after the list was built, T246) and files Kodi refuses
  because of a restricted root (``paths.kodi_refuses``: the longest roots containing the file,
  ASCII case ignored, T251) are skipped; the numbers count the items listed. A file of an open
  Source nested in a restricted one plays through a record of an open owner only. No validity
  check runs here: the list was checked when it was built.
"""

from __future__ import annotations

import unicodedata
from typing import Mapping, Sequence

from ..domain import paths
from ..kodi.plugin import Item, Listing
from ..library import sources
from ..slideshow import playlist
from ..storage import db, readmodels
from ..storage.readmodels import LocationMode

_MIN_WIDTH = 4


def label(position: int, count: int, name: str) -> str:
    """Build the label of a slideshow item: its place, zero-padded, and its file name.

    Args:
        position: The item's place, from 1.
        count: How many items the list has; the number is as wide as this, at least 4 digits.
        name: The file name.

    Returns:
        ``"{position:0{w}d} {name}"`` with ``w = max(4, len(str(count)))``, the name in NFC.
    """
    width = max(_MIN_WIDTH, len(str(count)))
    return f"{position:0{width}d} {unicodedata.normalize('NFC', name)}"


def _slideshow(conn: db.Connection, params: Mapping[str, str]) -> Listing | None:
    """List the pictures of a slideshow token.

    Args:
        conn: A library connection.
        params: The query parameters; ``token`` names the list.

    Returns:
        The numbered file items, Kodi not to save them while a Source can be restricted;
        ``None`` if the token cannot be read.
    """
    ids = playlist.read_token(params.get("token", ""))
    if ids is None:
        return None
    roots = {root.identity_root: root.access_root for root in sources.load_sources().roots}
    restricted = sources.restrictions()
    hidden = restricted.roots
    rows = readmodels.picture_rows(conn, ids, LocationMode.OFF)
    found = [
        row
        for row in rows
        if row.source_root in roots
        and row.source_root not in hidden
        and not paths.kodi_refuses(hidden, roots, row.identity_key)
    ]
    items = [
        Item(
            label(n, len(found), row.file_name),
            paths.access_path(roots[row.source_root], row.rel_path),
            size=row.file_size,
        )
        for n, row in enumerate(found, 1)
    ]
    return Listing(items, not restricted.possible)


def handle(conn: db.Connection, route: Sequence[str], params: Mapping[str, str]) -> Listing | None:
    """Answer one ``/internal/`` request.

    Args:
        conn: A library connection.
        route: The path segments below ``/internal/``.
        params: The query parameters, decoded.

    Returns:
        The listing, or ``None`` for an unknown route or token.
    """
    if list(route) != ["slideshow"]:
        return None
    return _slideshow(conn, params)
