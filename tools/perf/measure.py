r"""Measure the stage-1 performance PoC on a real Kodi (tasks T083, research R19 addendum).

Runs on any machine with Python 3.8 or later; standard library only. It connects either over HTTP
(``--transport http``, the default; needs Kodi's web server, Settings > Services > Control >
"Allow remote control via HTTP", with Basic authentication) or over Kodi's TCP JSON-RPC
(``--transport tcp``; default port 9090, no authentication, so for local use only; needed when the
Kodi build has no web server). Give the connection through the environment, which also keeps an
HTTP password out of the shell history and the process list::

    export KODI_HOST=localhost KODI_PORT=9090 KODI_TRANSPORT=tcp
    python3 -I tools/perf/measure.py lookup --source-root ROOT --leaf LEAF --repeat 10
    python3 -I tools/perf/measure.py probe --seconds 60
    python3 -I tools/perf/measure.py scan --log /path/to/kodi.log
    python3 -I tools/perf/measure.py report kodi-run1.log kodi-run2.log ...

Commands:

- ``lookup``: lists plug-in paths with JSON-RPC ``Files.GetDirectory`` and prints each one's
  client round trip (median, max) and item count. Without URLs it requests the R19 targets
  (:func:`r19_urls`). Every request gets a fresh ``reload`` value so Kodi lists it again.
- ``probe``: the GUI probe for ``--seconds`` with no scan running (the idle baseline).
- ``scan``: waits for the ``scan.start`` line in ``--log`` (start the scan by hand from the context
  menu, "Scan recursively"), probes the GUI every 100 ms until the ``scan.total`` line, and prints
  the probe's maximum and 99th percentile. Kodi has no JSON-RPC way to start this addon's script
  (R19 addendum: ``Addons.ExecuteAddon`` opens its plug-in instead), so the scan is started by hand.
  The probe starts when the poll of ``--log`` sees ``scan.start``, up to one polling interval
  (100 ms) after the scan started, so a stall inside that first interval is not seen.
- ``report``: reads ``kodi.log`` files and prints the median and max of each ``PERF`` metric
  (``picturelib.kodi.perf`` documents the lines), labelled with its PRD §9.3 row.

The GUI probe is ``XBMC.GetInfoBooleans`` with ``["true"]``. Kodi answers it on the GUI thread: the
JSON-RPC handler sends ``TMSG_GUI_INFOBOOL`` with ``SendMsg`` and waits until the main loop's
``CApplication::Process`` runs ``ProcessMessages`` (20.5-Nexus and 21.3-Omega; sources in the
R19 addendum). Its round trip is therefore long exactly while the GUI thread does not get round
to its loop. A probe is sent 100 ms after the previous one was sent, or at once when that one
took longer, so a stall shows as one long sample. The idle baseline (``probe``) needs at least 600
samples (60 s); during a scan (``scan``) the probe covers the whole scan from ``scan.start`` to
``scan.total``, however many samples that is.

Statistics: the median of an even count is the mean of the two middle values; the p-th percentile
is the nearest rank, the value at rank ``ceil(p * n / 100)`` of the sorted sample (1-based): the
smallest value with at least p% of the sample at or below it.

The password and the ``user:pass@`` part of any URL are never printed (:func:`mask`). This tool is
not packaged and the addon does not import it.
"""

from __future__ import annotations

import argparse
import base64
import codecs
import contextlib
import json
import math
import os
import re
import socket
import statistics
import sys
import time
import urllib.request
from typing import (
    Any,
    Callable,
    Iterable,
    Mapping,
    NamedTuple,
    Protocol,
    Sequence,
    TextIO,
    Tuple,
)
from urllib.parse import quote, unquote

WAITING, RUNNING, DONE = "waiting", "running", "done"
INTERVAL_SECONDS = 0.1
MIN_SAMPLES = 600
PROBE_METHOD = "XBMC.GetInfoBooleans"
PLUGIN = "plugin://script.picturelib/v1/"
DEFAULT_PORTS = {"http": "8080", "tcp": "9090"}
"""The default port of each transport: Kodi's web server and its TCP JSON-RPC server."""
RECV_SIZE = 1 << 20
"""Bytes asked for per read over TCP: a ``Files.GetDirectory`` answer can be several MB."""

