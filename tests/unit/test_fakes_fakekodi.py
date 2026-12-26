"""Tests for the shared fake Kodi state, ``tests/fakes/fakekodi.py`` (tasks T007).

The fake SMB access rules follow docs/poc.md "자격 증명 Source 접근": a path opens when it carries
credentials, or when its server has an entry in the password store (Kodi registers every
``passwords.xml`` entry for the whole server too). Anything else fails.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import fakekodi
import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs


@pytest.fixture
def share(tmp_path: Path) -> Path:
    """Register ``smb://nas/pics`` backed by a local directory holding ``a.jpg``.

    Args:
        tmp_path: pytest's per-test directory.

    Returns:
        The local directory behind the share.
    """
    local = tmp_path / "pics"
    local.mkdir()
    (local / "a.jpg").write_bytes(b"jpeg")
    fakekodi.state.add_smb_share("nas", "pics", local)
    return local


def test_smb_path_with_inline_credentials_opens(share: Path) -> None:
    """A path that carries credentials resolves to the share's local file.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    assert fakekodi.resolve("smb://user:pw@nas/pics/a.jpg") == share / "a.jpg"


def test_smb_path_without_credentials_opens_when_server_is_in_password_store(
    share: Path,
) -> None:
    """A path without credentials resolves when its server has a stored password.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    fakekodi.state.store_password("nas")

    assert fakekodi.resolve("smb://nas/pics/a.jpg") == share / "a.jpg"


def test_smb_path_without_credentials_fails_without_stored_password(share: Path) -> None:
    """A path without credentials on a server with no stored password is unreachable.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    with pytest.raises(fakekodi.Unreachable):
        fakekodi.resolve("smb://nas/pics/a.jpg")


def test_stored_password_opens_every_share_of_the_server(share: Path, tmp_path: Path) -> None:
    """A stored password covers the other shares of the same server (PoC C2).

    Args:
        share: The local directory behind ``smb://nas/pics``.
        tmp_path: pytest's per-test directory.
    """
    other = tmp_path / "other"
    other.mkdir()
    fakekodi.state.add_smb_share("nas", "공유-2", other)
    fakekodi.state.store_password("nas")

    assert fakekodi.resolve("smb://nas/공유-2/b.jpg") == other / "b.jpg"


def test_smb_host_matches_case_insensitively(share: Path) -> None:
    """Host names compare case-insensitively, as DNS and SMB do.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    assert fakekodi.resolve("smb://u:p@NAS/pics/a.jpg") == share / "a.jpg"


def test_unknown_share_is_unreachable(share: Path) -> None:
    """A share that was never registered fails even with credentials.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    with pytest.raises(fakekodi.Unreachable):
        fakekodi.resolve("smb://u:p@nas/missing/a.jpg")


def test_disconnected_smb_source_fails_even_with_credentials(share: Path) -> None:
    """A disconnected Source is unreachable whatever credentials the path carries.

    Args:
        share: The local directory behind ``smb://nas/pics``.
    """
    fakekodi.state.disconnect("smb://nas/pics/")

    with pytest.raises(fakekodi.Unreachable):
        fakekodi.resolve("smb://u:p@nas/pics/a.jpg")


