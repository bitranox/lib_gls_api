"""What is typed on the command line is what reaches GLS: every option, the day and the profile (review TD2, TD3)."""

from __future__ import annotations

import base64
import json
from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import PREFIX, FakeServer, Recorded, Reply, answer, make_settings, running_server
from lib_layered_config import Layer, deploy_config

from lib_gls_api import PickupOrder, __init__conf__, create_client
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

CREATED = {
    "CreatedShipment": {
        "ParcelData": [{"TrackID": "ABCD1234"}],
        "PrintData": [{"Data": base64.b64encode(b"%PDF label").decode(), "LabelFormat": "PDF"}],
    }
}
SHIPMENT = {
    "consignee": {"address": {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}},
    "parcels": [{"weight": "2.5"}],
    "references": ["ORDER-1"],
}
PRINTING = {"kind": "return_labels", "outputs": [{"format": "PNG"}]}
REPRINT = ("reprint", "--track-id", "ABCD1234", "--out", "{labels}")
ADDRESS = ("parcelshops", "address", "--country", "AT", "--zip", "1010")
NEAR = ("parcelshops", "near", "--latitude", "48.2", "--longitude", "16.37")
NEAR_WIRE = {"Latitude": "48.2", "Longitude": "16.37", "Distance": "30"}
ROUTE = ("allowed-services", "--from", "AT:1010", "--to", "DE:10115")
ROUTE_WIRE = {"Source": {"CountryCode": "AT", "ZIPCode": "1010"}, "Destination": {"CountryCode": "DE", "ZIPCode": "10115"}}
DAYS = ("track", "--from", "2027-01-01", "--to", "2027-01-04")
DAYS_WIRE = {"DateFrom": "2027-01-01", "DateTo": "2027-01-04"}
PICKUP = ("pickup", "--date", "2027-01-04", "--parcels", "2")
PICKUP_WIRE = {"ContactID": "1234567", "PreferredPickUpDate": "2027-01-04", "NumberOfParcels": 2, "Product": "PARCEL"}
A_UUID = "01890a5d-ac96-774b-bcce-b302099a8057"

#: A command line, and the whole JSON body it must send.
SENT: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (REPRINT, {"TrackID": "ABCD1234", "PrintingOptions": {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PDF"}}}),
    (
        (*REPRINT, "--created-on", "2027-01-04", "--format", "ZEBRA", "--template", "ZPL_200"),
        {
            "TrackID": "ABCD1234",
            "CreationDate": "2027-01-04",
            "PrintingOptions": {"ReturnLabels": {"TemplateSet": "ZPL_200", "LabelFormat": "ZEBRA"}},
        },
    ),
    (PICKUP, PICKUP_WIRE),
    ((*PICKUP, "--product", "EXPRESS"), PICKUP_WIRE | {"Product": "EXPRESS"}),
    ((*PICKUP, "--weight", "12.5"), PICKUP_WIRE | {"ExpectedTotalWeight": "12.5"}),
    ((*PICKUP, "--hazardous"), PICKUP_WIRE | {"ContainsHazGoods": True}),
    ((*PICKUP, "--information", "Ring twice"), PICKUP_WIRE | {"AdditionalInformation": "Ring twice"}),
    ((*PICKUP, "--contact-id", "ID-1"), PICKUP_WIRE | {"ContactID": "ID-1"}),
    ((*ROUTE, "--contact-id", "ID-1"), ROUTE_WIRE | {"ContactID": "ID-1"}),
    ((*DAYS, "--track-id", "ABCD1234"), DAYS_WIRE | {"TrackID": "ABCD1234"}),
    ((*ADDRESS, "--street", "Main"), {"CountryCode": "AT", "ZIPCode": "1010", "Street": "Main"}),
    ((*ADDRESS, "--street-number", "7"), {"CountryCode": "AT", "ZIPCode": "1010", "StreetNumber": "7"}),
    ((*ADDRESS, "--city", "Vienna"), {"CountryCode": "AT", "ZIPCode": "1010", "City": "Vienna"}),
    ((*ADDRESS, "--province", "W"), {"CountryCode": "AT", "ZIPCode": "1010", "Province": "W"}),
    ((*ADDRESS, "--distance", "5", "--max", "2"), {"CountryCode": "AT", "ZIPCode": "1010", "Distance": "5", "MaxNumberOfShops": "2"}),
    ((*NEAR, "--distance", "5"), NEAR_WIRE | {"Distance": "5"}),
    ((*NEAR, "--type", "LOCKER"), NEAR_WIRE | {"ParcelShopType": "LOCKER"}),
    ((*NEAR, "--partner", "P1", "--partner", "P2"), NEAR_WIRE | {"PartnerIDs": ["P1", "P2"]}),
    *(
        (("track", option, value), {key: value})
        for option, key, value in (
            ("--track-id", "TrackID", "ABCD1234"),
            ("--parcel-number", "ParcelNumber", "12345678901"),
            ("--shipment-reference", "ShipmentReference", "S-1"),
            ("--parcel-reference", "ShipmentUnitReference", "P-1"),
            ("--partner-number", "PartnerParcelNumber", "PP-1"),
            ("--global-parcel-id", "GlobalShipmentUnitId", A_UUID),
            ("--global-shipment-id", "GlobalShipmentId", A_UUID),
        )
    ),
]


def _reply(request: Recorded) -> Reply:
    if "/shipments/reprintparcel" in request.path or request.path.endswith("/shipments"):
        return answer(CREATED)
    lists: dict[str, object] = {"UnitItems": [], "ParcelShop": [], "Shipments": [], "AllowedServices": []}
    return answer({"UnitDetail": {"TrackID": "ABCD1234"}, "EstimatedPickUpDate": "2027-01-05", **lists})


def _run(server: FakeServer, *argv: str) -> int:
    found = make_settings(server, http={"max_retries": 0})
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: found))


