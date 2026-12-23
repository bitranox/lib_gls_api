"""Authentication: HTTP Basic, and tokens from a real token server."""

from __future__ import annotations

import base64
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import (
    CLIENT_SECRET,
    PREFIX,
    TOKEN_PATH,
    Behaviour,
    FakeClock,
    Hangup,
    Recorded,
    Reply,
    Silent,
    Trickle,
    answer,
    make_settings,
    refusal,
    running_server,
    token,
)

from lib_gls_api.adapters.auth import OAuthAuthenticator, TokenEndpoint
from lib_gls_api.adapters.call_budget import call_budget
from lib_gls_api.adapters.clock import SystemClock
from lib_gls_api.application.operations import CREATE_SHIPMENT, FIND_PARCELS, OperationRequest, RawResponse
from lib_gls_api.application.retry import RetryPolicy
from lib_gls_api.composition import ClientOverrides, create_transport
from lib_gls_api.domain.credentials import OAuthCredentials
from lib_gls_api.domain.errors import ApiError, AuthenticationError, GlsError, NetworkError, Outcome, RequestTimeoutError, ServerError, ThrottledError

if TYPE_CHECKING:
    from fake_gls import FakeServer

    from lib_gls_api.adapters.transport import ShipItTransport
    from lib_gls_api.application.handover import Handover
    from lib_gls_api.application.operations import ExchangeLimits, HttpRequest, SpooledResponse

pytestmark = pytest.mark.os_agnostic


def _transport(server: FakeServer, *, clock: FakeClock | None = None, http: dict[str, Any] | None = None, **changes: Any) -> ShipItTransport:
    settings = make_settings(server, http=http, **{"auth": "oauth2", **changes})
    return server.owns(create_transport(settings, overrides=ClientOverrides(clock=clock or FakeClock(), jitter=lambda: 1.0)))


def _read(transport: ShipItTransport) -> None:
    transport.call(OperationRequest(FIND_PARCELS, body=b"{}"))


def _token_requests(server: FakeServer) -> list[Recorded]:
    return [request for request in server.requests if request.path == TOKEN_PATH]


def test_basic_credentials_go_out_in_utf_8() -> None:
    with running_server([answer({})]) as server:
        _read(_transport(server, auth="basic", username="käse", password="pä:ß"))
    assert server.requests[0].headers["authorization"] == "Basic " + base64.b64encode("käse:pä:ß".encode()).decode()


def test_client_credentials_go_into_the_header_by_default() -> None:
    with running_server([token(), answer({})]) as server:
        _read(_transport(server, client_id="shop id", client_secret="a+b/c:d", scope="one two"))
    request = server.requests[0]
    assert request.method == "POST"
    assert urllib.parse.parse_qs(request.body.decode()) == {"grant_type": ["client_credentials"], "scope": ["one two"]}
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert request.headers["authorization"] == "Basic " + base64.b64encode(b"shop+id:a%2Bb%2Fc%3Ad").decode()
    assert server.requests[1].headers["authorization"] == "Bearer Token-Marker-1"


def test_client_credentials_can_go_into_the_form() -> None:
    with running_server([token(), answer({})]) as server:
        _read(_transport(server, token_auth="post"))
    form = urllib.parse.parse_qs(server.requests[0].body.decode())
    assert form == {"grant_type": ["client_credentials"], "client_id": ["shop-client"], "client_secret": [CLIENT_SECRET]}
    assert "authorization" not in server.requests[0].headers


@pytest.mark.parametrize(
    ("more", "used_until"),
    [
        ({"expires_in": 3600}, 3540.0),
        ({"expires_in": "3600"}, 3540.0),
        ({"expires_in": 60}, 30.0),
        ({"expires_in": None}, 240.0),
        ({"expires_in": "soon"}, 240.0),
        ({"expires_in": -1}, 240.0),
        ({"token_type": "bearer"}, 3540.0),
        ({"token_type": None}, 3540.0),
    ],
    ids=["number", "text", "short", "absent", "unreadable", "negative", "lower-case", "no-type"],
)
def test_a_token_is_replaced_before_it_ends(more: dict[str, object], used_until: float) -> None:
    clock = FakeClock()

    def reply(request: Recorded) -> Behaviour:
        return token(more=more) if request.path == TOKEN_PATH else answer({})

    with running_server(reply) as server:
        transport = _transport(server, clock=clock)
        _read(transport)
        clock.advance(used_until - 1)
        _read(transport)
        before = len(_token_requests(server))
        clock.advance(1)
        _read(transport)
    assert (before, len(_token_requests(server))) == (1, 2)


