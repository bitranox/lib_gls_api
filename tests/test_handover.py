"""A caller that has its error never has its request sent afterwards, and the error says which it was.

Real sockets throughout. A slow name server is a ``getaddrinfo`` that waits until the test lets it go on.
"""

from __future__ import annotations

import logging
import signal
import socket
import sys
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import Behaviour, FakeClock, Recorded, Silent, answer, make_settings, refusal, refusing_port, running_server, token
from loopback_tls import loopback_certificate

from lib_gls_api.adapters.http import HttpxSender, ssl_context
from lib_gls_api.application.operations import (
    CANCEL_PARCEL,
    CREATE_SHIPMENT,
    FIND_PARCELS,
    OPERATIONS,
    ExchangeFailedError,
    ExchangeLimits,
    HttpMethod,
    HttpRequest,
    OperationRequest,
    OperationSpec,
)
from lib_gls_api.composition import ClientOverrides, create_transport
from lib_gls_api.domain.errors import GlsError, NetworkError, Outcome, OutcomeUnknownError, RequestTimeoutError, SendState

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from lib_gls_api.adapters.transport import ShipItTransport

pytestmark = pytest.mark.os_agnostic

WRITES = [spec for spec in OPERATIONS if not spec.repeatable]
WORKER = "lib_gls_api-http"
ONCE = {"request_timeout": 0.5, "max_retries": 0}


def _request(spec: OperationSpec) -> OperationRequest:
    path_values = (("track_id", "ABCD1234"),) if "{track_id}" in spec.path else ()
    body = None if spec == CANCEL_PARCEL else b'{"name": "Example"}'
    return OperationRequest(spec, path_values=path_values, body=body, references=("ORDER-1",))


def _error(transport: ShipItTransport, spec: OperationSpec = CREATE_SHIPMENT) -> GlsError:
    with pytest.raises(GlsError) as caught:
        transport.call(_request(spec))
    return caught.value


def _wait_for_the_workers() -> None:
    for thread in threading.enumerate():
        if thread.name == WORKER:
            thread.join()


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]


def _interrupt_the_caller() -> None:
    assert sys.platform != "win32"
    main = threading.main_thread().ident
    assert main is not None
    signal.pthread_kill(main, signal.SIGINT)


class _NameServer:
    """``getaddrinfo`` that answers only after :meth:`go_on`."""

    def __init__(self, *, asked: Callable[[], None] = lambda: None) -> None:
        self._real = socket.getaddrinfo
        self._go_on = threading.Event()
        self._asked = asked

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self._asked()
        self._go_on.wait()
        return self._real(*args, **kwargs)

    def go_on(self) -> None:
        self._go_on.set()


