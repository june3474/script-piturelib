"""Tests for the fake ``xbmc`` module, ``tests/fakes/xbmc.py`` (tasks T008).

``Files.GetDirectory`` follows research R5 and Kodi 20.5 ``CFileOperations::GetDirectory``: each
item has ``file``, ``filetype``, ``label``, ``type`` plus the requested properties; SMB item paths
come back without credentials (PoC C3); a folder Kodi cannot open is an ``Invalid params.``
error (-32602), and so is a folder of a locked or unshared picture Source (Kodi 21.3
``CFileUtils::RemoteAccessAllowed``, T246). ``Files.GetSources`` lists the picture Sources but the
locked ones, a single SMB path without user details (``CFileOperations::GetRootDirectory``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import fakekodi
import pytest
import xbmc


def _get_directory(directory: str, properties: list[str] | None = None) -> dict[str, Any]:
    """Call ``Files.GetDirectory`` through the fake JSON-RPC and decode the response.

    Args:
        directory: The folder to list.
        properties: Item properties to request; none if ``None``.

    Returns:
        The decoded JSON-RPC response.
    """
    params: dict[str, Any] = {"directory": directory, "media": "files"}
    if properties is not None:
        params["properties"] = properties
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetDirectory", "params": params}
    response: dict[str, Any] = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    return response


def test_log_records_message_and_level() -> None:
    """Every log call is kept with its level."""
    xbmc.log("scan started", xbmc.LOGINFO)
    xbmc.log("detail")

    assert fakekodi.state.log == [("scan started", xbmc.LOGINFO), ("detail", xbmc.LOGDEBUG)]


def test_executebuiltin_records_command() -> None:
    """Builtins are recorded in call order, not executed."""
    xbmc.executebuiltin("SlideShow(plugin://script.picturelib/internal/slideshow?token=a)")
    xbmc.executebuiltin("Container.Refresh")

    assert fakekodi.state.builtins == [
        "SlideShow(plugin://script.picturelib/internal/slideshow?token=a)",
        "Container.Refresh",
    ]


def test_get_directory_lists_files_and_folders_with_properties(tmp_path: Path) -> None:
    """A local folder lists both kinds of entry in Kodi's item shape, Korean names intact.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "2024").mkdir()
    photo = tmp_path / "가족.jpg"
    photo.write_bytes(b"12345")
    fakekodi.state.set_timezone("UTC0")
    os.utime(photo, (0, 1_714_737_501))

    response = _get_directory(f"{tmp_path}/", ["lastmodified", "size"])

    files = response["result"]["files"]
    assert files[1] == {
        "file": f"{tmp_path}/가족.jpg",
        "filetype": "file",
        "label": "가족.jpg",
        "type": "unknown",
        "lastmodified": "2024-05-03 11:58:21",
        "size": 5,
    }
    assert (files[0]["file"], files[0]["filetype"]) == (f"{tmp_path}/2024/", "directory")
    assert response["result"]["limits"] == {"start": 0, "end": 2, "total": 2}


def test_get_directory_returns_only_base_fields_without_properties(tmp_path: Path) -> None:
    """Unrequested properties are absent, as in Kodi.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "a.jpg").write_bytes(b"x")

    item = _get_directory(f"{tmp_path}/")["result"]["files"][0]

    assert sorted(item) == ["file", "filetype", "label", "type"]


def test_get_directory_lastmodified_changes_with_mtime(tmp_path: Path) -> None:
    """A modified file reports a different ``lastmodified`` (rescan change detection, R5).

    Args:
        tmp_path: pytest's per-test directory.
    """
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    os.utime(photo, (0, 1_700_000_000))
    before = _get_directory(f"{tmp_path}/", ["lastmodified"])["result"]["files"][0]
    os.utime(photo, (0, 1_700_000_060))
    after = _get_directory(f"{tmp_path}/", ["lastmodified"])["result"]["files"][0]

    assert before["lastmodified"] != after["lastmodified"]


def test_get_directory_skips_hidden_entries(tmp_path: Path) -> None:
    """Dot files are hidden, as Kodi hides them by default.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / ".DS_Store").write_bytes(b"x")
    (tmp_path / "a.jpg").write_bytes(b"x")

    files = _get_directory(f"{tmp_path}/")["result"]["files"]

    assert [f["label"] for f in files] == ["a.jpg"]


