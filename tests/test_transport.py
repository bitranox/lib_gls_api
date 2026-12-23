"""The transport against a real HTTP server: requests, retries, and what is known after a lost write."""

from __future__ import annotations

import logging
import socket
import time
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import (
    ACCEPT,
    PASSWORD,
    PREFIX,
    Behaviour,
    Cut,
    FakeClock,
    FakeServer,
    Hangup,
    Reply,
    Silent,
    Trickle,
    answer,
    make_settings,
    refusal,
    refusing_port,
    running_server,
    token,
    unclosed_sockets,
)

from lib_gls_api.application.operations import (
    CANCEL_PARCEL,
    CREATE_SHIPMENT,
    END_OF_DAY,
    FIND_PARCELS,
    OPEN_PARCEL_SHOPS,
    OPERATIONS,
    PARCEL_SHOP,
    ExchangeLimits,
    OperationRequest,
    OperationSpec,
)
from lib_gls_api.application.retry import RetryPolicy
from lib_gls_api.composition import ClientOverrides, create_transport
from lib_gls_api.domain.errors import (
    ApiError,
    AuthenticationError,
    BackendInactiveError,
    CompletedButUnreadableError,
    ConfigurationError,
    EndOfDayIncompleteError,
    GlsError,
    NetworkError,
    NotFoundError,
    Outcome,
    OutcomeUnknownError,
    RequestTimeoutError,
    ServerError,
    ThrottledError,
    UnexpectedResponseError,
)

if TYPE_CHECKING:
    from pathlib import Path

    from lib_gls_api.adapters.transport import ShipItTransport

pytestmark = pytest.mark.os_agnostic

WRITES = [spec for spec in OPERATIONS if not spec.repeatable]
READS = [spec for spec in OPERATIONS if spec.repeatable]
#: Ends an exchange with a server that never answers; everything else gets the roomy default.
SHORT = {"request_timeout": 2.0}
MARK = "Erika-Marker"

each_write = pytest.mark.parametrize("spec", WRITES, ids=lambda spec: spec.name)


def _request(spec: OperationSpec) -> OperationRequest:
    values = {"track_id": "ABCD1234", "shop_id": "shop 1/2", "country_code": "AT"}
    return OperationRequest(
        spec,
        path_values=tuple((name, value) for name, value in values.items() if "{" + name + "}" in spec.path),
        body=b'{"name": "Erika-Marker"}',
        references=("ORDER-1", "PARCEL-1"),
    )


def _transport(server: FakeServer | str, *, clock: FakeClock | None = None, http: dict[str, Any] | None = None, **changes: Any) -> ShipItTransport:
    settings = make_settings(server, http=http, **changes)
    made = create_transport(settings, overrides=ClientOverrides(clock=clock or FakeClock(), jitter=lambda: 1.0))
    return made if isinstance(server, str) else server.owns(made)


def _fails(transport: ShipItTransport, spec: OperationSpec) -> GlsError:
    with pytest.raises(GlsError) as caught:
        transport.call(_request(spec))
    error = caught.value
    assert (error.__cause__, error.__context__) == (None, None)
    assert MARK not in f"{error}{error!r}"
    return error


# --- the request -------------------------------------------------------------------------------


def test_a_request_carries_the_headers_the_body_and_the_encoded_path() -> None:
    with running_server([answer({"a": 1}), answer({})]) as server:
        transport = _transport(server, requester="Night Shift")
        found = transport.call(_request(CREATE_SHIPMENT))
        transport.call(_request(PARCEL_SHOP))
    create, shop = server.requests
    assert (found.status, found.body) == (200, b'{"a": 1}')
    assert (create.method, create.path, create.body) == ("POST", PREFIX + "/shipments", b'{"name": "Erika-Marker"}')
    assert create.headers["accept"] == ACCEPT
    assert create.headers["content-type"] == "application/glsVersion1+json"
    assert create.headers["requester"] == "Night Shift"
    assert create.headers["authorization"] == "Basic c2hvcDpQYXNzdzByZC1NYXJrZXI="
    assert (shop.method, shop.path) == ("GET", PREFIX + "/parcelshop/shop%201%2F2")
    assert shop.headers["content-type"] == "application/glsVersion1+json"


