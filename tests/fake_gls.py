"""An in-process GLS: a scripted HTTP server on a loopback port, and a clock that moves only when told to.

The library talks to it over real HTTP through its real sender, so nothing inside the library is
patched. Each request is answered by the next scripted behaviour, or by a callable that sees the
request, and every request is recorded.
"""

from __future__ import annotations

import gc
import json
import secrets
import socket
import sys
import threading
import urllib.parse
import warnings
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Protocol, TypeVar

from lib_gls_api.config import GlsSettings

if TYPE_CHECKING:
    import ssl
    from collections.abc import Generator

__all__ = [
    "ACCEPT",
    "CLIENT_SECRET",
    "PASSWORD",
    "PREFIX",
    "TOKEN_PATH",
    "Behaviour",
    "Cut",
    "FakeClock",
    "FakeServer",
    "Hangup",
    "Recorded",
    "Reply",
    "Silent",
    "Trickle",
    "answer",
    "make_settings",
    "refusal",
    "refusing_port",
    "running_server",
    "token",
    "unclosed_sockets",
]

PREFIX = "/backend/rs"
TOKEN_PATH = "/oauth2/token"
PASSWORD = "Passw0rd-Marker"
CLIENT_SECRET = "Client-Secret-Marker"
ACCEPT = "application/glsVersion1+json, application/json"


class _Closeable(Protocol):
    def close(self) -> None: ...


_C = TypeVar("_C", bound=_Closeable)


@dataclass(frozen=True)
class Reply:
    """An answer; ``close_silently`` then drops the connection without having announced it."""

    status: int = 200
    body: bytes = b"{}"
    headers: dict[str, str] = field(default_factory=dict[str, str])
    close_silently: bool = False


@dataclass(frozen=True)
class Silent:
    """Read the request and never answer (until the server stops)."""


@dataclass(frozen=True)
class Hangup:
    """Read the request and close the connection without answering."""


@dataclass(frozen=True)
class Trickle:
    """Answer with ``status`` and then send the body one byte every ``interval`` seconds."""

    interval: float = 0.05
    length: int = 2000
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True)
class Cut:
    """Announce ``length`` body bytes, send only ``body``, and drop the connection."""

    body: bytes
    length: int
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict[str, str])


Behaviour = Reply | Silent | Trickle | Hangup | Cut
Script = Sequence[Behaviour] | Callable[["Recorded"], Behaviour]


@dataclass(frozen=True)
class Recorded:
    """One request the server received; ``connection`` is the client's port."""

    method: str
    path: str
    query: list[tuple[str, str]]
    headers: dict[str, str]
    body: bytes
    connection: int = 0

    @property
    def json(self) -> Any:
        """The body as JSON."""
        return json.loads(self.body)


def answer(content: object, status: int = 200) -> Reply:
    """Answer with ``content`` as JSON."""
    return Reply(status=status, body=json.dumps(content).encode(), headers={"content-type": "application/glsVersion1+json"})


def refusal(code: str | None, *args: str, status: int = 400, message: str = "refused") -> Reply:
    """Refuse the way GLS does: everything in headers, an empty body."""
    headers = {"message": message, "args": json.dumps(list(args))}
    return Reply(status=status, body=b"", headers=headers if code is None else headers | {"error": code})


def token(value: str = "Token-Marker-1", *, more: dict[str, object] | None = None) -> Reply:
    """Answer a token request."""
    return answer({"access_token": value, "token_type": "Bearer", "expires_in": 3600} | (more or {}))


class _QuietServer(ThreadingHTTPServer):
    """Keeps the traceback of a client that breaks the connection off stderr, which CLI tests read."""

    def handle_error(self, request: socket.socket | tuple[bytes, socket.socket], client_address: Any) -> None:
        """A client that gives up, or refuses the certificate, is part of a test."""
        if not isinstance(sys.exception(), OSError):
            super().handle_error(request, client_address)


class FakeServer:
    """A scripted HTTP server on 127.0.0.1; with ``tls``, an https server."""

    def __init__(self, script: Script, *, port: int = 0, tls: ssl.SSLContext | None = None) -> None:
        self._script: list[Behaviour] | Callable[[Recorded], Behaviour] = script if callable(script) else list(script)
        self.requests: list[Recorded] = []
        self.stopping = threading.Event()
        self._owned: list[_Closeable] = []
        self._lock = threading.Lock()
        self._server = _QuietServer(("127.0.0.1", port), _handler_for(self))
        self._scheme = "http" if tls is None else "https"
        if tls is not None:
            # The handshake belongs to the thread of the connection, so it is not done in accept().
            self._server.socket = tls.wrap_socket(self._server.socket, server_side=True, do_handshake_on_connect=False)
        self._server.daemon_threads = True
        self._server.block_on_close = False
        # A short poll interval makes stop() return in milliseconds instead of half a second.
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)

    @property
    def url(self) -> str:
        """The base URL, such as ``http://127.0.0.1:<port>``."""
        host, port = self._server.server_address[:2]
        return f"{self._scheme}://{host!s}:{port}"

    def next_behaviour(self, request: Recorded) -> Behaviour:
        """Record ``request`` and return how to answer it."""
        with self._lock:
            self.requests.append(request)
            if callable(self._script):
                return self._script(request)
            return self._script.pop(0) if self._script else Reply(status=599, body=b"script exhausted")

    def start(self) -> None:
        """Serve in a background thread."""
        self._thread.start()

    def owns(self, closeable: _C) -> _C:
        """Close ``closeable`` (a transport talking to this server) when the server stops; return it."""
        self._owned.append(closeable)
        return closeable

    def stop(self) -> None:
        """Close what it owns, stop serving and release every handler that is still waiting."""
        for closeable in reversed(self._owned):
            closeable.close()
        self.stopping.set()
        self._server.shutdown()
        self._server.server_close()