def test_get_directory_strips_credentials_from_smb_items(tmp_path: Path) -> None:
    """SMB item paths come back without the credentials of the requested folder.

    Args:
        tmp_path: pytest's per-test directory.
    """
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.jpg").write_bytes(b"x")
    fakekodi.state.add_smb_share("nas", "공유-2", tmp_path)

    files = _get_directory("smb://user:pw@nas/공유-2/")["result"]["files"]

    assert [f["file"] for f in files] == ["smb://nas/공유-2/a.jpg", "smb://nas/공유-2/sub/"]


def test_get_directory_of_unreachable_folder_is_invalid_params_error(tmp_path: Path) -> None:
    """A folder Kodi cannot open yields a JSON-RPC error instead of an empty list.

    Args:
        tmp_path: pytest's per-test directory.
    """
    fakekodi.state.add_smb_share("nas", "pics", tmp_path)

    response = _get_directory("smb://nas/pics/")

    assert "result" not in response
    assert response["error"] == {"code": -32602, "message": "Invalid params."}


def test_get_directory_of_missing_folder_is_error(tmp_path: Path) -> None:
    """A local folder that does not exist is the same error.

    Args:
        tmp_path: pytest's per-test directory.
    """
    assert _get_directory(f"{tmp_path}/missing/")["error"]["code"] == -32602


@pytest.mark.parametrize(
    "target",
    [
        pytest.param("missing", id="dangling link"),
        pytest.param("링크", id="link to itself"),
    ],
)
def test_get_directory_lists_a_link_that_cannot_be_followed_as_a_file(
    tmp_path: Path, target: str
) -> None:
    """A link ``stat`` cannot follow is a file without a date or size, as in Kodi 21.3 (T268).

    ``CPosixDirectory::GetDirectory`` stats a ``DT_LNK`` entry; when that fails the item is not a
    folder and keeps no date (``CFileItem::Serialize`` gives ``""``) and size 0.

    Args:
        tmp_path: pytest's per-test directory.
        target: What the link ``링크`` points to; itself loops (``ELOOP``).
    """
    (tmp_path / "링크").symlink_to(tmp_path / target)

    files = _get_directory(f"{tmp_path}/", ["lastmodified", "size"])["result"]["files"]

    assert files == [
        {
            "file": f"{tmp_path}/링크",
            "filetype": "file",
            "label": "링크",
            "type": "unknown",
            "lastmodified": "",
            "size": 0,
        }
    ]


def test_unimplemented_json_rpc_method_fails_loudly() -> None:
    """Methods the fake does not model raise instead of returning made-up data."""
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetFileDetails", "params": {}}

    with pytest.raises(NotImplementedError):
        xbmc.executeJSONRPC(json.dumps(request))


# --- locked and unshared Sources (Kodi 21.3 FileOperations.cpp, FileUtils.cpp) ----------------


def _get_sources(media: str = "pictures") -> dict[str, Any]:
    """Call ``Files.GetSources`` through the fake JSON-RPC and decode the response.

    Args:
        media: The ``media`` parameter.

    Returns:
        The decoded JSON-RPC response.
    """
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetSources", "params": {"media": media}}
    response: dict[str, Any] = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    return response


def _source_files() -> list[tuple[str, str]]:
    """List what ``Files.GetSources`` returns for pictures.

    Returns:
        ``(label, file)`` of every returned Source, in order.
    """
    return [(s["label"], s["file"]) for s in _get_sources()["result"]["sources"]]


def test_get_sources_lists_every_picture_source_with_its_label_and_file() -> None:
    """Each Source is ``label`` and ``file``; SMB user details are stripped, an unshared one stays.

    Kodi's ``GetRootDirectory`` skips only locked Sources; ``allowsharing`` does not hide one.
    Breaks if the fake leaks SMB credentials or drops unshared Sources.
    """
    local = fakekodi.state.add_source({"a.jpg": b"x"}, name="사진")
    fakekodi.state.add_source({"b.jpg": b"x"}, kind="smb", name="net")
    fakekodi.state.add_source({"c.jpg": b"x"}, name="closed", allowsharing="false")

    assert _source_files() == [
        ("사진", f"{local.local_dir}/"),
        ("net", "smb://nas/net/"),
        ("closed", f"{fakekodi.state.root}/sources/closed/"),
    ]


def test_get_sources_leaves_out_a_locked_source_until_it_is_unlocked() -> None:
    """A Source with ``<lockmode>`` is locked at start; unlocking it (by name) lists it."""
    fakekodi.state.add_source({"a.jpg": b"x"}, name="open")
    fakekodi.state.add_source({"b.jpg": b"x"}, name="locked", lockmode=True)

    before = [label for label, _ in _source_files()]
    fakekodi.state.unlocked_sources.add("locked")
    after = [label for label, _ in _source_files()]

    assert (before, after) == (["open"], ["open", "locked"])


