"""Final-stage validity check of picture lists (tasks T074, PRD §7.10, spec FR-032).

Every picture list passes through :func:`filter_accessible` just before it is shown. Folder items
(albums, folders, years, ...) are never filtered (contracts/external-lookup.md §1); callers pass
picture rows only.

- A row is reached through its folder's access path, built now from its own owning Source root
  (credentials included, in memory only) and the stored relative path (PRD §4.1, research R6). A
  file below nested Sources has a record per owning Source; each is checked through its own root.
- Each folder is listed once per call with ``Files.GetDirectory`` (research R5); the listings are
  kept for that call only, so a file that comes back is shown again by the next call.
- SMB rows are checked per file first (decided 2026-12-04): a row of an SMB Source (``smb://``,
  any case) whose folder has not been listed in the call is asked with ``xbmcvfs.exists`` at its
  access path. Kodi stats every entry of an SMB listing twice, about 8 ms per entry, against
  4.2 ms for one ``exists`` (one ``smbc_stat``, the password store applied). A file found is kept
  and its Source counts as having answered; a file not found falls back to the folder listing
  below, so no file the listing would keep is dropped. Once a folder is listed, its rows are
  judged by the listing. With ``exists`` the server decides whether the stored path opens (a
  case-only rename on a case-insensitive server still opens); that is accepted. Rows of other
  Sources (local, ``nfs``, ``sftp``, ``http(s)``, ...) are only ever listed.
- A row is kept when its file name, as stored (disk spelling, research R6), is a file in that
  listing. Names are compared exactly, not normalised: the path handed to Kodi is the stored one,
  and a byte-exact file system does not open another normal form. A rescan stores the new
  spelling of a renamed file (``scan`` updates ``rel_path``).
- Rows of an unreachable folder, a disconnected Source, or a root no longer in ``sources.xml``
  are left out with a debug log line only. The library is not touched: an access failure is not
  a deleted file (constitution VI).
- Root shortcut: the first folder of a Source that cannot be listed in a call makes the check
  list that Source's root once (not again if the failed folder is the root). If the root cannot
  be listed either, the Source is off: its later rows in the call are left out without listing
  any more of its folders (each listing of an SMB server that is off waits about 3 s). If the
  root lists, the other folders are listed as before, so a deleted subfolder drops only its own
  rows, and the root listing serves the rows directly in the root. Nothing of this outlives the
  call: a Source that comes back shows again on the next one.
- Every folder listing, the root's included, logs ``validity.folder`` (``kodi.perf``): its time,
  the folder's scheme (not its path), its file count and whether it could be listed. The per-file
  checks of a call log one ``validity.files`` line, none without any: how many files were asked,
  how many were found and their total time; never a path.
- :class:`Folders` holds one check's listings. Besides :func:`filter_accessible`, the recursive
  slideshow uses it directly to ask whether a row's folder was listed and whether a row's Source
  answered, so it can put some network rows in without listing their folders
  (``slideshow.playlist``). Whoever makes a :class:`Folders` calls :meth:`Folders.log_files` once
  the check is done.
"""

from __future__ import annotations

import time
from typing import Iterable, Protocol, TypeVar

from ..domain import paths
from ..kodi import jsonrpc, log, perf, vfs
from . import sources


class Located(Protocol):
    """A picture row the check can locate; any object with these attributes works."""

    @property
    def source_root(self) -> str:
        """Identity key of the record's owning Source root (no credentials)."""

    @property
    def rel_path(self) -> str:
        """``/``-separated path below that root in disk notation; the last segment is the name."""


RowT = TypeVar("RowT", bound=Located)
_SMB = "smb://"


def checked_per_file(row: Located) -> bool:
    """Tell whether a row is asked per file before its folder is listed (an SMB Source).

    Args:
        row: The picture row.

    Returns:
        True if its Source root's scheme is ``smb``, in any case.
    """
    return row.source_root.lower().startswith(_SMB)


