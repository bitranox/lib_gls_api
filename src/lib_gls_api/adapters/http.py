"""One HTTP exchange under a hard deadline, over httpx2.

A failure says whether the request can have reached the server, because a write must not be sent
again when it can. Only three httpx2 errors prove that it did not: the connection failed, it timed
out while connecting, or no pooled connection was free.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
import threading
from typing import TYPE_CHECKING, BinaryIO, Protocol, TypeVar, cast

import httpx2

from ..application.operations import ExchangeFailedError, FailureKind, RawResponse, SpooledResponse
from ..domain.errors import SendState
from .deadline import call_with_deadline

if TYPE_CHECKING:
    import ssl
    from collections.abc import Iterator
    from pathlib import Path

    from ..application.operations import ExchangeLimits, HttpRequest

__all__ = ["HttpxSender", "ssl_context"]

#: What is kept of the body of an answer that is not a success.
_KEPT_ERROR_BYTES = 4096

_NOT_SENT = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout)


def ssl_context(ca_file: Path | None) -> ssl.SSLContext:
    """Return the system's certificate checks, plus the authority in ``ca_file``.

    Args:
        ca_file: A PEM file, or None.

    Returns:
        The context.

    Raises:
        OSError: The file cannot be read or holds no certificate (``ssl.SSLError`` is an OSError).
    """
    context = httpx2.create_ssl_context()
    if ca_file is not None:
        context.load_verify_locations(cafile=str(ca_file))
    return context


_T = TypeVar("_T")


class _Receiver(Protocol[_T]):
    """Turns an answer into the result of the exchange."""

    def receive(self, response: httpx2.Response, pieces: Iterator[bytes]) -> _T:
        """Read the body of a success."""
        ...

    def refused(self, answer: RawResponse) -> _T:
        """Wrap an answer that is not a success."""
        ...

    def discard(self, result: _T) -> None:
        """Release a result nobody receives."""
        ...


class _InMemory:
    """Reads the body into memory."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes

    def receive(self, response: httpx2.Response, pieces: Iterator[bytes]) -> RawResponse:
        body = bytearray()
        for piece in pieces:
            room = self._max_bytes - len(body)
            body += piece[:room]
            if len(piece) > room:
                raise _oversized(self._max_bytes, body=bytes(body))
        return RawResponse(status=response.status_code, headers=_headers(response), body=bytes(body))

    def refused(self, answer: RawResponse) -> RawResponse:
        return answer

    def discard(self, result: RawResponse) -> None:
        """Nothing to release."""


