"""Sends an operation to GLS: headers, authentication, retries, and errors that say what is known.

The rule everything here serves: a request that may have created or changed something at GLS is
never sent a second time once GLS may have received it.
"""

from __future__ import annotations

import contextlib
import logging
import math
import re
import urllib.parse
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Generic, TypeVar

from ..application.handover import Handover, SendRecord
from ..application.operations import (
    CANCEL_PARCEL,
    CREATE_SHIPMENT,
    REPRINT_PARCEL,
    ExchangeFailedError,
    ExchangeLimits,
    FailureKind,
    HttpRequest,
    RawResponse,
    SpooledResponse,
)
from ..domain.enums import GlsErrorCode
from ..domain.errors import (
    ApiError,
    AuthenticationError,
    CompletedButUnreadableError,
    FieldProblem,
    GlsError,
    NetworkError,
    Outcome,
    OutcomeUnknownError,
    Refusal,
    RequestTimeoutError,
    SendState,
    ServerError,
    ThrottledError,
    UnexpectedResponseError,
)
from ..domain.refusals import refusal_error
from ..domain.text import loggable, printable
from .answers import read_refusal
from .call_budget import call_budget

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Iterator
    from typing import BinaryIO

    from ..application.operations import OperationRequest
    from ..application.ports import Authenticator, Clock, HttpSender
    from ..application.retry import RetryPolicy
    from .call_budget import CallBudget

__all__ = ["GlsEndpoint", "ShipItTransport", "TransportPolicy"]

_ACCEPT = "application/glsVersion1+json, application/json"
_CONTENT_TYPE = "application/glsVersion1+json"
_PIECE_BYTES = 64 * 1024
_DIGITS = re.compile(r"[0-9]+")
_LONGEST_WAIT_DIGITS = 15
_UNAUTHORIZED = 401
#: A write answered with one of these was not carried out: 4xx, but not 408.
_REFUSALS = frozenset(range(400, 500)) - {408}
_SERVER_ERRORS = range(500, 600)
#: A write is sent only while more than this part of the time for one attempt is left. With less,
#: it would likely turn a certain "not sent" into "unknown".
_LEAST_TIME_FOR_A_WRITE = 0.5
_CANCELLED_BEFORE = "An earlier cancellation of the same parcel is a possible cause"
_APP_NOT_LINKED = "the token URL issued this token, but ShipIT refused it; ask GLS to link the app to your ShipIT account"
_PROVES_NOTHING = "At GLS, finding no parcel does not prove that there is none"

_logger = logging.getLogger("lib_gls_api")

_Answer = TypeVar("_Answer", RawResponse, SpooledResponse)


@dataclass(frozen=True, slots=True)
class GlsEndpoint:
    """Where GLS is.

    Attributes:
        base_url: Scheme and host.
        path_prefix: The path before every operation; ``/`` means none.
        requester: The ``Requester`` header, or None.
    """

    base_url: str
    path_prefix: str
    requester: str | None = None


@dataclass(frozen=True, slots=True)
class TransportPolicy:
    """What a call may take.

    Attributes:
        limits: One attempt of a call.
        download_limits: One attempt of a download.
        call_timeout: Everything one call may take, in seconds.
        retry: How often and how patiently a request is repeated.
    """

    limits: ExchangeLimits
    download_limits: ExchangeLimits
    call_timeout: float
    retry: RetryPolicy


@dataclass(frozen=True, slots=True)
class _Failed:
    """A failed attempt: the error it ends with, and whether another attempt may follow.

    ``wait`` is what the server asked for, in seconds.
    """

    error: GlsError
    again: bool = False
    wait: float | None = None


@dataclass(frozen=True, slots=True)
class _Call(Generic[_Answer]):
    """One call: its request, its URL, how one exchange is run and what one may take."""

    request: OperationRequest
    url: str
    exchange: Callable[[HttpRequest, ExchangeLimits, Handover], _Answer]
    limits: ExchangeLimits
    record: SendRecord

    @property
    def write(self) -> bool:
        """Whether GLS may be changed by it."""
        return not self.request.spec.repeatable


