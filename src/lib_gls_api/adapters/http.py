"""One HTTP exchange under a hard deadline, over httpx2.

A failure says whether the request can have reached the server, because a write must not be sent
again when it can. The worker asks the :class:`Handover` just before the first byte leaves, so
every failure before that point proves that nothing was sent, and a request whose caller has given
up by then never leaves.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
from dataclasses import replace
from typing import TYPE_CHECKING, BinaryIO, Protocol, TypeVar, cast

import httpx2

from ..application.handover import Handover
from ..application.operations import ExchangeFailedError, FailureKind, RawResponse, SpooledResponse
from ..domain.errors import SendState
from .deadline import call_with_deadline

if TYPE_CHECKING:
    import ssl
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from ..application.operations import ExchangeLimits, HttpRequest

__all__ = ["HttpxSender", "ssl_context"]

#: What is kept of the body of an answer that is not a success.
_KEPT_ERROR_BYTES = 4096

#: The trace event of httpcore2 for "the request line and the headers are written next".
_BEFORE_THE_FIRST_BYTE = ".send_request_headers.started"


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
        with contextlib.suppress(MemoryError):
            return self._whole(response, pieces)
        # GLS has carried the request out, so this is an answer that cannot be read, not a failed call.
        raise ExchangeFailedError("the answer needs more memory than there is", kind=FailureKind.OVERSIZED)

    def _whole(self, response: httpx2.Response, pieces: Iterator[bytes]) -> RawResponse:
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
        return SpooledResponse(status=answer.status, headers=answer.headers, body=answer.body, file=io.BytesIO(), late=answer.late)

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
        self._closed = False
        # Redirects would carry the credentials to another host.
        self._kept = _client(verify, httpx2.Limits(max_connections=100, max_keepalive_connections=20))
        self._fresh = _client(verify, httpx2.Limits(max_connections=100, max_keepalive_connections=0))

    def close(self) -> None:
        """Close the pooled connections; every later request fails without being sent."""
        self._closed = True
        self._kept.close()
        self._fresh.close()

    def send(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover | None = None) -> RawResponse:
        """Send one request and read the answer into memory.

        Args:
            request: The request.
            limits: What the exchange may take.
            handover: Tells the caller afterwards whether the request was sent.

        Returns:
            The answer, whatever its status.

        Raises:
            ExchangeFailedError: There is no usable answer.
        """
        return self._exchange(request, limits=limits, handover=handover or Handover(), receiver=_InMemory(limits.max_bytes))

    def spool(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover | None = None) -> SpooledResponse:
        """Send one request and write the body of a success into a temporary file.

        Args:
            request: The request.
            limits: What the exchange may take.
            handover: Tells the caller afterwards whether the request was sent.

        Returns:
            The answer, whatever its status; the caller closes it.

        Raises:
            ExchangeFailedError: There is no usable answer.
            OSError: The temporary file cannot be written.
        """
        return self._exchange(request, limits=limits, handover=handover or Handover(), receiver=_Spooled(limits.max_bytes))

    def _exchange(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover, receiver: _Receiver[_T]) -> _T:
        client = self._fresh if limits.fresh_connection else self._kept
        timeout = httpx2.Timeout(limits.timeout, connect=min(self._connect_timeout, limits.timeout))
        if self._closed:
            raise _unsendable("the client is closed")
        extensions = {"trace": _asking_before_the_first_byte(handover)}
        refusals: list[RawResponse] = []

        def work() -> _T:
            # Leaving the block closes the connection when the body was not read to its end.
            with client.stream(
                request.method.value, request.url, headers=list(request.headers), content=request.body, timeout=timeout, extensions=extensions
            ) as response:
                pieces = _until(handover, response.iter_bytes())
                if response.is_success:
                    return receiver.receive(response, pieces)
                refusal = RawResponse(status=response.status_code, headers=_headers(response), body=b"")
                refusals.append(refusal)
                return receiver.refused(replace(refusal, body=_error_body(pieces)))

        try:
            return call_with_deadline(lambda: _telling_what_was_not_sent(work, handover), timeout=limits.timeout, discard=receiver.discard)
        except ExchangeFailedError as exc:
            failure = exc
        except TimeoutError:
            # Before the question whether it was sent: the answer is final only after this.
            handover.abandon()
            if refusals:
                # GLS has answered; only the body, which rarely says more than the headers, is late.
                return receiver.refused(replace(refusals[0], late=True))
            failure = _too_late(limits.timeout) if handover.sent else _not_connected(limits.timeout)
        except httpx2.RequestError as exc:
            failure = _failure(exc, timeout=limits.timeout, sent=handover.sent)
        finally:
            handover.abandon()
        raise failure


def _headers(response: httpx2.Response) -> dict[str, str]:
    return {name.lower(): value for name, value in response.headers.items()}


def _telling_what_was_not_sent(work: Callable[[], _T], handover: Handover) -> _T:
    """Do the work; turn an unforeseen exception before the first byte into one that says so.

    It runs on the worker thread, where no interrupt arrives, so no Ctrl-C is taken for a failure.
    """
    try:
        return work()
    except (ExchangeFailedError, httpx2.RequestError):
        raise
    except Exception as exc:
        if handover.sent:
            raise
        # Only the class name: the text can quote the URL.
        reason = type(exc).__name__
    raise _unsendable(reason)


def _unsendable(reason: str) -> ExchangeFailedError:
    return ExchangeFailedError(reason, kind=FailureKind.UNSENDABLE, state=SendState.NOT_SENT)


def _asking_before_the_first_byte(handover: Handover) -> Callable[[str, dict[str, object]], None]:
    """Return a trace function that stops a request nobody waits for before anything of it is sent."""

    def trace(event: str, info: dict[str, object]) -> None:
        # The CONNECT request to a proxy only asks for a tunnel; GLS sees nothing of it.
        if event.endswith(_BEFORE_THE_FIRST_BYTE) and getattr(info["request"], "method", None) != b"CONNECT" and not handover.claim():
            raise _nobody_waits()

    return trace


def _until(handover: Handover, pieces: Iterator[bytes]) -> Iterator[bytes]:
    """Yield ``pieces`` as long as somebody waits for them."""
    for piece in pieces:
        if handover.abandoned:
            raise _nobody_waits()
        yield piece


def _nobody_waits() -> ExchangeFailedError:
    return ExchangeFailedError("nobody waits for the answer", kind=FailureKind.DEADLINE)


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
    return ExchangeFailedError(f"no complete answer within {timeout:g} seconds", kind=FailureKind.DEADLINE, seconds=timeout)


def _not_connected(timeout: float) -> ExchangeFailedError:
    return ExchangeFailedError(f"no connection within {timeout:g} seconds", kind=FailureKind.DEADLINE, state=SendState.NOT_SENT, seconds=timeout)


def _failure(exc: httpx2.RequestError, *, timeout: float, sent: bool) -> ExchangeFailedError:
    if not sent:
        return ExchangeFailedError(type(exc).__name__, kind=FailureKind.CONNECTION, state=SendState.NOT_SENT)
    if isinstance(exc, httpx2.TimeoutException):
        return _too_late(timeout)
    # Only the class name: httpx2's own text can quote the URL or a header.
    return ExchangeFailedError(type(exc).__name__, kind=FailureKind.CONNECTION)
