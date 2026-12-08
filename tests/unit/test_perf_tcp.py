"""Tests for ``tools/perf/measure.py``'s JSON-RPC over Kodi's raw TCP server (port 9090).

Kodi's TCP JSON-RPC is a stream of JSON objects without length prefix or separator; next to the
answers it carries notifications (a ``method``, no ``id``). :class:`measure.AnswerStream` picks
the answer to one request out of that stream; it is tested with literal byte strings. The
transport itself is tested end to end against a real TCP server on ``127.0.0.1`` (stdlib
``socketserver`` in a thread), and the connection options through ``parse_args``.
"""

from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import re
import socket
import socketserver
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

import pytest

from tools.perf import measure

Reply = Callable[[Dict[str, Any]], Optional[List[bytes]]]
"""What the fake Kodi sends for a request: the chunks to send, or ``None`` to hang up."""

PING = b'{"id":1,"jsonrpc":"2.0","result":"pong"}'
NOTIFICATION = (
    b'{"jsonrpc":"2.0","method":"GUI.OnScreensaverActivated",'
    b'"params":{"data":{"shuttingdown":false},"sender":"xbmc"}}'
)
HANGUL_ANSWER = '{"id":7,"jsonrpc":"2.0","result":{"label":"사진"}}'.encode()


# --- picking the answer out of the stream -----------------------------------------------------


def test_one_answer_in_one_chunk_is_returned() -> None:
    """A whole answer in one ``recv()`` is the answer to its request."""
    stream = measure.AnswerStream()

    assert stream.feed(PING, 1) == {"id": 1, "jsonrpc": "2.0", "result": "pong"}


def test_incomplete_answer_gives_nothing_yet() -> None:
    """Half an answer is not an answer: the caller has to read on."""
    stream = measure.AnswerStream()

    assert stream.feed(PING[:20], 1) is None


@pytest.mark.parametrize("split", range(1, len(HANGUL_ANSWER)))
def test_answer_split_anywhere_is_joined(split: int) -> None:
    """Split at any byte, inside ``사`` or ``진`` (3 UTF-8 bytes each) too, it decodes unchanged.

    Args:
        split: The byte offset where the first ``recv()`` ends.
    """
    stream = measure.AnswerStream()

    first = stream.feed(HANGUL_ANSWER[:split], 7)
    second = stream.feed(HANGUL_ANSWER[split:], 7)

    assert first is None
    assert second == {"id": 7, "jsonrpc": "2.0", "result": {"label": "사진"}}


def test_answer_delivered_one_byte_at_a_time_is_joined() -> None:
    """Every byte in its own ``recv()``: only the last one completes the answer."""
    stream = measure.AnswerStream()

    results = [stream.feed(HANGUL_ANSWER[i : i + 1], 7) for i in range(len(HANGUL_ANSWER))]

    assert results[:-1] == [None] * (len(HANGUL_ANSWER) - 1)
    assert results[-1] == {"id": 7, "jsonrpc": "2.0", "result": {"label": "사진"}}


def test_notification_before_the_answer_in_the_same_chunk_is_skipped() -> None:
    """A notification that arrives just before the answer is not taken for it."""
    stream = measure.AnswerStream()

    assert stream.feed(NOTIFICATION + PING, 1) == {"id": 1, "jsonrpc": "2.0", "result": "pong"}


def test_notification_alone_is_not_an_answer() -> None:
    """A whole notification, with no answer after it yet, gives nothing."""
    stream = measure.AnswerStream()

    first = stream.feed(NOTIFICATION, 1)
    second = stream.feed(PING, 1)

    assert first is None
    assert second == {"id": 1, "jsonrpc": "2.0", "result": "pong"}


def test_answer_to_another_request_is_skipped() -> None:
    """A stale answer (say, of a probe that timed out) is not the answer to this request."""
    stream = measure.AnswerStream()
    stale = b'{"id":4,"jsonrpc":"2.0","result":{"true":true}}'

    assert stream.feed(stale + b'{"id":5,"jsonrpc":"2.0","result":"pong"}', 5) == {
        "id": 5,
        "jsonrpc": "2.0",
        "result": "pong",
    }


def test_stale_answer_alone_gives_nothing() -> None:
    """Only an answer with another id has arrived: read on."""
    stream = measure.AnswerStream()

    assert stream.feed(b'{"id":4,"jsonrpc":"2.0","result":"pong"}', 5) is None


def test_answer_followed_by_part_of_a_notification_waits_for_its_end() -> None:
    """Answer 1 with half a notification after it gives nothing until the notification ends.

    The text ends mid-object (not at a ``}``), so it is not parsed yet; the rest of the
    notification completes it and the answer is found.
    """
    stream = measure.AnswerStream()

    first = stream.feed(PING + NOTIFICATION[:30], 1)
    second = stream.feed(NOTIFICATION[30:], 1)

    assert first is None
    assert second == {"id": 1, "jsonrpc": "2.0", "result": "pong"}


