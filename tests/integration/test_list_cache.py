"""Kodi's saved lists must not outlive a restriction (T246 addendum, 2026-12-05).

``CGUIMediaWindow::GetDirectory`` loads a saved list (``special://temp/archive_cache/*.fi``) before
asking the plug-in at all, and saves one when listing took over a second and the plug-in ended its
directory with ``cacheToDisc=True`` (Kodi 21.3 ``PluginDirectory.cpp``: otherwise
``CACHE_NEVER``). A list made while a Source was unlocked or shared could then be shown after it is
restricted again. So while any picture Source has a ``<lockmode>`` or does not allow sharing, every
list is ended with ``cacheToDisc=False``, whether the Source is locked now or not; with no such
Source Kodi keeps saving slow lists (task T171). The decision reads ``sources.xml`` only: no
``Files.GetSources`` call is made for it.

Driven through ``entry.run_default`` against the fake Kodi, whose ``endOfDirectory`` records its
arguments. Each test names the break it catches.
"""

from __future__ import annotations

import json
import sys
from typing import Callable

import fakekodi
import pytest
import xbmc
from fakekodi import SourceEntry
from picturelib import entry
from picturelib.slideshow import playlist

BASE = "plugin://script.picturelib"
HANDLE = 7

End = Callable[[str], "dict[str, object]"]


@pytest.fixture
def end(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> End:
    """Give the test a function that requests a plug-in URL and returns how it was ended.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``end(path)``: the path below :data:`BASE`, query included; gives the arguments of the
        one ``endOfDirectory`` call.
    """

    def request(path: str) -> dict[str, object]:
        """Invoke ``default.py`` for one URL.

        Args:
            path: The URL's part after :data:`BASE`.

        Returns:
            The ``endOfDirectory`` arguments.
        """
        route, _, query = (BASE + path).partition("?")
        monkeypatch.setattr(sys, "argv", [route, str(HANDLE), "?" + query if query else ""])
        kodi.plugin_calls.clear()
        entry.run_default()
        (ended,) = [c.args for c in kodi.plugin_calls if c.function == "endOfDirectory"]
        return ended

    return request


@pytest.fixture
def methods(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the method of every JSON-RPC call; the fake still answers them.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The methods, in call order; filled as calls are made.
    """
    called: list[str] = []
    execute = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Record the method, then answer as the fake does.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        called.append(json.loads(jsonrpccommand)["method"])
        return execute(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return called


def _sources(kodi: fakekodi.State, second: SourceEntry) -> None:
    """Define an open Source ``Open`` and a second one, a picture in each folder.

    Args:
        kodi: The fake Kodi state.
        second: The second Source's entry; its path is set here.
    """
    opened = kodi.add_source({"o.jpg": b"x"}, name="Open")
    other = kodi.add_source({"c.jpg": b"x"}, name="Other")
    kodi.write_sources(SourceEntry("Open", (opened.path,)), second._replace(paths=(other.path,)))


ROUTES = ["/v1/", "/v1/folders", "/v1/albums?id=system.all-pictures", "/v1/dates"]


@pytest.mark.parametrize("path", ROUTES)
def test_lists_may_be_saved_while_no_source_can_be_restricted(
    kodi: fakekodi.State, end: End, path: str
) -> None:
    """Breaks if Kodi's saving of slow lists (T171) is turned off without a reason.

    Args:
        kodi: The fake Kodi state.
        end: The request function.
        path: The list asked for.
    """
    _sources(kodi, SourceEntry("Other", ()))

    assert end(path) == {
        "handle": HANDLE,
        "succeeded": True,
        "updateListing": False,
        "cacheToDisc": True,
    }


RESTRICTABLE = [
    pytest.param(SourceEntry("Other", (), lockmode=True), False, id="locked"),
    pytest.param(SourceEntry("Other", (), lockmode=True), True, id="lock-unlocked-now"),
    pytest.param(SourceEntry("Other", (), allowsharing="false"), False, id="unshared"),
]


@pytest.mark.parametrize("path", ROUTES)
@pytest.mark.parametrize(("second", "unlocked"), RESTRICTABLE)
def test_lists_are_not_saved_while_a_source_can_be_restricted(
    kodi: fakekodi.State, end: End, path: str, second: SourceEntry, unlocked: bool
) -> None:
    """Breaks if a list made while a Source is open can be saved and shown once it is locked.

    Args:
        kodi: The fake Kodi state.
        end: The request function.
        path: The list asked for.
        second: The second Source, with a lock or unshared.
        unlocked: Whether the user unlocked it in this session.
    """
    _sources(kodi, second)
    if unlocked:
        kodi.unlocked_sources.add("Other")

    assert end(path) == {
        "handle": HANDLE,
        "succeeded": True,
        "updateListing": False,
        "cacheToDisc": False,
    }


def test_the_decision_asks_kodi_for_no_source(
    kodi: fakekodi.State, end: End, methods: list[str]
) -> None:
    """Breaks if deciding costs a ``Files.GetSources`` round trip without a ``<lockmode>``.

    Args:
        kodi: The fake Kodi state.
        end: The request function.
        methods: The JSON-RPC methods called.
    """
    _sources(kodi, SourceEntry("Other", (), allowsharing="no"))

    ended = end("/v1/folders")

    assert (ended["cacheToDisc"], methods) == (False, [])


def test_list_is_not_saved_when_kodi_cannot_say_which_sources_are_locked(
    kodi: fakekodi.State, end: End
) -> None:
    """Breaks if a failed ``Files.GetSources`` lets a list be saved.

    Args:
        kodi: The fake Kodi state.
        end: The request function.
    """
    _sources(kodi, SourceEntry("Other", (), lockmode=True))
    kodi.jsonrpc_errors.add("Files.GetSources")

    assert end("/v1/folders")["cacheToDisc"] is False


def test_slideshow_list_is_not_saved_while_a_source_can_be_restricted(
    kodi: fakekodi.State, end: End
) -> None:
    """Breaks if the ``/internal/`` list is the one list left to Kodi's saving.

    Args:
        kodi: The fake Kodi state.
        end: The request function.
    """
    _sources(kodi, SourceEntry("Other", (), lockmode=True))
    token = playlist.write_token([])

    assert end(f"/internal/slideshow?token={token}")["cacheToDisc"] is False


def test_failed_list_is_still_ended_as_failed_with_a_lock(kodi: fakekodi.State, end: End) -> None:
    """Breaks if a lock changes how a failing list ends; Kodi saves no failed list anyway.

    Args:
        kodi: The fake Kodi state.
        end: The request function.
    """
    _sources(kodi, SourceEntry("Other", (), lockmode=True))

    assert end("/v1/nothing")["succeeded"] is False
