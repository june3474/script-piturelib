"""Fake ``xbmcaddon`` (Kodi 20 Nexus) for this addon only (tasks T011).

- Settings live in ``fakekodi.state.settings`` and start from ``resources/settings.xml``. Typed
  getters and setters raise ``TypeError`` for an unknown ID or another type, as Kodi raises
  ``WrongTypeException``.
- ``getLocalizedString`` reads the repository's ``en_gb/strings.po``. An unknown ID raises
  ``KeyError`` so a missing string fails the test (Kodi would show an empty label).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import fakekodi
from fakekodi import ADDON_ID, REPO_ROOT, SettingValue

_STRINGS_FILE = REPO_ROOT / "resources" / "language" / "resource.language.en_gb" / "strings.po"
_ADDON_XML = ET.parse(REPO_ROOT / "addon.xml").getroot()
_STRINGS = fakekodi.read_po(_STRINGS_FILE)


def _typed(setting_id: str, kind: type) -> SettingValue:
    """Read a setting that must have a given type.

    Args:
        setting_id: The setting ID.
        kind: ``bool``, ``int``, or ``str``.

    Returns:
        The value.

    Raises:
        TypeError: If the setting is unknown or has another type.
    """
    value = fakekodi.state.settings.get(setting_id)
    same_type = type(value) is kind
    if value is None or not same_type:
        raise TypeError(f"Invalid setting type: {setting_id}")
    return value


def _store(setting_id: str, value: SettingValue) -> bool:
    """Write a setting, keeping its type.

    Args:
        setting_id: The setting ID.
        value: The new value.

    Returns:
        ``True``.

    Raises:
        TypeError: If the setting is unknown or has another type.
    """
    _typed(setting_id, type(value))
    fakekodi.state.settings[setting_id] = value
    return True


class Addon:
    """This addon's settings, strings, and information."""

    def __init__(self, id: str | None = None) -> None:
        """Get the addon.

        Args:
            id: The addon ID; ``None`` for the running addon.

        Raises:
            NotImplementedError: For another addon.
        """
        if id not in (None, ADDON_ID):
            raise NotImplementedError(f"fake xbmcaddon only models {ADDON_ID}, not {id}")

    def getLocalizedString(self, id: int) -> str:
        """Return an ``en_gb`` string.

        Args:
            id: The string ID.

        Returns:
            The string.

        Raises:
            KeyError: If ``strings.po`` has no such ID.
        """
        if id not in _STRINGS:
            raise KeyError(f"no string {id} in {_STRINGS_FILE}")
        return _STRINGS[id]

    def getSetting(self, id: str) -> str:
        """Read a setting as text.

        Args:
            id: The setting ID.

        Returns:
            The value as Kodi stores it (``"true"``/``"false"`` for booleans); empty if unknown.
        """
        value = fakekodi.state.settings.get(id)
        if value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    def getSettingBool(self, id: str) -> bool:
        """Read a boolean setting.

        Args:
            id: The setting ID.

        Returns:
            The value.
        """
        return bool(_typed(id, bool))

    def getSettingInt(self, id: str) -> int:
        """Read an integer setting.

        Args:
            id: The setting ID.

        Returns:
            The value.
        """
        return int(_typed(id, int))

    def getSettingString(self, id: str) -> str:
        """Read a string setting.

        Args:
            id: The setting ID.

        Returns:
            The value.
        """
        return str(_typed(id, str))

    def setSetting(self, id: str, value: str) -> None:
        """Write a setting from text, converted to the setting's type.

        Args:
            id: The setting ID.
            value: The value as text (``"true"``/``"false"`` for booleans).

        Raises:
            TypeError: If the setting is unknown or the text does not fit its type.
        """
        current = fakekodi.state.settings.get(id)
        if isinstance(current, bool):
            if value not in ("true", "false"):
                raise TypeError(f"not a boolean: {value!r}")
            _store(id, value == "true")
        elif isinstance(current, int):
            _store(id, int(value))
        else:
            _store(id, value)

    def setSettingBool(self, id: str, value: bool) -> bool:
        """Write a boolean setting.

        Args:
            id: The setting ID.
            value: The value.

        Returns:
            ``True``.
        """
        return _store(id, value)

    def setSettingInt(self, id: str, value: int) -> bool:
        """Write an integer setting.

        Args:
            id: The setting ID.
            value: The value.

        Returns:
            ``True``.
        """
        return _store(id, value)

    def setSettingString(self, id: str, value: str) -> bool:
        """Write a string setting.

        Args:
            id: The setting ID.
            value: The value.

        Returns:
            ``True``.
        """
        return _store(id, value)

    def getAddonInfo(self, id: str) -> str:
        """Return addon information.

        Args:
            id: ``"id"``, ``"name"``, ``"version"``, ``"path"``, or ``"profile"``.

        Returns:
            The value. ``path`` is a real path; ``profile`` is a ``special://`` path, as in Kodi.

        Raises:
            NotImplementedError: For other keys.
        """
        info = {
            "id": ADDON_ID,
            "name": _ADDON_XML.get("name", ""),
            "version": _ADDON_XML.get("version", ""),
            "path": str(REPO_ROOT),
            "profile": f"special://profile/addon_data/{ADDON_ID}/",
        }
        if id not in info:
            raise NotImplementedError(f"fake getAddonInfo has no {id!r}")
        return info[id]

    def openSettings(self) -> None:
        """Open the settings dialog; the fake only counts the call."""
        fakekodi.state.settings_opened += 1
