"""Tests for the performance measurement log lines (tasks T082, research R19), on the Kodi fakes.

The format is the one ``kodi.perf`` documents and ``tools/perf/measure.py`` parses::

    [script.picturelib] PERF <metric> <key>=<value> ... ms=<milliseconds, 3 decimals>

Durations are made deterministic with the fake clock: frozen with ``set_time``, it moves by
``jsonrpc_seconds`` on every ``Files.GetDirectory``, by ``file_open_seconds`` on every file
opened and by ``exists_seconds`` on every ``xbmcvfs.exists``. A folder listing therefore "takes"
exactly 250 ms, a picture read 10 ms and a per-file check 4 ms where a test sets them, and every
expected ``ms`` value below is that arithmetic, done by hand.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from typing import Callable, Iterator, NamedTuple

import fakekodi
import pytest
import xbmc
import xbmcplugin
from fakekodi import Source
from picturelib import entry
from picturelib.domain import paths
from picturelib.kodi import perf, ui
from picturelib.library import scan as scan_module
from picturelib.library.scan import scan
from picturelib.library.validity import filter_accessible

EPOCH = 1_700_000_000
LISTING = 0.25  # seconds per Files.GetDirectory
READ = 0.01  # seconds per file opened
HANDLE = 9
PREFIX = "[script.picturelib] PERF "
COUNTERS = ("added", "updated", "excluded", "failed")

JpegBuilder = Callable[..., bytes]
SourceBuilder = Callable[..., Source]


class Row(NamedTuple):
    """A picture row as the validity check reads it.

    Attributes:
        source_root: Identity key of the record's owning Source root.
        rel_path: Path below that root.
    """

    source_root: str
    rel_path: str


@pytest.fixture(autouse=True)
def _frozen_clock(kodi: fakekodi.State) -> None:
    """Run every test in UTC on a frozen clock.

    Args:
        kodi: The fake Kodi state.
    """
    kodi.set_timezone("UTC0")
    kodi.set_time(EPOCH)


@pytest.fixture
def listings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the folder of every ``Files.GetDirectory`` request; the fake still answers them.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        The requested ``directory`` values, in call order.
    """
    directories: list[str] = []
    answer = xbmc.executeJSONRPC

    def recording(jsonrpccommand: str) -> str:
        """Note the requested folder, then let the fake answer.

        Args:
            jsonrpccommand: The JSON-encoded request.

        Returns:
            The fake's response.
        """
        directories.append(json.loads(jsonrpccommand)["params"]["directory"])
        return answer(jsonrpccommand)

    monkeypatch.setattr(xbmc, "executeJSONRPC", recording)
    return directories


def _perf(kodi: fakekodi.State, metric: str) -> list[str]:
    """List the logged lines of one metric.

    Args:
        kodi: The fake Kodi state.
        metric: The metric name, such as ``scan.folder``.

    Returns:
        The whole messages, in order.
    """
    return [message for message, _ in kodi.log if message.startswith(f"{PREFIX}{metric} ")]


def _three_folders(make_source: SourceBuilder, jpeg_bytes: JpegBuilder, **kind: str) -> Source:
    """Make a Source with one image in each of three nested folders.

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        **kind: ``kind`` and ``credentials`` for ``make_source``.

    Returns:
        The Source: ``a.jpg``, ``s1/b.jpg``, ``s1/s2/c.jpg``.
    """
    jpeg = jpeg_bytes()
    tree = {"a.jpg": jpeg, "s1/b.jpg": jpeg, "s1/s2/c.jpg": jpeg}
    return make_source(tree, **kind)


