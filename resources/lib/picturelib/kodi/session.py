"""Home-window properties shared by every PictureLib interpreter (tasks T037).

Kodi runs each addon invocation in its own Python interpreter of the same process; the home window
(10000) properties are shared by all of them and vanish when Kodi restarts.

- ``PictureLib.Session``: the Kodi session ID (research R3).
- ``PictureLib.LibraryVersion``: a new UUID after each library change, for skin widgets (R12).
- ``PictureLib.Job.<id>.Alive``: a write job's heartbeat, the clock time. A running job beats, and
  so does a waiting one (R3).
- ``PictureLib.NetworkNotice.<kind>``: set once the network Source notice of that kind was shown,
  so it is shown once per Kodi session (spec FR-057): ``scan`` as the first line of a scan's
  progress dialog, ``browse`` as a Kodi notification with a ``/v1/`` list opened in a media window
  (never for a skin widget on Home).
- ``PictureLib.Menu.Slideshow``: ``true`` or ``false``, the service's copy of the "Add recursive
  slideshow(PictureLib) context menu" setting, which the ``visible`` conditions of both recursive
  slideshow context menu items in ``addon.xml`` read (research R11).
"""

from __future__ import annotations

import time
import uuid

import xbmcgui

_HOME = 10000
_SESSION = "PictureLib.Session"
_LIBRARY_VERSION = "PictureLib.LibraryVersion"
MENU_SLIDESHOW = "PictureLib.Menu.Slideshow"


def set_home_property(key: str, value: str) -> None:
    """Set a home-window property.

    Args:
        key: The property name (case-insensitive in Kodi).
        value: The value.
    """
    xbmcgui.Window(_HOME).setProperty(key, value)


def get_home_property(key: str) -> str:
    """Read a home-window property.

    Args:
        key: The property name (case-insensitive in Kodi).

    Returns:
        The value, or an empty string if unset.
    """
    return xbmcgui.Window(_HOME).getProperty(key)


def clear_home_property(key: str) -> None:
    """Remove a home-window property.

    Args:
        key: The property name (case-insensitive in Kodi).
    """
    xbmcgui.Window(_HOME).clearProperty(key)


def session_id() -> str:
    """Return the ID of the running Kodi session, creating it on first use.

    Returns:
        The value of ``PictureLib.Session``; a new UUID is stored there if it was empty.
    """
    current = get_home_property(_SESSION)
    if not current:
        current = str(uuid.uuid4())
        set_home_property(_SESSION, current)
    return current


def bump_library_version() -> str:
    """Signal a library change: set ``PictureLib.LibraryVersion`` to a new UUID.

    A UUID differs on every call, even twice in the same second (research R12).

    Returns:
        The new value.
    """
    version = str(uuid.uuid4())
    set_home_property(_LIBRARY_VERSION, version)
    return version


def library_version() -> str:
    """Read ``PictureLib.LibraryVersion``; it differs after a library change.

    Returns:
        The value, or an empty string before the first change in this Kodi session.
    """
    return get_home_property(_LIBRARY_VERSION)


def _heartbeat_key(job_id: int) -> str:
    """Name a job's heartbeat property.

    Args:
        job_id: The write job ID.

    Returns:
        ``PictureLib.Job.<id>.Alive``.
    """
    return f"PictureLib.Job.{job_id}.Alive"


def write_heartbeat(job_id: int) -> None:
    """Record that a write job is alive now.

    Args:
        job_id: The write job ID.
    """
    set_home_property(_heartbeat_key(job_id), repr(time.time()))


def heartbeat_at(job_id: int) -> float | None:
    """Return when a write job last recorded that it is alive.

    Args:
        job_id: The write job ID.

    Returns:
        Seconds since the Unix epoch, or ``None`` if the job has no heartbeat.
    """
    value = get_home_property(_heartbeat_key(job_id))
    return float(value) if value else None


def clear_heartbeat(job_id: int) -> None:
    """Remove a finished write job's heartbeat.

    Args:
        job_id: The write job ID.
    """
    clear_home_property(_heartbeat_key(job_id))


def _notice_key(kind: str) -> str:
    """Name the property of a once-per-session notice.

    Args:
        kind: The notice kind, such as ``scan``.

    Returns:
        ``PictureLib.NetworkNotice.<kind>``.
    """
    return f"PictureLib.NetworkNotice.{kind}"


def notice_shown(kind: str) -> bool:
    """Tell whether a once-per-session notice was already claimed, without claiming it.

    Args:
        kind: The notice kind.

    Returns:
        True once :func:`claim_notice` succeeded for the kind in this Kodi session.
    """
    return bool(get_home_property(_notice_key(kind)))


def claim_notice(kind: str) -> bool:
    """Claim a once-per-session notice (spec FR-057); the caller shows it only on success.

    Two interpreters claiming at the same moment may both succeed; a second notice is acceptable.

    Args:
        kind: The notice kind.

    Returns:
        True the first time in this Kodi session, False afterwards.
    """
    if notice_shown(kind):
        return False
    set_home_property(_notice_key(kind), "1")
    return True
