"""The ``Authorization`` header: HTTP Basic, or a token from the OAuth2 client credentials grant.

A token lives in memory only. GLS documents neither its lifetime nor how the client identifies
itself to the token URL, so both are settings.
"""

from __future__ import annotations

import base64
import contextlib
import logging
import math
import re
import threading
import urllib.parse
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from ..application.operations import ExchangeFailedError, ExchangeLimits, FailureKind, HttpMethod, HttpRequest, RawResponse
from ..application.retry import retry_after
from ..domain.credentials import AccessToken
from ..domain.enums import TokenAuthStyle
from ..domain.errors import AuthenticationError, NetworkError, Refusal, RequestTimeoutError, ServerError, ThrottledError
from .call_budget import active_budget
from .wire import read_json

if TYPE_CHECKING:
    from collections.abc import Generator

    from ..application.ports import Clock, HttpSender
    from ..application.retry import RetryPolicy
    from ..domain.credentials import BasicCredentials, OAuthCredentials
    from ..domain.errors import GlsError

__all__ = ["OPERATION_NAME", "BasicAuthenticator", "OAuthAuthenticator", "TokenEndpoint"]

#: The operation named in the error of a failed token request.
OPERATION_NAME = "token_request"

_MAX_TOKEN_ANSWER_BYTES = 64 * 1024
_TOKEN = re.compile(r"[\x21-\x7e]+")
_ERROR_WORD = re.compile(r"[a-z_]{1,64}")
_NUMBER = re.compile(r"[0-9]{1,18}")
_THROTTLED = 429
#: The statuses of a token URL that is busy or down: 408 and 5xx.
_PASSING = frozenset({408, *range(500, 600)})

_logger = logging.getLogger("lib_gls_api")


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode("ascii")


class BasicAuthenticator:
    """HTTP Basic with a user name and a password in UTF-8.

    Examples:
        >>> from lib_gls_api.domain.credentials import BasicCredentials
        >>> BasicAuthenticator(BasicCredentials(username="a", password="b")).authorization()
        'Basic YTpi'
    """

    def __init__(self, credentials: BasicCredentials) -> None:
        """Create the authenticator."""
        self._authorization = _basic(credentials.username, credentials.password)

    def authorization(self) -> str:
        """Return the header value."""
        return self._authorization

    def refused(self, authorization: str) -> bool:
        """Return False: there is no other password to try."""
        return False


@dataclass(frozen=True, slots=True)
class TokenEndpoint:
    """Where and how a token is fetched.

    Attributes:
        url: The token URL.
        style: Whether the client credentials go into the header or the form.
        scope: The scope, sent when set.
        timeout: Seconds one token request may take.
        lifetime: Seconds a token is used when the answer names no lifetime.
        margin: Seconds before its end from which a token is replaced.
    """

    url: str
    style: TokenAuthStyle = TokenAuthStyle.BASIC
    scope: str | None = None
    timeout: float = 15.0
    lifetime: float = 300.0
    margin: float = 60.0


@dataclass(frozen=True, slots=True)
class _FailedFetch:
    """A token request that failed, and the wait the server asked for, in seconds."""

    error: GlsError
    asked: float = 0.0