def test_the_query_is_encoded_and_a_single_slash_means_no_prefix() -> None:
    with running_server([answer({})]) as server:
        _transport(server, path_prefix="/").call(OperationRequest(END_OF_DAY, query=(("date", "2026-12-23&x=1"),)))
    assert server.requests[0].path == "/shipments/endofday"
    assert server.requests[0].query == [("date", "2026-12-23&x=1")]
    assert "requester" not in server.requests[0].headers


@pytest.mark.parametrize("value", ["", ".", ".."])
def test_a_path_value_that_would_name_another_operation_is_refused(value: str) -> None:
    with running_server([]) as server, pytest.raises(ValueError, match="path"):
        _transport(server).call(OperationRequest(CANCEL_PARCEL, path_values=(("track_id", value),)))
    assert server.requests == []


def test_a_redirect_is_never_followed() -> None:
    with running_server([answer({})]) as other, running_server([Reply(status=307, headers={"location": other.url})] * 2) as server:
        read = _fails(_transport(server), FIND_PARCELS)
        write = _fails(_transport(server), CREATE_SHIPMENT)
    assert isinstance(read, ApiError)
    assert isinstance(write, OutcomeUnknownError)
    assert write.status == 307
    assert other.requests == []


# --- no double shipment ------------------------------------------------------------------------


@each_write
@pytest.mark.parametrize(
    ("behaviour", "http"),
    [(Silent(), SHORT), (Trickle(), SHORT), (Hangup(), {}), (Cut(b'{"a', length=50), {}), (Reply(headers={"content-encoding": "gzip"}, body=b"no gzip"), {})],
    ids=["silent", "trickle", "hangup", "cut", "undecodable"],
)
def test_a_write_whose_answer_is_lost_is_sent_once_and_unknown(spec: OperationSpec, behaviour: Behaviour, http: dict[str, Any]) -> None:
    with running_server([behaviour, *[answer({})] * 5]) as server:
        started = time.monotonic()
        error = _fails(_transport(server, http=http), spec)
        elapsed = time.monotonic() - started
    assert len(server.requests) == 1
    assert isinstance(error, OutcomeUnknownError)
    assert (error.outcome, error.operation, error.references) == (Outcome.UNKNOWN, spec.name, ("ORDER-1", "PARCEL-1"))
    assert "ORDER-1" in str(error)
    assert elapsed < 15


@each_write
@pytest.mark.parametrize("status", [302, 408, 500, 502, 503])
def test_a_write_answered_with_a_server_error_is_sent_once_and_unknown(spec: OperationSpec, status: int) -> None:
    with running_server([refusal(None, status=status, message=MARK), *[answer({})] * 5]) as server:
        error = _fails(_transport(server), spec)
    assert len(server.requests) == 1
    assert isinstance(error, OutcomeUnknownError)
    assert (error.outcome, error.status) == (Outcome.UNKNOWN, status)


@each_write
@pytest.mark.parametrize(
    ("status", "kind"), [(400, ApiError), (401, AuthenticationError), (403, ApiError), (429, ThrottledError), (490, BackendInactiveError)], ids=str
)
def test_a_refused_write_is_sent_once(spec: OperationSpec, status: int, kind: type[GlsError]) -> None:
    with running_server([refusal(None, status=status), *[answer({})] * 5]) as server:
        error = _fails(_transport(server), spec)
    assert len(server.requests) == 1
    assert isinstance(error, kind)
    assert error.outcome is Outcome.REFUSED


@each_write
def test_a_write_refused_for_its_token_is_not_sent_again(spec: OperationSpec) -> None:
    replies: list[Behaviour] = [token("one"), refusal(None, status=401), token("two"), answer({})]
    with running_server(replies) as server:
        transport = _transport(server, auth="oauth2")
        error = _fails(transport, spec)
        sent = len(server.requests)
        transport.call(_request(spec))
    assert isinstance(error, AuthenticationError)
    assert (sent, error.outcome) == (2, Outcome.REFUSED)
    assert server.requests[3].headers["authorization"] == "Bearer two"