def test_disconnect_matches_whole_segments(tmp_path: Path) -> None:
    """Disconnecting ``/x/Photos`` leaves ``/x/Photos2`` reachable.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.disconnect(f"{tmp_path}/Photos")

    with pytest.raises(fakekodi.Unreachable):
        fakekodi.resolve(f"{tmp_path}/Photos/a.jpg")
    assert fakekodi.resolve(f"{tmp_path}/Photos2/a.jpg") == tmp_path / "Photos2" / "a.jpg"


def test_unsupported_network_scheme_fails_loudly() -> None:
    """Schemes the fake does not model raise instead of pretending to work."""
    with pytest.raises(NotImplementedError):
        fakekodi.resolve("sftp://nas/pics/a.jpg")


def test_nfs_export_opens_without_credentials(tmp_path: Path) -> None:
    """An NFS export (``nfs://host/export``) opens with no credentials; NFS has no user login.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.add_nfs_export("nas", "pics", tmp_path)

    assert fakekodi.resolve("nfs://NAS/pics/sub/a.jpg") == tmp_path / "sub" / "a.jpg"
    assert fakekodi.resolve("nfs://nas/pics/") == tmp_path


def test_unknown_nfs_export_is_unreachable(tmp_path: Path) -> None:
    """An export the fake server does not serve fails like an unknown share.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.add_nfs_export("nas", "pics", tmp_path)

    with pytest.raises(fakekodi.Unreachable):
        fakekodi.resolve("nfs://nas/other/a.jpg")


def _dirty_every_part_of_the_state(share_dir: Path) -> None:
    """Change every kind of state the fakes keep, through their public APIs.

    Args:
        share_dir: A local directory to serve as an SMB share and a disconnected Source.
    """
    fakekodi.state.add_smb_share("nas", "pics", share_dir)
    fakekodi.state.store_password("nas")
    fakekodi.state.disconnect(str(share_dir))
    xbmcaddon.Addon().setSettingBool("autoupdate", True)
    xbmcgui.Window(10000).setProperty("PictureLib.Session", "old")
    fakekodi.state.window_id = 10002
    fakekodi.state.info_labels["System.BuildVersion"] = "20.5"
    fakekodi.state.script_dialog("select", 1)
    xbmcgui.Dialog().notification("PictureLib", "x")
    xbmcgui.DialogProgress().create("Scan")
    fakekodi.state.cancel_progress_when = lambda updates: True
    fakekodi.state.window_layouts["w.xml"] = {50: xbmcgui.ControlList}
    fakekodi.state.window_default_controls["w.xml"] = 50
    fakekodi.state.script_window(fakekodi.press(xbmcgui.ACTION_NAV_BACK))
    xbmcgui.WindowXMLDialog("w.xml", "/addon")
    xbmcgui.ListItem("a").getLabel()
    xbmc.executebuiltin("Container.Refresh")
    xbmcplugin.setContent(1, "images")
    xbmc.log("x")
    fakekodi.state.abort_requested = True
    fakekodi.state.on_wait = lambda timeout: None
    xbmc.Monitor()
    xbmcaddon.Addon().openSettings()
    fakekodi.state.unlocked_sources.add("pics")
    fakekodi.state.jsonrpc_errors.add("Files.GetSources")
    fakekodi.state.kodi_settings["pictures.generatethumbs"] = False
    fakekodi.state.textures[1] = "image://a/"


def test_reset_clears_every_part_of_the_state(tmp_path: Path) -> None:
    """After ``reset`` the fake behaves like a fresh Kodi in every respect.

    Args:
        tmp_path: pytest's per-test directory.
    """
    _dirty_every_part_of_the_state(tmp_path / "pics")
    (tmp_path / "pics").mkdir()

    fakekodi.reset(tmp_path / "new")

    state = fakekodi.state
    with pytest.raises(fakekodi.Unreachable):
        fakekodi.resolve("smb://u:p@nas/pics/")
    assert fakekodi.resolve(str(tmp_path / "pics")) == tmp_path / "pics"
    assert xbmcaddon.Addon().getSettingBool("autoupdate") is False
    assert xbmcgui.Window(10000).getProperty("PictureLib.Session") == ""
    assert xbmcgui.getCurrentWindowId() == 10000
    assert xbmc.getInfoLabel("System.BuildVersion") == ""
    with pytest.raises(AssertionError):
        xbmcgui.Dialog().select("x", ["a", "b"])
    assert state.dialog_calls[:-1] == []
    assert (state.progress, state.cancel_progress_when) == ([], None)
    assert (state.window_layouts, list(state.window_events), state.windows) == ({}, [], [])
    assert (state.window_default_controls, state.gui_lock_calls) == ({}, 0)
    assert (state.builtins, state.plugin_calls, state.log) == ([], [], [])
    assert (state.abort_requested, state.on_wait, state.monitors) == (False, None, [])
    assert state.settings_opened == 0
    assert (state.unlocked_sources, state.jsonrpc_errors) == (set(), set())
    assert (state.kodi_settings, state.textures) == ({"pictures.generatethumbs": True}, {})
    assert xbmcvfs.translatePath("special://profile/").startswith(str(tmp_path / "new"))


def test_set_time_controls_time_time_until_reset(tmp_path: Path) -> None:
    """``set_time`` freezes ``time.time``; ``reset`` gives back the real clock.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.set_time(1_000_000.5)
    frozen = time.time()

    fakekodi.reset(tmp_path)

    assert frozen == 1_000_000.5
    assert time.time() > 1_700_000_000


def test_advance_moves_the_frozen_clock() -> None:
    """``advance`` moves a frozen clock forward and keeps it frozen there."""
    fakekodi.state.set_time(1_000.0)

    fakekodi.state.advance(0.25)

    assert (time.time(), time.time()) == (1_000.25, 1_000.25)


def test_advance_needs_a_frozen_clock() -> None:
    """The real clock cannot be moved, so ``advance`` without ``set_time`` fails loudly."""
    with pytest.raises(RuntimeError, match="set_time"):
        fakekodi.state.advance(1.0)


def test_each_json_rpc_call_takes_the_configured_time(tmp_path: Path) -> None:
    """With ``jsonrpc_seconds`` set, every ``executeJSONRPC`` call moves the frozen clock.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.set_time(1_000.0)
    fakekodi.state.jsonrpc_seconds = 0.25
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetDirectory"}
    request["params"] = {"directory": str(tmp_path), "media": "files", "properties": []}

    xbmc.executeJSONRPC(json.dumps(request))
    xbmc.executeJSONRPC(json.dumps(request))

    assert time.time() == 1_000.5


def test_each_file_open_takes_the_configured_time(tmp_path: Path) -> None:
    """With ``file_open_seconds`` set, every ``xbmcvfs.File`` opened moves the frozen clock.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "a.jpg").write_bytes(b"jpeg")
    fakekodi.state.set_time(1_000.0)
    fakekodi.state.file_open_seconds = 0.01

    with xbmcvfs.File(str(tmp_path / "a.jpg")) as file:
        file.readBytes()

    assert time.time() == pytest.approx(1_000.01)


