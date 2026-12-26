"""Fake ``xbmc`` (Kodi 20 Nexus) backed by ``fakekodi`` (tasks T008).

JSON-RPC implements only the methods the addon uses (research R18); any other method raises
``NotImplementedError`` so a test cannot pass on made-up data. ``Files.GetSources`` (pictures
only) leaves out locked Sources; ``Files.GetDirectory`` refuses a folder whose picture Source is
locked or not shared (``fakekodi.remote_access_allowed``, T246). ``Settings.GetSettingValue`` reads
``fakekodi.state.kodi_settings``; ``Textures.GetTextures`` (only filtered by one URL) and
``Textures.RemoveTexture`` work on ``fakekodi.state.textures``. ``getCondVisibility`` likewise
answers only the conditions declared in ``fakekodi.state.conditions``, and
``Window.IsActive(<name>)`` for the windows of ``fakekodi.WINDOW_IDS`` from
``fakekodi.state.window_id``.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import fakekodi

LOGDEBUG = 0
LOGINFO = 1
LOGWARNING = 2
LOGERROR = 3
LOGFATAL = 4
LOGNONE = 7

ISO_639_1 = 0
ISO_639_2 = 1
ENGLISH_NAME = 2

_INVALID_PARAMS = {"code": -32602, "message": "Invalid params."}
_INTERNAL_ERROR = {"code": -32603, "message": "Internal error."}
_PROPERTIES = ("lastmodified", "size")
_WINDOW_IS_ACTIVE = re.compile(r"^Window\.IsActive\((?P<name>[^()]+)\)$", re.IGNORECASE)
_W3C_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?)?$")


def log(msg: str, level: int = LOGDEBUG) -> None:
    """Record a log line.

    Args:
        msg: The message.
        level: One of the ``LOG*`` constants.
    """
    fakekodi.state.log.append((msg, level))


def executebuiltin(function: str, wait: bool = False) -> None:
    """Record a builtin command without running it.

    Args:
        function: The builtin, such as ``"Container.Refresh"``.
        wait: Whether Kodi would block until it finished (ignored).
    """
    fakekodi.state.builtins.append(function)


def getInfoLabel(cLine: str) -> str:
    """Record an info label query; return its value set in ``fakekodi.state.info_labels``.

    Args:
        cLine: The info label, such as ``"System.BuildVersion"``.

    Returns:
        Its value, or an empty string if unset.
    """
    fakekodi.state.info_label_queries.append(cLine)
    return fakekodi.state.info_labels.get(cLine, "")


def getRegion(id: str) -> str:
    """Record a region query; return its value set in ``fakekodi.state.regions``.

    Args:
        id: The region setting, such as ``"dateshortraw"``.

    Returns:
        Its value, or ``""`` for an undeclared id, as Kodi answers an id it does not know.
    """
    fakekodi.state.region_queries.append(id)
    return fakekodi.state.regions.get(id, "")


def _window_is_active(name: str) -> bool:
    """Answer ``Window.IsActive(<name>)`` from the active window.

    Args:
        name: The window name; case is ignored, as in Kodi.

    Returns:
        Whether that window is the active one.

    Raises:
        NotImplementedError: For a window the fake does not model.
    """
    window_id = fakekodi.WINDOW_IDS.get(name.lower())
    if window_id is None:
        raise NotImplementedError(f"fake Kodi has no window {name}")
    return fakekodi.state.window_id == window_id


def getCondVisibility(condition: str) -> bool:
    """Record a condition query and answer it.

    Args:
        condition: The condition, such as ``"Window.IsMedia"``.

    Returns:
        ``Window.IsActive(<name>)`` from the active window; any other its value declared in
        ``fakekodi.state.conditions``.

    Raises:
        NotImplementedError: For a condition no test declared, so none is answered made up.
    """
    fakekodi.state.condition_queries.append(condition)
    window = _WINDOW_IS_ACTIVE.match(condition)
    if window is not None:
        return _window_is_active(window.group("name"))
    if condition not in fakekodi.state.conditions:
        raise NotImplementedError(f"fake Kodi has no condition {condition}")
    return fakekodi.state.conditions[condition]


def getLanguage(format: int = ENGLISH_NAME, region: bool = False) -> str:
    """Return the GUI language in the requested format.

    Args:
        format: ``ISO_639_1``, ``ISO_639_2``, or ``ENGLISH_NAME``.
        region: Whether to add the region; not modelled.

    Returns:
        The language from ``fakekodi.state.language``.

    Raises:
        NotImplementedError: If ``region`` is requested.
    """
    if region:
        raise NotImplementedError("fake getLanguage does not model regions")
    return fakekodi.state.language[format]


def _item(entry: Path, base: str, properties: list[str]) -> dict[str, Any]:
    """Build one ``Files.GetDirectory`` item.

    A link that ``stat`` cannot follow (dangling, or looping) is a file without a date (``""``)
    and of size 0, as Kodi 21.3 ``CPosixDirectory::GetDirectory`` lists it.

    Args:
        entry: The local file or folder.
        base: The requested folder path, without credentials, ending with ``/``.
        properties: The requested item properties.

    Returns:
        The item as Kodi returns it.
    """
    is_dir = entry.is_dir()
    item: dict[str, Any] = {
        "file": base + entry.name + ("/" if is_dir else ""),
        "filetype": "directory" if is_dir else "file",
        "label": entry.name,
        "type": "unknown",
    }
    try:
        stat = entry.stat()
        lastmodified = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
        size = 0 if is_dir else stat.st_size
    except OSError:
        lastmodified, size = "", 0
    if "lastmodified" in properties:
        item["lastmodified"] = lastmodified
    if "size" in properties:
        item["size"] = size
    return item


def _get_directory(params: dict[str, Any]) -> dict[str, Any]:
    """Answer ``Files.GetDirectory`` from the fake file system.

    Args:
        params: The request parameters.

    Returns:
        The ``result`` or ``error`` member of the response.

    Raises:
        NotImplementedError: For a ``media`` or property the fake does not model.
    """
    properties: list[str] = params.get("properties", [])
    if params.get("media") != "files" or not set(properties) <= set(_PROPERTIES):
        raise NotImplementedError(f"fake Files.GetDirectory cannot answer {params}")
    directory: str = params["directory"]
    if not fakekodi.remote_access_allowed(directory):
        return {"error": _INVALID_PARAMS}
    try:
        entries = fakekodi.list_dir(directory)
    except OSError:
        return {"error": _INVALID_PARAMS}
    base = fakekodi.strip_credentials(directory).rstrip("/") + "/"
    files = [_item(entry, base, properties) for entry in entries]
    limits = {"start": 0, "end": len(files), "total": len(files)}
    return {"result": {"files": files, "limits": limits}}


def _get_sources(params: dict[str, Any]) -> dict[str, Any]:
    """Answer ``Files.GetSources`` with the unlocked picture Sources.

    Args:
        params: The request parameters.

    Returns:
        The ``result`` member of the response.

    Raises:
        NotImplementedError: For a ``media`` other than ``pictures``.
    """
    if params.get("media") != "pictures":
        raise NotImplementedError(f"fake Files.GetSources cannot answer {params}")
    sources = fakekodi.unlocked_picture_sources()
    limits = {"start": 0, "end": len(sources), "total": len(sources)}
    return {"result": {"sources": sources, "limits": limits}}


def _get_setting_value(params: dict[str, Any]) -> dict[str, Any]:
    """Answer ``Settings.GetSettingValue``.

    Args:
        params: The request parameters.

    Returns:
        The ``result`` member; Kodi's ``Invalid params.`` for a setting it does not have.
    """
    setting = params["setting"]
    if setting not in fakekodi.state.kodi_settings:
        return {"error": _INVALID_PARAMS}
    return {"result": {"value": fakekodi.state.kodi_settings[setting]}}


def _like(pattern: str, texts: dict[int, str]) -> list[int]:
    """Compare texts as Kodi's ``is`` rule on a text field does: ``LIKE``, run by SQLite.

    Args:
        pattern: The rule's value; ``%`` and ``_`` are wildcards, ASCII case is ignored.
        texts: The texts by ID.

    Returns:
        The IDs of the matching texts, in ID order.
    """
    conn = sqlite3.connect(":memory:")
    try:
        return [
            key
            for key, text in sorted(texts.items())
            if conn.execute("SELECT ? LIKE ?", (text, pattern)).fetchone()[0]
        ]
    finally:
        conn.close()


def _get_textures(params: dict[str, Any]) -> dict[str, Any]:
    """Answer ``Textures.GetTextures`` for one URL.

    Args:
        params: The request parameters.

    Returns:
        The ``result`` member: each texture's ID and the properties asked for.

    Raises:
        NotImplementedError: For a filter or property the fake does not model.
    """
    rule: dict[str, str] = params.get("filter", {})
    properties: list[str] = params.get("properties", [])
    if (rule.get("field"), rule.get("operator")) != ("url", "is") or not set(properties) <= {"url"}:
        raise NotImplementedError(f"fake Textures.GetTextures cannot answer {params}")
    textures: list[dict[str, Any]] = []
    for key in _like(rule["value"], fakekodi.state.textures):
        url = {"url": fakekodi.state.textures[key]} if properties else {}
        textures.append({"textureid": key, **url})
    return {"result": {"textures": textures}}


def _remove_texture(params: dict[str, Any]) -> dict[str, Any]:
    """Answer ``Textures.RemoveTexture``.

    Args:
        params: The request parameters.

    Returns:
        The ``result`` member ``"OK"``; Kodi's ``Invalid params.`` for an unknown ID.
    """
    if fakekodi.state.textures.pop(params["textureid"], None) is None:
        return {"error": _INVALID_PARAMS}
    return {"result": "OK"}


_METHODS = {
    "Files.GetDirectory": _get_directory,
    "Files.GetSources": _get_sources,
    "Settings.GetSettingValue": _get_setting_value,
    "Textures.GetTextures": _get_textures,
    "Textures.RemoveTexture": _remove_texture,
}


def executeJSONRPC(jsonrpccommand: str) -> str:
    """Answer a JSON-RPC request.

    Args:
        jsonrpccommand: The JSON-encoded request.

    Returns:
        The JSON-encoded response; Kodi's internal error for a method in
        ``fakekodi.state.jsonrpc_errors``.

    Raises:
        NotImplementedError: For a method the fake does not model.
    """
    request = json.loads(jsonrpccommand)
    method = _METHODS.get(request.get("method"))
    if method is None:
        raise NotImplementedError(f"fake JSON-RPC has no {request.get('method')}")
    response = {"id": request.get("id"), "jsonrpc": "2.0"}
    if request["method"] in fakekodi.state.jsonrpc_errors:
        response["error"] = _INTERNAL_ERROR
    else:
        response.update(method(request.get("params", {})))
    fakekodi.state.took(fakekodi.state.jsonrpc_seconds)
    return json.dumps(response)


class Monitor:
    """Kodi's monitor. Subclasses override the ``on*`` callbacks.

    Attributes:
        fake_abort_signalled: Whether ``fakekodi.state.raise_abort`` reached this monitor.
    """

    def __init__(self) -> None:
        """Register the monitor so ``fakekodi`` can deliver callbacks to it."""
        self.fake_abort_signalled = False
        fakekodi.state.monitors.append(self)

    def onSettingsChanged(self) -> None:
        """Handle a change of the addon's settings. Does nothing unless overridden."""

    def abortRequested(self) -> bool:
        """Tell whether Kodi is shutting down.

        Returns:
            ``fakekodi.state.abort_requested``, or whether ``raise_abort`` reached this monitor.
        """
        return fakekodi.state.abort_requested or self.fake_abort_signalled

    def waitForAbort(self, timeout: float = -1) -> bool:
        """Wait for shutdown. The fake returns at once after running ``fakekodi.state.on_wait``.

        Args:
            timeout: Seconds to wait; ``-1`` waits until shutdown.

        Returns:
            Whether Kodi is shutting down, as :meth:`abortRequested` tells.
        """
        if fakekodi.state.on_wait is not None:
            fakekodi.state.on_wait(timeout)
        return self.abortRequested()


class InfoTagPicture:
    """A list item's picture info (Kodi 20). Kodi has it in ``xbmc``, not ``xbmcgui``."""

    def __init__(self) -> None:
        """Create an empty tag."""
        self.fake_resolution: tuple[int, int] | None = None
        self.fake_datetime_taken: str | None = None

    def setResolution(self, width: int, height: int) -> None:
        """Set the picture size.

        Args:
            width: Width in pixels.
            height: Height in pixels.
        """
        self.fake_resolution = (width, height)

    def setDateTimeTaken(self, datetimetaken: str) -> None:
        """Set when the picture was taken.

        Kodi parses the value with ``CDateTime::SetFromW3CDateTime``; a value without the ``T``
        separator keeps only the date, so the fake rejects anything but W3C.

        Args:
            datetimetaken: A W3C date-time, such as ``"2024-05-03T11:58:21"``.

        Raises:
            ValueError: If the value is not W3C.
        """
        if not _W3C_DATE_TIME.match(datetimetaken):
            raise ValueError(f"not a W3C date-time: {datetimetaken!r}")
        self.fake_datetime_taken = datetimetaken