def test_unfinished_object_after_the_answer_is_kept_for_the_next_request() -> None:
    """Answer 1, then a notification cut right after an inner ``}``; its rest comes with answer 2.

    The first read ends at a ``}``, so it is parsed: answer 1 is found and the unfinished
    notification stays in the buffer. Dropping it would leave the next read starting
    mid-object, and answer 2 would never be found.
    """
    stream = measure.AnswerStream()
    answer_2 = b'{"id":2,"jsonrpc":"2.0","result":"OK"}'
    cut = NOTIFICATION.index(b"false}") + len(b"false}")

    first = stream.feed(PING + NOTIFICATION[:cut], 1)
    second = stream.feed(NOTIFICATION[cut:] + answer_2, 2)

    assert first == {"id": 1, "jsonrpc": "2.0", "result": "pong"}
    assert second == {"id": 2, "jsonrpc": "2.0", "result": "OK"}


def test_whitespace_between_and_after_objects_is_allowed() -> None:
    """Line ends around the objects (as a pretty-printing server would send) change nothing."""
    stream = measure.AnswerStream()

    assert stream.feed(NOTIFICATION + b"\r\n " + PING + b"\n", 1) == {
        "id": 1,
        "jsonrpc": "2.0",
        "result": "pong",
    }


def test_error_answer_is_returned_like_any_answer() -> None:
    """An ``error`` answer with our id is the answer; raising is the caller's part."""
    stream = measure.AnswerStream()
    error = b'{"error":{"code":-32601,"message":"Method not found."},"id":3,"jsonrpc":"2.0"}'

    assert stream.feed(error, 3) == {
        "error": {"code": -32601, "message": "Method not found."},
        "id": 3,
        "jsonrpc": "2.0",
    }


def test_large_answer_in_small_chunks_is_parsed_without_retrying_every_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5,000 labels in 7-byte chunks (about 15,000 reads): at most two parse attempts.

    A parse is tried only when the text read so far ends with ``}``; in this answer that is
    the last two bytes (``}}``), so at most one early attempt fails and one succeeds. Trying on
    every chunk would make thousands of attempts on an ever longer text (quadratic).

    Args:
        monkeypatch: Wraps the module's JSON decoder to count its calls.
    """
    labels = ",".join(f'"사진-{number:04d}"' for number in range(5000))
    data = ('{"id":9,"jsonrpc":"2.0","result":{"files":[' + labels + "]}}").encode()
    calls = []
    real: Callable[[str, int], tuple[Any, int]] = measure._raw_decode

    def counting(text: str, index: int) -> tuple[Any, int]:
        """Count a call and decode with the real decoder.

        Args:
            text: The text.
            index: Where the object starts.

        Returns:
            The real decoder's result.
        """
        calls.append(index)
        return real(text, index)

    monkeypatch.setattr(measure, "_raw_decode", counting)
    stream = measure.AnswerStream()

    results = [stream.feed(data[i : i + 7], 9) for i in range(0, len(data), 7)]

    answer = results[-1]
    assert answer is not None
    assert results[:-1] == [None] * (len(results) - 1)
    files = answer["result"]["files"]
    assert (len(files), files[0], files[-1]) == (5000, "사진-0000", "사진-4999")
    assert 1 <= len(calls) <= 2


# --- the connection options -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "environ", "transport", "port"),
    [
        (["probe"], {}, "http", 8080),
        (["probe"], {"KODI_TRANSPORT": "tcp"}, "tcp", 9090),
        (["probe"], {"KODI_TRANSPORT": "http"}, "http", 8080),
        (["--transport", "tcp", "probe"], {}, "tcp", 9090),
        (["--transport", "http", "probe"], {"KODI_TRANSPORT": "tcp"}, "http", 8080),
        (["--transport", "tcp", "probe"], {"KODI_TRANSPORT": "http"}, "tcp", 9090),
        (["probe"], {"KODI_TRANSPORT": "tcp", "KODI_PORT": "9191"}, "tcp", 9191),
        (["probe"], {"KODI_PORT": "8181"}, "http", 8181),
        (["--port", "9999", "probe"], {"KODI_TRANSPORT": "tcp", "KODI_PORT": "9191"}, "tcp", 9999),
        (["--port", "8888", "probe"], {}, "http", 8888),
    ],
)
def test_transport_and_its_default_port(
    argv: list[str], environ: dict[str, str], transport: str, port: int
) -> None:
    """``--transport`` beats ``KODI_TRANSPORT`` (default http); the port follows the transport.

    ``--port`` beats ``KODI_PORT``, which beats the transport's default: 8080 for Kodi's web
    server, 9090 for its TCP JSON-RPC server.

    Args:
        argv: The arguments.
        environ: The environment.
        transport: The expected transport.
        port: The expected port.
    """
    arguments = measure.parse_args(argv, environ)

    assert (arguments.transport, arguments.port) == (transport, port)


@pytest.mark.parametrize(
    ("argv", "environ"),
    [(["probe"], {"KODI_TRANSPORT": "udp"}), (["probe"], {"KODI_TRANSPORT": "TCP"})],
)
def test_unknown_transport_in_the_environment_is_a_usage_error(
    argv: list[str], environ: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A ``KODI_TRANSPORT`` other than ``http`` or ``tcp`` exits with status 2 and says why.

    Args:
        argv: The arguments.
        environ: The environment.
        capsys: Captures the usage message.
    """
    with pytest.raises(SystemExit) as exit_info:
        measure.parse_args(argv, environ)

    assert exit_info.value.code == 2
    assert "KODI_TRANSPORT" in capsys.readouterr().err