def test_each_exists_call_takes_the_configured_time(tmp_path: Path) -> None:
    """With ``exists_seconds`` set, every ``xbmcvfs.exists`` moves the frozen clock, found or not.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "a.jpg").write_bytes(b"jpeg")
    fakekodi.state.set_time(1_000.0)
    fakekodi.state.exists_seconds = 0.004

    xbmcvfs.exists(str(tmp_path / "a.jpg"))
    xbmcvfs.exists(str(tmp_path / "missing.jpg"))

    assert time.time() == pytest.approx(1_000.008)


def test_kodi_calls_take_no_time_by_default(tmp_path: Path) -> None:
    """Without the settings, JSON-RPC and file opens leave a frozen clock where it is.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "a.jpg").write_bytes(b"jpeg")
    fakekodi.state.set_time(1_000.0)
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetDirectory"}
    request["params"] = {"directory": str(tmp_path), "media": "files", "properties": []}

    xbmc.executeJSONRPC(json.dumps(request))
    xbmcvfs.File(str(tmp_path / "a.jpg")).close()

    assert time.time() == 1_000.0


def test_set_timezone_changes_localtime_until_reset(tmp_path: Path) -> None:
    """``set_timezone`` sets ``TZ`` like Kodi's ``CPosixTimezone``; ``reset`` restores it.

    Args:
        tmp_path: pytest's per-test directory.
    """
    before_env = os.environ.get("TZ")
    before_offset = time.localtime(0).tm_gmtoff
    fakekodi.state.set_timezone("KST-9")
    seoul_hour = time.localtime(0).tm_hour

    fakekodi.reset(tmp_path)

    assert seoul_hour == 9
    assert os.environ.get("TZ") == before_env
    assert time.localtime(0).tm_gmtoff == before_offset


