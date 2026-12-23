"""An answer means the same whatever the letter case of its keys: GLS's samples and specification differ."""

from __future__ import annotations

import json
from datetime import date
from typing import TYPE_CHECKING, Any, cast

import pytest
from fake_gls import Reply, answer, make_settings, running_server

from lib_gls_api import CreatedShipment, Outcome, UnexpectedResponseError, create_client
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment
from lib_gls_api.models._base import AnswerFormatError, read_answer
from lib_gls_api.models.operations import AllowedServices, Cancellation, EndOfDayReport, ValidationReport, WeightUpdate
from lib_gls_api.models.parcelshops import ParcelShop, ParcelShops
from lib_gls_api.models.pickups import PickupConfirmation
from lib_gls_api.models.tracking import ParcelDetails, ProofOfDelivery, TrackedParcels

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from lib_gls_api.models._base import AnswerModel

pytestmark = pytest.mark.os_agnostic

ADDRESS = {"Name1": "Example", "ZIPCode": "1010", "eMail": "shop@example.com"}
SPAN = {"From": 25200000, "To": 61200000}
SHOP = {
    "ParcelShopID": "S1",
    "Address": ADDRESS,
    "Location": {"Latitude": "48.2", "Longitude": "16.4"},
    "WorkingDay": [{"DayOfWeek": "MON", "OpeningHours": {"OpeningHours": [SPAN]}, "Breaks": [{"OpeningHours": SPAN}]}],
    "Holidays": [{"StartDate": "2027-01-01", "EndDate": "2027-01-02"}],
}
PARCEL = {
    "TrackID": "AAAA0001",
    "Barcodes": {"Primary2D": "A B "},
    "ServiceArea": {"Service": [{"Header": "H", "Information": [{"Name": "N", "Value": "V"}]}]},
    "ExpressData": {"KurierTourNumber": "", "Kurier1D": "K1"},
    "ExpressArea": {"TourNumber": "T9", "ImportStation": "I"},
    "MondialRelayArea": {"MondialRelayNumber": "M1"},
}
FILE = {"Data": "JVBERg==", "LabelFormat": "PDF"}

ANSWERS: dict[str, tuple[type[AnswerModel], dict[str, Any], str | None]] = {
    "created": (CreatedShipment, {"CreatedShipment": {"ParcelData": [PARCEL, {}], "PrintData": [FILE, {"Data": "@"}], "GDPR": ["G"]}}, "CreatedShipment"),
    "validated": (ValidationReport, {"success": False, "validationResult": {"Issues": [{"Rule": "COMMON", "Parameters": ["P"]}]}}, None),
    "cancelled": (Cancellation, {"TrackID": "A", "result": "CANCELLED"}, None),
    "services": (AllowedServices, {"AllowedServices": [{"ProductName": "PARCEL"}, {"ServiceName": "service_tyre"}]}, None),
    "end of day": (EndOfDayReport, {"Shipments": [{"Shipper": {"Address": ADDRESS}, "ShipmentUnit": [{"TrackID": "A", "Weight": "2"}]}]}, None),
    "weight": (WeightUpdate, {"UpdatedWeight": "2.5"}, None),
    "found": (TrackedParcels, {"UnitItems": [{"TrackID": "A", "Status": "DELIVERED"}]}, None),
    "details": (
        ParcelDetails,
        {
            "UnitDetail": {
                "Service": [{"Service": {"ServiceName": "S1"}}],
                "ShipmentService": [{"ShopDelivery": {"ServiceName": "S2"}}],
                "History": [{"LocationCode": "L"}],
            }
        },
        "UnitDetail",
    ),
    "proof": (ProofOfDelivery, {"PODItem": {"ImageData": "JVBERg=="}}, "PODItem"),
    "pickup": (PickupConfirmation, {"PreferredPickUpDate": "2027-01-05"}, None),
    "pickup, other key": (PickupConfirmation, {"EstimatedPickUpDate": "2027-01-05"}, None),
    "shop": (ParcelShop, SHOP, None),
    "shops": (ParcelShops, {"ParcelShop": [SHOP]}, None),
}


def _spelled(value: object, how: Callable[[str], str]) -> object:
    if isinstance(value, dict):
        return {how(key): _spelled(item, how) for key, item in cast("dict[str, object]", value).items()}
    return [_spelled(item, how) for item in cast("list[object]", value)] if isinstance(value, list) else value


@pytest.mark.parametrize("how", [str.lower, str.upper, str.swapcase], ids=["lower", "upper", "swapped"])
@pytest.mark.parametrize("name", ANSWERS)
def test_an_answer_means_the_same_in_any_letter_case(name: str, how: Callable[[str], str]) -> None:
    kind, body, key = ANSWERS[name]

    found = read_answer(kind, json.dumps(_spelled(body, how)).encode(), key=key)

    assert found == read_answer(kind, json.dumps(body).encode(), key=key)


def test_the_samples_above_reach_what_is_read_below_a_key() -> None:
    created = read_answer(CreatedShipment, json.dumps(ANSWERS["created"][1]).encode(), key="CreatedShipment")
    parcel = created.parcels[0]
    shop = read_answer(ParcelShop, json.dumps(SHOP).encode())
    details = read_answer(ParcelDetails, json.dumps(ANSWERS["details"][1]).encode(), key="UnitDetail")

    assert (parcel.services[0].values, parcel.mondial_relay_number) == ((("N", "V"),), "M1")
    assert (parcel.express.tour_number, parcel.express.import_station, parcel.express.barcode_1d) == ("T9", "I", "K1")
    assert (created.unreadable_parcels, created.unreadable_documents) == (1, 1)
    assert (shop.latitude, len(shop.opening_hours[0].open), len(shop.opening_hours[0].breaks)) == (48.2, 1, 1)
    assert details.service_names == ("S1", "S2")


