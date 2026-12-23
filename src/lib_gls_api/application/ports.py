"""The ports: what the client needs of a transport, and the transport of its helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable
    from contextlib import AbstractContextManager

    from .handover import Handover, SendRecord
    from .operations import ExchangeLimits, HttpRequest, OperationRequest, RawResponse, SpooledResponse

__all__ = ["Authenticator", "Clock", "GlsTransport", "HttpSender"]


class GlsTransport(Protocol):
    """Sends operations to GLS and raises the library's errors."""

    def call(self, request: OperationRequest, *, record: SendRecord | None = None) -> RawResponse:
        """Send ``request`` and return the successful answer; ``record`` learns whether it was sent."""
        ...

    def download(self, request: OperationRequest) -> AbstractContextManager[Iterable[bytes]]:
        """Send ``request`` and give the successful answer in pieces, out of a temporary file."""
        ...

    def close(self) -> None:
        """Release the connections."""
        ...


class HttpSender(Protocol):
    """Runs one HTTP exchange under a hard deadline.

    ``handover`` tells the caller, also after an interrupt, whether the request was sent.
    """

    def send(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover | None = None) -> RawResponse:
        """Return the answer, whatever its status; raise ExchangeFailedError when there is none."""
        ...

    def spool(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover | None = None) -> SpooledResponse:
        """Like :meth:`send`, with the body of a success in a temporary file."""
        ...

    def close(self) -> None:
        """Release the connections."""
        ...


class Authenticator(Protocol):
    """Supplies the ``Authorization`` header."""

    def authorization(self) -> str:
        """Return the header value, fetching a token when one is needed."""
        ...

    def refused(self, authorization: str) -> bool:
        """Forget ``authorization``, which GLS refused; return whether a new one can be had."""
        ...


class Clock(Protocol):
    """Monotonic time and sleeping."""

    def monotonic(self) -> float:
        """Return seconds that never go backwards."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait ``seconds``."""
        ...