@contextmanager
def _silent_listener() -> Generator[int]:
    """Accept connections and never say a word; yield the port."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        yield listener.getsockname()[1]


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
@pytest.mark.parametrize("spec", [*WRITES, FIND_PARCELS], ids=lambda spec: spec.name)
def test_a_request_the_caller_gave_up_before_connecting_never_leaves(spec: OperationSpec, closed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    names = _NameServer()
    with running_server(lambda _: answer({})) as server:
        transport = server.owns(create_transport(make_settings(server, http=ONCE)))
        monkeypatch.setattr(socket, "getaddrinfo", names)
        error = _error(transport, spec)
        if closed:
            transport.close()
        names.go_on()
        _wait_for_the_workers()
        assert server.requests == []
    assert error.outcome is (None if spec.repeatable else Outcome.NOT_SENT)
    assert isinstance(error, RequestTimeoutError if spec.repeatable else NetworkError)


@pytest.mark.os_posix
def test_an_interrupt_before_connecting_stops_the_write_and_the_log_says_so(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    names = _NameServer(asked=_interrupt_the_caller)
    with running_server(lambda _: answer({})) as server:
        transport = server.owns(create_transport(make_settings(server)))
        monkeypatch.setattr(socket, "getaddrinfo", names)
        with pytest.raises(KeyboardInterrupt):
            transport.call(_request(CREATE_SHIPMENT))
        names.go_on()
        _wait_for_the_workers()
        assert server.requests == []
    assert _warnings(caplog) == ["create_shipment: interrupted before anything was sent. References: ORDER-1"]


@pytest.mark.os_posix
def test_an_interrupt_after_sending_says_that_gls_may_have_carried_it_out(caplog: pytest.LogCaptureFixture) -> None:
    def interrupt(_: Recorded) -> Behaviour:
        _interrupt_the_caller()
        return Silent()

    with running_server(interrupt) as server:
        transport = server.owns(create_transport(make_settings(server)))
        with pytest.raises(KeyboardInterrupt):
            transport.call(_request(CREATE_SHIPMENT))
    assert _warnings(caplog) == ["create_shipment: interrupted; GLS may have carried it out. References: ORDER-1"]


@pytest.mark.parametrize("auth", ["basic", "oauth2"])
@pytest.mark.parametrize("spec", [*WRITES, FIND_PARCELS], ids=lambda spec: spec.name)
def test_a_call_on_a_closed_client_was_not_sent(spec: OperationSpec, auth: str, caplog: pytest.LogCaptureFixture) -> None:
    clock = FakeClock()
    with running_server([]) as server:
        transport = create_transport(make_settings(server, auth=auth), overrides=ClientOverrides(clock=clock))
        transport.close()
        error = _error(transport, spec)
        assert server.requests == []
    assert (type(error), error.outcome) == (NetworkError, None if spec.repeatable else Outcome.NOT_SENT)
    assert "the client is closed" in str(error)
    assert clock.sleeps == []
    assert "may have" not in caplog.text


@pytest.mark.parametrize("url", ["https://a..example.com/", "https://999.1.1.1/", "https://gls.example.com:x/"])
def test_an_url_the_http_client_refuses_was_not_sent(url: str) -> None:
    sender = HttpxSender(connect_timeout=5.0, verify=ssl_context(None))
    with pytest.raises(ExchangeFailedError) as caught:
        sender.send(HttpRequest(HttpMethod.POST, url=url), limits=ExchangeLimits(timeout=20.0, max_bytes=1))
    sender.close()
    assert caught.value.state is SendState.NOT_SENT


def test_a_write_stuck_in_the_tls_handshake_was_not_sent() -> None:
    with _silent_listener() as port:
        transport = create_transport(make_settings(f"https://127.0.0.1:{port}", http=ONCE))
        error = _error(transport)
        transport.close()
    assert error.outcome is Outcome.NOT_SENT


def test_a_write_stuck_behind_a_silent_proxy_was_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    with _silent_listener() as port:
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{port}")
        transport = create_transport(make_settings("https://gls.example.com", http=ONCE))
        error = _error(transport)
        transport.close()
    assert error.outcome is Outcome.NOT_SENT


def test_a_write_over_https_whose_answer_is_lost_is_unknown(tmp_path: Path) -> None:
    tls, trusted = loopback_certificate(tmp_path)
    with running_server([Silent()], tls=tls) as server:
        error = _error(server.owns(create_transport(make_settings(server, ca_file=str(trusted), http=ONCE | {"request_timeout": 2.0}))))
        assert len(server.requests) == 1
    assert (type(error), error.outcome) == (OutcomeUnknownError, Outcome.UNKNOWN)


def test_a_wait_that_leaves_a_write_too_little_time_is_not_made() -> None:
    clock = FakeClock()
    http = {"request_timeout": 10.0, "call_timeout": 12.0, "max_retries": 9, "backoff_cap": 30.0}
    settings = make_settings(f"http://127.0.0.1:{refusing_port()}", http=http)
    transport = create_transport(settings, overrides=ClientOverrides(clock=clock, jitter=lambda: 1.0))
    error = _error(transport)
    transport.close()
    assert error.outcome is Outcome.NOT_SENT
    assert clock.sleeps == [1.0, 2.0]  # waiting 4 seconds more would leave 5, not more than half of 10


def test_a_write_is_not_sent_when_its_token_took_too_long() -> None:
    clock = FakeClock()

    def script(request: Recorded) -> Behaviour:
        if not request.path.endswith("token"):
            return answer({})
        clock.advance(8.0)
        return token()

    with running_server(script) as server:
        settings = make_settings(server, auth="oauth2", http={"request_timeout": 10.0, "call_timeout": 12.0})
        error = _error(server.owns(create_transport(settings, overrides=ClientOverrides(clock=clock))))
    assert (type(error), error.outcome) == (RequestTimeoutError, Outcome.NOT_SENT)
    assert len(server.requests) == 1


def test_a_call_limit_as_short_as_the_attempt_limit_still_sends_a_write() -> None:
    with running_server([answer({}), refusal(None, status=500)]) as server:
        transport = server.owns(create_transport(make_settings(server, http={"request_timeout": 20.0, "call_timeout": 20.0})))
        assert transport.call(_request(CREATE_SHIPMENT)).succeeded
        assert isinstance(_error(transport), OutcomeUnknownError)
