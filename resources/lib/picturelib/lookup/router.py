"""Plugin router (tasks T077): parse a ``plugin://`` URL and answer it with one directory.

``entry.run_default`` hands every ``plugin://`` invocation to :func:`route`.

- The plugin root (``plugin://script.picturelib/``, with or without the ``/``, with or without a
  query), which no add-on browser lists since the plugin declares no content type (Tier 2,
  2026-11-16), is not a lookup: it opens the addon settings. The directory is ended first with
  ``succeeded=False``, so Kodi's Pictures window is not left waiting on the plugin while the modal
  dialog is open. The library is not opened, nothing is logged as a warning and no
  ``lookup.request`` is logged.
- The URL's first path segment picks the handler in :data:`HANDLERS`: ``v1`` and ``v2``
  are the external lookup contract (``lookup.v1`` answers both, T276; it also shows the network
  Source notice of spec FR-057 for a list opened in a media window, never for a skin widget on
  Home); ``internal`` is the internal lists, which are not part of the contract
  (``lookup.internal``: the slideshow list of research R13). Anything else,
  such as ``v3``, is unsupported and fails (external-lookup §3).
- Query values are UTF-8 percent-decoded (a ``+`` is a space, a bad byte becomes U+FFFD); a repeated
  parameter keeps its first value; a blank value is kept.
- The library is opened after the handler is known. If it cannot be opened, the error reaches
  ``entry``, which shows its notice once and fails the listing.
- A handler returns its items with whether Kodi may save the list, or ``None`` for an unknown
  route. The directory then ends exactly once: ``succeeded=True`` with content type ``images``,
  or ``succeeded=False``. An unexpected error in a handler is logged with its traceback
  (credentials hidden by ``kodi.log``) and fails the listing; Kodi saves no failed list.
- Kodi loads a saved list instead of asking the plugin, and saves one that took over a second to
  list unless the directory ends with ``cacheToDisc=False`` (``CGUIMediaWindow::GetDirectory``).
  While a picture Source has a ``<lockmode>`` or does not allow sharing, the handlers say so
  (``library.sources.restrictions``): a list made while it was open must not be shown once it is
  restricted again (T246 addendum, 2026-12-05). Otherwise Kodi's saving is kept for speed (T171).
- Every other invocation logs ``lookup.request`` (``kodi.perf``): the time from :func:`route` being
  called to ``endOfDirectory`` returning, the route, the query values in :data:`_LOGGED_PARAMS`
  (redacted), the item count and whether it succeeded. ``id`` is among them, so the album list
  (``/v1/albums?id=system.all-albums``) is told from the node root (``/v1/albums``) in the
  measurements. A slideshow ``token`` is never one of them.
"""

from __future__ import annotations

import time
import traceback
from typing import Callable, Mapping, Optional, Sequence
from urllib.parse import parse_qsl, urlsplit

from ..kodi import log, perf, plugin, settings
from ..kodi.plugin import Listing
from ..storage import db
from . import internal, v1

Handler = Callable[[db.Connection, Sequence[str], Mapping[str, str]], Optional[Listing]]
"""Answers one request: ``(conn, route segments below the version, params) -> listing``.

``None`` means the handler has no such route.
"""


HANDLERS: dict[str, Handler] = {
    "v1": v1.handle,
    "v2": v1.handle_v2,
    "internal": internal.handle,
}
_LOGGED_PARAMS = ("id", "path", "limit", "offset", "media", "reload")


def parse(url: str) -> tuple[list[str], dict[str, str]]:
    """Split a plugin URL into its path segments and its query parameters.

    Args:
        url: The plugin URL with its query.

    Returns:
        The path segments without the leading and trailing ``/``, and the decoded parameters
        (first value of a repeated one, blank values kept).
    """
    parts = urlsplit(url)
    params: dict[str, str] = {}
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        params.setdefault(name, value)
    return parts.path.strip("/").split("/"), params


def _serve(
    handler: Handler, route: Sequence[str], params: Mapping[str, str], url: str
) -> Listing | None:
    """Run a handler on the library and add its items.

    Args:
        handler: The handler.
        route: The path segments below the version.
        params: The query parameters.
        url: The URL, for the log.

    Returns:
        The listing added; ``None`` if the listing failed.
    """
    conn = db.open_library()
    try:
        listing = handler(conn, route, params)
        if listing is None:
            log.warning(f"no plugin path {url}")
            return None
        plugin.set_content("images")
        plugin.add_items(listing.items)
    except Exception:
        log.error(f"plugin path {url} failed:\n{traceback.format_exc()}")
        return None
    finally:
        conn.close()
    return listing


def _log_request(
    start: float, segments: Sequence[str], params: Mapping[str, str], items: int | None
) -> None:
    """Log the measurement of one invocation (``lookup.request``, ``kodi.perf``).

    Args:
        start: When the invocation was received, from ``time.time()``.
        segments: The URL's path segments.
        params: The query parameters.
        items: How many items were added; ``None`` if the listing failed.
    """
    fields = {name: params[name] for name in _LOGGED_PARAMS if name in params}
    ok = int(items is not None)
    route = "/".join(segments)
    perf.log(
        "lookup.request", perf.elapsed_ms(start), route=route, **fields, items=items or 0, ok=ok
    )


def route(url: str) -> None:
    """Answer one plugin invocation with its directory.

    Args:
        url: The plugin URL with its query, such as
            ``plugin://script.picturelib/v1/albums?id=system.random``.
    """
    start = time.time()
    segments, params = parse(url)
    if segments == [""]:
        plugin.end(False)
        settings.open_dialog()
        return
    handler = HANDLERS.get(segments[0])
    listing = None
    if handler is None:
        log.warning(f"no plugin path {url}")
    else:
        listing = _serve(handler, segments[1:], params, url)
    if listing is None:
        plugin.end(False)
        _log_request(start, segments, params, None)
        return
    plugin.end(True, cache_to_disc=listing.cache_to_disc)
    _log_request(start, segments, params, len(listing.items))