class _Handler(BaseHTTPRequestHandler):
    """Answers each request with the fake server's next behaviour."""

    protocol_version = "HTTP/1.1"
    fake: ClassVar[FakeServer]

    def _record(self) -> Recorded:
        parts = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("content-length") or 0)
        return Recorded(
            method=self.command,
            path=parts.path,
            query=urllib.parse.parse_qsl(parts.query, keep_blank_values=True),
            headers={name.lower(): value for name, value in self.headers.items()},
            body=self.rfile.read(length) if length else b"",
            connection=self.client_address[1],
        )

    def serve(self) -> None:
        """Answer one request."""
        behaviour = self.fake.next_behaviour(self._record())
        if isinstance(behaviour, Silent):
            self.fake.stopping.wait(30)
        elif isinstance(behaviour, Hangup):
            self.close_connection = True
        elif isinstance(behaviour, Trickle):
            self._trickle(behaviour)
        elif isinstance(behaviour, Cut):
            self._cut(behaviour)
        else:
            self._reply(behaviour)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Keep the per-request log line off stderr, which CLI tests read."""

    def _reply(self, behaviour: Reply) -> None:
        self.send_response(behaviour.status)
        for name, value in behaviour.headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(behaviour.body)))
        self.end_headers()
        self.wfile.write(behaviour.body)
        # Without a Connection header: the client believes the connection can be used again.
        self.close_connection = self.close_connection or behaviour.close_silently

    def _cut(self, behaviour: Cut) -> None:
        self.send_response(behaviour.status)
        for name, value in behaviour.headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(behaviour.length))
        self.end_headers()
        self.wfile.write(behaviour.body)
        self.wfile.flush()
        self.close_connection = True

    def _trickle(self, behaviour: Trickle) -> None:
        self.send_response(behaviour.status)
        for name, value in behaviour.headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(behaviour.length))
        self.end_headers()
        for _ in range(behaviour.length):
            if self.fake.stopping.wait(behaviour.interval):
                return
            try:
                self.wfile.write(b" ")
                self.wfile.flush()
            except OSError:
                return


def _handler_for(server: FakeServer) -> type[BaseHTTPRequestHandler]:
    # The stdlib dispatches on do_<METHOD> attributes; one method serves every verb.
    verbs = {f"do_{verb}": _Handler.serve for verb in ("GET", "POST", "PUT", "DELETE")}
    return type("Handler", (_Handler,), {"fake": server, **verbs})


@contextmanager
def running_server(script: Script, *, port: int = 0, tls: ssl.SSLContext | None = None) -> Generator[FakeServer]:
    """Run a started server for the ``with`` block and stop it afterwards."""
    server = FakeServer(script, port=port, tls=tls)
    server.start()
    try:
        yield server
    finally:
        server.stop()


def refusing_port() -> int:
    """Return a port nothing listens on, below the range the system hands out by itself."""
    floor = 49152  # the Windows and macOS dynamic range starts here
    if sys.platform.startswith("linux"):
        floor = int(Path("/proc/sys/net/ipv4/ip_local_port_range").read_text(encoding="utf-8").split()[0])
    # At random: tests of other workers and other test runs look for one at the same time.
    for _ in range(100):
        port = 10000 + secrets.randbelow(floor - 10000)
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise RuntimeError("no free port below the dynamic range")


class FakeClock:
    """A clock that moves only when told to, or when the code under test sleeps."""

    def __init__(self, *, on_sleep: Callable[[], None] | None = None) -> None:
        self.elapsed = 0.0
        self.sleeps: list[float] = []
        self._on_sleep = on_sleep

    def monotonic(self) -> float:
        """Seconds since the start."""
        return self.elapsed

    def sleep(self, seconds: float) -> None:
        """Record the sleep and move the clock instead of waiting."""
        self.sleeps.append(seconds)
        self.elapsed += seconds
        if self._on_sleep is not None:
            self._on_sleep()

    def advance(self, seconds: float) -> None:
        """Move the clock without recording a sleep."""
        self.elapsed += seconds


def make_settings(server: FakeServer | str, *, http: dict[str, Any] | None = None, **changes: Any) -> GlsSettings:
    """Return settings that reach ``server`` with HTTP Basic, plus ``changes``.

    Args:
        server: The fake server, or a base URL.
        http: Changes to ``[gls.http]``; the limits are roomy by default.
        **changes: Top-level settings; ``auth="oauth2"`` points the token URL at the server too.

    Returns:
        The settings.
    """
    url = server if isinstance(server, str) else server.url
    base: dict[str, Any] = {
        "base_url": url,
        "path_prefix": PREFIX,
        "auth": "basic",
        "username": "shop",
        "password": PASSWORD,
        "client_id": "shop-client",
        "client_secret": CLIENT_SECRET,
        "token_url": url + TOKEN_PATH,
        "contact_id": "1234567",
        "http": {"request_timeout": 20.0, "token_timeout": 20.0, "max_retries": 2} | (http or {}),
    }
    return GlsSettings.model_validate(base | changes)


def unclosed_sockets(use: Callable[[], None]) -> list[str]:
    """Run ``use``, collect garbage, and return the unclosed-socket warnings it left."""
    gc.collect()  # what earlier tests in this process left behind is not this test's
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        use()
        gc.collect()
    return [str(warning.message) for warning in caught if issubclass(warning.category, ResourceWarning)]
