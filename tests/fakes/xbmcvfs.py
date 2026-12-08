"""Fake ``xbmcvfs`` (Kodi 20 Nexus) over the fake file system in ``fakekodi`` (tasks T010).

Like Kodi, failures come back as return values (``False``, empty data, zero sizes), not
exceptions. Paths go through ``fakekodi.resolve``, so the fake SMB access rules and disconnected
Sources apply.
"""

from __future__ import annotations

import os
from types import TracebackType
from typing import BinaryIO

import fakekodi


def translatePath(path: str) -> str:
    """Turn a ``special://`` path into a local path.

    Args:
        path: Any path.

    Returns:
        The local path; other paths unchanged.
    """
    return fakekodi.translate_path(path)


def exists(path: str) -> bool:
    """Tell whether a file exists, or a folder when the path ends with ``/``.

    Like Kodi's ``CFile::Exists``, a path without the trailing slash is also true for a folder
    (one ``stat``). Each call moves the frozen clock by ``fakekodi.state.exists_seconds``.

    Args:
        path: A file path, or a folder path with a trailing slash.

    Returns:
        Whether it exists and can be reached.
    """
    fakekodi.state.took(fakekodi.state.exists_seconds)
    try:
        local = fakekodi.resolve(path)
    except OSError:
        return False
    return local.is_dir() if path.endswith("/") else local.exists()


def listdir(path: str) -> tuple[list[str], list[str]]:
    """List a folder.

    Args:
        path: A folder path.

    Returns:
        The folder names and the file names; both empty if the folder cannot be read.
    """
    try:
        entries = fakekodi.list_dir(path)
    except OSError:
        return [], []
    return [e.name for e in entries if e.is_dir()], [e.name for e in entries if not e.is_dir()]


def mkdirs(path: str) -> bool:
    """Create a folder and all missing parents.

    Args:
        path: A folder path.

    Returns:
        Whether the folder exists afterwards.
    """
    try:
        fakekodi.resolve(path).mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return True


def delete(file: str) -> bool:
    """Delete a file.

    Args:
        file: A file path.

    Returns:
        Whether a file was deleted.
    """
    try:
        fakekodi.resolve(file).unlink()
    except OSError:
        return False
    return True


def rename(file: str, newFile: str) -> bool:
    """Rename a file. Never overwrites: Kodi's result for an existing target differs by platform.

    Args:
        file: The current path.
        newFile: The new path.

    Returns:
        Whether the file was renamed.
    """
    try:
        source = fakekodi.resolve(file)
        target = fakekodi.resolve(newFile)
        if target.exists():
            return False
        source.rename(target)
    except OSError:
        return False
    return True


class Stat:
    """File status. Every field is zero when the path cannot be read, as in Kodi."""

    def __init__(self, path: str) -> None:
        """Read the status of a path; links are followed.

        The device and inode are the real ones unless ``fakekodi.state.stat_ids`` declares
        others for the file or folder.

        Args:
            path: A file or folder path.
        """
        try:
            local = fakekodi.resolve(path)
            result = os.stat(local)
            self._size, self._mtime = result.st_size, int(result.st_mtime)
            ids = fakekodi.state.stat_ids.get(local.resolve(), (result.st_dev, result.st_ino))
            self._dev, self._ino = ids
        except OSError:
            self._size, self._mtime, self._dev, self._ino = 0, 0, 0, 0

    def st_dev(self) -> int:
        """Return the device number.

        Returns:
            The device the file or folder is on.
        """
        return self._dev

    def st_ino(self) -> int:
        """Return the inode number.

        Returns:
            The inode number; 0 when the file system gives none (Kodi on Windows).
        """
        return self._ino

    def st_size(self) -> int:
        """Return the size in bytes.

        Returns:
            The size in bytes.
        """
        return self._size

    def st_mtime(self) -> int:
        """Return the modification time.

        Returns:
            Seconds since the Unix epoch.
        """
        return self._mtime


class File:
    """A file opened for reading, or for writing with mode ``"w"`` (which truncates).

    Opening never raises. If the path cannot be opened, reads return nothing and writes fail.
    """

    def __init__(self, filepath: str, mode: str | None = None) -> None:
        """Open a file.

        Args:
            filepath: The file path.
            mode: ``"w"`` to write (creating or truncating the file); anything else reads.
        """
        self._handle: BinaryIO | None
        writing = mode is not None and mode.startswith("w")
        try:
            local = fakekodi.resolve(filepath)
            self._handle = open(local, "wb" if writing else "rb")  # noqa: SIM115 - closed by close()
        except OSError:
            self._handle = None
        self._writing = writing
        fakekodi.state.took(fakekodi.state.file_open_seconds)

    def __enter__(self) -> File:
        """Use the file as a context manager.

        Returns:
            This file.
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

    def readBytes(self, numBytes: int = 0) -> bytearray:
        """Read bytes from the current position.

        Args:
            numBytes: How many bytes to read; ``0`` reads to the end.

        Returns:
            The bytes read; empty if the file is not open for reading.
        """
        if self._handle is None or self._writing:
            return bytearray()
        return bytearray(self._handle.read(numBytes if numBytes > 0 else -1))

    def read(self, numBytes: int = 0) -> str:
        """Read text (UTF-8) from the current position.

        Args:
            numBytes: How many bytes to read; ``0`` reads to the end.

        Returns:
            The decoded text.
        """
        return self.readBytes(numBytes).decode("utf-8")

    def write(self, buffer: str | bytes | bytearray) -> bool:
        """Write text (as UTF-8) or bytes.

        Args:
            buffer: The data to write.

        Returns:
            Whether the data was written.
        """
        if self._handle is None or not self._writing:
            return False
        self._handle.write(buffer.encode("utf-8") if isinstance(buffer, str) else bytes(buffer))
        return True

    def size(self) -> int:
        """Return the file size.

        Returns:
            The size in bytes; ``0`` if the file is not open.
        """
        if self._handle is None:
            return 0
        self._handle.flush()
        return os.fstat(self._handle.fileno()).st_size

    def seek(self, seekBytes: int, iWhence: int = 0) -> int:
        """Move the read position.

        Args:
            seekBytes: The offset.
            iWhence: ``0`` from the start, ``1`` from the current position, ``2`` from the end.

        Returns:
            The new position; ``-1`` if the file is not open.
        """
        if self._handle is None:
            return -1
        return self._handle.seek(seekBytes, iWhence)

    def tell(self) -> int:
        """Return the current position.

        Returns:
            The position; ``-1`` if the file is not open.
        """
        if self._handle is None:
            return -1
        return self._handle.tell()

    def close(self) -> None:
        """Close the file. Safe to call more than once."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None