def test_the_margin_before_the_end_of_a_token_is_a_setting() -> None:
    clock = FakeClock()

    def reply(request: Recorded) -> Behaviour:
        return token(more={"expires_in": 3600}) if request.path == TOKEN_PATH else answer({})

    with running_server(reply) as server:
        transport = _transport(server, clock=clock, refresh_margin=600.0)
        _read(transport)
        clock.advance(2999)
        _read(transport)
        before = len(_token_requests(server))
        clock.advance(1)
        _read(transport)
    assert (before, len(_token_requests(server))) == (1, 2)


def test_a_token_request_waits_as_long_as_its_own_setting_says() -> None:
    with running_server([Silent()]) as server, pytest.raises(RequestTimeoutError, match="within 1 seconds"):
        _read(_transport(server, http={"token_timeout": 1.0, "request_timeout": 3.0}))


def test_eight_threads_fetch_one_token() -> None:
    def reply(request: Recorded) -> Behaviour:
        return token() if request.path == TOKEN_PATH else answer({})

    with running_server(reply) as server, ThreadPoolExecutor(8) as pool:
        transport = _transport(server)
        for done in [pool.submit(_read, transport) for _ in range(8)]:
            done.result()
    assert len(_token_requests(server)) == 1
    assert len(server.requests) == 9


@pytest.mark.parametrize(
    ("behaviour", "kind", "attempts"),
    [
        (answer({"error": "invalid_client", "error_description": "Secret-Text"}, status=401), AuthenticationError, 1),
        (answer({"error": "Secret Text"}, status=400), AuthenticationError, 1),
        (Reply(status=403, body=b"Secret-Text"), AuthenticationError, 1),
        (Reply(status=404, body=b"Secret-Text"), AuthenticationError, 1),
        (Reply(status=302, headers={"location": "/Secret-Text"}), AuthenticationError, 1),
        (Reply(body=b"Secret-Text"), AuthenticationError, 1),
        (Reply(body=b"x" * 100000), AuthenticationError, 1),
        (answer({"token_type": "Bearer"}), AuthenticationError, 1),
        (answer({"access_token": ""}), AuthenticationError, 1),
        (answer({"access_token": 5}), AuthenticationError, 1),
        (answer({"access_token": "Secret Text"}), AuthenticationError, 1),
        (answer({"access_token": "Secret-Text\r\nX: y"}), AuthenticationError, 1),
        (answer({"access_token": "Secret-Text", "token_type": "mac"}), AuthenticationError, 1),
        (answer(["Secret-Text"]), AuthenticationError, 1),
        (Reply(status=503), ServerError, 3),
        (Reply(status=408), ServerError, 3),
        (Reply(status=429), ThrottledError, 3),
        (Hangup(), NetworkError, 3),
        (Silent(), RequestTimeoutError, 1),
        (Trickle(status=503), ServerError, 1),
    ],
    ids=range(20),
)
@pytest.mark.parametrize(("spec", "outcome"), [(CREATE_SHIPMENT, Outcome.NOT_SENT), (FIND_PARCELS, None)], ids=["write", "read"])
def test_a_failed_token_request_sends_no_operation(behaviour: Behaviour, kind: type[GlsError], attempts: int, spec: Any, outcome: Outcome | None) -> None:
    http = {"token_timeout": 2.0} if isinstance(behaviour, (Silent, Trickle)) else {}
    with running_server([behaviour] * 4) as server:
        transport = _transport(server, http=http)
        with pytest.raises(GlsError) as caught:
            transport.call(OperationRequest(spec, body=b"{}", references=("ORDER-1",)))
    error = caught.value
    assert type(error) is kind
    assert error.outcome is outcome
    assert "Secret" not in f"{error}{error!r}"
    assert (error.__cause__, error.__context__) == (None, None)
    assert "token_request" in str(error)
    assert len(server.requests) == attempts
    assert not [request for request in server.requests if request.path.startswith(PREFIX)]


