"""A parcel exists once GLS has answered: what can be read of an answer reaches the caller, and what cannot is said."""

from __future__ import annotations

import base64
import json
import logging
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import answer, make_settings, running_server

from lib_gls_api import Address, CompletedButUnreadableError, CreatedShipment, ParcelIdentifier, create_client
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment
from lib_gls_api.models._base import read_answer
from lib_gls_api.models.operations import EndOfDayReport, ValidationReport
from lib_gls_api.models.tracking import ParcelDetails, TrackedParcels

if TYPE_CHECKING:
    from pathlib import Path

    from lib_gls_api.models._base import AnswerModel

pytestmark = pytest.mark.os_agnostic

PDF = b"%PDF-1.4 label"
FILE = {"Data": base64.b64encode(PDF).decode(), "LabelFormat": "PDF"}
GOOD = {"TrackID": "AAAA0001"}
MARK = "Erika-Marker"
TO = Address(name1="Erika Example", street="Sample Street 1", zip_code="1010", city="Vienna", country_code="AT")


def _created(**body: Any) -> CreatedShipment:
    return read_answer(CreatedShipment, json.dumps({"ParcelData": [GOOD]} | body).encode())


# --- lists of texts ----------------------------------------------------------------------------

ODD = [1001, "A", None, 2.5, True, {MARK: 1}, ["B"]]
READ = ("1001", "A", "2.5")
TEXT_LISTS: list[Any] = [
    pytest.param(CreatedShipment, {"ParcelData": [GOOD], "ShipmentReference": ODD}, ("references",), id="shipment references"),
    pytest.param(CreatedShipment, {"ParcelData": [GOOD], "GDPR": ODD}, ("gdpr_lines",), id="gdpr"),
    pytest.param(
        CreatedShipment,
        {"ParcelData": [GOOD | {"ShipmentUnitReference": ODD}]},
        (
            "parcels",
            0,
            "references",
        ),
        id="parcel references",
    ),
    pytest.param(
        ValidationReport,
        {"success": False, "validationResult": {"Issues": [{"Parameters": ODD}]}},
        (
            "issues",
            0,
            "parameters",
        ),
        id="issue parameters",
    ),
    pytest.param(
        EndOfDayReport,
        {"Shipments": [{"ShipmentUnit": [{"ShipmentUnitReference": ODD}]}]},
        (
            "shipments",
            0,
            "parcels",
            0,
            "references",
        ),
        id="closed parcel",
    ),
    pytest.param(
        TrackedParcels,
        {"UnitItems": [{"ShipmentReference": ODD}]},
        (
            "parcels",
            0,
            "shipment_references",
        ),
        id="found shipment",
    ),
    pytest.param(
        TrackedParcels,
        {"UnitItems": [{"ShipmentUnitReference": ODD}]},
        (
            "parcels",
            0,
            "parcel_references",
        ),
        id="found parcel",
    ),
    pytest.param(ParcelDetails, {"ShipmentReference": ODD}, ("shipment_references",), id="details shipment"),
    pytest.param(ParcelDetails, {"ShipmentUnitReference": ODD}, ("parcel_references",), id="details parcel"),
]


@pytest.mark.parametrize(("kind", "body", "path"), TEXT_LISTS)
def test_an_odd_entry_of_a_text_list_costs_only_itself(
    kind: type[AnswerModel], body: Any, path: tuple[str | int, ...], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="lib_gls_api"):
        texts: Any = read_answer(kind, json.dumps(body).encode()).model_dump()
    for step in path:
        texts = texts[step]

    assert texts == READ
    (line,) = [record.getMessage() for record in caplog.records]
    assert "3 " in line
    assert MARK not in line


# --- files and parcels -------------------------------------------------------------------------


@pytest.mark.parametrize("odd", [{"Data": "%%"}, {"Data": MARK + "!"}, {"Data": 7}, {"Data": " "}, {"Data": ""}, {"LabelFormat": "PDF"}, "text", 7], ids=repr)
def test_an_unreadable_file_costs_only_itself_and_is_counted(odd: object, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="lib_gls_api"):
        created = _created(PrintData=[odd, FILE, odd])

    assert created.track_ids == ("AAAA0001",)
    assert ([file.data for file in created.documents], created.unreadable_documents) == ([PDF], 2)
    assert len(caplog.records) == 1
    assert MARK not in caplog.text


@pytest.mark.parametrize("odd", [{"ParcelNumber": "1"}, {"TrackID": None}, {"TrackID": ""}, {"TrackID": {MARK: 1}}, "text"], ids=repr)
def test_a_parcel_without_a_track_id_does_not_cost_the_others(odd: object, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="lib_gls_api"):
        created = _created(ParcelData=[GOOD, odd, {"TrackID": "BBBB0002"}])

    assert (created.track_ids, created.unreadable_parcels) == (("AAAA0001", "BBBB0002"), 1)
    assert len(caplog.records) == 1
    assert MARK not in caplog.text


def test_a_track_id_sent_as_a_number_is_a_text() -> None:
    assert _created(ParcelData=[{"TrackID": 12345678}]).track_ids == ("12345678",)


def test_an_answer_without_anything_odd_counts_nothing() -> None:
    created = _created(PrintData=[FILE])

    assert (created.unreadable_documents, created.unreadable_parcels) == (0, 0)


def test_the_counts_survive_being_stored() -> None:
    created = _created(ParcelData=[GOOD, {}], PrintData=[FILE, {"Data": "%%"}])

    assert CreatedShipment.model_validate_json(created.model_dump_json()) == created
    assert CreatedShipment.model_validate(created.model_dump()) == created
    assert (created.unreadable_documents, created.unreadable_parcels) == (1, 1)


