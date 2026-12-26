"""Tests for the network Source notices (tasks T161, spec FR-057, PRD §9.2), on the Kodi fakes.

A Source whose path is URL-shaped (``smb://``, ``nfs://``, ...; not ``special://``) is a network
Source, whose scanning and listing can be slow. Two notices say so, each at most once per Kodi
session (home-window properties, which vanish when Kodi restarts):

- the scan notice, the first line of every update of a scan's progress dialog, when one of its
  targets belongs to a network Source (tasks T201; it is not a notification);
- the browse notice, a Kodi notification at the first external lookup request (``/v1/``) opened
  in a media window (``Window.IsMedia``, such as Pictures) while a registered network Source has
  records in the library. A list a skin widget loads on Home (not a media window) never shows it
  and leaves it for a later list.

Every expected value is a hand-written literal.
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Callable, List, Optional, Tuple, cast

import fakekodi
import pytest
import xbmcgui
from fakekodi import Source
from picturelib import entry
from picturelib.library import autoupdate
from picturelib.library.scan import scan
from picturelib.storage import pictures

SCAN_NOTICE = "Scanning a network source can take a long time."
RESULT_ONE_ADDED = "Added 1 files"
RESULT_NONE = "No changes"
RESULT_ONE_FAILED = "Failed 1 items"
BROWSE_NOTICE = "Lists with pictures from a network source can take a long time to open."
ALL_MEDIA = "/v1/albums?id=system.all-media"
HANDLE = 5

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]
# Invokes the plug-in for a URL; gives its notifications and item count (None if it failed).
Requester = Callable[[str], Tuple[List[str], Optional[int]]]


@pytest.fixture(autouse=True)
def _utc_and_fixed_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC at a fixed moment.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(1_700_000_000)


def _notifications(kodi: fakekodi.State) -> list[str]:
    """List the messages of every notification shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        The messages, in order.
    """
    return [
        str(call.args["message"]) for call in kodi.dialog_calls if call.method == "notification"
    ]


def _kodi_restarts(kind: str) -> None:
    """Drop a notice's home-window property, as a Kodi restart does.

    Args:
        kind: The notice kind, ``scan`` or ``browse``.
    """
    xbmcgui.Window(10000).clearProperty(f"PictureLib.NetworkNotice.{kind}")


# --- the scan notice --------------------------------------------------------------------------


def _dialogs(kodi: fakekodi.State) -> list[list[str]]:
    """List the messages of every progress dialog shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        One list per dialog, in creation order, of its update messages in order.
    """
    return [[update.message for update in record.updates] for record in kodi.progress]


def _first_lines(kodi: fakekodi.State) -> list[list[str]]:
    """List the first line of every update of every progress dialog shown so far.

    Args:
        kodi: The fake Kodi state.

    Returns:
        One list per dialog, in creation order, of the first line of each of its updates.
    """
    return [[message.split("\n")[0] for message in dialog] for dialog in _dialogs(kodi)]


def test_network_scan_shows_the_notice_above_every_progress_line(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An SMB Source scan puts the notice above both stages, on every update of its dialog.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")

    scan([source.path])

    assert _dialogs(kodi) == [
        [
            "Scanning a network source can take a long time.\nChecking folders\n0 files",
            "Scanning a network source can take a long time.\nProcessing\n0 / 1 files",
            "Scanning a network source can take a long time.\nProcessing\n1 / 1 files - pics1",
        ]
    ]


def test_network_scan_shows_the_notice_as_no_notification(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The notice is in the dialog only: the one notification is the result.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")

    scan([source.path])

    assert _notifications(kodi) == [RESULT_ONE_ADDED]


def test_second_network_scan_of_the_session_does_not_show_the_notice_again(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The scan notice is shown once per Kodi session; the next dialog starts with the stage.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    kodi.dialog_calls.clear()
    kodi.progress.clear()

    scan([source.path])

    assert _dialogs(kodi) == [
        ["Checking folders\n0 files", "Processing\n0 / 1 files", "Processing\n1 / 1 files - pics1"]
    ]
    assert _notifications(kodi) == [RESULT_NONE]


def test_network_scan_shows_the_notice_again_in_a_new_kodi_session(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """After Kodi restarts (the home property is gone) the next network scan shows it again.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    _kodi_restarts("scan")
    kodi.progress.clear()

    scan([source.path])

    assert _first_lines(kodi) == [[SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE]]