def test_tcp_description_names_the_endpoint_without_any_password_text() -> None:
    """Kodi's TCP server has no authentication: no password, and no word about one."""
    environ = {"KODI_TRANSPORT": "tcp", "KODI_USER": "me", "KODI_PASSWORD": "s3cret-xyz"}

    text = measure.describe(measure.parse_args(["--host", "kodi-host", "probe"], environ))

    assert text == "Kodi JSON-RPC tcp://kodi-host:9090"


def test_http_description_is_unchanged_when_tcp_is_in_the_environment_but_http_chosen() -> None:
    """``--transport http`` over ``KODI_TRANSPORT=tcp``: web server URL, password set, hidden."""
    environ = {"KODI_TRANSPORT": "tcp", "KODI_PASSWORD": "s3cret-xyz"}

    text = measure.describe(measure.parse_args(["--transport", "http", "probe"], environ))

    assert text == "Kodi JSON-RPC http://localhost:8080/jsonrpc, password set"


# --- a real TCP server standing in for Kodi's ------------------------------------------------


class _FakeKodiTcp:
    """A TCP server on ``127.0.0.1`` that answers JSON-RPC requests the way a script says.

    Each request (one JSON object; the client waits for its answer before the next) is
    recorded and given to ``reply``; its chunks are sent ``gap`` seconds apart, so the client
    reads them one by one.

    Attributes:
        requests: The requests received, decoded, in order.
        connections: How many connections were accepted.
        client_closed: Set when the client closed a connection.
    """

    def __init__(self, reply: Reply, gap: float) -> None:
        """Start serving in a thread.

        Args:
            reply: Gives the chunks for each request.
            gap: Seconds to wait after each chunk.
        """
        self.requests: list[dict[str, Any]] = []
        self.connections = 0
        self.client_closed = threading.Event()
        fake = self

        class Handler(socketserver.BaseRequestHandler):
            """Serves one connection."""

            def handle(self) -> None:
                """Read requests until the client hangs up or ``reply`` says to."""
                fake.connections += 1
                fake._serve(self.request, reply, gap)

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever)
        self._thread.start()

    @property
    def port(self) -> int:
        """The port it listens on.

        Returns:
            The port.
        """
        return int(self._server.server_address[1])

    def _serve(self, connection: socket.socket, reply: Reply, gap: float) -> None:
        """Answer the requests of one connection.

        Args:
            connection: The accepted connection.
            reply: Gives the chunks for each request.
            gap: Seconds to wait after each chunk.
        """
        connection.settimeout(10.0)
        buffer = b""
        while True:
            data = connection.recv(65536)
            if not data:
                self.client_closed.set()
                return
            buffer += data
            try:
                request = json.loads(buffer.decode("utf-8"))
            except ValueError:
                continue
            buffer = b""
            self.requests.append(request)
            chunks = reply(request)
            if chunks is None:
                return
            for chunk in chunks:
                connection.sendall(chunk)
                time.sleep(gap)

    def stop(self) -> None:
        """Stop serving and close the listening socket and every connection thread."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()


@pytest.fixture
def fake_kodi() -> Iterator[Callable[..., _FakeKodiTcp]]:
    """Start fake Kodi TCP servers for a test; all are stopped after it.

    Yields:
        ``start(reply, gap=0.0)``, which starts one and returns it.
    """
    servers: list[_FakeKodiTcp] = []

    def start(reply: Reply, gap: float = 0.0) -> _FakeKodiTcp:
        """Start one server.

        Args:
            reply: Gives the chunks for each request.
            gap: Seconds to wait after each chunk.

        Returns:
            The running server.
        """
        servers.append(_FakeKodiTcp(reply, gap))
        return servers[-1]

    yield start
    for server in servers:
        server.stop()


def _answer(request: dict[str, Any], result: Any) -> bytes:
    """Encode Kodi's answer to a request, compact as Kodi writes it.

    Args:
        request: The request.
        result: The ``result`` member.

    Returns:
        The UTF-8 JSON bytes.
    """
    body = {"id": request["id"], "jsonrpc": "2.0", "result": result}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _pong(request: dict[str, Any]) -> list[bytes]:
    """Answer any request with ``"pong"``.

    Args:
        request: The request.

    Returns:
        One chunk.
    """
    return [_answer(request, "pong")]


def _tcp(port: int) -> argparse.Namespace:
    """Give the arguments for the TCP transport to ``127.0.0.1``.

    Args:
        port: The server's port.

    Returns:
        The parsed arguments.
    """
    argv = ["--transport", "tcp", "--host", "127.0.0.1", "--port", str(port), "probe"]
    return measure.parse_args(argv, {})


def _closed_port() -> int:
    """Find a port on ``127.0.0.1`` with nothing listening: bind one, then close it.

    Returns:
        The port.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