class ShipItTransport:
    """The transport of the ShipIT REST API; one may be used from several threads.

    Attributes:
        endpoint: Where GLS is.
        authenticator: Supplies the ``Authorization`` header.
    """

    def __init__(self, endpoint: GlsEndpoint, *, sender: HttpSender, authenticator: Authenticator, policy: TransportPolicy, clock: Clock) -> None:
        """Create the transport.

        Args:
            endpoint: Where GLS is.
            sender: Runs one exchange; the transport closes it.
            authenticator: Supplies the ``Authorization`` header.
            policy: What a call may take.
            clock: Time and sleeping.
        """
        self.endpoint = endpoint
        self.authenticator = authenticator
        self._sender = sender
        self._policy = policy
        self._clock = clock

    def close(self) -> None:
        """Release the connections."""
        self._sender.close()

    def call(self, request: OperationRequest, *, record: SendRecord | None = None) -> RawResponse:
        """Send ``request`` and return the successful answer.

        Args:
            request: The operation with its values.
            record: Learns whether the request was sent, for a caller that is interrupted.

        Returns:
            The answer, its status between 200 and 299.

        Raises:
            GlsError: There is no such answer. For a write, ``outcome`` says what is known, and one
                log line repeats it.
            ValueError: A path value is empty or a dot segment.
        """
        send = self._sender.send
        call = _Call(
            request,
            url=_url(self.endpoint, request),
            exchange=lambda sent, own, handover: send(sent, limits=own, handover=handover),
            limits=self._policy.limits,
            record=record or SendRecord(),
        )
        try:
            return self._run(call)
        except GlsError as error:
            if not request.spec.repeatable:
                _log_failed_write(request, error)
            raise

    @contextlib.contextmanager
    def download(self, request: OperationRequest) -> Generator[Iterable[bytes]]:
        """Send ``request`` and give the successful answer in pieces of at most 64 KiB.

        The whole body is in a temporary file before the block runs, so a repeated download never
        repeats a piece and a slow reader uses up no deadline.

        Args:
            request: The operation with its values.

        Yields:
            The pieces.

        Raises:
            GlsError: There is no successful answer.
            OSError: The temporary file cannot be written.
        """
        spool = self._sender.spool
        call = _Call(
            request,
            url=_url(self.endpoint, request),
            exchange=lambda sent, own, handover: spool(sent, limits=own, handover=handover),
            limits=self._policy.download_limits,
            record=SendRecord(),
        )
        with self._run(call) as answer:
            yield _pieces(answer.file)

    def _run(self, call: _Call[_Answer]) -> _Answer:
        renewed = False
        retry = 0
        with call_budget(self._clock, seconds=self._policy.call_timeout) as budget:
            while True:
                authorization = self._authorization(call.request)
                found = self._attempt(call, authorization=authorization, budget=budget)
                if not isinstance(found, _Failed):
                    return found
                if _is_unauthorized(found.error) and self.authenticator.refused(authorization):
                    if call.request.spec.repeatable and not renewed:
                        renewed = True
                        continue
                    found = replace(found, error=_token_refused(found.error))
                retry += 1
                self._wait(found, call=call, retry=retry, budget=budget)

    def _least_time(self, call: _Call[_Answer]) -> float:
        """Return the seconds that must be left when an attempt starts."""
        return min(call.limits.timeout, self._policy.call_timeout) * _LEAST_TIME_FOR_A_WRITE if call.write else 0.0

    def _wait(self, failed: _Failed, *, call: _Call[_Answer], retry: int, budget: CallBudget) -> None:
        """Wait before attempt ``retry + 1``, or raise the error when there is none."""
        policy = self._policy.retry
        wait = policy.wait(retry) if failed.wait is None else min(failed.wait, policy.backoff_cap)
        if not failed.again or retry > policy.max_retries or not budget.allows_wait(wait + self._least_time(call)):
            raise failed.error
        _logger.warning("%s: %s; trying again in %.1f seconds", call.request.spec.name, type(failed.error).__name__, wait)
        self._clock.sleep(wait)

    def _authorization(self, request: OperationRequest) -> str:
        try:
            return self.authenticator.authorization()
        except GlsError as error:
            if not request.spec.repeatable:
                error.outcome = Outcome.NOT_SENT
            raise

    def _attempt(self, call: _Call[_Answer], *, authorization: str, budget: CallBudget) -> _Answer | _Failed:
        request = call.request
        write = call.write
        remaining = budget.remaining()
        if remaining <= self._least_time(call):
            return _Failed(RequestTimeoutError(request.spec.name, seconds=budget.seconds, outcome=Outcome.NOT_SENT if write else None))
        handover = call.record.last = Handover()
        limits = ExchangeLimits(timeout=min(call.limits.timeout, remaining), max_bytes=call.limits.max_bytes, fresh_connection=write)
        started = self._clock.monotonic()
        try:
            answer = call.exchange(HttpRequest(request.spec.method, url=call.url, headers=self._headers(authorization), body=request.body), limits, handover)
        except ExchangeFailedError as exc:
            return _write_failed(request, exc) if write else _read_failed(request, exc)
        except BaseException:
            # Ctrl-C and its kind go on unchanged, but a write may be on its way.
            if write:
                known = "interrupted; GLS may have carried it out" if handover.sent else "interrupted before anything was sent"
                _logger.warning("%s: %s. References: %s", request.spec.name, known, _named(request))
            raise
        _logger.debug("%s: HTTP %d after %.3f seconds, %d bytes", request.spec.name, answer.status, self._clock.monotonic() - started, len(answer.body))
        if answer.succeeded:
            return answer
        return _refused_write(request, answer) if write else _refused_read(request, answer)

    def _headers(self, authorization: str) -> tuple[tuple[str, str], ...]:
        headers = (("Accept", _ACCEPT), ("Content-Type", _CONTENT_TYPE), ("Authorization", authorization))
        return headers if self.endpoint.requester is None else (*headers, ("Requester", self.endpoint.requester))