_LINE = re.compile(
    r"\[script\.picturelib\] PERF (?P<metric>[a-z][a-z0-9_.]*)(?P<fields>(?: \S+)*)$"
)
_USER_INFO = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]{0,31}://)[^/\s]+@")
_GROUP_FIELDS = {
    "lookup.request": ("route", "id", "path", "limit"),
    "validity.folder": ("scheme",),
    "scan.folder": ("scheme",),
}
_AGGREGATIONS = ("v1/albums", "v1/folders", "v1/lastfolders", "v1/dates", "v1/places")
# The album list (the All albums node) and the other album nodes, by their public IDs: written
# out, not imported, so that the tool stays stand-alone.
_ALBUM_LIST_ID = "system.all-albums"
_OTHER_NODE_IDS = (
    "system.system-albums",
    "system.user-albums",
    "system.recently-added-albums",
    "system.random-albums",
    "system.albums-by-years",
    "system.albums-by-places",
)
_LookupResult = Tuple[str, Sequence[float], int]
_raw_decode = json.JSONDecoder().raw_decode


class PerfLine(NamedTuple):
    """One ``PERF`` line of ``kodi.log``.

    Attributes:
        metric: The metric name, such as ``scan.folder``.
        fields: The other fields in line order, values decoded.
        ms: The duration in milliseconds; ``None`` for an event.
    """

    metric: str
    fields: dict[str, str]
    ms: float | None


class Summary(NamedTuple):
    """Statistics of a sample.

    Attributes:
        n: How many values.
        median: The median.
        p99: The 99th percentile (nearest rank).
        maximum: The largest value.
    """

    n: int
    median: float
    p99: float
    maximum: float


class ReportRow(NamedTuple):
    """One line of the ``report`` table.

    Attributes:
        metric: The metric name.
        group: The fields that tell this group from others of the metric, such as
            ``scheme=smb``; ``ok=0`` for failures.
        prd: The PRD §9.3 row it measures (R19 addendum), ``diagnostic``, ``failed`` or ``-``.
        n: How many lines.
        median: The median duration in milliseconds.
        maximum: The longest duration in milliseconds.
    """

    metric: str
    group: str
    prd: str
    n: int
    median: float
    maximum: float


class ProbeSummary(NamedTuple):
    """Statistics of the GUI probe's round trips.

    Attributes:
        samples: How many samples.
        p99: The 99th percentile in milliseconds; ``None`` without samples.
        maximum: The longest round trip in milliseconds; ``None`` without samples.
        errors: How many probes failed (their time still counts as a sample).
        enough: Whether there are at least :data:`MIN_SAMPLES`, as the idle baseline needs.
    """

    samples: int
    p99: float | None
    maximum: float | None
    errors: int
    enough: bool


# --- parsing and statistics -------------------------------------------------------------------


def parse_line(line: str) -> PerfLine | None:
    """Read a PictureLib ``PERF`` line out of a ``kodi.log`` line.

    Args:
        line: A log line, with or without its line end.

    Returns:
        The measurement; ``None`` for any other line, or a ``PERF`` line with a field that is
        not ``key=value`` or an ``ms`` that is not a number.
    """
    match = _LINE.search(line.rstrip("\r\n"))
    if match is None:
        return None
    fields: dict[str, str] = {}
    for part in match.group("fields").split():
        key, separator, value = part.partition("=")
        if not separator or not key:
            return None
        fields[key] = unquote(value)
    ms = fields.pop("ms", None)
    try:
        return PerfLine(match.group("metric"), fields, None if ms is None else float(ms))
    except ValueError:
        return None


def median(values: Sequence[float]) -> float:
    """Give the median: the middle value, or the mean of the two middle values.

    Args:
        values: The sample.

    Returns:
        The median.

    Raises:
        ValueError: If the sample is empty.
    """
    return float(statistics.median(values))


def percentile(values: Sequence[float], p: float) -> float:
    """Give the nearest-rank percentile: the value at rank ``ceil(p * n / 100)`` when sorted.

    Args:
        values: The sample.
        p: The percentile, above 0 and at most 100.

    Returns:
        The smallest value with at least ``p`` percent of the sample at or below it.

    Raises:
        ValueError: If the sample is empty or ``p`` is outside (0, 100].
    """
    if not values:
        raise ValueError("no values")
    if not 0 < p <= 100:
        raise ValueError(f"percentile {p} is not in (0, 100]")
    ordered = sorted(values)
    return ordered[math.ceil(p * len(ordered) / 100) - 1]