def test_get_sources_gives_a_multipath_source_as_kodi_builds_it() -> None:
    """Several ``<path>`` elements come back as one ``multipath://`` of the encoded paths.

    ``CURL::Encode`` writes lower-case hex and keeps only ASCII letters, digits and ``-._!()``;
    a multipath is not an SMB item, so its user details stay (``CFileItem::IsSmb``).
    """
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("multi", ("/data/a b(1)/", "smb://u:p@nas/사진/"))
    )

    assert _source_files() == [
        (
            "multi",
            "multipath://%2fdata%2fa%20b(1)%2f/smb%3a%2f%2fu%3ap%40nas%2f%ec%82%ac%ec%a7%84%2f/",
        )
    ]


def test_get_sources_answers_an_error_while_the_method_is_set_to_fail() -> None:
    """A method in ``jsonrpc_errors`` answers Kodi's internal error instead of a result."""
    fakekodi.state.add_source({"a.jpg": b"x"})
    fakekodi.state.jsonrpc_errors.add("Files.GetSources")

    response = _get_sources()

    assert "result" not in response
    assert response["error"]["code"] == -32603


def test_get_sources_of_another_media_fails_loudly() -> None:
    """Only the ``pictures`` Sources are modelled."""
    with pytest.raises(NotImplementedError):
        _get_sources("video")


def test_get_directory_refuses_a_folder_of_a_locked_source_until_it_is_unlocked() -> None:
    """A locked Source fails ``RemoteAccessAllowed``: ``Invalid params.``, credentials or not."""
    source = fakekodi.state.add_source({"d/a.jpg": b"x"}, kind="smb", lockmode=True)

    locked = _get_directory(f"{source.path}d/")
    fakekodi.state.unlocked_sources.add(source.name)
    unlocked = _get_directory(f"{source.path}d/")

    assert locked["error"]["code"] == -32602
    assert [f["label"] for f in unlocked["result"]["files"]] == ["a.jpg"]


@pytest.mark.parametrize("value", ["false", "FALSE", "Off", "no", "disabled", "0"])
def test_get_directory_refuses_a_folder_of_an_unshared_source(value: str) -> None:
    """``XMLUtils::GetBoolean`` reads these values (any case) as false: the folder is refused.

    Args:
        value: The ``<allowsharing>`` text.
    """
    source = fakekodi.state.add_source({"a.jpg": b"x"}, allowsharing=value)

    assert _get_directory(source.path)["error"]["code"] == -32602


@pytest.mark.parametrize("value", ["true", "Yes", "maybe", ""])
def test_get_directory_lists_a_source_whose_sharing_value_is_not_false(value: str) -> None:
    """Any other ``<allowsharing>`` text, or an empty one, keeps Kodi's default: shared.

    Args:
        value: The ``<allowsharing>`` text.
    """
    source = fakekodi.state.add_source({"a.jpg": b"x"}, allowsharing=value)

    assert [f["label"] for f in _get_directory(source.path)["result"]["files"]] == ["a.jpg"]


def test_get_directory_lets_the_longest_matching_source_decide(tmp_path: Path) -> None:
    """A locked Source inside an open one closes its own folders only; the open one's stay open.

    Args:
        tmp_path: pytest's per-test directory.
    """
    for folder in ("in", "in/deep", "out"):
        (tmp_path / folder).mkdir()
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("outer", (f"{tmp_path}/",)),
        fakekodi.SourceEntry("inner", (f"{tmp_path}/in/",), lockmode=True),
    )

    found = {
        rel: "error" not in _get_directory(f"{tmp_path}/{rel}") for rel in ("", "out/", "in/deep/")
    }

    assert found == {"": True, "out/": True, "in/deep/": False}


def test_get_directory_opens_an_open_source_inside_a_locked_one(tmp_path: Path) -> None:
    """The longest match decides in the other direction too: an open inner Source lists.

    Args:
        tmp_path: pytest's per-test directory.
    """
    for folder in ("in", "out"):
        (tmp_path / folder).mkdir()
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("outer", (f"{tmp_path}/",), lockmode=True),
        fakekodi.SourceEntry("inner", (f"{tmp_path}/in/",)),
    )

    found = {rel: "error" not in _get_directory(f"{tmp_path}/{rel}") for rel in ("out/", "in/")}

    assert found == {"out/": False, "in/": True}


def test_get_directory_checks_each_part_of_a_multipath_source(tmp_path: Path) -> None:
    """Every part of a locked multipath Source is refused.

    Args:
        tmp_path: pytest's per-test directory.
    """
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
    fakekodi.state.write_sources(
        fakekodi.SourceEntry("multi", (f"{tmp_path}/a/", f"{tmp_path}/b/"), lockmode=True)
    )

    assert [_get_directory(f"{tmp_path}/{p}/")["error"]["code"] for p in "ab"] == [-32602] * 2