class _Spooled:
    """Writes the body into an anonymous temporary file, which belongs to the worker until it is handed over."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes

    def receive(self, response: httpx2.Response, pieces: Iterator[bytes]) -> SpooledResponse:
        with contextlib.ExitStack() as unfinished:
            file = unfinished.enter_context(cast("BinaryIO", tempfile.TemporaryFile()))  # noqa: SIM115 - the ExitStack is its context manager
            written = 0
            for piece in pieces:
                written += len(piece)
                if written > self._max_bytes:
                    raise _oversized(self._max_bytes)
                file.write(piece)
            file.seek(0)
            unfinished.pop_all()
        return SpooledResponse(status=response.status_code, headers=_headers(response), body=b"", file=file)

    def refused(self, answer: RawResponse) -> SpooledResponse:
        return SpooledResponse(status=answer.status, headers=answer.headers, body=answer.body, file=io.BytesIO())

    def discard(self, result: SpooledResponse) -> None:
        result.close()


def _client(verify: ssl.SSLContext, limits: httpx2.Limits) -> httpx2.Client:
    # The mount wins over HTTP_PROXY and ALL_PROXY: through a proxy, plain http would hand the
    # credential to it in clear text. https keeps the environment's proxy, which only tunnels it.
    direct = httpx2.HTTPTransport(limits=limits)
    return httpx2.Client(verify=verify, follow_redirects=False, limits=limits, mounts={"http://": direct})


class HttpxSender:
    """Sends requests through two httpx2 clients, one of them without kept-alive connections."""

    def __init__(self, *, connect_timeout: float, verify: ssl.SSLContext) -> None:
        """Create the sender.

        Args:
            connect_timeout: Seconds to open a connection.
            verify: The certificate checks.
        """
        self._connect_timeout = connect_timeout
        # Redirects would carry the credentials to another host.
        self._kept = _client(verify, httpx2.Limits(max_connections=100, max_keepalive_connections=20))
        self._fresh = _client(verify, httpx2.Limits(max_connections=100, max_keepalive_connections=0))

    def close(self) -> None:
        """Close the pooled connections."""
        self._kept.close()
        self._fresh.close()

    def send(self, request: HttpRequest, *, limits: ExchangeLimits) -> RawResponse:
        """Send one request and read the answer into memory.

        Args:
            request: The request.
            limits: What the exchange may take.

        Returns:
            The answer, whatever its status.

        Raises:
            ExchangeFailedError: There is no usable answer.
        """
        return self._exchange(request, limits=limits, receiver=_InMemory(limits.max_bytes))

    def spool(self, request: HttpRequest, *, limits: ExchangeLimits) -> SpooledResponse:
        """Send one request and write the body of a success into a temporary file.

        Args:
            request: The request.
            limits: What the exchange may take.

        Returns:
            The answer, whatever its status; the caller closes it.

        Raises:
            ExchangeFailedError: There is no usable answer.
            OSError: The temporary file cannot be written.
        """
        return self._exchange(request, limits=limits, receiver=_Spooled(limits.max_bytes))

    def _exchange(self, request: HttpRequest, *, limits: ExchangeLimits, receiver: _Receiver[_T]) -> _T:
        client = self._fresh if limits.fresh_connection else self._kept
        timeout = httpx2.Timeout(limits.timeout, connect=min(self._connect_timeout, limits.timeout))
        abandoned = threading.Event()

        def work() -> _T:
            # Leaving the block closes the connection when the body was not read to its end.
            with client.stream(request.method.value, request.url, headers=list(request.headers), content=request.body, timeout=timeout) as response:
                pieces = _until(abandoned, response.iter_bytes())
                if response.is_success:
                    return receiver.receive(response, pieces)
                return receiver.refused(RawResponse(status=response.status_code, headers=_headers(response), body=_error_body(pieces)))

        try:
            return call_with_deadline(work, timeout=limits.timeout, discard=receiver.discard)
        except ExchangeFailedError as exc:
            failure = exc
        except TimeoutError:
            failure = _too_late(limits.timeout)
        except httpx2.RequestError as exc:
            failure = _failure(exc, timeout=limits.timeout)
        finally:
            abandoned.set()
        raise failure


def _headers(response: httpx2.Response) -> dict[str, str]:
    return {name.lower(): value for name, value in response.headers.items()}


def _until(abandoned: threading.Event, pieces: Iterator[bytes]) -> Iterator[bytes]:
    """Yield ``pieces`` as long as somebody waits for them."""
    for piece in pieces:
        if abandoned.is_set():
            raise ExchangeFailedError("nobody waits for the answer", kind=FailureKind.DEADLINE)
        yield piece


def _error_body(pieces: Iterator[bytes]) -> bytes:
    """Return the start of the body; the status already says what matters, so a broken body is no failure."""
    body = bytearray()
    with contextlib.suppress(httpx2.RequestError):
        for piece in pieces:
            body += piece[: _KEPT_ERROR_BYTES - len(body)]
            if len(body) == _KEPT_ERROR_BYTES:
                break
    return bytes(body)


def _oversized(max_bytes: int, *, body: bytes = b"") -> ExchangeFailedError:
    return ExchangeFailedError(f"the answer is larger than {max_bytes} bytes", kind=FailureKind.OVERSIZED, body=body)


def _too_late(timeout: float) -> ExchangeFailedError:
    # MAYBE_SENT even while connecting: the abandoned worker can still connect and send.
    return ExchangeFailedError(f"no complete answer within {timeout:g} seconds", kind=FailureKind.DEADLINE, seconds=timeout)


def _failure(exc: httpx2.RequestError, *, timeout: float) -> ExchangeFailedError:
    if isinstance(exc, _NOT_SENT):
        return ExchangeFailedError(type(exc).__name__, kind=FailureKind.CONNECTION, state=SendState.NOT_SENT)
    if isinstance(exc, httpx2.TimeoutException):
        return _too_late(timeout)
    # Only the class name: httpx2's own text can quote the URL or a header.
    return ExchangeFailedError(type(exc).__name__, kind=FailureKind.CONNECTION)
