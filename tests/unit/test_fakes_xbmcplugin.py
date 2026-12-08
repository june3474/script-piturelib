"""Tests for the fake ``xbmcplugin`` module, ``tests/fakes/xbmcplugin.py`` (tasks T012)."""

from __future__ import annotations

import fakekodi
import xbmcgui
import xbmcplugin
from fakekodi import PluginCall


def test_directory_calls_are_recorded_in_order_with_kodi_parameter_names() -> None:
    """Every call lands in the log with its arguments, including defaults."""
    folder = xbmcgui.ListItem("2024")
    photo = xbmcgui.ListItem("a.jpg")

    xbmcplugin.setContent(7, "images")
    xbmcplugin.setPluginCategory(7, "앨범")
    xbmcplugin.addSortMethod(7, 0)
    added = xbmcplugin.addDirectoryItem(7, "plugin://script.picturelib/v1/x", folder, True)
    added_many = xbmcplugin.addDirectoryItems(7, [("smb://nas/pics/a.jpg", photo, False)], 1)
    xbmcplugin.endOfDirectory(7, succeeded=False)

    assert (added, added_many) == (True, True)
    assert fakekodi.state.plugin_calls == [
        PluginCall("setContent", {"handle": 7, "content": "images"}),
        PluginCall("setPluginCategory", {"handle": 7, "category": "앨범"}),
        PluginCall(
            "addSortMethod", {"handle": 7, "sortMethod": 0, "labelMask": "", "label2Mask": ""}
        ),
        PluginCall(
            "addDirectoryItem",
            {
                "handle": 7,
                "url": "plugin://script.picturelib/v1/x",
                "listitem": folder,
                "isFolder": True,
                "totalItems": 0,
            },
        ),
        PluginCall(
            "addDirectoryItems",
            {"handle": 7, "items": [("smb://nas/pics/a.jpg", photo, False)], "totalItems": 1},
        ),
        PluginCall(
            "endOfDirectory",
            {"handle": 7, "succeeded": False, "updateListing": False, "cacheToDisc": True},
        ),
    ]