@pytest.mark.parametrize(("data", "area"), [("TourNumber", "tourNumber"), ("tourNumber", "TourNumber")])
def test_express_data_wins_over_the_express_area_in_any_letter_case(data: str, area: str) -> None:
    body = {"ParcelData": [{"TrackID": "A", "ExpressData": {data: "own"}, "ExpressArea": {area: "area"}}]}

    assert read_answer(CreatedShipment, json.dumps(body).encode()).parcels[0].express.tour_number == "own"


@pytest.mark.parametrize("body", ['{"updatedweight": "1", "UpdatedWeight": "2"}', '{"UpdatedWeight": "2", "updatedweight": "1"}'])
def test_the_documented_spelling_wins_over_another(body: str) -> None:
    assert read_answer(WeightUpdate, body.encode()).weight == 2


# --- the shops of a country --------------------------------------------------------------------


@pytest.mark.parametrize("key", ["ParcelShop", "parcelShop", "PARCELSHOP"])
@pytest.mark.parametrize("shops", [[SHOP, SHOP], SHOP], ids=["list", "single"])
def test_the_shops_of_a_country_are_read_in_any_letter_case(key: str, shops: object) -> None:
    with running_server([answer({key: shops})]) as server, create_client(make_settings(server)) as gls, gls.open_parcel_shops("AT") as found:
        assert {shop.shop_id for shop in found} == {"S1"}


@pytest.mark.parametrize("body", [{"ParcelShop": []}, {"parcelshop": []}, {"ParcelShop": None}], ids=repr)
def test_a_country_may_have_no_shop(body: object) -> None:
    with running_server([answer(body)]) as server, create_client(make_settings(server)) as gls, gls.open_parcel_shops("AT") as found:
        assert list(found) == []


@pytest.mark.parametrize(
    "body", [{}, {"error": "boom"}, {"ParcelShops": [SHOP]}, {"ParcelShop": "x"}, {"ParcelShop": 7}, {"More": {"ParcelShop": [SHOP]}}], ids=repr
)
def test_an_answer_that_is_no_shop_list_is_not_a_country_without_shops(body: object) -> None:
    with (
        running_server([answer(body)]) as server,
        create_client(make_settings(server)) as gls,
        gls.open_parcel_shops("AT") as found,
        pytest.raises(UnexpectedResponseError) as caught,
    ):
        list(found)

    assert [problem.field for problem in caught.value.problems] == ["ParcelShop"]


@pytest.mark.parametrize("around", [b'\xef\xbb\xbf{"ParcelShop": %s}', b'{"note": "\xfc", "ParcelShop": %s}'], ids=["byte-order-mark", "odd-byte"])
def test_an_odd_byte_beside_the_shops_of_a_country_costs_no_shop(around: bytes) -> None:
    body = around.replace(b"%s", json.dumps([SHOP]).encode())
    with running_server([Reply(body=body)]) as server, create_client(make_settings(server)) as gls, gls.open_parcel_shops("AT") as found:
        assert [shop.shop_id for shop in found] == ["S1"]


def test_a_null_in_the_shop_list_of_a_country_is_no_shop() -> None:
    body = {"ParcelShop": [None, SHOP, None]}
    with running_server([answer(body)]) as server, create_client(make_settings(server)) as gls, gls.open_parcel_shops("AT") as found:
        assert [shop.shop_id for shop in found] == ["S1"]


LISTS: dict[str, tuple[type[AnswerModel], str]] = {
    "shops": (ParcelShops, "ParcelShop"),
    "parcels": (TrackedParcels, "UnitItems"),
    "closed shipments": (EndOfDayReport, "Shipments"),
    "services": (AllowedServices, "AllowedServices"),
}


@pytest.mark.parametrize(("kind", "key"), LISTS.values(), ids=LISTS)
def test_an_answer_with_other_content_but_no_list_cannot_be_read(kind: type[AnswerModel], key: str) -> None:
    with pytest.raises(AnswerFormatError) as caught:
        read_answer(kind, b'{"error": "boom"}')

    assert [(problem.field, problem.message) for problem in caught.value.problems] == [(key, "is missing")]


@pytest.mark.parametrize(("kind", "key"), LISTS.values(), ids=LISTS)
def test_an_empty_answer_and_an_empty_list_mean_nothing_found(kind: type[AnswerModel], key: str) -> None:
    bodies: tuple[dict[str, object], ...] = ({}, {key: []}, {key.upper(): None})
    for body in bodies:
        assert read_answer(kind, json.dumps(body).encode()) == kind()


def test_an_end_of_day_whose_answer_names_no_shipments_was_carried_out() -> None:
    with running_server([answer({"error": "boom"})]) as server, create_client(make_settings(server)) as gls, pytest.raises(UnexpectedResponseError) as caught:
        gls.end_of_day(date(2027, 1, 4))

    assert caught.value.outcome == Outcome.COMPLETED


def test_the_command_keeps_the_previous_file_when_the_answer_is_no_shop_list(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kept = tmp_path / "at.jsonl"
    kept.write_text("previous\n", encoding="utf-8")
    with running_server([answer({"error": "boom"})]) as server:
        found = make_settings(server)
        code = main(["parcelshops", "country", "AT", "--out", str(kept), "--overwrite", "--json"], environment=CliEnvironment(load=lambda _profile: found))

    assert code == 2
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "UnexpectedResponseError"
    assert kept.read_text(encoding="utf-8") == "previous\n"