def summarize(values: Sequence[float]) -> Summary:
    """Give the count, median, 99th percentile and maximum of a sample.

    Args:
        values: The sample, not empty.

    Returns:
        The statistics.
    """
    return Summary(len(values), median(values), percentile(values, 99), max(values))


# --- the report -------------------------------------------------------------------------------


def _scan_kind(fields: Mapping[str, str]) -> str:
    """Tell a cancelled scan, a scan that changed the library and one that changed nothing.

    Args:
        fields: The fields of a ``scan.total`` line.

    Returns:
        ``cancelled``, ``changed`` or ``unchanged``.
    """
    if fields.get("cancelled") == "1":
        return "cancelled"
    changed = fields.get("added", "0") != "0" or fields.get("updated", "0") != "0"
    return "changed" if changed else "unchanged"


def _group(line: PerfLine) -> str:
    """Name the group of a line within its metric.

    Args:
        line: The line.

    Returns:
        Space-separated ``key=value`` of the grouping fields, ``ok=0`` for a failure.
    """
    if line.metric == "scan.total":
        return "kind=" + _scan_kind(line.fields)
    names = _GROUP_FIELDS.get(line.metric, ())
    parts = [f"{name}={line.fields[name]}" for name in names if name in line.fields]
    if line.fields.get("ok") == "0":
        parts.append("ok=0")
    return " ".join(parts)


def _lookup_prd(fields: Mapping[str, str]) -> str:
    """Tell which PRD §9.3 row a plug-in request measures (R19 addendum).

    Args:
        fields: The fields of a ``lookup.request`` line.

    Returns:
        ``album list`` (``/v1/albums?id=system.all-albums``, whatever its ``limit``: a node
        lists all its folders), ``aggregation first response`` (with ``limit``), ``aggregation
        full completion`` (without), or ``-``. The plain ``/v1/albums`` lists the album nodes and
        the user albums, and the other nodes a part of the albums, years or cities
        (PRD §7.6.1): ``-`` (T217a).
    """
    route = fields.get("route", "")
    album_id = fields.get("id")
    if route == "v1/albums" and album_id == _ALBUM_LIST_ID:
        return "album list"
    if route == "v1/albums" and (album_id is None or album_id in _OTHER_NODE_IDS):
        return "-"
    if route in _AGGREGATIONS:
        return "aggregation first response" if "limit" in fields else "aggregation full completion"
    return "-"


def _prd(line: PerfLine) -> str:
    """Tell which PRD §9.3 row a line measures.

    Args:
        line: The line.

    Returns:
        The row label; ``failed`` for failures and cancelled scans; ``diagnostic`` for the
        metrics that only explain the others.
    """
    if line.fields.get("ok") == "0" or line.fields.get("cancelled") == "1":
        return "failed"
    if line.metric == "lookup.request":
        return _lookup_prd(line.fields)
    labels = {"scan.total": "full scan time", "validity.folder": "validity check"}
    return labels.get(line.metric, "diagnostic")


def report_rows(lines: Iterable[str]) -> list[ReportRow]:
    """Group the ``PERF`` durations of log lines and summarise each group.

    Args:
        lines: ``kodi.log`` lines, of any number of Kodi runs.

    Returns:
        One row per metric and group, sorted by both; events and other lines are skipped.
    """
    groups: dict[tuple[str, str], tuple[str, list[float]]] = {}
    for text in lines:
        line = parse_line(text)
        if line is None or line.ms is None:
            continue
        groups.setdefault((line.metric, _group(line)), (_prd(line), []))[1].append(line.ms)
    rows = []
    for (metric, group), (prd, values) in sorted(groups.items()):
        summary = summarize(values)
        rows.append(ReportRow(metric, group, prd, summary.n, summary.median, summary.maximum))
    return rows


def format_table(headers: Sequence[str], rows: Sequence[Sequence[str]], align: str) -> str:
    """Lay out a text table.

    Args:
        headers: The column titles.
        rows: The cells, as text.
        align: One letter per column: ``l`` left, ``r`` right.

    Returns:
        The lines, columns two spaces apart and as wide as their widest cell, no trailing spaces.
    """
    table = [list(headers)] + [list(row) for row in rows]
    widths = [max(len(row[column]) for row in table) for column in range(len(headers))]
    lines = []
    for row in table:
        cells = [
            cell.ljust(width) if side == "l" else cell.rjust(width)
            for cell, width, side in zip(row, widths, align)
        ]
        lines.append("  ".join(cells).rstrip())
    return "\n".join(lines)