# --- calls over TCP ---------------------------------------------------------------------------


def test_tcp_call_sends_the_request_and_returns_the_result(
    fake_kodi: Callable[..., _FakeKodiTcp],
) -> None:
    """``JSONRPC.Ping`` goes out as one JSON-RPC 2.0 object; the answer's ``result`` comes back.

    Args:
        fake_kodi: Starts the fake Kodi.
    """
    server = fake_kodi(_pong)

    with contextlib.closing(measure._connect(_tcp(server.port), 5.0)) as kodi:
        result = kodi.call("JSONRPC.Ping", {})

    assert result == "pong"
    assert server.requests == [{"id": 1, "jsonrpc": "2.0", "method": "JSONRPC.Ping", "params": {}}]


def test_tcp_hangul_round_trips_with_the_answer_split_inside_a_character(
    fake_kodi: Callable[..., _FakeKodiTcp],
) -> None:
    """A Hangul path reaches Kodi intact; a Hangul label split mid-character reads back intact.

    Args:
        fake_kodi: Starts the fake Kodi.
    """

    def reply(request: dict[str, Any]) -> list[bytes]:
        """Answer with a Hangul label, cut after the first byte of ``모``.

        Args:
            request: The request.

        Returns:
            Two chunks.
        """
        data = _answer(request, {"files": [{"label": "사진 모음"}]})
        cut = data.index("모".encode()) + 1
        return [data[:cut], data[cut:]]

    server = fake_kodi(reply, gap=0.05)
    directory = "plugin://script.picturelib/v1/folders?path=/사진/모음"

    with contextlib.closing(measure._connect(_tcp(server.port), 5.0)) as kodi:
        result = kodi.call("Files.GetDirectory", {"directory": directory})

    assert result == {"files": [{"label": "사진 모음"}]}
    assert server.requests[0]["params"] == {"directory": directory}


def test_tcp_skips_notifications_and_stale_answers(
    fake_kodi: Callable[..., _FakeKodiTcp],
) -> None:
    """A notification and an answer with another id arrive first; the answer to ours is used.

    Args:
        fake_kodi: Starts the fake Kodi.
    """

    def reply(request: dict[str, Any]) -> list[bytes]:
        """Send a notification, a stale answer, then the answer.

        Args:
            request: The request.

        Returns:
            Three chunks.
        """
        stale = b'{"id":99,"jsonrpc":"2.0","result":"stale"}'
        return [NOTIFICATION, stale, _answer(request, {"true": True})]

    server = fake_kodi(reply, gap=0.02)

    with contextlib.closing(measure._connect(_tcp(server.port), 5.0)) as kodi:
        result = kodi.call("XBMC.GetInfoBooleans", {"booleans": ["true"]})

    assert result == {"true": True}


def test_tcp_calls_share_one_connection_with_rising_ids(
    fake_kodi: Callable[..., _FakeKodiTcp],
) -> None:
    """Three calls: one connection, ids 1, 2, 3.

    Args:
        fake_kodi: Starts the fake Kodi.
    """
    server = fake_kodi(_pong)

    with contextlib.closing(measure._connect(_tcp(server.port), 5.0)) as kodi:
        for _ in range(3):
            kodi.call("JSONRPC.Ping", {})

    assert server.connections == 1
    assert [request["id"] for request in server.requests] == [1, 2, 3]