def test_the_oauth_error_word_is_the_code() -> None:
    with running_server([answer({"error": "invalid_client"}, status=401)]) as server, pytest.raises(ApiError) as caught:
        _read(_transport(server))
    assert caught.value.code == "invalid_client"


def test_the_token_request_shares_the_budget_of_the_call() -> None:
    clock = FakeClock()
    with running_server([Reply(status=503)] * 9) as server, pytest.raises(ServerError):
        _read(_transport(server, clock=clock, http={"call_timeout": 2.5, "max_retries": 9}))
    assert clock.sleeps == [1.0]


@pytest.mark.parametrize(("header", "sleeps"), [("7", [7.0]), ("0", [1.0])])
def test_the_token_request_honours_retry_after(header: str, sleeps: list[float]) -> None:
    clock = FakeClock()
    with running_server([Reply(status=503, headers={"retry-after": header}), token(), answer({})]) as server:
        _read(_transport(server, clock=clock))

    assert clock.sleeps == sleeps


def test_a_token_url_that_asks_for_a_long_wait_is_not_asked_early() -> None:
    clock = FakeClock()
    with running_server([Reply(status=429, headers={"retry-after": "31"})]) as server, pytest.raises(ThrottledError):
        _read(_transport(server, clock=clock))

    assert (clock.sleeps, len(server.requests)) == ([], 1)


def test_a_token_refusal_that_stalls_is_not_asked_for_again() -> None:
    with running_server([Trickle(status=503), token(), answer({})]) as server:
        with pytest.raises(ServerError):
            _read(_transport(server, http={"token_timeout": 0.6}))
        assert len(server.requests) == 1


class _HeldSender:
    """A token request that stays under way until the test ends it."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def send(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover | None = None) -> RawResponse:
        del request, limits, handover
        self.entered.set()
        self.release.wait()
        return RawResponse(status=200, headers={}, body=b'{"access_token": "one", "token_type": "Bearer"}')

    def spool(self, request: HttpRequest, *, limits: ExchangeLimits, handover: Handover | None = None) -> SpooledResponse:
        raise NotImplementedError

    def close(self) -> None:
        """Nothing is open."""


def test_waiting_for_the_token_of_another_thread_ends_with_the_budget_of_the_call() -> None:
    sender, clock = _HeldSender(), SystemClock()
    authenticator = OAuthAuthenticator(
        OAuthCredentials(client_id="shop", client_secret=CLIENT_SECRET),
        endpoint=TokenEndpoint("https://gls.example.com/token"),
        sender=sender,
        clock=clock,
        retry=RetryPolicy(max_retries=0, backoff_base=1.0, backoff_cap=30.0),
    )

    def ask_briefly() -> str:
        with call_budget(clock, seconds=0.05):
            return authenticator.authorization()

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(authenticator.authorization)
        sender.entered.wait()
        second = pool.submit(ask_briefly)
        # Only a caller that ignores its budget is still waiting after this, for the first one's token.
        ended = second in wait([second], timeout=5).done
        sender.release.set()

    assert ended
    assert isinstance(second.exception(), RequestTimeoutError)
    assert "within 0.05 seconds" in str(second.exception())
    assert first.result() == "Bearer one"


def test_an_exhausted_budget_after_the_token_sends_nothing() -> None:
    clock = FakeClock()

    def slow(request: Recorded) -> Behaviour:
        clock.advance(700)
        return refusal(None) if request.path != TOKEN_PATH else token()

    with running_server(slow) as server, pytest.raises(RequestTimeoutError) as caught:
        _transport(server, clock=clock).call(OperationRequest(CREATE_SHIPMENT, body=b"{}"))
    assert caught.value.outcome is Outcome.NOT_SENT
    assert len(server.requests) == 1