def format_report(rows: Sequence[ReportRow]) -> str:
    """Lay out the report rows.

    Args:
        rows: The rows.

    Returns:
        The table, durations in milliseconds with three decimals.
    """
    if not rows:
        return "no PERF lines found (is Kodi debug logging on? research R19 addendum)"
    cells = [
        (row.metric, row.group, row.prd, str(row.n), f"{row.median:.3f}", f"{row.maximum:.3f}")
        for row in rows
    ]
    headers = ("metric", "group", "prd_9.3", "n", "median_ms", "max_ms")
    return format_table(headers, cells, "lllrrr")


def lookup_table(results: Sequence[_LookupResult]) -> str:
    """Lay out the client round trips of the ``lookup`` command.

    Args:
        results: Per URL: the URL, its round trips in milliseconds, and the item count of the
            last answer.

    Returns:
        The table; credentials in URLs are hidden.
    """
    cells = [
        (mask(url, []), str(len(times)), str(items), f"{median(times):.3f}", f"{max(times):.3f}")
        for url, times, items in results
    ]
    return format_table(("url", "n", "items", "median_ms", "max_ms"), cells, "lrrrr")


# --- the probe --------------------------------------------------------------------------------


def probe_summary(samples: Sequence[float], errors: int) -> ProbeSummary:
    """Summarise the probe's round trips.

    Args:
        samples: The round trips in milliseconds.
        errors: How many probes failed.

    Returns:
        The statistics.
    """
    if not samples:
        return ProbeSummary(0, None, None, errors, False)
    count = len(samples)
    return ProbeSummary(count, percentile(samples, 99), max(samples), errors, count >= MIN_SAMPLES)


def format_probe(summary: ProbeSummary, require_full_minute: bool = True) -> str:
    """Write the probe result.

    Args:
        summary: The statistics.
        require_full_minute: Whether the probe needs :data:`MIN_SAMPLES` samples to be the R19
            metric: true for the idle baseline (``probe``), false for a probe that covered a
            whole scan from ``scan.start`` to ``scan.total`` (``scan``).

    Returns:
        One line, and a warning line when ``require_full_minute`` is true and there are fewer
        than :data:`MIN_SAMPLES` samples.
    """
    every = f"every {INTERVAL_SECONDS * 1000:.0f} ms"
    text = f"GUI probe {PROBE_METHOD} {every}: {summary.samples} samples"
    if summary.p99 is not None and summary.maximum is not None:
        text += f", p99 {summary.p99:.3f} ms, max {summary.maximum:.3f} ms"
    text += f", {summary.errors} errors"
    if require_full_minute and not summary.enough:
        text += f"\nWARNING: fewer than {MIN_SAMPLES} samples; not usable as the R19 metric"
    return text


def next_phase(phase: str, line: str) -> str:
    """Follow a scan through new log lines: the probe window is ``scan.start`` to ``scan.total``.

    Args:
        phase: :data:`WAITING`, :data:`RUNNING` or :data:`DONE`.
        line: A new ``kodi.log`` line.

    Returns:
        The phase after the line.
    """
    parsed = parse_line(line)
    if parsed is None:
        return phase
    if phase == WAITING and parsed.metric == "scan.start":
        return RUNNING
    if phase == RUNNING and parsed.metric == "scan.total":
        return DONE
    return phase


# --- requests and credentials -----------------------------------------------------------------


def mask(text: str, secrets: Sequence[str]) -> str:
    """Hide secrets and the ``user:pass@`` of URLs in text to print.

    Args:
        text: The text.
        secrets: Values to replace with ``<PASSWORD>``; empty ones are ignored.

    Returns:
        The text.
    """
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<PASSWORD>")
    return _USER_INFO.sub(r"\1<CRED>@", text)


def r19_urls(source_root: str, leaf: str) -> list[str]:
    """Build the R19 lookup targets, in the order of the R19 table.

    Args:
        source_root: The measured Source root as an identity key (no credentials, no trailing
            ``/``), such as ``smb://192.0.2.10/perf``.
        leaf: One leaf folder below it, the same way.

    Returns:
        The plug-in URLs.

    Raises:
        ValueError: If a path has credentials in it.
    """
    if _USER_INFO.search(source_root) or _USER_INFO.search(leaf):
        raise ValueError(
            "folder paths are identity keys and have no credentials (constitution III)"
        )
    root, folder = quote(source_root, safe=""), quote(leaf, safe="")
    queries = (
        "albums?id=system.all-albums",
        "albums?id=system.all-media&limit=20",
        "albums?id=system.recently-added&limit=20",
        "albums?id=system.all-media",
        "albums?id=system.recently-added",
        f"folders?path={folder}&limit=20",
        f"folders?path={folder}",
        f"folders?path={root}",
        "lastfolders",
        "dates",
    )
    return [PLUGIN + query for query in queries]