def test_tcp_error_answer_raises_value_error(fake_kodi: Callable[..., _FakeKodiTcp]) -> None:
    """Kodi's ``error`` member becomes a ``ValueError`` naming the method and the message.

    Args:
        fake_kodi: Starts the fake Kodi.
    """

    def reply(request: dict[str, Any]) -> list[bytes]:
        """Answer with a JSON-RPC error.

        Args:
            request: The request.

        Returns:
            One chunk.
        """
        error = {"code": -32601, "message": "Method not found."}
        return [json.dumps({"error": error, "id": request["id"], "jsonrpc": "2.0"}).encode()]

    server = fake_kodi(reply)

    connection = contextlib.closing(measure._connect(_tcp(server.port), 5.0))
    with connection as kodi, pytest.raises(ValueError, match=r"No\.Such: .*Method not found"):
        kodi.call("No.Such", {})


def test_tcp_server_hanging_up_raises_os_error(fake_kodi: Callable[..., _FakeKodiTcp]) -> None:
    """Kodi closing the connection before answering is an ``OSError``, not a hang.

    Args:
        fake_kodi: Starts the fake Kodi.
    """
    server = fake_kodi(lambda request: None)
    connection = contextlib.closing(measure._connect(_tcp(server.port), 5.0))

    with connection as kodi, pytest.raises(OSError):
        kodi.call("JSONRPC.Ping", {})


def test_tcp_connection_refused_raises_os_error() -> None:
    """Nothing listening on the port (Kodi not running) is an ``OSError``."""
    port = _closed_port()

    with pytest.raises(OSError), contextlib.closing(measure._connect(_tcp(port), 2.0)) as kodi:
        kodi.call("JSONRPC.Ping", {})


def test_tcp_silent_server_times_out_with_os_error(fake_kodi: Callable[..., _FakeKodiTcp]) -> None:
    """No answer within the timeout of one read is an ``OSError`` (socket timeout).

    Args:
        fake_kodi: Starts the fake Kodi.
    """
    server = fake_kodi(lambda request: [])
    started = time.monotonic()
    connection = contextlib.closing(measure._connect(_tcp(server.port), 0.3))

    with connection as kodi, pytest.raises(OSError):
        kodi.call("JSONRPC.Ping", {})

    assert time.monotonic() - started < 5.0


def test_tcp_timeout_applies_to_each_read_not_to_the_whole_answer(
    fake_kodi: Callable[..., _FakeKodiTcp],
) -> None:
    """Six chunks 0.15 s apart (about 0.75 s) with a 0.5 s timeout: each read is in time.

    Args:
        fake_kodi: Starts the fake Kodi.
    """

    def reply(request: dict[str, Any]) -> list[bytes]:
        """Send the answer in six pieces.

        Args:
            request: The request.

        Returns:
            Six chunks.
        """
        data = _answer(request, "slow but steady")
        size = len(data) // 6 + 1
        return [data[i : i + size] for i in range(0, len(data), size)]

    server = fake_kodi(reply, gap=0.15)
    started = time.monotonic()

    with contextlib.closing(measure._connect(_tcp(server.port), 0.5)) as kodi:
        result = kodi.call("JSONRPC.Ping", {})

    assert result == "slow but steady"
    assert time.monotonic() - started > 0.5


def test_tcp_close_ends_the_connection(fake_kodi: Callable[..., _FakeKodiTcp]) -> None:
    """After ``close`` the server sees the client hang up.

    Args:
        fake_kodi: Starts the fake Kodi.
    """
    server = fake_kodi(_pong)
    kodi = measure._connect(_tcp(server.port), 5.0)
    kodi.call("JSONRPC.Ping", {})

    kodi.close()

    assert server.client_closed.wait(5.0)


# --- the commands over TCP --------------------------------------------------------------------


def test_probe_command_over_tcp(
    fake_kodi: Callable[..., _FakeKodiTcp], capsys: pytest.CaptureFixture[str]
) -> None:
    """``probe``: a ping, then GUI probes, on one connection that is closed at the end.

    The password in the environment is neither used nor printed.

    Args:
        fake_kodi: Starts the fake Kodi.
        capsys: Captures the tool's output.
    """
    server = fake_kodi(_pong)
    argv = ["--host", "127.0.0.1", "--port", str(server.port), "probe", "--seconds", "0.25"]
    environ = {"KODI_TRANSPORT": "tcp", "KODI_PASSWORD": "s3cret-xyz"}

    status = measure.main(argv, environ)

    out = capsys.readouterr().out
    methods = [request["method"] for request in server.requests]
    assert status == 0
    assert out.splitlines()[0] == f"Kodi JSON-RPC tcp://127.0.0.1:{server.port}"
    assert ", 0 errors" in out
    assert "s3cret-xyz" not in out and "PASSWORD" not in out
    assert methods[0] == "JSONRPC.Ping"
    assert len(methods) >= 3
    assert set(methods[1:]) == {"XBMC.GetInfoBooleans"}
    assert server.requests[1]["params"] == {"booleans": ["true"]}
    assert server.connections == 1
    assert server.client_closed.wait(5.0)