def test_automatic_update_leaves_the_notice_for_the_first_manual_scan(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The update's background dialog cannot show the notice, so it does not use it up.

    The next manual scan of the session shows it on every update; the one after shows none.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    kodi.settings["autoupdate"] = True
    autoupdate.run()
    shown_by_update = [u.heading + "\n" + u.message for r in kodi.progress for u in r.updates]
    kodi.progress.clear()

    scan([source.path])
    scan([source.path])

    assert [text for text in shown_by_update if SCAN_NOTICE in text] == []
    assert _first_lines(kodi) == [
        [SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE],
        ["Checking folders", "Processing", "Processing"],
    ]


def test_scan_of_a_password_store_smb_source_shows_the_notice(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An SMB Source without credentials in its path is a network Source too.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb", credentials="store")

    scan([source.path])

    assert _first_lines(kodi) == [[SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE]]


def test_scan_of_a_folder_below_a_network_source_shows_the_notice(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A target below the Source root belongs to the network Source as well.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"사진/a.jpg": jpeg_bytes(), "b.jpg": jpeg_bytes()}, kind="smb")

    scan([source.path + "사진/"])

    assert _dialogs(kodi) == [
        [
            "Scanning a network source can take a long time.\nChecking folders\n0 files",
            "Scanning a network source can take a long time.\nProcessing\n0 / 1 files",
            "Scanning a network source can take a long time.\nProcessing\n1 / 1 files - 사진",
        ]
    ]


def test_scan_of_a_local_source_never_shows_the_notice(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A local Source scan shows the stage lines only, and only the result notification.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()})

    scan([source.path])

    assert _dialogs(kodi) == [
        ["Checking folders\n0 files", "Processing\n0 / 1 files", "Processing\n1 / 1 files - pics1"]
    ]
    assert _notifications(kodi) == [RESULT_ONE_ADDED]


def test_scan_of_special_path_source_never_shows_the_notice(
    kodi: fakekodi.State, jpeg_bytes: JpegBuilder
) -> None:
    """A ``special://`` Source is local (translated to a local folder).

    Args:
        kodi: The fake Kodi state.
        jpeg_bytes: The JPEG builder.
    """
    folder = kodi.special["profile"] / "pics"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(jpeg_bytes())
    sources_xml = (
        "<sources><pictures><source><name>p</name>"
        '<path pathversion="1">special://profile/pics/</path>'
        "</source></pictures></sources>"
    )
    (kodi.special["profile"] / "sources.xml").write_text(sources_xml, encoding="utf-8")

    scan(["special://profile/pics/"])

    assert _dialogs(kodi) == [
        ["Checking folders\n0 files", "Processing\n0 / 1 files", "Processing\n1 / 1 files - pics"]
    ]
    assert _notifications(kodi) == [RESULT_ONE_ADDED]


