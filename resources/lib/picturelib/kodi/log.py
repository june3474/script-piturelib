"""Logging to ``kodi.log`` with credentials hidden (tasks T033, constitution III).

Every addon log line goes through this module, which prefixes ``[script.picturelib]`` and applies
``redact`` to the whole message, so a path with ``user:pass@`` is never written to the log.
"""

from __future__ import annotations

import xbmc

from ..domain.redact import redact

_PREFIX = "[script.picturelib] "


def _write(message: str, level: int) -> None:
    """Write one redacted, prefixed line.

    Args:
        message: The message.
        level: One of the ``xbmc.LOG*`` levels.
    """
    xbmc.log(_PREFIX + redact(message), level)


def debug(message: str) -> None:
    """Log at debug level.

    Args:
        message: The message; credentials in it are hidden.
    """
    _write(message, xbmc.LOGDEBUG)


def info(message: str) -> None:
    """Log at info level.

    Args:
        message: The message; credentials in it are hidden.
    """
    _write(message, xbmc.LOGINFO)


def warning(message: str) -> None:
    """Log at warning level.

    Args:
        message: The message; credentials in it are hidden.
    """
    _write(message, xbmc.LOGWARNING)


def error(message: str) -> None:
    """Log at error level.

    Args:
        message: The message; credentials in it are hidden.
    """
    _write(message, xbmc.LOGERROR)