class OAuthAuthenticator:
    """Fetches a token when one is needed; several threads fetch one together."""

    def __init__(self, credentials: OAuthCredentials, *, endpoint: TokenEndpoint, sender: HttpSender, clock: Clock, retry: RetryPolicy) -> None:
        """Create the authenticator.

        Args:
            credentials: The client credentials.
            endpoint: Where and how a token is fetched.
            sender: Runs the token request.
            clock: Tells when a token is to be replaced.
            retry: How often and how patiently a token request is repeated.
        """
        self._request = _token_request(credentials, endpoint=endpoint)
        self._endpoint = endpoint
        self._sender = sender
        self._clock = clock
        self._retry = retry
        self._lock = threading.Lock()
        self._token: AccessToken | None = None

    def authorization(self) -> str:
        """Return the header value.

        Returns:
            ``Bearer`` and the token.

        Raises:
            AuthenticationError: The token URL refused the credentials or gave no usable token.
            ServerError: It failed, also after the retries.
            ThrottledError: It answered 429, also after the retries.
            NetworkError: The connection failed, also after the retries.
            RequestTimeoutError: No complete answer arrived in time.
        """
        # The lock is held while the token is fetched: the other threads wait for that one token.
        with self._locked() as held:
            if not held:
                raise RequestTimeoutError(OPERATION_NAME, seconds=self._limit())
            if self._token is None or self._clock.monotonic() >= self._token.renew_at:
                self._token = self._fetched()
            return _bearer(self._token)

    def refused(self, authorization: str) -> bool:
        """Forget the token, unless another thread has replaced it already.

        Args:
            authorization: The header value GLS refused.

        Returns:
            True: a new token can be fetched.
        """
        with self._locked() as held:
            # Not held: another thread is fetching a new token, so the refused one is on its way out.
            if held and self._token is not None and _bearer(self._token) == authorization:
                self._token = None
        return True

    @contextlib.contextmanager
    def _locked(self) -> Generator[bool]:
        """Take the lock within the budget of the call, and yield whether that worked."""
        budget = active_budget()
        held = self._lock.acquire() if budget is None else self._lock.acquire(timeout=max(0.0, budget.remaining()))
        try:
            yield held
        finally:
            if held:
                self._lock.release()

    def _limit(self) -> float:
        """Return the seconds to name when the time of the call was used up before the token request."""
        budget = active_budget()
        return self._endpoint.timeout if budget is None else budget.seconds

    def _fetched(self) -> AccessToken:
        retry = 0
        while True:
            # Before the request, so that the time it takes shortens the use of the token.
            started = self._clock.monotonic()
            found = self._attempt()
            if isinstance(found, RawResponse):
                return self._token_from(found, started=started)
            retry += 1
            wait = self._retry.wait_after(retry, asked=found.asked)
            budget = active_budget()
            passing = isinstance(found.error, (NetworkError, ServerError, ThrottledError))
            if not passing or wait is None or (budget is not None and not budget.allows_wait(wait)):
                raise found.error
            _logger.warning("%s: %s; trying again in %.1f seconds", OPERATION_NAME, type(found.error).__name__, wait)
            self._clock.sleep(wait)

    def _attempt(self) -> RawResponse | _FailedFetch:
        budget = active_budget()
        timeout = self._endpoint.timeout if budget is None else min(self._endpoint.timeout, budget.remaining())
        if timeout <= 0:
            return _FailedFetch(RequestTimeoutError(OPERATION_NAME, seconds=self._limit()))
        try:
            answer = self._sender.send(self._request, limits=ExchangeLimits(timeout=timeout, max_bytes=_MAX_TOKEN_ANSWER_BYTES))
        except ExchangeFailedError as exc:
            error = _no_answer(exc, timeout=timeout)
            if exc.kind is FailureKind.UNSENDABLE:
                raise error from None  # it would fail the same way again
            return _FailedFetch(error)
        if answer.late:
            raise _refusal(answer)  # the caller has waited the full time already
        return answer if answer.succeeded else _FailedFetch(_refusal(answer), asked=retry_after(answer.headers.get("retry-after", "")))

    def _token_from(self, answer: RawResponse, *, started: float) -> AccessToken:
        fields = _fields(answer.body)
        value = fields.get("access_token")
        kind = fields.get("token_type")
        problem = None
        if not isinstance(value, str) or _TOKEN.fullmatch(value) is None:
            problem = "the answer holds no usable access_token"
        elif kind is not None and (not isinstance(kind, str) or kind.lower() != "bearer"):
            problem = "the token is not of type Bearer"
        if problem is not None:
            raise AuthenticationError(OPERATION_NAME, refusal=Refusal(status=answer.status), detail=problem)
        lifetime = _seconds(fields.get("expires_in")) or self._endpoint.lifetime
        return AccessToken(value=cast("str", value), renew_at=started + lifetime - min(self._endpoint.margin, lifetime / 2))


def _bearer(token: AccessToken) -> str:
    return f"Bearer {token.value}"


def _token_request(credentials: OAuthCredentials, *, endpoint: TokenEndpoint) -> HttpRequest:
    form = [("grant_type", "client_credentials")]
    headers = [("Accept", "application/json"), ("Content-Type", "application/x-www-form-urlencoded")]
    if endpoint.scope:
        form.append(("scope", endpoint.scope))
    if endpoint.style is TokenAuthStyle.POST:
        form += [("client_id", credentials.client_id), ("client_secret", credentials.client_secret)]
    else:
        # RFC 6749, 2.3.1: both values are form-encoded before they go into the Basic header.
        headers.append(("Authorization", _basic(urllib.parse.quote_plus(credentials.client_id), urllib.parse.quote_plus(credentials.client_secret))))
    return HttpRequest(method=HttpMethod.POST, url=endpoint.url, headers=tuple(headers), body=urllib.parse.urlencode(form).encode("ascii"))


def _no_answer(failure: ExchangeFailedError, *, timeout: float) -> GlsError:
    if failure.kind is FailureKind.DEADLINE:
        return RequestTimeoutError(OPERATION_NAME, seconds=timeout)
    if failure.kind is FailureKind.OVERSIZED:
        return AuthenticationError(OPERATION_NAME, refusal=Refusal(status=200), detail=failure.reason)
    return NetworkError(OPERATION_NAME, reason=failure.reason)


def _refusal(answer: RawResponse) -> GlsError:
    word = _fields(answer.body).get("error")
    # The OAuth error word only: error_description is free text.
    code = word if isinstance(word, str) and _ERROR_WORD.fullmatch(word) else None
    refusal = Refusal(status=answer.status, code=code)
    if answer.status == _THROTTLED:
        return ThrottledError(OPERATION_NAME, refusal=refusal)
    if answer.status in _PASSING:
        return ServerError(OPERATION_NAME, refusal=refusal)
    return AuthenticationError(OPERATION_NAME, refusal=refusal)


def _fields(body: bytes) -> dict[str, object]:
    try:
        value = read_json(body)
    except ValueError:
        return {}
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _seconds(value: object) -> float | None:
    """Return a lifetime above zero, or None for anything else."""
    if isinstance(value, str) and _NUMBER.fullmatch(value):
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 10**18:
        return None
    return float(value) if math.isfinite(value) else None