@pytest.mark.parametrize("spec", [FIND_PARCELS, CREATE_SHIPMENT], ids=lambda spec: spec.name)
def test_a_refused_new_token_points_at_the_app(spec: OperationSpec) -> None:
    replies: list[Behaviour] = [token("one"), refusal(None, status=401), token("two"), refusal(None, status=401)]
    with running_server(replies) as server:
        error = _fails(_transport(server, auth="oauth2"), spec)
    assert isinstance(error, AuthenticationError)
    assert (error.status, error.code) == (401, None)
    assert error.outcome is (None if spec.repeatable else Outcome.REFUSED)
    assert "ask GLS to link the app" in str(error)


@pytest.mark.parametrize(("auth", "code"), [("basic", None), ("oauth2", "SOMETHING_NEW")])
def test_another_access_refusal_does_not_point_at_the_app(auth: str, code: str | None) -> None:
    refused = refusal(code, status=401)
    replies: list[Behaviour] = [refused] if auth == "basic" else [token("one"), refused, token("two"), refused]
    with running_server(replies) as server:
        error = _fails(_transport(server, auth=auth), FIND_PARCELS)
    assert isinstance(error, AuthenticationError)
    assert error.code == code
    assert "link the app" not in str(error)


@each_write
def test_a_write_answered_above_the_size_limit_was_carried_out(spec: OperationSpec) -> None:
    with running_server([Reply(body=b"x" * 5000), *[answer({})] * 5]) as server:
        error = _fails(_transport(server, http={"max_answer_bytes": 1024}), spec)
    assert len(server.requests) == 1
    assert isinstance(error, CompletedButUnreadableError)
    assert (error.outcome, error.body, error.references) == (Outcome.COMPLETED, b"x" * 1024, ("ORDER-1", "PARCEL-1"))


@each_write
def test_a_write_that_could_not_connect_is_tried_again(spec: OperationSpec) -> None:
    port = refusing_port()
    servers: list[FakeServer] = []

    def open_port() -> None:
        servers.append(FakeServer([answer({"ok": True})], port=port))
        servers[0].start()

    clock = FakeClock(on_sleep=open_port)
    transport = _transport(f"http://127.0.0.1:{port}", clock=clock)
    try:
        assert transport.call(_request(spec)).body == b'{"ok": true}'
    finally:
        transport.close()
        for server in servers:
            server.stop()
    assert len(servers[0].requests) == 1
    assert clock.sleeps == [1.0]


def test_a_write_that_never_connects_was_not_sent() -> None:
    clock = FakeClock()
    transport = _transport(f"http://127.0.0.1:{refusing_port()}", clock=clock)
    error = _fails(transport, CREATE_SHIPMENT)
    transport.close()
    assert isinstance(error, NetworkError)
    assert error.outcome is Outcome.NOT_SENT
    assert clock.sleeps == [1.0, 2.0]


@each_write
def test_a_write_uses_no_connection_the_server_may_have_closed(spec: OperationSpec) -> None:
    with running_server([Reply(close_silently=True), answer({}), answer({})]) as server:
        transport = _transport(server)
        transport.call(_request(FIND_PARCELS))
        transport.call(_request(spec))
        transport.call(_request(spec))
    assert len({request.connection for request in server.requests}) == 3


def test_reads_share_a_connection() -> None:
    with running_server([answer({}), answer({})]) as server:
        transport = _transport(server)
        transport.call(_request(FIND_PARCELS))
        transport.call(_request(FIND_PARCELS))
    assert len({request.connection for request in server.requests}) == 1


def test_a_second_cancellation_names_its_likely_cause() -> None:
    with running_server([refusal(None, status=500), refusal(None, status=500)]) as server:
        transport = _transport(server)
        cancel, create = _fails(transport, CANCEL_PARCEL), _fails(transport, CREATE_SHIPMENT)
    assert "earlier cancellation" in str(cancel)
    assert "earlier cancellation" not in str(create)


