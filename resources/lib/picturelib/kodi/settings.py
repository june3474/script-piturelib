"""Typed access to the addon settings of ``resources/settings.xml`` (tasks T034, PRD §7.14).

Every call reads the current value from Kodi, so a long-running service sees changes the user saves.
The values are returned as stored; a child setting (``└`` in PRD §7.14) is not combined with its
parent here.

Also the add-on's version from ``addon.xml``, which the export file records (export-format §2).
"""

from __future__ import annotations

import xbmcaddon


def addon_version() -> str:
    """Give the running add-on's version, from ``addon.xml``.

    Returns:
        The version, such as ``0.1.0``.
    """
    return xbmcaddon.Addon().getAddonInfo("version")


def open_dialog() -> None:
    """Open the addon's settings dialog on its first category; returns when the user closes it."""
    xbmcaddon.Addon().openSettings()


def _bool(key: str) -> bool:
    """Read a boolean setting.

    Args:
        key: The setting ID.

    Returns:
        The value.
    """
    return xbmcaddon.Addon().getSettingBool(key)


def autoupdate() -> bool:
    """Return whether the library is updated when Kodi starts.

    Returns:
        The ``autoupdate`` setting.
    """
    return _bool("autoupdate")


def autoupdate_confirm_delete() -> bool:
    """Return whether the automatic update asks before deleting.

    Returns:
        The ``autoupdate_confirm_delete`` setting.
    """
    return _bool("autoupdate_confirm_delete")


def scan_exclude_videos() -> bool:
    """Return whether scanning skips new video clips.

    Returns:
        The ``scan_exclude_videos`` setting.
    """
    return _bool("scan_exclude_videos")


def exclude_case_sensitive() -> bool:
    """Return whether the scan exclusion patterns tell upper and lower case apart (PRD §7.3.3).

    Returns:
        The ``exclude_case_sensitive`` setting; it applies to the file and the path patterns.
    """
    return _bool("exclude_case_sensitive")


def exclude_file_globs() -> str:
    """Return the file scan exclusion patterns as entered (PRD §7.3.3).

    Returns:
        The ``exclude_file_globs`` setting, patterns separated by ``|``.
    """
    return xbmcaddon.Addon().getSettingString("exclude_file_globs")


def exclude_path_globs() -> str:
    """Return the path scan exclusion patterns as entered (PRD §7.3.3).

    Returns:
        The ``exclude_path_globs`` setting, patterns separated by ``|``.
    """
    return xbmcaddon.Addon().getSettingString("exclude_path_globs")


def location_enabled() -> bool:
    """Return whether Exif locations are used.

    Returns:
        The ``location_enabled`` setting.
    """
    return _bool("location_enabled")


def location_geocode() -> bool:
    """Return whether latitude and longitude are turned into country and city.

    Returns:
        The ``location_geocode`` setting, regardless of ``location_enabled``.
    """
    return _bool("location_geocode")


def delete_empty_albums() -> bool:
    """Return whether albums left empty are deleted.

    Returns:
        The ``delete_empty_albums`` setting.
    """
    return _bool("delete_empty_albums")


def recent_album_count() -> int:
    """Return how many items the Recently added album holds.

    Returns:
        The ``recent_album_count`` setting (50, 100, 200, or 500).
    """
    return xbmcaddon.Addon().getSettingInt("recent_album_count")


def random_album_count() -> int:
    """Return how many items the Random album holds.

    Returns:
        The ``random_album_count`` setting (50, 100, 200, or 500).
    """
    return xbmcaddon.Addon().getSettingInt("random_album_count")


def menu_slideshow() -> bool:
    """Return whether folders and albums get the recursive slideshow menu.

    Returns:
        The ``menu_slideshow`` setting.
    """
    return _bool("menu_slideshow")


def slideshow_exclude_videos() -> bool:
    """Return whether slideshows skip videos.

    Returns:
        The ``slideshow_exclude_videos`` setting.
    """
    return _bool("slideshow_exclude_videos")
