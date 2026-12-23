"""Cancelling several parcels: what is sent, when it stops, and what is known of each one afterwards."""

from __future__ import annotations

import json
import logging
import signal
import sys
import threading
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import Behaviour, Hangup, Recorded, Silent, answer, make_settings, refusal, refusing_port, running_server, token

from lib_gls_api import Address, CreatedShipment, ParcelData, ParcelIdentifier, create_client
from lib_gls_api.cancellation import cancel_each
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from fake_gls import FakeServer

    from lib_gls_api import GlsSettings, ShipmentCancellation
    from lib_gls_api.application.handover import SendRecord

pytestmark = pytest.mark.os_agnostic

THREE = ("AAAA0001", "BBBB0002", "CCCC0003")
CANCELLED = answer({"result": "CANCELLED"})
SCANNED = answer({"result": "SCANNED"})
UNREADABLE = answer(["odd"])
REFUSED = refusal("INVALID_FIELD_VALUE", "TrackID")
BROKEN = refusal(None, status=500)
DENIED = refusal(None, status=401)
#: The write is given up quickly where the server never answers.
ONCE = {"request_timeout": 0.5, "max_retries": 0}


def _asked(server: FakeServer) -> list[str]:
    return [sent.path.rsplit("/", 1)[-1] for sent in server.requests]


def _failed(done: ShipmentCancellation) -> list[tuple[str, str, bool]]:
    return [(item.track_id, str(item.error.outcome), item.tried) for item in done.failed]


def _exchange(second: str) -> CreatedShipment:
    return CreatedShipment(parcels=(ParcelData.model_validate({"TrackID": "AAAA0001", "ExchangeParcelID": second}),))


def test_a_parcel_named_twice_is_cancelled_once() -> None:
    with running_server([CANCELLED, CANCELLED, BROKEN]) as server, create_client(make_settings(server)) as gls:
        done = gls.cancel_shipment(["AAAA0001", "BBBB0002", "AAAA0001"])

    assert (_asked(server), done.accepted) == (["AAAA0001", "BBBB0002"], True)


def test_the_second_parcel_of_an_exchange_is_cancelled_too() -> None:
    with running_server([CANCELLED, SCANNED]) as server, create_client(make_settings(server)) as gls:
        done = gls.cancel_shipment(_exchange("XCHG0001"))

    assert (_asked(server), done.accepted) == (["AAAA0001", "XCHG0001"], False)


def test_an_exchange_parcel_that_cannot_be_named_is_reported_and_does_not_stop_the_first() -> None:
    with running_server([CANCELLED]) as server, create_client(make_settings(server)) as gls:
        done = gls.cancel_shipment(_exchange("no/such-id"))

    assert (_asked(server), _failed(done)) == (["AAAA0001"], [("no/such-id", "not_sent", False)])


@pytest.mark.parametrize("operation", ["create_shipment", "reprint_parcel"])
def test_the_log_of_a_created_exchange_names_both_parcels(operation: str, caplog: pytest.LogCaptureFixture) -> None:
    to = Address(name1="Erika Example", street="Sample Street", zip_code="1010", city="Vienna", country_code="AT")
    created = {"CreatedShipment": {"ParcelData": [{"TrackID": "AAAA0001", "ExchangeParcelID": "XCHG0001"}]}}
    with caplog.at_level(logging.INFO, logger="lib_gls_api"), running_server([answer(created)]) as server, create_client(make_settings(server)) as gls:
        if operation == "create_shipment":
            gls.ship(to, weights=["2"], reference="ORDER-1")
        else:
            gls.reprint_parcel(ParcelIdentifier(track_id="ZZZZ0009"))

    assert f"{operation}: HTTP 200. TrackIDs: AAAA0001, XCHG0001" in caplog.messages


@pytest.mark.parametrize("first", [REFUSED, BROKEN, UNREADABLE, SCANNED], ids=["refused", "server error", "unreadable", "scanned"])
def test_what_concerns_one_parcel_does_not_stop_the_others(first: Behaviour) -> None:
    with running_server([first, CANCELLED, CANCELLED]) as server, create_client(make_settings(server)) as gls:
        gls.cancel_shipment(THREE)

    assert _asked(server) == list(THREE)


@pytest.mark.parametrize(
    ("first", "outcome"),
    [
        (DENIED, "refused"),
        (refusal(None, status=403), "refused"),
        (refusal("ACCESS_TO_SHIPPER_DENIED"), "refused"),
        (refusal(None, status=429), "refused"),
        (refusal(None, status=490), "refused"),
        (Silent(), "unknown"),
        (Hangup(), "unknown"),
    ],
    ids=["401", "403", "shipper", "429", "490", "timeout", "hangup"],
)
def test_what_must_hit_all_stops_and_the_rest_was_not_sent(first: Behaviour, outcome: str) -> None:
    with running_server([CANCELLED, first]) as server, create_client(make_settings(server, http=ONCE)) as gls:
        done = gls.cancel_shipment([*THREE, "DDDD0004"])

    assert _asked(server) == ["AAAA0001", "BBBB0002"]
    assert len(done.parcels) == 1
    assert _failed(done) == [("BBBB0002", outcome, True), ("CCCC0003", "not_sent", False), ("DDDD0004", "not_sent", False)]