def test_an_incomplete_end_of_day_names_the_open_parcels() -> None:
    with running_server([refusal("COULD_NOT_TRANSMIT", "ABCD1234", "WXYZ5678")]) as server:
        error = _fails(_transport(server), END_OF_DAY)
    assert isinstance(error, EndOfDayIncompleteError)
    assert (error.track_ids, error.outcome) == (("ABCD1234", "WXYZ5678"), Outcome.UNKNOWN)


class _InterruptError(Exception):
    """Stands for the exception lib_cli_exit_tools raises out of its signal handler."""


@pytest.mark.parametrize("kind", [KeyboardInterrupt, _InterruptError])
def test_an_interrupted_write_is_logged_and_the_interrupt_goes_on(kind: type[BaseException], caplog: pytest.LogCaptureFixture) -> None:
    from lib_gls_api.adapters.transport import ShipItTransport, TransportPolicy

    class _Interrupted:
        def send(self, request: object, *, limits: object, handover: object = None) -> Any:
            raise kind

        def spool(self, request: object, *, limits: object, handover: object = None) -> Any:
            raise kind

        def close(self) -> None: ...

    settings = make_settings("http://127.0.0.1:9")
    real = create_transport(settings)
    limits = ExchangeLimits(timeout=1.0, max_bytes=1)
    retry = RetryPolicy(max_retries=0, backoff_base=1.0, backoff_cap=1.0)
    policy = TransportPolicy(limits=limits, download_limits=limits, call_timeout=1.0, retry=retry)
    transport = ShipItTransport(real.endpoint, sender=_Interrupted(), authenticator=real.authenticator, policy=policy, clock=FakeClock())
    real.close()
    with caplog.at_level(logging.DEBUG, logger="lib_gls_api"), pytest.raises(kind):
        transport.call(_request(CREATE_SHIPMENT))
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "create_shipment" in warnings[0]
    assert "ORDER-1" in warnings[0]


# --- reads -------------------------------------------------------------------------------------


@pytest.mark.parametrize("spec", READS, ids=lambda spec: spec.name)
@pytest.mark.parametrize(
    "behaviour",
    [
        Hangup(),
        Cut(b"{", length=9),
        refusal(None, status=500),
        refusal(None, status=408),
        refusal(None, status=429),
        Reply(headers={"content-encoding": "gzip"}, body=b"no"),
    ],
    ids=["hangup", "cut", "500", "408", "429", "undecodable"],
)
def test_a_read_is_repeated_after_a_passing_failure(spec: OperationSpec, behaviour: Behaviour) -> None:
    clock = FakeClock()
    with running_server([behaviour, behaviour, answer({"ok": 1})]) as server:
        assert _transport(server, clock=clock).call(_request(spec)).body == b'{"ok": 1}'
    assert len(server.requests) == 3
    assert clock.sleeps == [1.0, 2.0]


@pytest.mark.parametrize(
    ("behaviour", "kind", "requests"),
    [
        (Hangup(), NetworkError, 3),
        (refusal(None, status=503), ServerError, 3),
        (refusal(None, status=429), ThrottledError, 3),
        (refusal(None, status=490), BackendInactiveError, 1),
        (refusal(None, status=401), AuthenticationError, 1),
        (refusal("INVALID_SHIPMENT_ID", status=400), NotFoundError, 1),
        (refusal("INVALID_SHIPMENT_ID", status=500), NotFoundError, 1),
        (Silent(), RequestTimeoutError, 1),
        (Trickle(), RequestTimeoutError, 1),
        (Reply(body=b"x" * 5000), UnexpectedResponseError, 1),
    ],
    ids=["hangup", "503", "429", "490", "401", "400", "500-code", "silent", "trickle", "oversized"],
)
def test_a_read_that_keeps_failing_ends_with_its_error(behaviour: Behaviour, kind: type[GlsError], requests: int) -> None:
    short = behaviour in (Silent(), Trickle())
    with running_server([behaviour] * 4) as server:
        error = _fails(_transport(server, http={"max_answer_bytes": 1024} | (SHORT if short else {})), FIND_PARCELS)
    assert type(error) is kind
    assert error.outcome is None
    assert len(server.requests) == requests