def _url(endpoint: GlsEndpoint, request: OperationRequest) -> str:
    path = request.spec.path
    for name, value in request.path_values:
        if value in {"", ".", ".."}:
            # Percent-encoding leaves dots alone, and "/x/.." is another path than the one meant.
            raise ValueError(f"{request.spec.name}: the path value {name} is empty or a dot segment")
        path = path.replace("{" + name + "}", urllib.parse.quote(value, safe=""))
    prefix = endpoint.path_prefix.rstrip("/") if request.spec.prefixed else ""
    query = "?" + urllib.parse.urlencode(request.query) if request.query else ""
    return f"{endpoint.base_url}{prefix}{path}{query}"


def _pieces(file: BinaryIO) -> Iterator[bytes]:
    while piece := file.read(_PIECE_BYTES):
        yield piece


def _log_failed_write(request: OperationRequest, error: GlsError) -> None:
    """Write the one line that closes a failed write: nothing GLS or the caller wrote, except the references."""
    said = [type(error).__name__]
    if isinstance(error, (ApiError, OutcomeUnknownError)):
        said += [f"HTTP {error.status}"] if error.status is not None else []
        said += [loggable(str(error.code))] if error.code is not None else []
    level = logging.INFO if error.outcome is Outcome.REFUSED else logging.WARNING
    _logger.log(level, "%s: %s, outcome %s. References: %s", request.spec.name, ", ".join(said), error.outcome, _named(request))


def _named(request: OperationRequest) -> str:
    return printable(", ".join(request.references)) or "none given"


def _is_unauthorized(error: GlsError) -> bool:
    return isinstance(error, ApiError) and error.status == _UNAUTHORIZED


def _token_refused(error: GlsError) -> GlsError:
    """Return the refusal of an issued token with its likely cause; one with a GLS code speaks for itself."""
    if not isinstance(error, AuthenticationError) or error.code is not None:
        return error
    refusal = Refusal(status=error.status, field=error.field, message=error.gls_message, args=error.gls_args)
    return AuthenticationError(error.operation, refusal=refusal, outcome=error.outcome, detail=_APP_NOT_LINKED)


def _read_failed(request: OperationRequest, failure: ExchangeFailedError) -> _Failed:
    name = request.spec.name
    if failure.kind in (FailureKind.CONNECTION, FailureKind.UNSENDABLE):
        return _Failed(NetworkError(name, reason=failure.reason), again=failure.kind is FailureKind.CONNECTION)
    if failure.kind is FailureKind.OVERSIZED:
        return _Failed(UnexpectedResponseError(name, problems=[_whole_answer(failure)]))
    # The caller has waited the full time already.
    return _Failed(RequestTimeoutError(name, seconds=failure.seconds))


def _write_failed(request: OperationRequest, failure: ExchangeFailedError) -> _Failed:
    name = request.spec.name
    if failure.state is SendState.NOT_SENT:
        again = failure.kind is not FailureKind.UNSENDABLE
        return _Failed(NetworkError(name, reason=failure.reason, outcome=Outcome.NOT_SENT), again=again)
    if failure.kind is FailureKind.OVERSIZED:
        problems = [_whole_answer(failure)]
        return _Failed(CompletedButUnreadableError(name, problems=problems, references=request.references, body=failure.body))
    reason = failure.reason if failure.kind is FailureKind.DEADLINE else f"the connection failed: {failure.reason}"
    return _unknown(request, reason=reason)


def _refused_read(request: OperationRequest, answer: RawResponse | SpooledResponse) -> _Failed:
    error = refusal_error(request.spec.name, refusal=read_refusal(answer), outcome=None)
    again = isinstance(error, (ServerError, ThrottledError))
    return _Failed(error, again=again, wait=_retry_after(answer) if isinstance(error, ThrottledError) else None)


def _refused_write(request: OperationRequest, answer: RawResponse | SpooledResponse) -> _Failed:
    refusal = read_refusal(answer)
    if answer.status not in _REFUSALS and refusal.code != GlsErrorCode.COULD_NOT_TRANSMIT:
        return _unknown(request, reason=refusal.summary(), refusal=refusal)
    return _Failed(refusal_error(request.spec.name, refusal=refusal, outcome=Outcome.REFUSED))


def _unknown(request: OperationRequest, *, reason: str, refusal: Refusal | None = None) -> _Failed:
    name = request.spec.name
    hint = _PROVES_NOTHING if request.spec in {CREATE_SHIPMENT, REPRINT_PARCEL} else ""
    if request.spec == CANCEL_PARCEL and refusal is not None and refusal.status in _SERVER_ERRORS:
        hint = _CANCELLED_BEFORE
    return _Failed(OutcomeUnknownError(name, references=request.references, reason=reason, refusal=refusal, hint=hint))


def _whole_answer(failure: ExchangeFailedError) -> FieldProblem:
    return FieldProblem(field="<answer>", message=failure.reason)


def _retry_after(answer: RawResponse | SpooledResponse) -> float | None:
    """Return the seconds of ``Retry-After``; its other form, a date, is not used."""
    text = answer.headers.get("retry-after", "").strip()
    if _DIGITS.fullmatch(text) is None:
        return None
    # A number of this length is above every cap; int() refuses the very long ones.
    return float(text) if len(text) <= _LONGEST_WAIT_DIGITS else math.inf