def with_reload(url: str, token: str) -> str:
    """Add a ``reload`` value, so Kodi lists the path again (external-lookup contract).

    Args:
        url: The plug-in URL.
        token: A value not used before.

    Returns:
        The URL with ``reload=<token>``.
    """
    return url + ("&" if "?" in url else "?") + "reload=" + quote(token, safe="")


# --- Kodi's TCP stream ------------------------------------------------------------------------


class AnswerStream:
    """Kodi's TCP JSON-RPC byte stream, read for the answer to one request at a time.

    The stream is JSON objects back to back, without length prefix or separator: answers (with
    the request's ``id``) and notifications (a ``method``, no ``id``). Bytes are decoded as UTF-8
    incrementally, so a character split between two reads is joined. A parse is tried only when
    the text read so far, right-stripped, ends with ``}``: a large answer read in many chunks is
    then parsed about once instead of once per chunk. (An answer read together with the start of
    the next object is therefore found once that object is complete.)
    """

    def __init__(self) -> None:
        """Start with nothing read."""
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._pieces: list[str] = []
        self._may_be_complete = False

    def feed(self, data: bytes, request_id: int) -> dict[str, Any] | None:
        """Add bytes read from the connection and look for the answer.

        Args:
            data: The bytes of one read.
            request_id: The ``id`` of the request waiting for its answer.

        Returns:
            The answer with that ``id``; ``None`` while it is not complete. Notifications and
            answers with other ids before it are dropped; the bytes after it are kept.

        Raises:
            UnicodeDecodeError: If the bytes are not UTF-8.
        """
        text = self._decoder.decode(data)
        self._pieces.append(text)
        stripped = text.rstrip()
        if stripped:
            self._may_be_complete = stripped.endswith("}")
        if not self._may_be_complete:
            return None
        return self._take(request_id)

    def _take(self, request_id: int) -> dict[str, Any] | None:
        """Parse the complete objects read so far, up to the answer with an ``id``.

        Args:
            request_id: The ``id`` of the request.

        Returns:
            The answer; ``None`` if the complete objects do not include it.
        """
        text = "".join(self._pieces)
        position, answer = 0, None
        while answer is None:
            while text[position : position + 1] in (" ", "\t", "\n", "\r"):
                position += 1
            try:
                value, position = _raw_decode(text, position)
            except ValueError:
                break
            if isinstance(value, dict) and value.get("id") == request_id:
                answer = value
        rest = text[position:]
        self._pieces = [rest]
        self._may_be_complete = rest.rstrip().endswith("}")
        return answer


def _parser(environ: Mapping[str, str]) -> argparse.ArgumentParser:
    """Build the command-line parser; connection defaults come from the environment.

    Args:
        environ: The environment.

    Returns:
        The parser. The password has no default, so ``--help`` never shows it. The port has
        none either: :func:`parse_args` fills it in once the transport is known.
    """
    parser = argparse.ArgumentParser(
        prog="measure.py", description="Measure the PictureLib stage-1 performance PoC."
    )
    parser.add_argument(
        "--host", default=environ.get("KODI_HOST", "localhost"), help="env KODI_HOST"
    )
    parser.add_argument(
        "--transport",
        choices=sorted(DEFAULT_PORTS),
        default=environ.get("KODI_TRANSPORT", "http"),
        help="env KODI_TRANSPORT; http: Kodi's web server; tcp: its TCP JSON-RPC (no auth)",
    )
    parser.add_argument("--port", type=int, help="env KODI_PORT; default 8080 (http) or 9090 (tcp)")
    parser.add_argument("--user", default=environ.get("KODI_USER", "kodi"), help="env KODI_USER")
    parser.add_argument("--password", help="prefer env KODI_PASSWORD; never printed")
    commands = parser.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report", help="median and max of each PERF metric")
    report.add_argument("logs", nargs="+", help="kodi.log files")
    lookup = commands.add_parser("lookup", help="client round trip of plug-in paths")
    lookup.add_argument("urls", nargs="*", help="plug-in URLs; default the R19 targets")
    lookup.add_argument("--source-root", help="identity key of the Source root (R19 targets)")
    lookup.add_argument("--leaf", help="identity key of one leaf folder (R19 targets)")
    lookup.add_argument("--repeat", type=int, default=1, help="requests per URL")
    probe = commands.add_parser("probe", help="GUI probe with no scan (idle baseline)")
    probe.add_argument("--seconds", type=float, default=60.0)
    scan = commands.add_parser("scan", help="GUI probe during a scan started by hand")
    scan.add_argument("--log", required=True, help="Kodi's kodi.log, readable from here")
    scan.add_argument("--timeout", type=float, default=7200.0, help="seconds to wait in all")
    return parser


