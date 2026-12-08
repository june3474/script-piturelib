"""File access through Kodi's virtual file system (tasks T035).

Kodi reports VFS failures as return values (``False``, empty data), not exceptions. The readers here
keep that: an unreadable file reads as empty. Writing raises ``OSError`` so a failed export is not
mistaken for a written one. Error texts go through ``redact`` (constitution III).
"""

from __future__ import annotations

import os
import posixpath
import uuid
from types import TracebackType
from typing import Iterable

import xbmcaddon
import xbmcvfs

from ..domain.paths import access_path, is_network
from ..domain.redact import redact

# How many bytes ``write_text_atomic`` gathers before it writes them.
_WRITE_PIECE_BYTES = 64 * 1024
# The network protocols whose ``xbmcvfs.Stat`` IDs identify a folder (T268).
_STAT_SCHEMES = ("smb://", "nfs://")


def translate(path: str) -> str:
    """Turn a ``special://`` path into a path the operating system can open.

    Args:
        path: Any Kodi path.

    Returns:
        The translated path; other paths unchanged.
    """
    return xbmcvfs.translatePath(path)


def addon_resource(*parts: str) -> str:
    """Give the local path of a file shipped in the addon's ``resources`` folder.

    Args:
        *parts: The path below ``resources``, one part per folder, such as ``"data", "x.gz"``.

    Returns:
        A path the operating system can open (``special://`` translated).
    """
    addon_path = translate(xbmcaddon.Addon().getAddonInfo("path"))
    return os.path.join(addon_path, "resources", *parts)


def exists(path: str) -> bool:
    """Tell whether a file, or a folder given with a trailing ``/``, exists and can be reached.

    Args:
        path: A file path, or a folder path ending with ``/`` (Kodi checks folders only then).

    Returns:
        Whether it exists.
    """
    return xbmcvfs.exists(path)


def folder_identity(path: str) -> tuple[int, int] | None:
    """Give the identity of a folder: its device and inode numbers, links followed (T268).

    A local path asks the operating system, which also gives the NTFS file ID of a folder or
    junction on Windows, where ``xbmcvfs.Stat`` gives inode 0. An ``smb://`` or ``nfs://`` path
    (scheme in any case) asks Kodi's ``xbmcvfs.Stat``, which gives what the server reports
    (libsmbclient: the file ID, else a hash of the path). Any other protocol was not checked to
    give usable IDs and has no identity. Kodi's ``Stat`` does not reliably fill its fields when
    the stat fails, so call this only for a folder that was just listed.

    Args:
        path: The folder, as it can be opened (credentials included); ``special://`` allowed.

    Returns:
        ``(st_dev, st_ino)``; ``None`` for a protocol other than SMB and NFS, when the stat fails,
        or when the inode number is 0.
    """
    local = translate(path)
    if local[:6].lower() in _STAT_SCHEMES:
        stat = xbmcvfs.Stat(local)
        identity = (stat.st_dev(), stat.st_ino())
    elif is_network(local):
        return None
    else:
        try:
            result = os.stat(local)
        except OSError:
            return None
        identity = (result.st_dev, result.st_ino)
    return identity if identity[1] else None


def _read(file: xbmcvfs.File, count: int) -> bytes:
    """Read up to ``count`` bytes from the current position.

    Args:
        file: An open file.
        count: The most bytes to read.

    Returns:
        The bytes read. ``0`` or less reads nothing: Kodi's ``readBytes(0)`` reads the whole file.
    """
    if count <= 0:
        return b""
    return bytes(file.readBytes(count))


def read_head(path: str, max_bytes: int) -> bytes:
    """Read the start of a file, such as the EXIF block of a JPEG.

    Args:
        path: The file path.
        max_bytes: The most bytes to read.

    Returns:
        Up to ``max_bytes`` bytes; empty if the file cannot be read.
    """
    file = xbmcvfs.File(path)
    try:
        return _read(file, max_bytes)
    finally:
        file.close()