def test_probe_over_tcp_counts_failures_after_kodi_hangs_up(
    fake_kodi: Callable[..., _FakeKodiTcp], capsys: pytest.CaptureFixture[str]
) -> None:
    """Kodi answers the ping, then closes: every probe after it is counted as an error.

    Args:
        fake_kodi: Starts the fake Kodi.
        capsys: Captures the tool's output.
    """
    server = fake_kodi(lambda request: _pong(request) if request["id"] == 1 else None)
    argv = ["--transport", "tcp", "--port", str(server.port), "probe", "--seconds", "0.25"]

    status = measure.main(["--host", "127.0.0.1", *argv], {})

    out = capsys.readouterr().out
    counts = re.search(r": (\d+) samples, .* (\d+) errors", out)
    assert status == 0
    assert counts is not None
    assert int(counts.group(1)) >= 2
    assert counts.group(1) == counts.group(2)


def test_lookup_command_over_tcp(
    fake_kodi: Callable[..., _FakeKodiTcp], capsys: pytest.CaptureFixture[str]
) -> None:
    """``lookup`` lists a path twice with fresh ``reload`` values and counts its items.

    Args:
        fake_kodi: Starts the fake Kodi.
        capsys: Captures the tool's output.
    """
    files = [{"file": f"/m/{name}.jpg", "filetype": "file", "label": name} for name in "abc"]
    server = fake_kodi(lambda request: [_answer(request, {"files": files, "limits": {}})])
    url = "plugin://script.picturelib/v1/dates"
    argv = ["--transport", "tcp", "--host", "127.0.0.1", "--port", str(server.port)]

    status = measure.main([*argv, "lookup", url, "--repeat", "2"], {})

    lines = capsys.readouterr().out.splitlines()
    directories = [request["params"]["directory"] for request in server.requests]
    assert status == 0
    assert lines[0] == f"Kodi JSON-RPC tcp://127.0.0.1:{server.port}"
    assert lines[2].split()[:3] == [url, "2", "3"]
    assert [request["method"] for request in server.requests] == ["Files.GetDirectory"] * 2
    assert all(re.fullmatch(re.escape(url) + r"\?reload=perf-\d+-0-[01]", d) for d in directories)
    assert directories[0] != directories[1]
    assert server.connections == 1
    assert server.client_closed.wait(5.0)


LOG_PREFIX = "2026-11-10 20:00:00.001 T:1001    debug <general>: [script.picturelib] PERF "


def _append_line(log: Path, line: str) -> None:
    """Append one ``PERF`` line to a log, as Kodi writes it while the tool reads.

    Args:
        log: The log file.
        line: The part after ``PERF ``.
    """
    with log.open("a", encoding="utf-8") as file:
        file.write(LOG_PREFIX + line + "\n")