def parse_args(argv: Sequence[str], environ: Mapping[str, str]) -> argparse.Namespace:
    """Read the arguments; the password comes from ``--password`` or ``KODI_PASSWORD``.

    The port is ``--port``, else ``KODI_PORT``, else the transport's default
    (:data:`DEFAULT_PORTS`). The user and the password are not used over ``tcp``.

    Args:
        argv: The arguments.
        environ: The environment.

    Returns:
        The arguments.
    """
    parser = _parser(environ)
    arguments = parser.parse_args(argv)
    if arguments.transport not in DEFAULT_PORTS:
        parser.error(f"KODI_TRANSPORT {arguments.transport!r} is not http or tcp")
    if arguments.port is None:
        arguments.port = int(environ.get("KODI_PORT", DEFAULT_PORTS[arguments.transport]))
    if arguments.password is None:
        arguments.password = environ.get("KODI_PASSWORD")
    targets = arguments.command != "lookup" or arguments.urls
    if not (targets or (arguments.source_root and arguments.leaf)):
        parser.error("lookup needs URLs or both --source-root and --leaf")
    return arguments


def _endpoint(arguments: argparse.Namespace) -> str:
    """Give the JSON-RPC endpoint.

    Args:
        arguments: The arguments.

    Returns:
        ``http://host:port/jsonrpc``, or ``tcp://host:port`` for the TCP transport.
    """
    if arguments.transport == "tcp":
        return f"tcp://{arguments.host}:{arguments.port}"
    return f"http://{arguments.host}:{arguments.port}/jsonrpc"


def describe(arguments: argparse.Namespace) -> str:
    """Name the connection for the output, without the user name or the password.

    Args:
        arguments: The arguments.

    Returns:
        One line; over ``tcp`` (no authentication) without any word about a password.
    """
    if arguments.transport == "tcp":
        return f"Kodi JSON-RPC {_endpoint(arguments)}"
    password = "password set" if arguments.password else "no password"
    return f"Kodi JSON-RPC {_endpoint(arguments)}, {password}"


# --- Kodi over HTTP or TCP --------------------------------------------------------------------


class _Kodi(Protocol):
    """A JSON-RPC connection to Kodi, over either transport."""

    def call(self, method: str, params: Mapping[str, Any]) -> Any:
        """Call one JSON-RPC method.

        Args:
            method: The method.
            params: Its parameters.

        Returns:
            The ``result`` member of the answer.
        """

    def close(self) -> None:
        """Release the connection."""


def _request(request_id: int, method: str, params: Mapping[str, Any]) -> bytes:
    """Encode a JSON-RPC 2.0 request.

    Args:
        request_id: Its ``id``.
        method: The method.
        params: Its parameters.

    Returns:
        The JSON bytes (ASCII, so UTF-8 too).
    """
    body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": dict(params)}
    return json.dumps(body).encode()


def _result(method: str, answer: Mapping[str, Any]) -> Any:
    """Take the result out of a JSON-RPC answer.

    Args:
        method: The method called, for the error message.
        answer: The decoded answer.

    Returns:
        Its ``result`` member.

    Raises:
        ValueError: If Kodi answered with an error.
    """
    if "error" in answer:
        raise ValueError(f"{method}: {answer['error']}")
    return answer["result"]