class RangeReader:
    """An open file for reading byte ranges, such as MP4 boxes. Use it as a context manager.

    Attributes:
        size: The file size in bytes; ``0`` if the file cannot be read.
    """

    def __init__(self, path: str) -> None:
        """Open a file for reading.

        Args:
            path: The file path.
        """
        self._file = xbmcvfs.File(path)
        self.size = self._file.size()

    def read_range(self, offset: int, size: int) -> bytes:
        """Read bytes at a position.

        Args:
            offset: The position from the start of the file.
            size: The most bytes to read.

        Returns:
            Up to ``size`` bytes; fewer at the end of the file.
        """
        self._file.seek(offset, 0)
        return _read(self._file, size)

    def close(self) -> None:
        """Close the file."""
        self._file.close()

    def __enter__(self) -> RangeReader:
        """Use the reader in a ``with`` block.

        Returns:
            This reader.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the file when the ``with`` block ends.

        Args:
            exc_type: The exception type, if one was raised.
            exc_value: The exception, if one was raised.
            traceback: The traceback, if an exception was raised.
        """
        self.close()


def read_text(path: str) -> str:
    """Read a whole UTF-8 text file, such as ``sources.xml``.

    Args:
        path: The file path.

    Returns:
        The text; empty if the file cannot be read.
    """
    file = xbmcvfs.File(path)
    try:
        return bytes(file.readBytes()).decode("utf-8")
    finally:
        file.close()


def _write_piece(file: xbmcvfs.File, path: str, piece: bytearray) -> None:
    """Write gathered bytes, then empty the buffer.

    Args:
        file: The open file.
        path: Its path, for the error.
        piece: The bytes to write; emptied once written.

    Raises:
        OSError: If Kodi reports the write as failed.
    """
    if not file.write(bytes(piece)):
        raise OSError(redact(f"cannot write {path}"))
    del piece[:]


def _write_all(path: str, chunks: Iterable[str]) -> None:
    """Create or truncate a file and write text chunks to it as UTF-8, in pieces of 64 KiB or more.

    Each ``File.write`` is a round trip on a network share, so one per chunk made an export of
    10,025 records take 13.7 s on SMB, against 0.12 s in 64 KiB writes (T139, 2026-12-03). Chunks
    are still taken one at a time, as the caller yields them. Their encoded bytes are gathered
    whole, so a piece never holds part of an encoded character; the rest goes at the end.

    Args:
        path: The file path.
        chunks: The text, in pieces.

    Raises:
        OSError: If a piece could not be written.
    """
    file = xbmcvfs.File(path, "w")
    try:
        piece = bytearray()
        for chunk in chunks:
            piece += chunk.encode("utf-8")
            if len(piece) >= _WRITE_PIECE_BYTES:
                _write_piece(file, path, piece)
        if piece:
            _write_piece(file, path, piece)
    finally:
        file.close()


def _free_name(folder: str, name: str) -> str:
    """Find the first unused file name: ``name``, then ``<stem>-2<ext>``, ``<stem>-3<ext>``, ...

    Args:
        folder: The folder.
        name: The wanted file name.

    Returns:
        The path of the first name that does not exist yet.
    """
    stem, extension = posixpath.splitext(name)
    candidate, number = name, 1
    while exists(access_path(folder, candidate)):
        number += 1
        candidate = f"{stem}-{number}{extension}"
    return access_path(folder, candidate)


def write_text_atomic(folder: str, final_name: str, chunks: Iterable[str]) -> str:
    """Write a text file so that it appears complete or not at all (export-format §1).

    The text goes to a hidden temporary file in the same folder, ``.<stem>-<random>.tmp``, which is
    renamed when complete. An existing file is never overwritten: the name gets ``-2``, ``-3``, ...
    If writing fails or ``chunks`` raises (such as on cancel), the temporary file is deleted.

    Args:
        folder: The target folder.
        final_name: The wanted file name.
        chunks: The text in pieces, written as UTF-8 in order.

    Returns:
        The path of the written file.

    Raises:
        OSError: If the file could not be written or renamed.
    """
    stem = posixpath.splitext(final_name)[0]
    temporary = access_path(folder, f".{stem}-{uuid.uuid4().hex}.tmp")
    try:
        _write_all(temporary, chunks)
        target = _free_name(folder, final_name)
        if not xbmcvfs.rename(temporary, target):
            raise OSError(redact(f"cannot rename {temporary} to {target}"))
    except BaseException:
        xbmcvfs.delete(temporary)
        raise
    return target
