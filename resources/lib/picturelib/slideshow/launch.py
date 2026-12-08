"""Start a recursive slideshow from the context menu (tasks T108, PRD §7.12, research R13).

- The target is the item the menu was opened on: an album of the plug-in list when its property
  ``picturelib.kind`` is ``album`` (its ``picturelib.public_id`` names it), else a folder by its
  path. A multipath Source item plays its parts that lie in a Picture Source, in the multipath's
  order (split as the library menu splits it, T195). A path in no Picture Source gets the library
  menu's notice and nothing else.
- Old token files are purged first. If "Exclude videos in the slideshow" left clips out, a notice
  says how many; an empty list says there is nothing to play and starts nothing.
- Otherwise the list's token file is written and Kodi runs ``SlideShow(<internal path>)`` with no
  option: Kodi then applies the user's shuffle setting (``notrandom`` would override it, PRD
  §7.12). The notices are sent before, so the slideshow does not hide them.
- Nothing is written to the library.
- Restricted Sources (``library.sources.restricted_roots``, T246) are treated as not there: the
  files they decide (the deepest Source roots containing a file, ASCII case ignored as Kodi
  matches them, decide: ``paths.kodi_refuses``, T251; so an open Source nested in one plays) never
  play and are never checked, and their own records are never used. A folder
  they decide is still in a Picture Source, so its slideshow ends like any empty list, with the
  "nothing to play" notice.
"""

from __future__ import annotations

import time
from typing import Callable, Sequence

from ..domain import paths
from ..kodi import context, plugin, settings, ui, vfs
from ..library import sources
from ..storage import db, representative
from . import playlist
from .playlist import Playlist

SLIDESHOW_URL = "plugin://script.picturelib/internal/slideshow?token="
_ALBUM = "album"
_NOT_IN_SOURCE = 30111
_VIDEOS_LEFT_OUT = 30421
_NOTHING_TO_PLAY = 30422


def _with_library(build: Callable[[db.Connection], Playlist], roots: Sequence[str]) -> Playlist:
    """Build a list on a library connection of its own, restricted Sources hidden (T246).

    Args:
        build: Builds the list.
        roots: The identity keys of the current Source roots.

    Returns:
        The list.
    """
    conn = db.open_library()
    try:
        representative.hide_below(conn, sources.restricted_roots(), roots)
        return build(conn)
    finally:
        conn.close()


def _folder_list(path: str, roots: Sequence[str], exclude_videos: bool) -> Playlist | None:
    """Build the list of a folder, or of the parts of a multipath Source.

    Args:
        path: The item's path, as the window lists it.
        roots: The identity keys of the current Source roots.
        exclude_videos: Whether to leave out video clips.

    Returns:
        The list; ``None``, after the notice, when no part lies in a Picture Source.
    """
    keys = [paths.identity_key(vfs.translate(part)) for part in sources.split_multipath(path)]
    inside = [key for key in keys if paths.containing_roots(roots, key)]
    if not inside:
        ui.notify(_NOT_IN_SOURCE, name=keys[0].rsplit("/", 1)[-1])
        return None
    return _with_library(
        lambda conn: playlist.build_folder(conn, roots, inside, exclude_videos), roots
    )


def _target_list(path: str) -> Playlist | None:
    """Build the list of the item the menu was opened on.

    Args:
        path: The item's path.

    Returns:
        The list; ``None`` when the item is in no Picture Source.
    """
    roots = [root.identity_root for root in sources.load_sources().roots]
    exclude_videos = settings.slideshow_exclude_videos()
    if context.focused_property("picturelib.kind") == _ALBUM:
        public_id = context.focused_property("picturelib.public_id")
        return _with_library(
            lambda conn: playlist.build_album(conn, roots, public_id, exclude_videos), roots
        )
    return _folder_list(path, roots, exclude_videos)


def run() -> None:
    """Play the item the context menu was opened on as a recursive slideshow."""
    path = context.focused_path()
    if path is None:
        return
    playlist.purge_old_tokens(time.time())
    found = _target_list(path)
    if found is None:
        return
    if found.videos_left_out:
        ui.notify(_VIDEOS_LEFT_OUT, count=found.videos_left_out)
    if not found.ids:
        ui.notify(_NOTHING_TO_PLAY)
        return
    plugin.run_builtin(f"SlideShow({SLIDESHOW_URL}{playlist.write_token(found.ids)})")
