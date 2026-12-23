"""Cancelling every parcel of a shipment: GLS knows only one parcel at a time."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from fake_gls import PREFIX, answer, make_settings, refusal, running_server

from lib_gls_api import CreatedShipment, ParcelData, RequestValueError, create_client
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from fake_gls import FakeServer

pytestmark = pytest.mark.os_agnostic

FIRST = {"TrackID": "AAAA0001", "result": "CANCELLED"}
SECOND = {"TrackID": "BBBB0002", "result": "CANCELLATION_PENDING"}


def _created(*track_ids: str) -> CreatedShipment:
    return CreatedShipment(parcels=tuple(ParcelData.model_validate({"TrackID": track_id}) for track_id in track_ids))


def test_every_parcel_of_a_created_shipment_is_cancelled() -> None:
    with running_server([answer(FIRST), answer(SECOND)]) as server, create_client(make_settings(server)) as gls:
        done = gls.cancel_shipment(_created("AAAA0001", "BBBB0002"))

    assert [sent.path for sent in server.requests] == [f"{PREFIX}/shipments/cancel/{track}" for track in ("AAAA0001", "BBBB0002")]
    assert (done.accepted, [item.track_id for item in done.parcels], done.failed) == (True, ["AAAA0001", "BBBB0002"], ())


def test_a_failure_does_not_stop_the_other_parcels() -> None:
    with running_server([refusal(None, status=500), answer(SECOND)]) as server, create_client(make_settings(server)) as gls:
        done = gls.cancel_shipment(["AAAA0001", "BBBB0002"])

    assert len(server.requests) == 2
    assert not done.accepted
    assert [(item.track_id, item.error.outcome) for item in done.failed] == [("AAAA0001", "unknown")]
    assert [item.track_id for item in done.parcels] == ["BBBB0002"]


def test_a_parcel_already_scanned_is_not_accepted() -> None:
    with running_server([answer({"TrackID": "AAAA0001", "result": "SCANNED"})]) as server, create_client(make_settings(server)) as gls:
        assert not gls.cancel_shipment(["AAAA0001"]).accepted


@pytest.mark.parametrize("given", [[], "AAAA0001", ["AAAA0001", "no/such"]], ids=["none", "a bare string", "one bad"])
def test_nothing_is_sent_when_the_list_is_wrong(given: list[str]) -> None:
    with running_server([]) as server, create_client(make_settings(server)) as gls, pytest.raises(RequestValueError):
        gls.cancel_shipment(given)

    assert server.requests == []


def _run(server: FakeServer, *argv: str) -> int:
    found = make_settings(server)
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: found))


def test_the_command_takes_several_track_ids(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer(FIRST), answer(SECOND)]) as server:
        assert _run(server, "cancel", "AAAA0001", "BBBB0002", "--json") == 0

    data = json.loads(capsys.readouterr().out)["data"]
    assert [item["result"] for item in data["parcels"]] == ["CANCELLED", "CANCELLATION_PENDING"]


def test_the_command_names_what_was_cancelled_and_what_was_not(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer(FIRST), refusal(None, status=500)]) as server:
        assert _run(server, "cancel", "AAAA0001", "BBBB0002", "--json") == 2

    found = json.loads(capsys.readouterr().out)
    assert (found["ok"], found["error"]["outcome"]) == (False, "unknown")
    assert [item["track_id"] for item in found["data"]["parcels"]] == ["AAAA0001"]
    assert [item["track_id"] for item in found["data"]["failed"]] == ["BBBB0002"]