@pytest.fixture
def get(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Give the test a function that invokes the plug-in for a URL, as Kodi does.

    Args:
        monkeypatch: pytest's monkeypatch fixture.

    Returns:
        ``get(path_and_query)`` below ``plugin://script.picturelib``.
    """

    def request(url: str) -> None:
        """Invoke ``default.py`` for one URL.

        Args:
            url: The path and query, such as ``/v1/albums?limit=5``.
        """
        path, _, query = ("plugin://script.picturelib" + url).partition("?")
        monkeypatch.setattr(sys, "argv", [path, str(HANDLE), "?" + query if query else ""])
        entry.run_default()

    return request


# --- the line format --------------------------------------------------------------------------


def test_line_has_the_metric_then_the_fields_in_order_then_ms(kodi: fakekodi.State) -> None:
    """Fields keep their order; ``ms`` comes last with three decimals; the level is debug.

    Args:
        kodi: The fake Kodi state.
    """
    perf.log("demo.step", 12.3456, b=1, a="two")

    assert kodi.log == [(f"{PREFIX}demo.step b=1 a=two ms=12.346", xbmc.LOGDEBUG)]


def test_event_line_has_no_ms(kodi: fakekodi.State) -> None:
    """A moment without a duration, such as a start, has no ``ms`` field.

    Args:
        kodi: The fake Kodi state.
    """
    perf.log("demo.start", None, targets=2)

    assert kodi.log == [(f"{PREFIX}demo.start targets=2", xbmc.LOGDEBUG)]


def test_values_are_percent_encoded_so_a_line_splits_on_spaces(kodi: fakekodi.State) -> None:
    """Hangul, spaces, ``=``, ``%`` and line breaks are encoded as UTF-8 ``%XX``.

    Args:
        kodi: The fake Kodi state.
    """
    perf.log("demo", 1.0, path="/m/사진 폴더=1%", note="a\nb")

    expected = f"{PREFIX}demo path=/m/%EC%82%AC%EC%A7%84%20%ED%8F%B4%EB%8D%94%3D1%25 note=a%0Ab"
    assert kodi.log[0][0] == expected + " ms=1.000"


def test_credentials_in_values_are_hidden(kodi: fakekodi.State) -> None:
    """Encoding keeps ``://`` and ``@``, so the log still hides ``user:pw`` (not ``user%3Apw``).

    Args:
        kodi: The fake Kodi state.
    """
    perf.log("demo", 1.0, path="smb://user:pw@nas/p/")

    assert kodi.log[0][0] == f"{PREFIX}demo path=smb://<CRED>@nas/p/ ms=1.000"


@pytest.mark.parametrize(
    ("path", "scheme"),
    [
        ("smb://user:pw@nas/pics/", "smb"),
        ("NFS://host/export/", "nfs"),
        ("/media/usb/pics/", "local"),
        ("C:\\Pictures\\", "local"),
    ],
)
def test_scheme_of_a_path(path: str, scheme: str) -> None:
    """A path's scheme tells local from network folders, lower-case, without the rest of the path.

    Args:
        path: A folder path.
        scheme: Its expected scheme field.
    """
    assert perf.scheme(path) == scheme


# --- scan -------------------------------------------------------------------------------------


def test_scan_logs_each_folder_with_its_listing_time(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Three folders, each listed in 250 ms and holding one picture.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    kodi.jsonrpc_seconds = LISTING

    scan([source.path])

    folder = f"{PREFIX}scan.folder scheme=local pictures=1 ms=250.000"
    assert _perf(kodi, "scan.folder") == [folder] * 3


def test_scan_logs_each_batch_with_its_time(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batches of two: 2 files read in 20 ms, then 1 in 10 ms.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        monkeypatch: pytest's monkeypatch fixture.
    """
    monkeypatch.setattr(scan_module, "BATCH_SIZE", 2)
    source = _three_folders(make_source, jpeg_bytes)
    kodi.file_open_seconds = READ

    scan([source.path])

    assert _perf(kodi, "scan.batch") == [
        f"{PREFIX}scan.batch files=2 written=2 ms=20.000",
        f"{PREFIX}scan.batch files=1 written=1 ms=10.000",
    ]


def test_rescan_batch_reads_and_writes_nothing(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
) -> None:
    """Unchanged files are neither read nor written, so the batch takes no time.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    scan([source.path])
    kodi.log.clear()
    kodi.file_open_seconds = READ

    scan([source.path])

    assert _perf(kodi, "scan.batch") == [f"{PREFIX}scan.batch files=3 written=0 ms=0.000"]


def test_scan_logs_its_start_first_and_its_total_last(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Total: 3 listings of 250 ms and 3 reads of 10 ms, 780 ms; the counts are the result's.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    kodi.jsonrpc_seconds, kodi.file_open_seconds = LISTING, READ

    scan([source.path])

    lines = [message for message, _ in kodi.log if message.startswith(PREFIX)]
    assert lines[0] == f"{PREFIX}scan.start targets=1"
    assert lines[-1] == (
        f"{PREFIX}scan.total folders=3 pictures=3 added=3 updated=0 excluded=0 failed=0 "
        "cancelled=0 ms=780.000"
    )


def test_cancelled_scan_still_logs_its_total(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Cancel while checking folders: nothing listed, nothing found, ``cancelled=1``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    kodi.cancel_progress_when = lambda updates: True

    scan([source.path])

    assert _perf(kodi, "scan.total") == [
        f"{PREFIX}scan.total folders=0 pictures=0 added=0 updated=0 excluded=0 failed=0 "
        "cancelled=1 ms=0.000"
    ]


def test_scan_total_counts_files_below_nested_sources_once(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The counters count files: three files, two of them with a record per Source, ``added=3``.

    ``s1`` is a Source inside the scanned one, so ``s1/b.jpg`` and ``s1/s2/c.jpg`` have two
    records each.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    nested = "".join(
        f'<source><name>s{index}</name><path pathversion="1">{path}</path></source>'
        for index, path in enumerate((source.path, f"{source.local_dir}/s1/"))
    )
    (kodi.special["profile"] / "sources.xml").write_text(
        f"<sources><pictures>{nested}</pictures></sources>", encoding="utf-8"
    )

    scan([source.path])

    [total] = _perf(kodi, "scan.total")
    counters = [field for field in total.split() if field.split("=")[0] in COUNTERS]
    assert counters == ["added=3", "updated=0", "excluded=0", "failed=0"]


def test_scan_total_pictures_counts_files_not_records_below_nested_sources(
    kodi: fakekodi.State,
    make_source: SourceBuilder,
    jpeg_bytes: JpegBuilder,
    library_db: sqlite3.Connection,
) -> None:
    """``pictures`` counts files: ``s1/b.jpg`` has a record under both Sources but counts once.

    Two files, ``a.jpg`` and ``s1/b.jpg``; ``s1`` is a Source inside the scanned one, so the
    library holds three records (``a.jpg`` and ``s1/b.jpg`` under the outer root, ``b.jpg``
    under ``s1``) while ``scan.total`` logs ``pictures=2``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        library_db: A library connection.
    """
    jpeg = jpeg_bytes()
    source = make_source({"a.jpg": jpeg, "s1/b.jpg": jpeg})
    nested = "".join(
        f'<source><name>s{index}</name><path pathversion="1">{path}</path></source>'
        for index, path in enumerate((source.path, f"{source.local_dir}/s1/"))
    )
    (kodi.special["profile"] / "sources.xml").write_text(
        f"<sources><pictures>{nested}</pictures></sources>", encoding="utf-8"
    )

    scan([source.path])

    records = library_db.execute("SELECT rel_path FROM picture ORDER BY rel_path").fetchall()
    assert [rel_path for (rel_path,) in records] == ["a.jpg", "b.jpg", "s1/b.jpg"]
    [total] = _perf(kodi, "scan.total")
    assert [field for field in total.split() if field.startswith("pictures=")] == ["pictures=2"]


def test_scan_logs_the_progress_dialog_update_intervals(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """While checking folders the dialog is updated after each 250 ms listing.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    kodi.jsonrpc_seconds = LISTING

    scan([source.path])

    assert _perf(kodi, "progress.update")[:3] == [f"{PREFIX}progress.update ms=250.000"] * 3


def test_progress_logs_the_time_since_the_previous_update_only(kodi: fakekodi.State) -> None:
    """The first update has no interval; a throttled ``advance`` sends nothing and logs nothing.

    Args:
        kodi: The fake Kodi state.
    """
    with ui.progress() as progress:
        progress.stage(30101)
        kodi.advance(0.5)
        progress.advance(1)  # unknown total, 0.5 s after the last update: sent
        progress.advance(1)  # same percent, no time passed: throttled
        progress.stage(30102, 4)  # a new stage is always sent
        kodi.advance(0.1)
        progress.advance(1)  # 25%: sent

    assert _perf(kodi, "progress.update") == [
        f"{PREFIX}progress.update ms=500.000",
        f"{PREFIX}progress.update ms=0.000",
        f"{PREFIX}progress.update ms=100.000",
    ]


def test_scan_lines_have_no_credentials_for_an_inline_credential_source(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """An SMB Source with ``user:pw@`` in its path: folders are ``scheme=smb``, no credential text.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes, kind="smb", credentials="inline")
    assert fakekodi.SMB_CREDENTIALS in source.path

    scan([source.path])

    lines = [message for message, _ in kodi.log]
    assert _perf(kodi, "scan.folder")[0] == f"{PREFIX}scan.folder scheme=smb pictures=1 ms=0.000"
    assert not [line for line in lines if "user:pw" in line or "user%3Apw" in line]


def test_scan_logging_adds_no_folder_listing(
    make_source: SourceBuilder, jpeg_bytes: JpegBuilder, listings: list[str]
) -> None:
    """Still one ``Files.GetDirectory`` per folder (research R5).

    Args:
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
        listings: The recorded listing requests.
    """
    source = _three_folders(make_source, jpeg_bytes)

    scan([source.path])

    assert len(listings) == 3


def test_perf_lines_are_debug_level(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Every measurement line is written at debug level, so Kodi drops it unless debug is on.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)

    scan([source.path])

    levels = {level for message, level in kodi.log if message.startswith(PREFIX)}
    assert levels == {xbmc.LOGDEBUG}


# --- /v1/ requests ----------------------------------------------------------------------------


@pytest.fixture
def scanned(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> Iterator[Source]:
    """Scan the three-folder Source, then start each test with an empty log and slow listings.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.

    Yields:
        The scanned Source.
    """
    source = _three_folders(make_source, jpeg_bytes)
    scan([source.path])
    kodi.log.clear()
    kodi.jsonrpc_seconds = LISTING
    yield source


def test_request_is_timed_from_receipt_to_end_of_directory(
    kodi: fakekodi.State,
    scanned: Source,
    get: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """3 folders checked (750 ms) plus an ``endOfDirectory`` taking 1 s: 1750 ms in all.

    Args:
        kodi: The fake Kodi state.
        scanned: The scanned Source.
        get: Invokes the plug-in.
        monkeypatch: pytest's monkeypatch fixture.
    """
    end = xbmcplugin.endOfDirectory

    def slow_end(handle: int, succeeded: bool = True, **options: bool) -> None:
        """End the directory, taking one second.

        Args:
            handle: The plug-in handle.
            succeeded: Whether the listing worked.
            **options: The other ``endOfDirectory`` arguments.
        """
        kodi.advance(1.0)
        end(handle, succeeded=succeeded, **options)

    monkeypatch.setattr(xbmcplugin, "endOfDirectory", slow_end)

    get("/v1/albums?id=system.all-media&limit=20&reload=r1")

    assert _perf(kodi, "lookup.request") == [
        f"{PREFIX}lookup.request route=v1/albums id=system.all-media limit=20 reload=r1 items=3 "
        "ok=1 ms=1750.000"
    ]


def test_album_list_request_logs_its_node_id(
    kodi: fakekodi.State, scanned: Source, get: Callable[[str], None]
) -> None:
    """``id`` is logged: the stage-2 gate tells the album list from the node root by it (T217a).

    ``id=system.all-albums`` of this library: five system albums and four album nodes.

    Args:
        kodi: The fake Kodi state.
        scanned: The scanned Source.
        get: Invokes the plug-in.
    """
    get("/v1/albums?id=system.all-albums")

    (line,) = _perf(kodi, "lookup.request")
    assert line.startswith(
        f"{PREFIX}lookup.request route=v1/albums id=system.all-albums items=9 ok=1 ms="
    )


def test_old_list_parameter_is_not_logged(
    kodi: fakekodi.State, scanned: Source, get: Callable[[str], None]
) -> None:
    """``list`` is no parameter any more: ``albums?list=all`` is the node root, logged as such.

    Args:
        kodi: The fake Kodi state.
        scanned: The scanned Source.
        get: Invokes the plug-in.
    """
    get("/v1/albums?list=all")

    (line,) = _perf(kodi, "lookup.request")
    assert line.startswith(f"{PREFIX}lookup.request route=v1/albums items=7 ok=1 ms=")


def test_failed_request_is_logged_with_no_items(
    kodi: fakekodi.State, scanned: Source, get: Callable[[str], None]
) -> None:
    """An unsupported path fails at once: ``ok=0``, no items, no listing.

    Args:
        kodi: The fake Kodi state.
        scanned: The scanned Source.
        get: Invokes the plug-in.
    """
    get("/v2/albums")

    assert _perf(kodi, "lookup.request") == [
        f"{PREFIX}lookup.request route=v2/albums items=0 ok=0 ms=0.000"
    ]


def test_request_lines_have_no_credentials_from_the_query(
    kodi: fakekodi.State, scanned: Source, get: Callable[[str], None]
) -> None:
    """A ``path`` value with ``user:pw@`` is logged with ``<CRED>`` instead.

    Args:
        kodi: The fake Kodi state.
        scanned: The scanned Source.
        get: Invokes the plug-in.
    """
    get("/v1/folders?path=smb%3A%2F%2Fuser%3Apw%40nas%2Fpics1&offset=0")

    assert _perf(kodi, "lookup.request") == [
        f"{PREFIX}lookup.request route=v1/folders path=smb://<CRED>@nas/pics1 offset=0 items=0 "
        "ok=1 ms=0.000"
    ]
    assert not [message for message, _ in kodi.log if "user:pw" in message or "%3Apw" in message]


def test_request_logging_adds_no_folder_listing(
    scanned: Source, get: Callable[[str], None], listings: list[str]
) -> None:
    """The full ``system.all-media`` list still lists each of its 3 folders once.

    Args:
        scanned: The scanned Source.
        get: Invokes the plug-in.
        listings: The recorded listing requests.
    """
    get("/v1/albums?id=system.all-media")

    assert len(listings) == 3


# --- validity check ---------------------------------------------------------------------------


def test_validity_logs_each_folder_check_with_its_time(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Two folders listed in 250 ms each; ``files`` counts files only, not the subfolder.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    root = paths.identity_key(source.path)
    kodi.jsonrpc_seconds = LISTING

    filter_accessible([Row(root, "a.jpg"), Row(root, "s1/b.jpg")], limit=10, offset=0)

    assert (
        _perf(kodi, "validity.folder")
        == [f"{PREFIX}validity.folder scheme=local files=1 ok=1 ms=250.000"] * 2
    )


def test_unreachable_folder_check_is_logged_as_failed(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A disconnected Source: the listing fails after its 250 ms, ``ok=0``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    kodi.disconnect(source.path)
    kodi.jsonrpc_seconds = LISTING

    filter_accessible([Row(paths.identity_key(source.path), "a.jpg")], limit=10, offset=0)

    assert _perf(kodi, "validity.folder") == [
        f"{PREFIX}validity.folder scheme=local files=0 ok=0 ms=250.000"
    ]


def test_root_listing_after_a_failed_folder_is_logged_like_any_listing(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A folder that fails makes the check list its Source root: two lines, failed then root.

    The root holds ``a.jpg`` and the folder ``s1``; only the file counts.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)
    kodi.disconnect(f"{source.local_dir}/s1")
    kodi.jsonrpc_seconds = LISTING

    filter_accessible([Row(paths.identity_key(source.path), "s1/b.jpg")], limit=10, offset=0)

    assert _perf(kodi, "validity.folder") == [
        f"{PREFIX}validity.folder scheme=local files=0 ok=0 ms=250.000",
        f"{PREFIX}validity.folder scheme=local files=1 ok=1 ms=250.000",
    ]


def test_validity_lines_have_no_credentials_for_an_inline_credential_source(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """The check lists ``smb://user:pw@nas/...`` but logs only ``scheme=smb``.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes, kind="smb", credentials="inline")

    filter_accessible([Row(paths.identity_key(source.path), "gone.jpg")], limit=10, offset=0)

    assert _perf(kodi, "validity.folder") == [
        f"{PREFIX}validity.folder scheme=smb files=1 ok=1 ms=0.000"
    ]
    assert not [message for message, _ in kodi.log if "user:pw" in message]


def test_per_file_checks_of_a_call_log_one_line_with_counts_and_total_time(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """Three SMB files asked at 4 ms each, two found: one line, 12 ms; the listing logs its own.

    ``gone.jpg`` is not found, so the root is listed (250 ms) and judges it.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes, kind="smb", credentials="inline")
    root = paths.identity_key(source.path)
    kodi.exists_seconds = 0.004
    kodi.jsonrpc_seconds = LISTING
    rows = [Row(root, "a.jpg"), Row(root, "s1/b.jpg"), Row(root, "gone.jpg")]

    filter_accessible(rows, limit=10, offset=0)

    assert _perf(kodi, "validity.files") == [f"{PREFIX}validity.files files=3 found=2 ms=12.000"]
    assert _perf(kodi, "validity.folder") == [
        f"{PREFIX}validity.folder scheme=smb files=1 ok=1 ms=250.000"
    ]
    assert not [message for message, _ in kodi.log if "user:pw" in message]


def test_per_file_line_counts_only_the_files_asked_before_the_page_filled(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """``limit=1``: the first file fills the page, so the line counts one file, found.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes, kind="smb", credentials="store")
    root = paths.identity_key(source.path)
    kodi.exists_seconds = 0.004

    filter_accessible([Row(root, "a.jpg"), Row(root, "s1/b.jpg")], limit=1, offset=0)

    assert _perf(kodi, "validity.files") == [f"{PREFIX}validity.files files=1 found=1 ms=4.000"]


def test_check_without_per_file_checks_logs_no_per_file_line(
    kodi: fakekodi.State, make_source: SourceBuilder, jpeg_bytes: JpegBuilder
) -> None:
    """A local Source is listed only, so there is no ``validity.files`` line to log.

    Args:
        kodi: The fake Kodi state.
        make_source: The Source builder.
        jpeg_bytes: The JPEG builder.
    """
    source = _three_folders(make_source, jpeg_bytes)

    filter_accessible([Row(paths.identity_key(source.path), "a.jpg")], limit=10, offset=0)

    assert _perf(kodi, "validity.files") == []
    assert len(_perf(kodi, "validity.folder")) == 1
