"""Waiting on Kodi's ``xbmc.Monitor`` (tasks T041, T043).

Waiting through the monitor instead of ``time.sleep`` ends the wait as soon as Kodi starts
shutting down, and lets Kodi deliver the monitor's callbacks meanwhile.

Every wait and abort check of an interpreter uses one monitor, created at first use (the service
creates it first thing, with :func:`start`). Kodi sends its abort signal only to the monitors that
exist at that moment: a monitor created afterwards never sees it, so the service, waiting on it,
would keep Kodi from exiting (Tier 2, Kodi 21.3, 2026-11-27).
"""

from __future__ import annotations

from typing import Callable

import xbmc

_shared: xbmc.Monitor | None = None


def _monitor() -> xbmc.Monitor:
    """Give the interpreter's one monitor, creating it at first use.

    Returns:
        The monitor.
    """
    global _shared
    if _shared is None:
        _shared = xbmc.Monitor()
    return _shared


def wait(seconds: float) -> bool:
    """Wait a while, or less if Kodi starts shutting down.

    Args:
        seconds: How long to wait.

    Returns:
        Whether Kodi is shutting down.
    """
    return _monitor().waitForAbort(seconds)


def aborted() -> bool:
    """Tell whether Kodi is shutting down, without waiting.

    Returns:
        Whether Kodi is shutting down.
    """
    return _monitor().abortRequested()


class _SettingsMonitor(xbmc.Monitor):
    """A monitor that hands Kodi's ``onSettingsChanged`` to a function."""

    def __init__(self, on_settings_changed: Callable[[], None]) -> None:
        """Create the monitor; Kodi delivers its callbacks while it waits.

        Args:
            on_settings_changed: Called each time the user saves the addon's settings.
        """
        super().__init__()
        self._on_settings_changed = on_settings_changed

    def onSettingsChanged(self) -> None:
        """Handle a change of the addon's settings."""
        self._on_settings_changed()


def start(on_settings_changed: Callable[[], None]) -> None:
    """Create the interpreter's monitor now, before any long work: the service's first step.

    Args:
        on_settings_changed: Called each time the user saves the addon's settings.
    """
    global _shared
    _shared = _SettingsMonitor(on_settings_changed)


def ensure() -> None:
    """Create the interpreter's monitor now if it does not exist yet, before any long work.

    A script started by ``RunScript`` has none until its first wait or check; Kodi's abort signal
    sent before then would never reach it.
    """
    _monitor()


def wait_for_abort() -> None:
    """Wait until Kodi shuts down: the service's main loop, on the interpreter's monitor."""
    while not _monitor().waitForAbort():
        pass