def test_without_a_connection_only_the_first_is_tried() -> None:
    with create_client(make_settings(f"http://127.0.0.1:{refusing_port()}", http=ONCE)) as gls:
        done = gls.cancel_shipment(THREE)

    assert _failed(done) == [(track, "not_sent", track == "AAAA0001") for track in THREE]


def test_without_a_token_only_the_first_is_tried() -> None:
    with running_server([token(more={"access_token": None})]) as server, create_client(make_settings(server, http=ONCE, auth="oauth2")) as gls:
        done = gls.cancel_shipment(THREE)

    assert (len(server.requests), _failed(done)) == (1, [(track, "not_sent", track == "AAAA0001") for track in THREE])


def _run(settings: GlsSettings, *argv: str) -> int:
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: settings))


@pytest.mark.parametrize(
    ("script", "outcome", "counts"),
    [
        ([CANCELLED, REFUSED, BROKEN], "unknown", "1 cancelled, 1 not cancelled, 1 not known, 0 not tried"),
        ([CANCELLED, REFUSED, REFUSED], "completed", "1 cancelled, 2 not cancelled, 0 not known, 0 not tried"),
        ([REFUSED, UNREADABLE, REFUSED], "completed", "0 cancelled, 2 not cancelled, 1 not known, 0 not tried"),
        ([CANCELLED, DENIED], "completed", "1 cancelled, 1 not cancelled, 0 not known, 1 not tried"),
        ([SCANNED, DENIED], "refused", "0 cancelled, 2 not cancelled, 0 not known, 1 not tried"),
        ([DENIED], "refused", "0 cancelled, 1 not cancelled, 0 not known, 2 not tried"),
        ([REFUSED, REFUSED, REFUSED], "refused", "0 cancelled, 3 not cancelled, 0 not known, 0 not tried"),
        ([Hangup()], "unknown", "0 cancelled, 0 not cancelled, 1 not known, 2 not tried"),
    ],
)
def test_the_command_says_what_is_known_of_all(script: list[Behaviour], outcome: str, counts: str, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server(script) as server:
        assert _run(make_settings(server, http=ONCE), "cancel", *THREE, "--json") == 2

    found = json.loads(capsys.readouterr().out)
    assert found["error"]["outcome"] == outcome
    assert found["error"]["message"].endswith(f"; {counts}")
    named = [item["track_id"] for item in found["data"]["parcels"]] + [item["track_id"] for item in found["data"]["failed"]]
    assert sorted(named) == list(THREE)


def test_the_command_without_a_connection_says_that_nothing_was_sent(capsys: pytest.CaptureFixture[str]) -> None:
    settings = make_settings(f"http://127.0.0.1:{refusing_port()}", http=ONCE)
    assert _run(settings, "cancel", *THREE, "--json") == 2

    found = json.loads(capsys.readouterr().out)
    assert found["error"]["outcome"] == "not_sent"
    assert [item["tried"] for item in found["data"]["failed"]] == [True, False, False]


def test_the_command_cancels_a_parcel_named_twice_once() -> None:
    with running_server([CANCELLED, BROKEN]) as server:
        assert _run(make_settings(server), "cancel", "AAAA0001", "AAAA0001") == 0


@pytest.mark.os_posix
def test_an_interrupt_names_what_is_cancelled_what_is_not_known_and_what_was_never_sent(caplog: pytest.LogCaptureFixture) -> None:
    script: list[Behaviour] = [CANCELLED, REFUSED, BROKEN]

    def serve(_: Recorded) -> Behaviour:
        if script:
            return script.pop(0)
        assert sys.platform != "win32"
        main_thread = threading.main_thread().ident
        assert main_thread is not None
        signal.pthread_kill(main_thread, signal.SIGINT)
        return Silent()

    tracks = [*THREE, "DDDD0004", "EEEE0005", "FFFF0006"]
    with running_server(serve) as server, create_client(make_settings(server)) as gls, pytest.raises(KeyboardInterrupt):
        gls.cancel_shipment(tracks)

    assert caplog.messages[-1] == (
        "cancel_shipment: interrupted. Cancelled: AAAA0001. Not cancelled: BBBB0002. Not known: CCCC0003, DDDD0004. Never sent: EEEE0005, FFFF0006"
    )


def test_an_interrupt_before_the_request_left_counts_the_parcel_as_never_sent(caplog: pytest.LogCaptureFixture) -> None:
    def interrupted(track_id: str, record: SendRecord) -> Any:
        assert (track_id, record.sent) == ("AAAA0001", False)
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        cancel_each(THREE, interrupted)

    assert caplog.messages == ["cancel_shipment: interrupted. Cancelled: none. Not cancelled: none. Not known: none. Never sent: AAAA0001, BBBB0002, CCCC0003"]