def test_local_scan_does_not_show_the_notice_while_a_network_source_is_only_registered(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Only the scan targets count, not every registered Source.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    make_source({"b.jpg": jpeg_bytes()}, kind="smb")

    scan([local.path])

    assert _first_lines(kodi) == [["Checking folders", "Processing", "Processing"]]
    assert _notifications(kodi) == [RESULT_ONE_ADDED]


def test_local_scan_leaves_the_notice_for_a_later_network_scan(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The notice is claimed only when it is shown.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    network = make_source({"b.jpg": jpeg_bytes()}, kind="smb")
    scan([local.path])

    scan([network.path])

    assert _first_lines(kodi) == [
        ["Checking folders", "Processing", "Processing"],
        [SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE],
    ]


def test_scan_of_local_and_network_targets_shows_the_notice_once(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Three targets, two of them network: one dialog, with the notice above every line.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    network = make_source({"b.jpg": jpeg_bytes()}, kind="smb")
    second = make_source({"c.jpg": jpeg_bytes()}, kind="smb")

    scan([local.path, network.path, second.path])

    assert _first_lines(kodi) == [[SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE, SCAN_NOTICE]]
    assert _notifications(kodi) == ["Added 3 files"]


def test_scan_whose_network_target_is_outside_every_source_does_not_show_the_notice(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A target that resolves to no Source is not scanned, so there is nothing slow to announce.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    make_source({"a.jpg": jpeg_bytes()}, kind="smb")

    scan(["smb://nas/elsewhere/"])

    assert _dialogs(kodi) == [["Checking folders\n0 files", "Processing\n0 / 0 files"]]
    assert _notifications(kodi) == [RESULT_ONE_FAILED]


def test_network_scan_cancelled_in_the_dialog_has_shown_the_notice(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A scan the user cancels showed the notice first, so the claim is spent.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    kodi.cancel_progress_when = lambda updates: True
    scan([source.path])
    kodi.cancel_progress_when = None

    scan([source.path])

    assert _dialogs(kodi) == [
        ["Scanning a network source can take a long time.\nChecking folders\n0 files"],
        ["Checking folders\n0 files", "Processing\n0 / 1 files", "Processing\n1 / 1 files - pics1"],
    ]


# --- the browse notice ------------------------------------------------------------------------


@pytest.fixture
def request_list(monkeypatch: pytest.MonkeyPatch, kodi: fakekodi.State) -> Requester:
    """Give the test a function that invokes the plug-in for a URL, as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        kodi: The fake Kodi state.

    Returns:
        ``request_list(path_and_query)`` below ``plugin://script.picturelib``, giving the
        notifications shown during that invocation and how many items it served (``None`` if
        the listing failed).
    """

    def request(url: str) -> tuple[list[str], int | None]:
        """Invoke ``default.py`` for one URL.

        Args:
            url: The path and query, such as ``/v1/albums?id=system.all-media``.

        Returns:
            The notifications and the item count.
        """
        kodi.dialog_calls.clear()
        kodi.plugin_calls.clear()
        path, _, query = ("plugin://script.picturelib" + url).partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        entry.run_default()
        items = sum(
            len(cast("list[object]", call.args["items"]))
            for call in kodi.plugin_calls
            if call.function == "addDirectoryItems"
        )
        ends = [
            call.args["succeeded"]
            for call in kodi.plugin_calls
            if call.function == "endOfDirectory"
        ]
        return _notifications(kodi), items if ends == [True] else None

    return request


def _in_media_window(kodi: fakekodi.State, media: bool = True) -> None:
    """Make the active window a media window (Pictures) or not (Home, where widgets load).

    Args:
        kodi: The fake Kodi state.
        media: The value of ``Window.IsMedia``.
    """
    kodi.conditions["Window.IsMedia"] = media


def _scanned_network_source(make_source: SourceBuilder, jpeg_bytes: JpegBuilder) -> Source:
    """Register an SMB Source with one picture and scan it.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Returns:
        The Source.
    """
    source = make_source({"a.jpg": jpeg_bytes()}, kind="smb")
    scan([source.path])
    return source


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_first_list_in_a_media_window_notifies_and_is_still_served(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    version: str,
) -> None:
    """A network Source with records: the first list shows the browse notice and its item.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        version: The contract version.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi)

    assert request_list(ALL_MEDIA.replace("v1", version)) == ([BROWSE_NOTICE], 1)


def test_second_list_of_the_session_does_not_notify_again(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """The browse notice is shown once per Kodi session.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi)
    request_list(ALL_MEDIA)

    assert request_list(ALL_MEDIA) == ([], 1)


def test_list_notifies_again_in_a_new_kodi_session(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """After Kodi restarts (the home property is gone) the next list notifies again.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi)
    request_list(ALL_MEDIA)
    _kodi_restarts("browse")

    assert request_list(ALL_MEDIA) == ([BROWSE_NOTICE], 1)


def test_widget_list_does_not_notify(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A list loaded while Home is active (a skin widget, a JSON-RPC call) shows no notice.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi, media=False)

    assert request_list(ALL_MEDIA) == ([], 1)


def test_widget_list_leaves_the_notice_for_the_first_list_in_a_media_window(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """The notice is claimed only when shown, so the widget does not use it up.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi, media=False)
    request_list(ALL_MEDIA)
    _in_media_window(kodi)

    assert request_list(ALL_MEDIA) == ([BROWSE_NOTICE], 1)


def test_registered_network_source_without_records_does_not_notify(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """An SMB Source that was never scanned adds nothing slow to the lists.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    make_source({"b.jpg": jpeg_bytes()}, kind="smb")
    scan([local.path])
    _in_media_window(kodi)

    assert request_list(ALL_MEDIA) == ([], 1)


def test_network_source_notifies_once_it_has_records(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A list without network records leaves the notice for a list after the SMB scan.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    network = make_source({"b.jpg": jpeg_bytes()}, kind="smb")
    scan([local.path])
    _in_media_window(kodi)
    request_list(ALL_MEDIA)
    scan([network.path])

    assert request_list(ALL_MEDIA) == ([BROWSE_NOTICE], 2)


@pytest.mark.parametrize("media", [True, False], ids=["media-window", "home"])
def test_local_only_library_never_notifies(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    media: bool,
) -> None:
    """Without a network Source no list shows the notice, in any window.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        media: The value of ``Window.IsMedia``.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    scan([local.path])
    _in_media_window(kodi, media)

    assert [request_list(ALL_MEDIA), request_list(ALL_MEDIA)] == [([], 1), ([], 1)]


def test_records_of_a_network_source_no_longer_registered_do_not_notify(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """Only registered Sources count: records of a removed SMB Source are not listed anyway.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    network = make_source({"b.jpg": jpeg_bytes()}, kind="smb")
    scan([local.path, network.path])
    kodi.sources.remove(network)
    kodi.add_source({}, name="other")  # rewrites sources.xml without the SMB Source
    _in_media_window(kodi)

    assert request_list(ALL_MEDIA) == ([], 1)


@pytest.mark.parametrize(
    "url",
    ["/", "/v3/albums", "/internal/slideshow", "/v1/bogus"],
    ids=["plugin-root", "unsupported-version", "internal", "unknown-v1-route"],
)
def test_requests_that_are_not_v1_lists_do_not_notify(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    url: str,
) -> None:
    """The settings dialog, other versions, internal paths and unknown routes show no notice.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        url: The path below ``plugin://script.picturelib``.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi)

    notifications, _ = request_list(url)

    assert notifications == []


def test_list_after_the_notice_checks_neither_window_nor_records(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once shown, a list costs one property read: no window query, no record lookup.

    The fake fails a window query once ``Window.IsMedia`` is no longer declared.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        monkeypatch: pytest's monkeypatch fixture.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi)
    request_list(ALL_MEDIA)
    del kodi.conditions["Window.IsMedia"]
    lookups: list[str] = []
    real = pictures.has_records

    def counting(conn: sqlite3.Connection, source_root: str) -> bool:
        """Note a record lookup, then do it.

        Args:
            conn: A library connection.
            source_root: The root's identity key.

        Returns:
            The real answer.
        """
        lookups.append(source_root)
        return real(conn, source_root)

    monkeypatch.setattr(pictures, "has_records", counting)

    assert (request_list(ALL_MEDIA), lookups) == (([], 1), [])


# --- the window query takes Kodi's GUI lock: asked last ------------------------------------------


@pytest.mark.parametrize("media", [True, False], ids=["media-window", "home"])
def test_local_only_library_never_queries_the_window(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
    media: bool,
) -> None:
    """Without a network Source no list asks Kodi for ``Window.IsMedia`` (it waits for a frame).

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
        media: The value of ``Window.IsMedia``.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    scan([local.path])
    _in_media_window(kodi, media)

    request_list(ALL_MEDIA)
    request_list(ALL_MEDIA)

    assert kodi.condition_queries == []


def test_network_source_without_records_does_not_query_the_window(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """A registered SMB Source that was never scanned costs no window query.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    local = make_source({"a.jpg": jpeg_bytes()})
    make_source({"b.jpg": jpeg_bytes()}, kind="smb")
    scan([local.path])
    _in_media_window(kodi)

    request_list(ALL_MEDIA)

    assert kodi.condition_queries == []


def test_network_source_with_records_queries_the_window_once_per_list(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    request_list: Requester,
) -> None:
    """While the notice is due, each list asks once whether it opens in a media window.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        request_list: Invokes the plug-in.
    """
    _scanned_network_source(make_source, jpeg_bytes)
    _in_media_window(kodi, media=False)

    request_list(ALL_MEDIA)
    request_list(ALL_MEDIA)

    assert kodi.condition_queries == ["Window.IsMedia", "Window.IsMedia"]