class Folders:
    """The folder listings of one check, read against the Sources defined when it starts."""

    def __init__(self) -> None:
        """Read the current Source roots; no folder is listed yet."""
        self._roots = {root.identity_root: root for root in sources.load_sources().roots}
        self._names: dict[str, frozenset[str] | None] = {}
        self._unknown: set[str] = set()
        self._judged: set[str] = set()
        self._dead: set[str] = set()
        self._reached: set[str] = set()
        self._files = 0
        self._found = 0
        self._files_ms = 0.0

    def holds(self, row: Located) -> bool:
        """Tell whether a row's file is in its folder, listing the folder on first use.

        An SMB row whose folder is not listed yet is asked per file first; only a file not found
        lists its folder.

        Args:
            row: The picture row.

        Returns:
            True if the file was found per file or the folder lists a file with the row's name;
            False without asking or listing anything for a Source whose root was found
            unreachable in this check.
        """
        root = self._roots.get(row.source_root)
        if root is None:
            self._note_unknown(row.source_root)
            return False
        if row.source_root in self._dead:
            return False
        folder, name = _folder_of(root, row)
        if folder not in self._names and checked_per_file(row) and self._exists(root, row):
            self._reached.add(row.source_root)
            return True
        names = self._listing(folder)
        if names is None:
            self._judge_root(root)
            return False
        self._reached.add(row.source_root)
        return name in names

    def listed(self, row: Located) -> bool:
        """Tell whether a row's folder has been listed in this check, successfully or not.

        Args:
            row: The picture row.

        Returns:
            True if :meth:`holds` would answer from a listing already made.
        """
        root = self._roots.get(row.source_root)
        return root is not None and _folder_of(root, row)[0] in self._names

    def reached(self, row: Located) -> bool:
        """Tell whether a row's Source has answered in this check.

        Args:
            row: The picture row.

        Returns:
            True if a folder of its Source was listed successfully, or a file of it was found per
            file, and its root was not found unreachable; False for a root no longer in
            ``sources.xml``.
        """
        return row.source_root in self._reached and row.source_root not in self._dead

    def log_files(self) -> None:
        """Log this check's per-file checks as one line (``validity.files``); nothing if none."""
        if self._files:
            perf.log("validity.files", self._files_ms, files=self._files, found=self._found)

    def _exists(self, root: sources.SourceRoot, row: Located) -> bool:
        """Ask Kodi whether a row's file exists, counting the call and its time.

        Args:
            root: The row's own Source root.
            row: The picture row.

        Returns:
            Whether the file at its access path (credentials included) exists.
        """
        start = time.time()
        found = vfs.exists(paths.access_path(root.access_root, row.rel_path))
        self._files_ms += perf.elapsed_ms(start)
        self._files += 1
        self._found += found
        return found

    def _listing(self, folder: str) -> frozenset[str] | None:
        """Give a folder's file names, listing it on first use in this call.

        Args:
            folder: The folder's access path.

        Returns:
            Its file names; ``None`` if Kodi cannot list it.
        """
        if folder not in self._names:
            self._names[folder] = _file_names(folder)
        return self._names[folder]

    def _judge_root(self, root: sources.SourceRoot) -> None:
        """After a failed listing, list the Source root once: a dead Source or a gone folder.

        Args:
            root: The Source root of the folder that failed.
        """
        if root.identity_root in self._judged:
            return
        self._judged.add(root.identity_root)
        if self._listing(paths.access_path(root.access_root, "")) is None:
            self._dead.add(root.identity_root)
        else:
            self._reached.add(root.identity_root)

    def _note_unknown(self, source_root: str) -> None:
        """Log, once per call, a root that is no longer a Picture Source.

        Args:
            source_root: The root's identity key.
        """
        if source_root not in self._unknown:
            self._unknown.add(source_root)
            log.debug(f"validity: {source_root} is not a current Picture Source")


def _folder_of(root: sources.SourceRoot, row: Located) -> tuple[str, str]:
    """Split a row into its folder's access path and its file name.

    Args:
        root: The row's own Source root.
        row: The picture row.

    Returns:
        The folder's access path (credentials included) and the name as stored.
    """
    folder_rel, _, name = row.rel_path.rpartition("/")
    return paths.access_path(root.access_root, folder_rel + "/" if folder_rel else ""), name


def _file_names(folder: str) -> frozenset[str] | None:
    """List the file names of a folder.

    Args:
        folder: The folder's access path.

    Returns:
        The names of its files (not subfolders); ``None`` if Kodi cannot list it.
    """
    start = time.time()
    try:
        entries = jsonrpc.get_directory(folder)
    except jsonrpc.DirectoryUnavailable as error:
        log.debug(f"validity: {error}")
        _log_check(start, folder, None)
        return None
    names = frozenset(entry.name for entry in entries if not entry.is_dir)
    _log_check(start, folder, len(names))
    return names


def _log_check(start: float, folder: str, files: int | None) -> None:
    """Log the measurement of one folder listing (``validity.folder``, ``kodi.perf``).

    Args:
        start: When the listing started, from ``time.time()``.
        folder: The folder's access path; only its scheme is logged.
        files: How many files it holds; ``None`` if it could not be listed.
    """
    ok = int(files is not None)
    perf.log(
        "validity.folder",
        perf.elapsed_ms(start),
        scheme=perf.scheme(folder),
        files=files or 0,
        ok=ok,
    )


def filter_accessible(rows: Iterable[RowT], *, limit: int, offset: int) -> list[RowT]:
    """Keep the rows whose files are accessible now, then take one page of them.

    Folders are listed lazily in row order; listing stops once ``offset + limit`` accessible rows
    are known.

    Args:
        rows: Picture rows, in display order.
        limit: How many accessible rows to return at most.
        offset: How many accessible rows to skip first.

    Returns:
        The same row objects, in input order.
    """
    kept: list[RowT] = []
    if limit <= 0:
        return kept
    folders = Folders()
    accessible = 0
    for row in rows:
        if not folders.holds(row):
            continue
        accessible += 1
        if accessible > offset:
            kept.append(row)
            if len(kept) == limit:
                break
    folders.log_files()
    return kept