class _HttpKodi:
    """A JSON-RPC connection to Kodi's web server; every call is its own HTTP request."""

    def __init__(self, arguments: argparse.Namespace, timeout: float) -> None:
        """Prepare the requests.

        Args:
            arguments: The arguments with the connection.
            timeout: Seconds to wait for each answer.
        """
        self._url = _endpoint(arguments)
        self._headers = {"Content-Type": "application/json"}
        if arguments.password is not None:
            secret = f"{arguments.user}:{arguments.password}".encode()
            self._headers["Authorization"] = "Basic " + base64.b64encode(secret).decode("ascii")
        self._timeout = timeout
        self._id = 0

    def call(self, method: str, params: Mapping[str, Any]) -> Any:
        """Call one JSON-RPC method.

        Args:
            method: The method.
            params: Its parameters.

        Returns:
            The ``result`` member of the answer.

        Raises:
            ValueError: If Kodi answers with an error.
        """
        self._id += 1
        request = urllib.request.Request(
            self._url, _request(self._id, method, params), self._headers, method="POST"
        )
        with urllib.request.urlopen(request, timeout=self._timeout) as response:
            answer = json.loads(response.read().decode("utf-8"))
        return _result(method, answer)

    def close(self) -> None:
        """Nothing to release: no connection outlives a call."""


class _TcpKodi:
    """A JSON-RPC connection to Kodi's TCP server (no authentication), one socket for all calls.

    The timeout applies to the connect and to each read of an answer, not to a whole answer: a
    large answer arriving steadily may take longer in all.
    """

    def __init__(self, arguments: argparse.Namespace, timeout: float) -> None:
        """Connect.

        Args:
            arguments: The arguments with the host and port.
            timeout: Seconds to wait for the connection and for each read.

        Raises:
            OSError: If Kodi cannot be reached.
        """
        self._socket = socket.create_connection((arguments.host, arguments.port), timeout)
        self._stream = AnswerStream()
        self._id = 0

    def call(self, method: str, params: Mapping[str, Any]) -> Any:
        """Call one JSON-RPC method and read until its answer arrives.

        Args:
            method: The method.
            params: Its parameters.

        Returns:
            The ``result`` member of the answer.

        Raises:
            ValueError: If Kodi answers with an error.
            ConnectionError: If Kodi closes the connection before answering.
            OSError: If sending fails or a read times out.
        """
        self._id += 1
        self._socket.sendall(_request(self._id, method, params))
        answer = None
        while answer is None:
            data = self._socket.recv(RECV_SIZE)
            if not data:
                raise ConnectionError(f"{method}: Kodi closed the JSON-RPC connection")
            answer = self._stream.feed(data, self._id)
        return _result(method, answer)

    def close(self) -> None:
        """Close the socket."""
        self._socket.close()


def _connect(arguments: argparse.Namespace, timeout: float) -> _Kodi:
    """Open a JSON-RPC connection over the chosen transport.

    Args:
        arguments: The arguments with the transport and the connection.
        timeout: Seconds to wait for each answer (over TCP: for each read).

    Returns:
        The connection; close it when done.

    Raises:
        OSError: If Kodi's TCP server cannot be reached.
    """
    if arguments.transport == "tcp":
        return _TcpKodi(arguments, timeout)
    return _HttpKodi(arguments, timeout)


def _probe_until(kodi: _Kodi, done: Callable[[], bool]) -> tuple[list[float], int]:
    """Send the GUI probe every :data:`INTERVAL_SECONDS` until ``done`` says so.

    ``JSONRPC.Ping`` (answered on Kodi's JSON-RPC server thread) is called first, so a wrong
    password or host fails here instead of filling the sample with errors.

    Args:
        kodi: The connection.
        done: Called before each probe.

    Returns:
        The round trips in milliseconds (failed probes included) and the failure count.
    """
    kodi.call("JSONRPC.Ping", {})
    samples: list[float] = []
    errors = 0
    next_send = time.monotonic()
    while not done():
        time.sleep(max(0.0, next_send - time.monotonic()))
        sent = time.monotonic()
        try:
            kodi.call(PROBE_METHOD, {"booleans": ["true"]})
        except (OSError, ValueError):
            errors += 1
        samples.append((time.monotonic() - sent) * 1000)
        next_send = sent + INTERVAL_SECONDS
    return samples, errors


class _LogTail:
    """New lines of a growing ``kodi.log``, followed through :func:`next_phase`.

    Attributes:
        phase: The scan's phase so far.
        total: The ``scan.total`` line that ended the scan, once seen.
    """

    def __init__(self, file: TextIO) -> None:
        """Start at the end of the file.

        Args:
            file: The open log.
        """
        file.seek(0, os.SEEK_END)
        self._file = file
        self._partial = ""
        self.phase = WAITING
        self.total: PerfLine | None = None

    def poll(self) -> str:
        """Read the lines written since the last call.

        Returns:
            The phase after them.
        """
        for chunk in iter(self._file.readline, ""):
            if not chunk.endswith("\n"):
                self._partial += chunk
                break
            line, self._partial = self._partial + chunk, ""
            before, self.phase = self.phase, next_phase(self.phase, line)
            if before == RUNNING and self.phase == DONE:
                self.total = parse_line(line)
        return self.phase