def test_get_info_label_is_empty_unless_set() -> None:
    """Unknown or unset info labels read as an empty string."""
    fakekodi.state.info_labels["System.BuildVersion"] = "20.5"

    assert xbmc.getInfoLabel("System.BuildVersion") == "20.5"
    assert xbmc.getInfoLabel("ListItem.Label") == ""


def test_info_label_queries_are_recorded_in_call_order() -> None:
    """Every info label read is kept, also an unset one, so a test can tell one was never read."""
    fakekodi.state.info_labels["System.BuildVersion"] = "20.5"
    xbmc.getInfoLabel("Container.FolderPath")
    xbmc.getInfoLabel("System.BuildVersion")

    assert fakekodi.state.info_label_queries == ["Container.FolderPath", "System.BuildVersion"]


def test_get_region_answers_the_declared_value_and_empty_for_any_other_id() -> None:
    """A declared region id answers its value; any other is ``""``, as Kodi's ``getRegion`` does.

    Kodi 20.5 and 21.3 ``ModuleXbmc.cpp`` return an empty string for an id they do not know (20.5
    has no ``dateshortraw``).
    """
    fakekodi.state.regions["dateshortraw"] = "DD/MM/YYYY"

    assert (xbmc.getRegion("dateshortraw"), xbmc.getRegion("dateshort")) == ("DD/MM/YYYY", "")


def test_get_region_queries_are_recorded_in_call_order() -> None:
    """Every region read is kept, also an undeclared one, so a test can tell which were asked."""
    fakekodi.state.regions["dateshort"] = "%d/%m/%Y"
    xbmc.getRegion("dateshortraw")
    xbmc.getRegion("dateshort")

    assert fakekodi.state.region_queries == ["dateshortraw", "dateshort"]


def test_window_is_media_is_false_unless_the_test_declares_it() -> None:
    """``Window.IsMedia`` defaults to false (Home, where widgets load); a test can make it true."""
    before = xbmc.getCondVisibility("Window.IsMedia")
    fakekodi.state.conditions["Window.IsMedia"] = True

    assert (before, xbmc.getCondVisibility("Window.IsMedia")) == (False, True)


def test_condition_queries_are_recorded_in_call_order() -> None:
    """Every query is kept, also one the fake then refuses, so a test can count GUI-lock calls."""
    xbmc.getCondVisibility("Window.IsMedia")
    with pytest.raises(NotImplementedError):
        xbmc.getCondVisibility("Player.HasVideo")
    xbmc.getCondVisibility("Window.IsMedia")

    assert fakekodi.state.condition_queries == [
        "Window.IsMedia",
        "Player.HasVideo",
        "Window.IsMedia",
    ]


def test_undeclared_condition_fails_loudly() -> None:
    """A condition the fake does not model raises instead of answering made up."""
    with pytest.raises(NotImplementedError, match="Player.HasVideo"):
        xbmc.getCondVisibility("Player.HasVideo")


def test_monitor_settings_changed_hook_reaches_subclass() -> None:
    """``notify_settings_changed`` calls the addon's ``onSettingsChanged`` override."""
    seen: list[str] = []

    class Watcher(xbmc.Monitor):
        """A monitor that records settings changes."""

        def onSettingsChanged(self) -> None:
            """Record the call."""
            seen.append("changed")

    Watcher()
    fakekodi.state.notify_settings_changed()

    assert seen == ["changed"]


def test_wait_for_abort_runs_hook_and_reports_abort() -> None:
    """``waitForAbort`` calls the wait hook with the timeout and returns the abort flag."""
    timeouts: list[float] = []

    def on_wait(timeout: float) -> None:
        """Record the timeout and ask Kodi to quit on the second wait.

        Args:
            timeout: The timeout passed to ``waitForAbort``.
        """
        timeouts.append(timeout)
        fakekodi.state.abort_requested = len(timeouts) == 2

    fakekodi.state.on_wait = on_wait
    monitor = xbmc.Monitor()

    results = [monitor.waitForAbort(1), monitor.waitForAbort(2.5)]

    assert (results, timeouts, monitor.abortRequested()) == ([False, True], [1, 2.5], True)


def test_raised_abort_reaches_only_the_monitors_that_exist_then() -> None:
    """``raise_abort`` models Kodi 21.3: a monitor created after the signal never sees it."""
    early = xbmc.Monitor()

    fakekodi.state.raise_abort()
    late = xbmc.Monitor()

    assert (early.abortRequested(), early.waitForAbort(1)) == (True, True)
    assert (late.abortRequested(), late.waitForAbort(1)) == (False, False)