@pytest.mark.parametrize(("header", "wait"), [("7", 7.0), ("30", 30.0), ("0", 1.0), ("Wed, 01 Jan 2020 00:00:00 GMT", 1.0), ("-5", 1.0)], ids=range(5))
@pytest.mark.parametrize("status", [429, 503])
def test_retry_after_lengthens_the_own_wait_and_never_shortens_it(status: int, header: str, wait: float) -> None:
    clock = FakeClock()
    with running_server([Reply(status=status, headers={"retry-after": header}), answer({})]) as server:
        _transport(server, clock=clock).call(_request(FIND_PARCELS))
    assert clock.sleeps == [wait]


@pytest.mark.parametrize("header", ["31", "9" * 400])
def test_a_retry_after_above_the_longest_wait_is_not_asked_early(header: str) -> None:
    clock = FakeClock()
    with running_server([Reply(status=429, headers={"retry-after": header}), answer({})]) as server:
        error = _fails(_transport(server, clock=clock), FIND_PARCELS)

    assert isinstance(error, ThrottledError)
    assert (clock.sleeps, len(server.requests)) == ([], 1)


def test_a_wait_beyond_the_budget_raises_at_once() -> None:
    clock = FakeClock()
    with running_server([refusal(None, status=500)] * 9) as server:
        error = _fails(_transport(server, clock=clock, http={"call_timeout": 4.0, "max_retries": 9}), FIND_PARCELS)
    assert isinstance(error, ServerError)
    assert clock.sleeps == [1.0, 2.0]


def test_a_read_renews_a_refused_token_once() -> None:
    replies: list[Behaviour] = [
        token("one"),
        refusal(None, status=401),
        token("two"),
        answer({}),
        refusal(None, status=401),
        token("three"),
        refusal(None, status=401),
    ]
    clock = FakeClock()
    with running_server(replies) as server:
        transport = _transport(server, auth="oauth2", clock=clock)
        transport.call(_request(FIND_PARCELS))
        error = _fails(transport, FIND_PARCELS)
    assert isinstance(error, AuthenticationError)
    assert [request.headers["authorization"] for request in server.requests if request.path.startswith(PREFIX)] == [
        "Bearer one",
        "Bearer two",
        "Bearer two",
        "Bearer three",
    ]
    assert clock.sleeps == []


# --- refusals ----------------------------------------------------------------------------------


def _refused(reply: Reply) -> ApiError:
    with running_server([reply]) as server:
        error = _fails(_transport(server), PARCEL_SHOP)
    assert isinstance(error, ApiError)
    return error


def test_a_structured_refusal_is_read_from_the_headers() -> None:
    error = _refused(refusal("INVALID_FIELD_VALUE", "Shipment.Consignee.Address.Name1", MARK, message=MARK))
    assert (error.status, error.code, error.field) == (400, "INVALID_FIELD_VALUE", "Shipment.Consignee.Address.Name1")
    assert (error.gls_message, error.gls_args) == (MARK, ("Shipment.Consignee.Address.Name1", MARK))


@pytest.mark.parametrize("args", [f'["{MARK}"', f'{{"a": "{MARK}"}}', "[", "NaN", "[" * 5000])
def test_unreadable_arguments_cost_nothing_but_themselves(args: str) -> None:
    error = _refused(Reply(status=400, body=b"", headers={"error": "INVALID_FIELD_VALUE", "args": args}))
    assert (error.code, error.field, error.gls_args) == ("INVALID_FIELD_VALUE", None, ())


@pytest.mark.parametrize("code", ["INVALID_SHIPMENT_ID", "ACCESS_TO_SHIPPER_DENIED", "MORE_THAN_ONE_RESULT"])
def test_an_argument_that_is_a_value_is_not_taken_for_a_field(code: str) -> None:
    assert _refused(refusal(code, "Example")).field is None