def _lookup(arguments: argparse.Namespace) -> str:
    """Run the ``lookup`` command.

    Args:
        arguments: The arguments.

    Returns:
        The output.
    """
    urls = arguments.urls or r19_urls(arguments.source_root, arguments.leaf)
    run = int(time.time())
    results: list[_LookupResult] = []
    with contextlib.closing(_connect(arguments, timeout=300.0)) as kodi:
        for number, url in enumerate(urls):
            times, items = [], 0
            for repetition in range(arguments.repeat):
                directory = with_reload(url, f"perf-{run}-{number}-{repetition}")
                start = time.perf_counter()
                params = {"directory": directory, "media": "files"}
                result = kodi.call("Files.GetDirectory", params)
                times.append((time.perf_counter() - start) * 1000)
                items = len(result.get("files") or [])
            results.append((url, times, items))
    return describe(arguments) + "\n" + lookup_table(results)


def _probe(arguments: argparse.Namespace) -> str:
    """Run the ``probe`` command.

    Args:
        arguments: The arguments.

    Returns:
        The output.
    """
    deadline = time.monotonic() + arguments.seconds
    with contextlib.closing(_connect(arguments, 30.0)) as kodi:
        samples, errors = _probe_until(kodi, lambda: time.monotonic() >= deadline)
    return describe(arguments) + "\n" + format_probe(probe_summary(samples, errors))


def _scan(arguments: argparse.Namespace) -> str:
    """Run the ``scan`` command.

    Args:
        arguments: The arguments.

    Returns:
        The output.

    Raises:
        ValueError: If no scan starts before the timeout.
    """
    deadline = time.monotonic() + arguments.timeout
    with open(arguments.log, encoding="utf-8", errors="replace") as file:
        tail = _LogTail(file)
        print("waiting for scan.start: start the scan from the context menu", file=sys.stderr)
        while tail.poll() == WAITING:
            if time.monotonic() >= deadline:
                raise ValueError("no scan.start line before the timeout (debug logging on?)")
            time.sleep(INTERVAL_SECONDS)
        print("scan started; probing until scan.total", file=sys.stderr)
        with contextlib.closing(_connect(arguments, 30.0)) as kodi:
            samples, errors = _probe_until(
                kodi, lambda: tail.poll() == DONE or time.monotonic() >= deadline
            )
    summary = probe_summary(samples, errors)
    text = describe(arguments) + "\n" + format_probe(summary, require_full_minute=False)
    if tail.total is None:
        return text + "\nWARNING: the timeout ended the probe before scan.total"
    if not samples:
        text += "\nWARNING: no probe was sent before scan.total; the scan was too short to measure"
    return text + f"\nscan.total {tail.total.fields} ms={tail.total.ms}"


def _report(arguments: argparse.Namespace) -> str:
    """Run the ``report`` command.

    Args:
        arguments: The arguments.

    Returns:
        The output.
    """
    lines: list[str] = []
    for path in arguments.logs:
        with open(path, encoding="utf-8", errors="replace") as file:
            lines.extend(file)
    return format_report(report_rows(lines))


_COMMANDS: dict[str, Callable[[argparse.Namespace], str]] = {
    "lookup": _lookup,
    "probe": _probe,
    "scan": _scan,
    "report": _report,
}


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Run one command and print its result, the password and URL credentials hidden.

    Args:
        argv: The arguments; ``None`` reads ``sys.argv``.
        environ: The environment; ``None`` reads ``os.environ``.

    Returns:
        0 on success, 1 if Kodi or a file could not be used. A usage error exits with status 2.
    """
    environment = os.environ if environ is None else environ
    arguments = parse_args(sys.argv[1:] if argv is None else argv, environment)
    secrets = [arguments.password or ""]
    try:
        text = _COMMANDS[arguments.command](arguments)
    except (OSError, ValueError) as error:
        print("error: " + mask(str(error), secrets), file=sys.stderr)
        return 1
    print(mask(text, secrets))
    return 0


if __name__ == "__main__":
    sys.exit(main())