@pytest.mark.parametrize(
    ("window_id", "condition", "active"),
    [
        (10002, "Window.IsActive(pictures)", True),
        (10002, "Window.IsActive(Pictures)", True),
        (10000, "Window.IsActive(pictures)", False),
        (10002, "Window.IsActive(home)", False),
        (10000, "Window.IsActive(home)", True),
        (10040, "Window.IsActive(addonbrowser)", True),
        (12007, "Window.IsActive(slideshow)", True),
        (12005, "Window.IsActive(fullscreenvideo)", True),
        (12005, "Window.IsActive(slideshow)", False),
    ],
)
def test_window_is_active_answers_from_the_active_window(
    window_id: int, condition: str, active: bool
) -> None:
    """``Window.IsActive(<name>)`` is true only for the active window; names ignore case, as Kodi.

    Args:
        window_id: The active window (``fakekodi.state.window_id``).
        condition: The condition asked.
        active: The expected answer.
    """
    fakekodi.state.window_id = window_id

    assert xbmc.getCondVisibility(condition) is active


def test_window_is_active_of_a_window_the_fake_does_not_model_fails_loudly() -> None:
    """A window name outside the fake's table raises instead of answering made up."""
    with pytest.raises(NotImplementedError, match="musicplaylist"):
        xbmc.getCondVisibility("Window.IsActive(musicplaylist)")


# --- settings and cached textures (T276, T277) ----------------------------------------------------


def _call(method: str, **params: object) -> dict[str, Any]:
    """Send one JSON-RPC request.

    Args:
        method: The method.
        **params: Its parameters.

    Returns:
        The decoded response.
    """
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response: dict[str, Any] = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    return response


def _texture_ids(url: str) -> list[int]:
    """List the cached textures Kodi finds for a URL.

    Args:
        url: The URL filtered on.

    Returns:
        Their IDs.
    """
    rule = {"field": "url", "operator": "is", "value": url}
    return [
        t["textureid"] for t in _call("Textures.GetTextures", filter=rule)["result"]["textures"]
    ]


def test_get_setting_value_answers_the_kodi_setting() -> None:
    """``pictures.generatethumbs`` is on in a fresh Kodi; a test can turn it off."""
    before = _call("Settings.GetSettingValue", setting="pictures.generatethumbs")["result"]
    fakekodi.state.kodi_settings["pictures.generatethumbs"] = False
    after = _call("Settings.GetSettingValue", setting="pictures.generatethumbs")["result"]

    assert (before, after) == ({"value": True}, {"value": False})


def test_get_setting_value_refuses_a_setting_that_does_not_exist() -> None:
    """Kodi answers ``Invalid params.``."""
    assert _call("Settings.GetSettingValue", setting="no.such")["error"]["code"] == -32602


def test_get_textures_compares_the_url_as_sql_like_does() -> None:
    """``is`` on a text field is ``LIKE``: ``%`` and ``_`` match other text, case is ignored."""
    fakekodi.state.textures.update(
        {3: "image://a%2fb/", 5: "image://A%2Fb/", 7: "image://a%2fxx2fb/"}
    )
    fakekodi.state.textures[9] = "image://other/"

    assert _texture_ids("image://a%2fb/") == [3, 5, 7]
    assert _texture_ids("image://a%2f%2fb/") == [7]
    assert _texture_ids("image://none/") == []


def test_get_textures_gives_the_properties_asked_for_with_the_id() -> None:
    """The ID always comes; the URL only when it is asked for."""
    fakekodi.state.textures[3] = "image://사진/"
    rule = {"field": "url", "operator": "is", "value": "image://사진/"}

    plain = _call("Textures.GetTextures", filter=rule)["result"]
    asked = _call("Textures.GetTextures", properties=["url"], filter=rule)["result"]

    assert plain == {"textures": [{"textureid": 3}]}
    assert asked == {"textures": [{"textureid": 3, "url": "image://사진/"}]}


def test_remove_texture_removes_it_and_refuses_an_unknown_id() -> None:
    """The answer is ``"OK"``; an ID that is not there is ``Invalid params.``."""
    fakekodi.state.textures.update({3: "image://a/", 4: "image://b/"})

    assert _call("Textures.RemoveTexture", textureid=3)["result"] == "OK"
    assert fakekodi.state.textures == {4: "image://b/"}
    assert _call("Textures.RemoveTexture", textureid=3)["error"]["code"] == -32602