# --- RemoteAccessAllowed picks the Source as CUtil::GetMatchingSource does (T250) ------------
#
# Kodi 21.3 compares the Source path and the folder, both with a trailing "/", with
# StringUtils::StartsWithNoCase (ToLowerAscii: only A-Z folded); the longest matching Source path
# wins, the first of equally long ones.

RESTRICTIONS = [
    pytest.param({"lockmode": True}, id="locked"),
    pytest.param({"allowsharing": "false"}, id="unshared"),
]


@pytest.mark.parametrize("restriction", RESTRICTIONS)
def test_remote_access_matches_a_source_without_ascii_case(
    tmp_path: Path, restriction: dict[str, Any]
) -> None:
    """``Photos/Private/Deep/`` is refused because of the restricted ``photos/private``.

    Args:
        tmp_path: pytest's per-test directory.
        restriction: The restricted Source's ``lockmode`` or ``allowsharing``.
    """
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("Photos", (f"{tmp_path}/Photos/",)),
        fakekodi.SourceEntry("private", (f"{tmp_path}/photos/private/",), **restriction),
    )

    assert fakekodi.remote_access_allowed(f"{tmp_path}/Photos/Private/Deep/") is False


def test_remote_access_lets_the_longest_source_decide_without_ascii_case(tmp_path: Path) -> None:
    """An open ``photos/public`` inside a locked ``Photos`` opens ``Photos/Public``.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("Photos", (f"{tmp_path}/Photos/",), lockmode=True),
        fakekodi.SourceEntry("public", (f"{tmp_path}/photos/public/",)),
    )

    assert fakekodi.remote_access_allowed(f"{tmp_path}/Photos/Public/") is True


@pytest.mark.parametrize(
    ("first_locked", "want"),
    [pytest.param(True, False, id="locked-first"), pytest.param(False, True, id="open-first")],
)
def test_remote_access_takes_the_first_of_sources_differing_only_in_ascii_case(
    tmp_path: Path, first_locked: bool, want: bool
) -> None:
    """Of ``Photos`` and ``photos`` (equally long), the first in ``sources.xml`` decides.

    Args:
        tmp_path: pytest's per-test directory.
        first_locked: Whether ``Photos`` (first) is the locked one, else ``photos`` (second).
        want: Whether ``photos/a/`` is allowed.
    """
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("Photos", (f"{tmp_path}/Photos/",), lockmode=first_locked),
        fakekodi.SourceEntry("photos", (f"{tmp_path}/photos/",), lockmode=not first_locked),
    )

    assert fakekodi.remote_access_allowed(f"{tmp_path}/photos/a/") is want


@pytest.mark.parametrize(
    ("source", "folder", "want"),
    [
        pytest.param("ä/", "Ä/x/", True, id="non-ascii-case-differs"),
        pytest.param("사진/Photos/", "사진/photos/x/", False, id="cjk-kept"),
        pytest.param("photos/", "Photos2/", True, id="segment-boundary"),
        pytest.param("photos/", "PHOTOS", False, id="the-source-itself-without-slash"),
    ],
)
def test_remote_access_folds_only_ascii_letters_of_whole_segments(
    tmp_path: Path, source: str, folder: str, want: bool
) -> None:
    """``ä`` and ``Ä`` stay apart, ``사진`` matches itself; ``photos`` does not hold ``Photos2``.

    Args:
        tmp_path: pytest's per-test directory.
        source: The locked Source's path below ``tmp_path``.
        folder: The requested folder below ``tmp_path``.
        want: Whether it is allowed.
    """
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("locked", (f"{tmp_path}/{source}",), lockmode=True)
    )

    assert fakekodi.remote_access_allowed(f"{tmp_path}/{folder}") is want


def test_unreachable_shares_still_match_with_case(tmp_path: Path) -> None:
    """Disconnecting ``/x/Photos`` leaves ``/x/photos`` reachable: only access matching changed.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.disconnect(f"{tmp_path}/Photos")

    assert fakekodi.resolve(f"{tmp_path}/photos/a.jpg") == tmp_path / "photos" / "a.jpg"
