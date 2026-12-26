"""The version of the Kodi the add-on runs in (task T276)."""

from __future__ import annotations

import re

import xbmc

# The oldest supported version, taken for a label that cannot be read: a feature only a newer
# Kodi has is then left out, not offered in vain.
_OLDEST = 20
_MAJOR = re.compile(r"\d+")


def kodi_major() -> int:
    """Give Kodi's major version, from ``System.BuildVersion``.

    Returns:
        The number the label starts with, such as 21 for ``21.3 (21.3.0) Git:...``.
    """
    match = _MAJOR.match(xbmc.getInfoLabel("System.BuildVersion"))
    return _OLDEST if match is None else int(match.group())