@pytest.mark.parametrize("lines", [[["a"]], [["a", 1]], [[1, 2, 3]], ["text"], [7]], ids=repr)
def test_malformed_service_lines_cost_only_themselves(lines: object) -> None:
    created = _created(ParcelData=[GOOD | {"ServiceArea": {"Service": [{"Header": "H", "Information": lines}]}}])

    assert (created.track_ids, created.parcels[0].services[0].header, created.parcels[0].services[0].values) == (("AAAA0001",), "H", ())


# --- no parcel at all --------------------------------------------------------------------------


@pytest.mark.parametrize("shipment", [{}, {"ParcelData": None}, {"ParcelData": []}, {"ParcelInfo": [GOOD]}, {"ParcelData": [{}, {"TrackID": ""}]}], ids=repr)
@pytest.mark.parametrize("operation", ["create_shipment", "reprint_parcel"])
def test_an_answer_without_a_parcel_is_unreadable_and_kept(operation: str, shipment: dict[str, Any]) -> None:
    with (
        running_server([answer({"CreatedShipment": shipment})]) as server,
        create_client(make_settings(server)) as gls,
        pytest.raises(CompletedButUnreadableError) as caught,
    ):
        if operation == "create_shipment":
            gls.ship(TO, weights=["2"], reference="ORDER-1")
        else:
            gls.reprint_parcel(ParcelIdentifier(shipment_reference="ORDER-1"))

    assert (caught.value.outcome, caught.value.references, json.loads(caught.value.body)) == ("completed", ("ORDER-1",), {"CreatedShipment": shipment})


# --- the command line --------------------------------------------------------------------------


def _request(tmp_path: Path, *, parcels: int = 1, **more: Any) -> str:
    address = {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    shipment = {"consignee": {"address": address}, "parcels": [{"weight": "2.5"}] * parcels, "references": ["ORDER-1"]}
    services = more.pop("services", None)
    if services:  # GLS picks the parcel up, so it asks for more
        shipment["consignee"] = {"address": address | {"contact_person": "Erika Example", "phone": "43 1 234567"}}
        shipment["shipper"] = {"alternative_address": address}
    path = tmp_path / "request.json"
    path.write_text(json.dumps({"shipment": shipment | ({"services": services} if services else {})} | more), encoding="utf-8")
    return str(path)


def _run(created: dict[str, Any], *argv: str) -> int:
    with running_server([answer({"CreatedShipment": created})]) as server:
        found = make_settings(server, http={"max_retries": 0})
        return main(list(argv), environment=CliEnvironment(load=lambda _profile: found))


@pytest.mark.parametrize("command", ["ship", "reprint"])
def test_the_command_saves_the_good_file_and_says_that_one_is_missing(command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    created = {"ParcelData": [GOOD], "PrintData": [FILE, {"Data": "@"}]}
    what = [_request(tmp_path)] if command == "ship" else ["--track-id", "AAAA0001"]

    assert _run(created, command, *what, "--out", str(tmp_path / "labels"), "--json") == 0

    shown = capsys.readouterr()
    data = json.loads(shown.out)["data"]
    assert ([parcel["track_id"] for parcel in data["parcels"]], data["unreadable_documents"]) == (["AAAA0001"], 1)
    assert [path.read_bytes() for path in (tmp_path / "labels").iterdir()] == [PDF]
    assert "1 label file" in shown.err
    assert "reprint --track-id AAAA0001" in shown.err


def test_the_command_says_that_no_label_came(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    created = {"ParcelData": [GOOD, {"TrackID": "BBBB0002"}]}

    assert _run(created, "ship", _request(tmp_path, parcels=2), "--out", str(tmp_path / "labels")) == 0

    shown = capsys.readouterr().err
    assert "no label" in shown
    assert "reprint --track-id AAAA0001" in shown
    assert "reprint --track-id BBBB0002" in shown


@pytest.mark.parametrize(
    "more",
    [
        {"return_options": {"print_data": False}},
        {"printing": {"kind": "default_printers"}},
        {"printing": {"kind": "named_printers", "label_printer": "P1"}},
        {"services": [{"kind": "pick_and_ship", "pickup_date": "2027-01-05"}]},
        {"services": [{"kind": "pick_and_return", "pickup_date": "2027-01-05"}]},
    ],
    ids=["not asked", "default printers", "named printers", "pick and ship", "pick and return"],
)
def test_the_command_is_silent_where_no_label_belongs(more: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run({"ParcelData": [GOOD]}, "ship", _request(tmp_path, **more), "--out", str(tmp_path / "labels")) == 0

    assert capsys.readouterr().err == ""


def test_the_command_says_that_gls_named_fewer_parcels(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    created = {"ParcelData": [GOOD, {"ParcelNumber": "2"}], "PrintData": [FILE]}

    assert _run(created, "ship", _request(tmp_path, parcels=3), "--out", str(tmp_path / "labels"), "--json") == 0

    shown = capsys.readouterr()
    assert json.loads(shown.out)["data"]["unreadable_parcels"] == 1
    assert "1 of 3 parcels" in shown.err


def test_an_answer_as_asked_warns_of_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    created = {"ParcelData": [GOOD], "PrintData": [FILE]}

    assert _run(created, "ship", _request(tmp_path), "--out", str(tmp_path / "labels")) == 0

    assert capsys.readouterr().err == ""
