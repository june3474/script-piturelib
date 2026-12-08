"""Tests for the fake ``xbmcaddon`` module, ``tests/fakes/xbmcaddon.py`` (tasks T011).

Settings start from the defaults in ``resources/settings.xml``. Typed getters and setters raise
``TypeError`` for an unknown ID or a setting of another type, as Kodi 20 raises
``WrongTypeException`` ("Invalid setting type") from ``xbmc/interfaces/legacy/Addon.cpp``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import fakekodi
import pytest
import xbmcaddon

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_get_localized_string_reads_english_strings_file() -> None:
    """IDs resolve to the ``msgid`` of ``en_gb/strings.po``."""
    assert xbmcaddon.Addon().getLocalizedString(30000) == "PictureLib"


def test_get_localized_string_fails_for_unknown_id() -> None:
    """A missing string fails the test instead of showing an empty label."""
    with pytest.raises(KeyError, match="30999"):
        xbmcaddon.Addon().getLocalizedString(30999)


def test_po_reader_round_trips_korean_text_through_utf8(tmp_path: Path) -> None:
    """Korean text, escaped quotes, and continuation lines are read as written.

    Args:
        tmp_path: pytest's per-test directory.
    """
    path = tmp_path / "strings.po"
    path.write_text(
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        '#. comment\nmsgctxt "#30100"\nmsgid "앨범 "\n"\\"가족\\""\nmsgstr ""\n\n'
        'msgctxt "#30101"\nmsgid "Scan"\nmsgstr ""\n',
        encoding="utf-8",
    )

    assert fakekodi.read_po(path) == {30100: '앨범 "가족"', 30101: "Scan"}


def test_get_setting_bool_and_int_return_settings_xml_defaults() -> None:
    """Fresh settings have the defaults of ``settings.xml``."""
    addon = xbmcaddon.Addon()

    assert addon.getSettingBool("autoupdate_confirm_delete") is True
    assert addon.getSettingInt("recent_album_count") == 100
    assert addon.getSetting("autoupdate") == "false"


def test_set_setting_bool_is_read_back() -> None:
    """A value set through the typed setter is what the typed getter returns."""
    addon = xbmcaddon.Addon()

    addon.setSettingBool("autoupdate", True)

    assert addon.getSettingBool("autoupdate") is True
    assert xbmcaddon.Addon().getSetting("autoupdate") == "true"


def test_set_setting_string_converts_to_the_setting_type() -> None:
    """``setSetting`` takes a string and stores it as the setting's type."""
    addon = xbmcaddon.Addon()

    addon.setSetting("recent_album_count", "200")
    addon.setSetting("location_enabled", "false")

    assert addon.getSettingInt("recent_album_count") == 200
    assert addon.getSettingBool("location_enabled") is False


def test_korean_string_setting_round_trips() -> None:
    """String settings keep Korean text."""
    addon = xbmcaddon.Addon()

    addon.setSettingString("exclude_file_globs", "임시/*|*.tmp")

    assert addon.getSettingString("exclude_file_globs") == "임시/*|*.tmp"


@pytest.mark.parametrize(
    ("getter", "setting_id"),
    [("getSettingBool", "recent_album_count"), ("getSettingInt", "autoupdate")],
)
def test_typed_getter_of_another_type_fails(getter: str, setting_id: str) -> None:
    """Reading a setting as the wrong type raises, as Kodi does.

    Args:
        getter: The typed getter name.
        setting_id: A setting of another type.
    """
    with pytest.raises(TypeError):
        getattr(xbmcaddon.Addon(), getter)(setting_id)


def test_typed_getter_of_unknown_setting_fails() -> None:
    """A misspelt setting ID raises instead of reading a default."""
    with pytest.raises(TypeError):
        xbmcaddon.Addon().getSettingBool("autoupdte")


def test_typed_setter_of_another_type_fails() -> None:
    """Writing a setting as the wrong type raises and keeps the old value."""
    addon = xbmcaddon.Addon()

    with pytest.raises(TypeError):
        addon.setSettingInt("autoupdate", 1)
    assert addon.getSettingBool("autoupdate") is False


def test_get_setting_of_unknown_setting_is_empty() -> None:
    """The untyped getter returns an empty string for an unknown ID, as Kodi does."""
    assert xbmcaddon.Addon().getSetting("missing") == ""


def test_get_addon_info_reports_identity_and_paths() -> None:
    """``id`` and ``version`` come from ``addon.xml``; ``path`` is the repository root."""
    version = ET.parse(REPO_ROOT / "addon.xml").getroot().get("version")
    addon = xbmcaddon.Addon()

    assert addon.getAddonInfo("id") == "script.picturelib"
    assert addon.getAddonInfo("version") == version
    assert addon.getAddonInfo("path") == str(REPO_ROOT)
    assert addon.getAddonInfo("profile") == "special://profile/addon_data/script.picturelib/"


def test_open_settings_is_recorded() -> None:
    """Opening the settings dialog is counted."""
    xbmcaddon.Addon().openSettings()

    assert fakekodi.state.settings_opened == 1


def test_other_addon_ids_are_not_modelled() -> None:
    """Asking for another addon fails loudly."""
    with pytest.raises(NotImplementedError):
        xbmcaddon.Addon("script.other")