def test_a_code_that_is_none_and_a_field_that_is_none_are_left_out() -> None:
    error = _refused(refusal(f"{MARK} was refused", f"{MARK} Street 1, 2nd floor"))
    assert (error.code, error.field) == (None, None)


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("Cannot deserialize value of type `com.example.model.TemplateSet` from String", "TemplateSet"),
        ("Cannot deserialize value of type com.example.Shipment$LabelFormat from", "LabelFormat"),
        ("Cannot interpret x as a valid decimal value", None),
    ],
)
def test_an_unstructured_refusal_is_read_from_the_body(text: str, field: str | None) -> None:
    error = _refused(Reply(status=400, body=text.encode() + b" " * 9000))
    assert (error.code, error.field) == (None, field)
    assert error.gls_message.startswith(text)
    assert len(error.gls_message) <= 4096


def test_long_headers_are_cut_and_binary_bodies_do_not_break_the_refusal() -> None:
    error = _refused(Reply(status=403, body=b"\xff\xfe\x00", headers={"message": "m" * 20000}))
    assert len(error.gls_message) == 8192


def test_a_refusal_whose_body_is_cut_is_still_that_refusal() -> None:
    with running_server([Cut(b"half", length=500, status=400)]) as server:
        error = _fails(_transport(server), CREATE_SHIPMENT)
    assert (error.outcome, len(server.requests)) == (Outcome.REFUSED, 1)


# --- downloads ---------------------------------------------------------------------------------


def test_a_download_comes_in_pieces_and_is_repeated_whole() -> None:
    content = b"0123456789" * 40000
    clock = FakeClock()
    replies: list[Behaviour] = [Cut(content[:1000], length=len(content)), Reply(body=content)]
    with running_server(replies) as server, _transport(server, clock=clock).download(_request(OPEN_PARCEL_SHOPS)) as pieces:
        found = list(pieces)
    assert b"".join(found) == content
    assert max(map(len, found)) <= 65536
    assert clock.sleeps == [1.0]


def test_a_download_has_its_own_limits() -> None:
    http = {"max_shop_list_bytes": 2048, "max_shop_bytes": 1024, "max_answer_bytes": 1024}
    with running_server([Reply(body=b"x" * 2048), Reply(body=b"x" * 2049)]) as server:
        transport = _transport(server, http=http)
        with transport.download(_request(OPEN_PARCEL_SHOPS)) as pieces:
            assert sum(map(len, pieces)) == 2048
        with pytest.raises(UnexpectedResponseError), transport.download(_request(OPEN_PARCEL_SHOPS)):
            pass


@pytest.mark.parametrize(("behaviour", "kind"), [(Trickle(), RequestTimeoutError), (refusal("INVALID_FIELD_VALUE"), ApiError)], ids=["trickle", "refused"])
def test_a_failed_download_raises_before_the_block(behaviour: Behaviour, kind: type[GlsError]) -> None:
    with running_server([behaviour]) as server, pytest.raises(kind), _transport(server, http={"shop_list_timeout": 2.0}).download(_request(OPEN_PARCEL_SHOPS)):
        pytest.fail("the block must not run")


@pytest.mark.os_linux
def test_opening_a_connection_has_its_own_limit() -> None:
    """A full queue: Linux then drops every further attempt to connect without an answer."""
    with socket.socket() as full, socket.socket() as first, socket.socket() as second:
        full.bind(("127.0.0.1", 0))
        full.listen(0)
        for waiting in (first, second):
            waiting.setblocking(False)
            waiting.connect_ex(full.getsockname())
        settings = make_settings(f"http://127.0.0.1:{full.getsockname()[1]}", http={"connect_timeout": 1.0, "request_timeout": 4.0, "max_retries": 0})
        with pytest.raises(NetworkError, match="ConnectTimeout"):
            create_transport(settings).call(_request(FIND_PARCELS))


def test_a_download_waits_as_long_as_its_own_setting_says() -> None:
    http = {"shop_list_timeout": 1.0, "request_timeout": 3.0}
    with (
        running_server([Trickle()]) as server,
        pytest.raises(RequestTimeoutError, match="within 1 seconds"),
        _transport(server, http=http).download(_request(OPEN_PARCEL_SHOPS)),
    ):
        pytest.fail("the block must not run")