@pytest.mark.parametrize(("argv", "body"), SENT, ids=[" ".join(argv) for argv, _ in SENT])
def test_each_option_reaches_gls(argv: tuple[str, ...], body: dict[str, Any], tmp_path: Path) -> None:
    with running_server(_reply) as server:
        assert _run(server, *(part.format(labels=tmp_path) for part in argv)) in (0, 1)

    assert [sent.json for sent in server.requests] == [body]


@pytest.mark.parametrize(
    ("part", "key", "wire"),
    [
        ({"printing": PRINTING}, "PrintingOptions", {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PNG"}}),
        ({"custom_content": {"barcode": "A"}}, "CustomContent", {"Barcode": "A"}),
        ({"return_options": {"routing_info": False}}, "ReturnOptions", {"ReturnPrintData": True, "ReturnRoutingInfo": False}),
    ],
)
def test_each_part_of_a_request_file_reaches_gls(part: dict[str, Any], key: str, wire: dict[str, Any], tmp_path: Path) -> None:
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"shipment": SHIPMENT} | part), encoding="utf-8")
    with running_server(_reply) as server:
        assert _run(server, "ship", str(request), "--out", str(tmp_path / "labels")) == 0

    assert server.requests[0].json[key] == wire


@pytest.mark.parametrize("command", ["ship", "reprint"])
def test_the_file_options_choose_the_name_and_replace_a_file(command: str, tmp_path: Path) -> None:
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"shipment": SHIPMENT}), encoding="utf-8")
    (tmp_path / "order-1.pdf").write_bytes(b"old")
    what = (str(request),) if command == "ship" else ("--track-id", "ABCD1234")
    with running_server(_reply) as server:
        assert _run(server, command, *what, "--out", str(tmp_path), "--stem", "order", "--overwrite") == 0

    assert (tmp_path / "order-1.pdf").read_bytes() == b"%PDF label"


@pytest.mark.parametrize(
    ("argv", "says"),
    [((*REPRINT, "--template", "ZPL_200"), "--template needs --format"), (("reprint", "--out", "{labels}"), "name the parcel")],
)
def test_a_reprint_that_is_not_clear_is_refused(argv: tuple[str, ...], says: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([]) as server:
        assert _run(server, *(part.format(labels=tmp_path) for part in argv), "--json") == 2

    assert server.requests == []
    assert says in json.loads(capsys.readouterr().out)["error"]["message"]


def test_the_end_of_day_closes_the_day_that_was_named() -> None:
    with running_server([answer({"Shipments": []})]) as server:
        assert _run(server, "end-of-day", "2027-01-04", "--yes") == 0

    (sent,) = server.requests
    assert (sent.path, sent.query) == (PREFIX + "/shipments/endofday", [("date", "2027-01-04")])


def test_the_contact_id_of_the_order_wins_over_the_default() -> None:
    with running_server([answer({"EstimatedPickUpDate": "2027-01-05"})]) as server, create_client(make_settings(server, contact_id="DEFAULT")) as gls:
        gls.order_pickup(PickupOrder(preferred_date=date(2027, 1, 4), parcels=1, contact_id="ORDER"))

    assert server.requests[0].json["ContactID"] == "ORDER"


def test_a_profile_file_is_read_only_when_the_profile_is_named(tmp_path: Path) -> None:
    with running_server(_reply) as plain, running_server(_reply) as profiled:
        _deploy(tmp_path, plain, profile=None)
        _deploy(tmp_path, profiled, profile="staging")

        assert main(["track", "--track-id", "ABCD1234"]) == 0
        assert (len(plain.requests), len(profiled.requests)) == (1, 0)
        assert main(["--profile", "staging", "track", "--track-id", "ABCD1234"]) == 0
        assert (len(plain.requests), len(profiled.requests)) == (1, 1)


def _deploy(folder: Path, server: FakeServer, *, profile: str | None) -> None:
    source = folder / "config.toml"
    source.write_text(
        f'[gls]\nbase_url = "{server.url}"\npath_prefix = "{PREFIX}"\nauth = "basic"\nusername = "u"\npassword = "p"\n',
        encoding="utf-8",
    )
    assert deploy_config(
        source,
        vendor=__init__conf__.LAYEREDCONF_VENDOR,
        app=__init__conf__.LAYEREDCONF_APP,
        slug=__init__conf__.LAYEREDCONF_SLUG,
        targets=[Layer.USER],
        profile=profile,
    )


def test_a_profile_without_any_file_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The environment still applies: a mistyped name would reach whatever system it names.
    with running_server(_reply) as elsewhere:
        _deploy(tmp_path, elsewhere, profile="staging")
        for key, value in {"BASE_URL": elsewhere.url, "PATH_PREFIX": PREFIX, "AUTH": "basic", "USERNAME": "u", "PASSWORD": "p"}.items():
            monkeypatch.setenv(f"LIB_GLS_API___GLS__{key}", value)

        assert main(["--profile", "stagign", "track", "--track-id", "ABCD1234"]) == 2
        assert elsewhere.requests == []
        assert "stagign" in capsys.readouterr().err
