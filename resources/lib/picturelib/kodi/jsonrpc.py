"""Folder listing through JSON-RPC ``Files.GetDirectory`` (tasks T036, research R5).

One call per folder returns names, modification times, and sizes, instead of a ``Stat`` round trip
per file on SMB. Only the item names are used: the returned paths have their SMB credentials
removed, so callers join the names to the access path they listed.

:func:`get_sources` lists the Sources Kodi shows now (``Files.GetSources``): Kodi leaves out the
locked ones, which is how a locked Source is told apart (T246).

:func:`get_setting_value` reads one of Kodi's own settings; :func:`get_texture_ids` and
:func:`remove_texture` find and delete pictures in Kodi's texture cache (T276, T277).
"""

from __future__ import annotations

import json
import time
from typing import Any, NamedTuple

import xbmc

from ..domain.redact import redact


class DirectoryUnavailable(Exception):
    """Kodi could not list a folder (missing, unreachable, or refused).

    The error text has its credentials hidden.
    """


class SourcesUnavailable(Exception):
    """Kodi could not list its Sources; the error text has its credentials hidden."""


class RequestFailed(Exception):
    """Kodi refused a request; the error text has its credentials hidden."""


class DirEntry(NamedTuple):
    """One item of a folder listing.

    Attributes:
        name: The file or folder name, as Kodi lists it.
        lastmodified: The modification time as UTC text ``YYYY-MM-DDTHH:MM:SSZ`` (see
            :func:`_utc_text`), or Kodi's text unchanged if it cannot be converted; compare it as
            text.
        size: The size in bytes (``0`` for folders).
        is_dir: Whether the item is a folder.
    """

    name: str
    lastmodified: str
    size: int
    is_dir: bool


def _utc_text(lastmodified: str) -> str:
    """Turn Kodi's ``lastmodified`` text into the same moment as UTC text.

    Kodi writes ``YYYY-MM-DD HH:MM:SS`` in local time of its time zone setting, which it applies to
    the whole process (``TZ`` and ``tzset``), so the text of an unchanged file changes when the
    user changes the zone. Compared as listed, every file would look modified and a video's capture
    time would be recomputed, against spec FR-055 (Tier 2 R8, task T194). The text is read back
    with the process's current zone, as Kodi wrote it. ``mktime`` is used instead of ``strptime``,
    which costs several times as much per file.

    Args:
        lastmodified: The text Kodi returned.

    Returns:
        ``YYYY-MM-DDTHH:MM:SSZ``; the text unchanged if it is not of Kodi's shape or the platform
        cannot convert it.
    """
    if len(lastmodified) != 19 or lastmodified[4:17:3] != "-- ::":
        return lastmodified
    try:
        epoch = time.mktime(
            (
                int(lastmodified[0:4]),
                int(lastmodified[5:7]),
                int(lastmodified[8:10]),
                int(lastmodified[11:13]),
                int(lastmodified[14:16]),
                int(lastmodified[17:19]),
                0,
                0,
                -1,
            )
        )
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))
    except (OverflowError, ValueError, OSError):
        return lastmodified


def _entry(item: dict[str, Any]) -> DirEntry:
    """Convert one ``Files.GetDirectory`` item.

    Args:
        item: The item with ``label``, ``filetype``, ``lastmodified``, and ``size``.

    Returns:
        The entry.
    """
    return DirEntry(
        name=str(item["label"]),
        lastmodified=_utc_text(str(item["lastmodified"])),
        size=int(item["size"]),
        is_dir=item["filetype"] == "directory",
    )


def get_directory(access_path: str) -> list[DirEntry]:
    """List a folder.

    Args:
        access_path: The folder as Kodi can open it now (credentials included if needed).

    Returns:
        The folder's files and subfolders, in Kodi's order.

    Raises:
        DirectoryUnavailable: If Kodi answers with an error.
    """
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "Files.GetDirectory",
        "params": {
            "directory": access_path,
            "media": "files",
            "properties": ["lastmodified", "size"],
        },
    }
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        message = response["error"].get("message", "")
        raise DirectoryUnavailable(redact(f"cannot list {access_path}: {message}"))
    files: list[dict[str, Any]] = response["result"].get("files", [])
    return [_entry(item) for item in files]


def get_sources(media: str) -> list[str]:
    """List the paths of the Sources Kodi shows now: ``Files.GetSources`` (T246).

    Kodi leaves out locked Sources and removes the user details of a single SMB path; other
    paths, a ``multipath://`` included, may still carry credentials: never log or show them.

    Args:
        media: ``pictures``, ``video``, ``music``, ``files`` or ``programs``.

    Returns:
        Each listed Source's ``file``, in Kodi's order.

    Raises:
        SourcesUnavailable: If Kodi answers with an error.
    """
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "Files.GetSources",
        "params": {"media": media},
    }
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        message = response["error"].get("message", "")
        raise SourcesUnavailable(redact(f"cannot list the {media} sources: {message}"))
    sources: list[dict[str, Any]] = response["result"].get("sources", [])
    return [str(item["file"]) for item in sources]


def _result(method: str, params: dict[str, Any]) -> Any:
    """Send a request and give its result.

    Args:
        method: The JSON-RPC method.
        params: Its parameters.

    Returns:
        The ``result`` member of the answer.

    Raises:
        RequestFailed: If Kodi answers with an error.
    """
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        message = response["error"].get("message", "")
        raise RequestFailed(redact(f"{method} {params}: {message}"))
    return response["result"]


def get_setting_value(setting: str) -> Any:
    """Read one of Kodi's own settings: ``Settings.GetSettingValue``.

    Args:
        setting: The setting ID, such as ``pictures.generatethumbs``.

    Returns:
        The value, of the setting's type.

    Raises:
        RequestFailed: If Kodi answers with an error.
    """
    return _result("Settings.GetSettingValue", {"setting": setting})["value"]


def get_texture_ids(url: str) -> list[int]:
    """Find the pictures Kodi's texture cache holds for a URL: ``Textures.GetTextures``.

    Kodi compares a text with ``LIKE``, for which the ``%`` and ``_`` of an encoded URL match any
    text and case does not count, so the answer can hold other URLs: those are left out here.

    Args:
        url: The art URL.

    Returns:
        The texture IDs with exactly this URL.

    Raises:
        RequestFailed: If Kodi answers with an error.
    """
    rule = {"field": "url", "operator": "is", "value": url}
    found = _result("Textures.GetTextures", {"properties": ["url"], "filter": rule})
    return [int(t["textureid"]) for t in found.get("textures", []) if t["url"] == url]


def remove_texture(texture_id: int) -> None:
    """Delete a picture from Kodi's texture cache, its file included: ``Textures.RemoveTexture``.

    Args:
        texture_id: The texture ID.

    Raises:
        RequestFailed: If Kodi answers with an error, as for an ID that is gone.
    """
    _result("Textures.RemoveTexture", {"textureid": texture_id})