def test_nothing_stays_open_after_calls_downloads_and_failures() -> None:
    def use() -> None:
        with running_server([answer({}), Reply(body=b"x" * 100000), refusal(None), answer({})]) as server:
            transport = _transport(server)
            transport.call(_request(FIND_PARCELS))
            with transport.download(_request(OPEN_PARCEL_SHOPS)) as pieces:
                next(iter(pieces))
            _fails(transport, FIND_PARCELS)
            transport.call(_request(CREATE_SHIPMENT))

    assert unclosed_sockets(use) == []


@pytest.mark.parametrize(
    ("behaviour", "spec", "level", "outcome"),
    [
        (refusal(None, status=401), CREATE_SHIPMENT, "INFO", "refused"),
        (refusal("INVALID_FIELD_VALUE", MARK, message=MARK), CREATE_SHIPMENT, "INFO", "refused"),
        (refusal(None, status=500), CREATE_SHIPMENT, "WARNING", "unknown"),
        (Hangup(), CREATE_SHIPMENT, "WARNING", "unknown"),
        (refusal("COULD_NOT_TRANSMIT"), END_OF_DAY, "WARNING", "unknown"),
        (Reply(body=b"x" * 5000), CREATE_SHIPMENT, "WARNING", "completed"),
        (None, CREATE_SHIPMENT, "WARNING", "not_sent"),
    ],
    ids=["401", "400", "500", "hangup", "end-of-day", "oversized", "unreachable"],
)
def test_a_failed_write_closes_with_one_line(
    behaviour: Behaviour | None, spec: OperationSpec, level: str, outcome: str, caplog: pytest.LogCaptureFixture
) -> None:
    http = {"max_answer_bytes": 1024, "max_retries": 0}
    with caplog.at_level(logging.DEBUG, logger="lib_gls_api"), running_server([behaviour or Hangup()]) as server:
        transport = _transport(server if behaviour else f"http://127.0.0.1:{refusing_port()}", http=http)
        _fails(transport, spec)
        transport.close()
    ours = [record for record in caplog.records if record.name == "lib_gls_api" and record.levelno >= logging.INFO]
    assert [record.levelname for record in ours] == [level]
    line = ours[0].getMessage()
    assert line.startswith(spec.name)
    assert f"outcome {outcome}" in line
    assert "ORDER-1" in line
    assert MARK not in line


# --- logging and construction ------------------------------------------------------------------


def test_the_log_names_operations_and_hides_everything_else(caplog: pytest.LogCaptureFixture) -> None:
    script: list[Behaviour] = [
        refusal(None, status=500, message=MARK),
        answer({"n": MARK}),
        answer({"n": MARK}),
        refusal("X_Y", MARK, status=500, message=MARK),
    ]
    with caplog.at_level(logging.DEBUG), running_server(script) as server:
        transport = _transport(server)
        transport.call(_request(FIND_PARCELS))
        transport.call(_request(CREATE_SHIPMENT))
        _fails(transport, CREATE_SHIPMENT)
    ours = [record for record in caplog.records if record.name.startswith("lib_gls_api")]
    assert [record.levelname for record in ours if record.levelno >= logging.INFO] == ["WARNING", "WARNING"]
    text = "\n".join(record.getMessage() for record in ours)
    assert "create_shipment" in text
    assert "ORDER-1" in ours[-1].getMessage()
    assert MARK not in text
    # Every logger: httpcore2 traces the headers of an answer at DEBUG, but never a credential.
    assert not [secret for secret in (PASSWORD, "c2hvcD") if secret in caplog.text]


def test_an_incomplete_configuration_names_every_key_at_once() -> None:
    settings = make_settings("http://127.0.0.1:9", password="", username="")
    with pytest.raises(ConfigurationError) as caught:
        create_transport(settings)
    assert [problem.field for problem in caught.value.problems] == ["gls.username", "gls.password"]


@pytest.mark.parametrize("content", [None, b"no certificate"], ids=["absent", "invalid"])
def test_an_unusable_certificate_file_is_a_configuration_error(tmp_path: Path, content: bytes | None) -> None:
    file = tmp_path / f"{MARK}.pem"
    if content is not None:
        file.write_bytes(content)
    with pytest.raises(ConfigurationError, match=r"gls\.ca_file") as caught:
        create_transport(make_settings("https://gls.example.com", ca_file=str(file)))
    assert MARK not in str(caught.value)
