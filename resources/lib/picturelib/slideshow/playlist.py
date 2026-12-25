"""The play list of a recursive slideshow and its token file (tasks T106, PRD §7.12, research R13).

- :func:`build_folder` lists the registered pictures below folders at any depth, each folder in
  natural path order (the stored ``path_sort``, spec FR-053); the folders of a multipath Source
  follow one another in the order given. :func:`build_album` lists an album's final list
  (``library.albums.resolve``: standard albums in member order, system and smart albums in their
  own), except that a ``path in`` smart album lists its folder's pictures at any depth, all
  together in the album's sort order, and applies its media type
  (``library.albums.path_in_recursive``). Both read one record per file, its representative of
  the current Sources (PRD §7.2), and play each file once.
- The final-stage validity check (PRD §7.9) applies to the whole list: inaccessible files are left
  out. A smart album's ``limit`` then keeps its first accessible pictures (smart-album-query §5).
  Then, with "Exclude videos in the slideshow" on, video clips are left out and counted; only
  accessible clips count, since the others would not have played anyway. Clips within the limit
  count toward it, as in the album's list, so the slideshow plays that list's images.
- A list without a limit starts sooner for network Sources. Its rows are taken in play order; once
  :data:`TRUST_AFTER` rows are confirmed (checked, accessible and kept; left-out videos do not
  count), a row of a network Source goes in unchecked if that Source has answered in this check
  (a folder of it listed or, for SMB, a file of it found; its root not found unreachable), its
  folder has not been listed yet (a listed folder judges its rows), and, with videos playing, it
  is not a video that must be checked: Kodi skips a missing picture silently but retries a
  missing video forever behind a "playback failed" dialog. For SMB (decided 2026-12-04) a video
  is never trusted but checked per file (``library.validity``), so its folder is not listed and
  the pictures beside it are trusted. For other network Sources a folder holding a video of the
  list is listed and judges all its rows. Rows of local Sources, of Sources no longer defined
  and of Sources found off are checked as before. With videos excluded, a trusted clip is
  counted as left out unchecked. A list with a limit is checked in full, so its limit counts
  pictures that are there. The check logs its per-file measurement line once the list is built.
- Building a list does not write to the library.
- The list goes to Kodi through a token file, ``<token>.json`` in :data:`TOKEN_FOLDER`, holding
  ``{"ids": [...]}`` and nothing else: no path and no credential reaches the disk (constitution
  III). The token is a UUID4 in hex; :func:`read_token` refuses any other string, so a token can
  never name a file outside the folder.
- Token files are deleted by :func:`purge_old_tokens` once their modification time is a day or
  more before ``now``. A file that cannot be deleted is left for the next time.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from typing import Collection, Iterable, NamedTuple, Sequence

from ..domain import paths
from ..kodi import log, vfs
from ..library import albums, validity
from ..storage import browse, db, readmodels, representative, smart
from ..storage.readmodels import LocationMode, PictureRow

TOKEN_FOLDER = "special://profile/addon_data/script.picturelib/slideshow/"
TOKEN_AGE_LIMIT = 24 * 60 * 60
TRUST_AFTER = 100  # confirmed rows before network rows go in unlisted
_TOKEN = re.compile(r"[0-9a-f]{32}")
_SUFFIX = ".json"
_VIDEO = "video"


class Playlist(NamedTuple):
    """The final list of a slideshow.

    Attributes:
        ids: The picture IDs to play, in order, each file once.
        videos_left_out: How many accessible video clips "Exclude videos in the slideshow" left
            out; 0 with the setting off.
    """

    ids: list[int]
    videos_left_out: int


def _unique(ids: Iterable[int]) -> list[int]:
    """Keep the first of repeated IDs.

    Args:
        ids: Representative record IDs, so one per file.

    Returns:
        The IDs in order, each once.
    """
    return list(dict.fromkeys(ids))


def _final(
    conn: db.Connection, ids: Sequence[int], exclude_videos: bool, cap: int | None = None
) -> Playlist:
    """Apply the validity check, the album's limit and the video setting to a list.

    Args:
        conn: A library connection.
        ids: The list before the check, in play order.
        exclude_videos: Whether to leave out video clips.
        cap: How many accessible pictures to keep at most (a smart album's limit), counted
            before video clips are left out; ``None`` keeps them all.

    Returns:
        The final list.
    """
    rows = readmodels.picture_rows(conn, _unique(ids), LocationMode.OFF)
    if cap is None:
        return _uncapped(rows, exclude_videos)
    accessible: list[PictureRow] = validity.filter_accessible(rows, limit=cap, offset=0)
    if not exclude_videos:
        return Playlist([row.id for row in accessible], 0)
    images = [row.id for row in accessible if row.media_type != _VIDEO]
    return Playlist(images, len(accessible) - len(images))


def _trusted(
    folders: validity.Folders, row: PictureRow, video_folders: set[str], exclude_videos: bool
) -> bool:
    """Tell whether a row may go in unchecked.

    Args:
        folders: The listings of this list's check.
        row: The row, met after :data:`TRUST_AFTER` confirmed rows.
        video_folders: The identity keys of the folders that must be listed (they hold a video
            that may play); not used for SMB rows.
        exclude_videos: Whether video clips are left out.

    Returns:
        True for a row of a network Source that has answered in this check, in a folder not
        listed yet: for SMB, unless it is a video that may play; for other network Sources, in
        a folder holding no video that may play.
    """
    if not (paths.is_network(row.source_root) and not folders.listed(row) and folders.reached(row)):
        return False
    if validity.checked_per_file(row):
        return exclude_videos or row.media_type != _VIDEO
    return row.parent_key not in video_folders


def _uncapped(rows: Sequence[PictureRow], exclude_videos: bool) -> Playlist:
    """Check a list without a cap, trusting network rows once enough rows are confirmed.

    Args:
        rows: The rows, in play order.
        exclude_videos: Whether to leave out video clips.

    Returns:
        The final list.
    """
    folders = validity.Folders()
    must_list = (
        set() if exclude_videos else {row.parent_key for row in rows if row.media_type == _VIDEO}
    )
    ids: list[int] = []
    videos = 0
    for row in rows:
        # No row is trusted before TRUST_AFTER rows are kept, so until then ``ids`` holds
        # confirmed rows only (images only when videos are excluded).
        checked = len(ids) < TRUST_AFTER or not _trusted(folders, row, must_list, exclude_videos)
        if checked and not folders.holds(row):
            continue
        if exclude_videos and row.media_type == _VIDEO:
            videos += 1
            continue
        ids.append(row.id)
    folders.log_files()
    return Playlist(ids, videos)


def build_folder(
    conn: db.Connection, roots: Collection[str], folder_keys: Sequence[str], exclude_videos: bool
) -> Playlist:
    """Build the list of the registered pictures below folders, at any depth.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        folder_keys: The folders' identity keys; several for the parts of a multipath Source.
        exclude_videos: Whether to leave out video clips.

    Returns:
        Each folder's pictures in natural path order, the folders in the given order; a file
        below two of them plays at its first place. A folder that is not there
        (``storage.representative.folder_hidden``) plays nothing.
    """
    ids: list[int] = []
    for key in folder_keys:
        if not representative.folder_hidden(conn, key):
            ids += browse.pictures_in(conn, roots, key, direct_only=False)
    return _final(conn, ids, exclude_videos)


def build_album(
    conn: db.Connection, roots: Collection[str], public_id: str, exclude_videos: bool
) -> Playlist:
    """Build the list of an album, in its final list order.

    Args:
        conn: A library connection.
        roots: The identity keys of the current Source roots.
        public_id: The album's public ID; an unknown one gives an empty list.
        exclude_videos: Whether to leave out video clips.

    Returns:
        The list.
    """
    album = albums.find_album(conn, public_id)
    if album is None:
        return Playlist([], 0)
    if album.type == "smart":
        query = smart.load_smart(conn, album.id)
        # ``resolve`` gives an ``in`` album's direct pictures only; a recursive slideshow also
        # plays those of its subfolders, sorted together with them.
        if query is not None and albums.path_in(query) is not None:
            return _final(conn, albums.path_in_recursive(conn, roots, query), exclude_videos)
    ids = albums.resolve(conn, roots, album)
    return _final(conn, ids, exclude_videos, albums.result_limit(conn, album))


def _token_path(token: str) -> str:
    """Give the local path of a token file.

    Args:
        token: A token that passed the :data:`_TOKEN` check.

    Returns:
        The file's path.
    """
    return os.path.join(vfs.translate(TOKEN_FOLDER), token + _SUFFIX)


def write_token(ids: Sequence[int]) -> str:
    """Write a list's picture IDs to a new token file.

    Args:
        ids: The picture IDs, in play order.

    Returns:
        The new token.
    """
    token = uuid.uuid4().hex
    os.makedirs(vfs.translate(TOKEN_FOLDER), exist_ok=True)
    with open(_token_path(token), "w", encoding="utf-8") as file:
        json.dump({"ids": list(ids)}, file)
    return token


def _ids(data: object) -> list[int] | None:
    """Take the ID list out of a token file's JSON value.

    Args:
        data: The decoded JSON.

    Returns:
        The IDs; ``None`` unless it is an object whose ``ids`` is a list of whole numbers.
    """
    ids = data.get("ids") if isinstance(data, dict) else None
    if not isinstance(ids, list):
        return None
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        return None
    return ids


def read_token(token: str) -> list[int] | None:
    """Read the picture IDs of a token file.

    Args:
        token: The token from the plug-in URL.

    Returns:
        The IDs in play order; ``None`` for a malformed token, or a missing or damaged file.
    """
    if not _TOKEN.fullmatch(token):
        log.warning("slideshow: malformed token")
        return None
    try:
        with open(_token_path(token), encoding="utf-8") as file:
            return _ids(json.load(file))
    except (OSError, ValueError):
        return None


def purge_old_tokens(now: float) -> None:
    """Delete the token files whose modification time is a day or more before ``now``.

    Args:
        now: The current time, from ``time.time()``.
    """
    folder = vfs.translate(TOKEN_FOLDER)
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        try:
            if name.endswith(_SUFFIX) and now - os.path.getmtime(path) >= TOKEN_AGE_LIMIT:
                os.remove(path)
        except OSError as error:
            log.debug(f"slideshow: cannot delete an old token file: {type(error).__name__}")