def test_scan_command_over_tcp(
    fake_kodi: Callable[..., _FakeKodiTcp], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``scan``: probes over one connection from ``scan.start`` to ``scan.total``, then closes it.

    Args:
        fake_kodi: Starts the fake Kodi.
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    server = fake_kodi(_pong)
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")
    total = "scan.total folders=1 pictures=1 added=1 updated=0 excluded=0 failed=0 cancelled=0"
    timers = [
        threading.Timer(0.3, _append_line, (log, "scan.start targets=1")),
        threading.Timer(0.8, _append_line, (log, total + " ms=1234.5")),
    ]
    argv = ["--transport", "tcp", "--host", "127.0.0.1", "--port", str(server.port)]
    for timer in timers:
        timer.start()
    try:
        status = measure.main([*argv, "scan", "--log", str(log), "--timeout", "10"], {})
    finally:
        for timer in timers:
            timer.cancel()
            timer.join()

    lines = capsys.readouterr().out.splitlines()
    methods = [request["method"] for request in server.requests]
    assert status == 0
    assert lines[0] == f"Kodi JSON-RPC tcp://127.0.0.1:{server.port}"
    assert lines[-1].startswith("scan.total ") and lines[-1].endswith(" ms=1234.5")
    assert methods[0] == "JSONRPC.Ping"
    assert set(methods[1:]) == {"XBMC.GetInfoBooleans"}
    assert server.connections == 1
    assert server.client_closed.wait(5.0)


def _run_scan(port: int, log: Path, timed_lines: list[tuple[float, str]], timeout: float) -> None:
    """Run ``scan`` while timers append ``PERF`` lines to the log; it must exit with status 0.

    Args:
        port: The fake Kodi's port.
        log: The log file, already created.
        timed_lines: Seconds after the start and the line (the part after ``PERF ``).
        timeout: The ``--timeout`` value in seconds.
    """
    timers = [threading.Timer(delay, _append_line, (log, line)) for delay, line in timed_lines]
    argv = ["--transport", "tcp", "--host", "127.0.0.1", "--port", str(port), "scan"]
    for timer in timers:
        timer.start()
    try:
        status = measure.main([*argv, "--log", str(log), "--timeout", str(timeout)], {})
    finally:
        for timer in timers:
            timer.cancel()
            timer.join()
    assert status == 0


def test_scan_that_reaches_scan_total_has_no_warning_however_few_samples(
    fake_kodi: Callable[..., _FakeKodiTcp], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A 0.5 s scan gives about 5 samples; the probe covered all of it, so nothing is warned.

    Args:
        fake_kodi: Starts the fake Kodi.
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    server = fake_kodi(_pong)
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")
    total = "scan.total folders=1 pictures=1 added=1 updated=0 excluded=0 failed=0 cancelled=0"

    _run_scan(server.port, log, [(0.2, "scan.start targets=1"), (0.7, total + " ms=500.0")], 10)

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3
    assert lines[1].startswith("GUI probe XBMC.GetInfoBooleans")
    assert lines[2].startswith("scan.total ") and lines[2].endswith(" ms=500.0")
    assert not any("WARNING" in line for line in lines)


def test_scan_ended_by_the_timeout_gives_only_the_timeout_warning(
    fake_kodi: Callable[..., _FakeKodiTcp], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No ``scan.total`` before the timeout: one warning line, the timeout one, after the probe.

    Args:
        fake_kodi: Starts the fake Kodi.
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    server = fake_kodi(_pong)
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")

    _run_scan(server.port, log, [(0.2, "scan.start targets=1")], 1.5)

    lines = capsys.readouterr().out.splitlines()
    warnings = [line for line in lines if "WARNING" in line]
    assert lines[1].startswith("GUI probe XBMC.GetInfoBooleans")
    assert warnings == ["WARNING: the timeout ended the probe before scan.total"]
    assert lines[-1] == warnings[0]


def _pong_appending_on(method: str, log: Path, line: str) -> Reply:
    """Answer every request with ``"pong"``; the first ``method`` request appends a line first.

    The line is in the log before the tool reads that answer, so the tool's next look at the log
    sees it: a fixed point of the scan, independent of timing.

    Args:
        method: The JSON-RPC method whose first request appends the line.
        log: The log file.
        line: The part after ``PERF ``.

    Returns:
        The reply for :class:`_FakeKodiTcp`.
    """
    appended = threading.Event()

    def reply(request: dict[str, Any]) -> list[bytes]:
        """Append the line on the first ``method`` request, then answer ``"pong"``.

        Args:
            request: The request.

        Returns:
            One chunk.
        """
        if request["method"] == method and not appended.is_set():
            appended.set()
            _append_line(log, line)
        return _pong(request)

    return reply


def test_scan_too_short_for_one_probe_warns_once(
    fake_kodi: Callable[..., _FakeKodiTcp], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``scan.total`` is in the log by the time Kodi answers the ping: 0 samples, one warning.

    The ``scan.total`` line has a Hangul field, which reaches the output intact.

    Args:
        fake_kodi: Starts the fake Kodi.
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")
    total = "scan.total folders=1 pictures=0 added=0 updated=0 cancelled=0 root=사진 ms=40.0"
    server = fake_kodi(_pong_appending_on("JSONRPC.Ping", log, total))

    _run_scan(server.port, log, [(0.2, "scan.start targets=1")], 10)

    lines = capsys.readouterr().out.splitlines()
    warnings = [line for line in lines if "WARNING" in line]
    assert [request["method"] for request in server.requests] == ["JSONRPC.Ping"]
    assert lines[1].startswith("GUI probe XBMC.GetInfoBooleans") and ": 0 samples," in lines[1]
    assert warnings == [
        "WARNING: no probe was sent before scan.total; the scan was too short to measure"
    ]
    assert lines[-1].startswith("scan.total ") and lines[-1].endswith(" ms=40.0")
    assert "'root': '사진'" in lines[-1]


def test_scan_with_one_sample_before_scan_total_has_no_warning(
    fake_kodi: Callable[..., _FakeKodiTcp], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``scan.total`` arrives while the first probe is answered: 1 sample is enough, no warning.

    Args:
        fake_kodi: Starts the fake Kodi.
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")
    total = "scan.total folders=1 pictures=1 added=1 updated=0 cancelled=0 ms=90.0"
    server = fake_kodi(_pong_appending_on(measure.PROBE_METHOD, log, total))

    _run_scan(server.port, log, [(0.2, "scan.start targets=1")], 10)

    lines = capsys.readouterr().out.splitlines()
    assert [request["method"] for request in server.requests] == [
        "JSONRPC.Ping",
        "XBMC.GetInfoBooleans",
    ]
    assert len(lines) == 3
    assert ": 1 samples," in lines[1]
    assert lines[2].startswith("scan.total ") and lines[2].endswith(" ms=90.0")


def test_scan_ended_by_the_timeout_before_any_probe_gives_only_the_timeout_warning(
    fake_kodi: Callable[..., _FakeKodiTcp], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The ping is answered after the whole timeout: 0 samples, yet only the timeout warning.

    The ping reaches the fake after the tool started, so answering it ``timeout`` seconds later
    is past the tool's deadline whatever the scheduling.

    Args:
        fake_kodi: Starts the fake Kodi.
        tmp_path: pytest's per-test directory.
        capsys: Captures the tool's output.
    """
    timeout = 0.6

    def slow_pong(request: dict[str, Any]) -> list[bytes]:
        """Answer ``"pong"`` after the tool's whole timeout.

        Args:
            request: The request.

        Returns:
            One chunk.
        """
        time.sleep(timeout)
        return _pong(request)

    server = fake_kodi(slow_pong)
    log = tmp_path / "kodi.log"
    log.write_text("", encoding="utf-8")

    _run_scan(server.port, log, [(0.1, "scan.start targets=1")], timeout)

    lines = capsys.readouterr().out.splitlines()
    warnings = [line for line in lines if "WARNING" in line]
    assert [request["method"] for request in server.requests] == ["JSONRPC.Ping"]
    assert ": 0 samples," in lines[1]
    assert warnings == ["WARNING: the timeout ended the probe before scan.total"]
    assert lines[-1] == warnings[0]


def test_probe_command_with_fewer_than_600_samples_warns(
    fake_kodi: Callable[..., _FakeKodiTcp], capsys: pytest.CaptureFixture[str]
) -> None:
    """The idle baseline still needs a full minute: a 0.25 s ``probe`` warns about its count.

    Args:
        fake_kodi: Starts the fake Kodi.
        capsys: Captures the tool's output.
    """
    server = fake_kodi(_pong)
    argv = ["--transport", "tcp", "--host", "127.0.0.1", "--port", str(server.port)]

    status = measure.main([*argv, "probe", "--seconds", "0.25"], {})

    lines = capsys.readouterr().out.splitlines()
    assert status == 0
    assert lines[-1] == "WARNING: fewer than 600 samples; not usable as the R19 metric"


def test_command_over_tcp_to_a_closed_port_is_an_error_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Kodi not listening: exit status 1 and one ``error:`` line, no traceback.

    Args:
        capsys: Captures the tool's output.
    """
    argv = ["--transport", "tcp", "--host", "127.0.0.1", "--port", str(_closed_port())]

    status = measure.main([*argv, "probe", "--seconds", "0.1"], {})

    assert status == 1
    assert capsys.readouterr().err.startswith("error: ")


# --- the web server transport still works -----------------------------------------------------


class _JsonRpcHttpHandler(http.server.BaseHTTPRequestHandler):
    """Kodi's web server for one test: answers ``POST /jsonrpc`` with ``"pong"``."""

    seen: list[tuple[str, str, dict[str, Any]]] = []

    def do_POST(self) -> None:
        """Record path, ``Authorization`` and body; answer with ``"pong"``."""
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((self.path, self.headers.get("Authorization", ""), request))
        body = _answer(request, "pong")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output quiet.

        Args:
            format: The message format.
            *args: Its values.
        """


def test_http_transport_posts_to_the_web_server_with_basic_auth() -> None:
    """``--transport http`` (the default): ``POST /jsonrpc`` with the user and password."""
    seen: list[tuple[str, str, dict[str, Any]]] = []
    handler = type("Handler", (_JsonRpcHttpHandler,), {"seen": seen})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    argv = ["--host", "127.0.0.1", "--port", str(server.server_address[1]), "probe"]
    try:
        arguments = measure.parse_args(argv, {"KODI_USER": "kodi", "KODI_PASSWORD": "pw"})
        with contextlib.closing(measure._connect(arguments, 5.0)) as kodi:
            result = kodi.call("JSONRPC.Ping", {})
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

    assert result == "pong"
    assert seen == [
        (
            "/jsonrpc",
            "Basic a29kaTpwdw==",  # base64 of "kodi:pw"
            {"id": 1, "jsonrpc": "2.0", "method": "JSONRPC.Ping", "params": {}},
        )
    ]
