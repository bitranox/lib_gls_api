"""The client against a real HTTP server: each operation's request, its answer, and its errors."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import traceback
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import PREFIX, Behaviour, FakeServer, Recorded, Reply, answer, make_settings, refusal, running_server
from pydantic import ValidationError

from lib_gls_api import (
    Address,
    AddressSearch,
    ApiError,
    CashService,
    ClientDefaults,
    CompletedButUnreadableError,
    Consignee,
    CustomContent,
    DefaultPrinters,
    ExWorksService,
    GlsClient,
    GlsError,
    LocationSearch,
    NamedService,
    NetworkError,
    NotFoundError,
    Outcome,
    OutcomeUnknownError,
    Parcel,
    ParcelIdentifier,
    ParcelShopType,
    PickAndReturnService,
    PickAndShipService,
    PickupOrder,
    Place,
    Product,
    RequestValueError,
    ReturnLabels,
    ReturnOptions,
    ReturnQrFormat,
    ServiceName,
    Shipment,
    Shipper,
    ShopDeliveryService,
    ShopReturnService,
    UnreadableAnswerError,
    create_client,
    create_transport,
    parcel_shipment,
    pickup_shipment,
    shop_delivery_shipment,
    shop_return_shipment,
)
from lib_gls_api.application.operations import OPERATIONS

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.os_agnostic

DAY = date(2027, 1, 4)
CREATED = {"CreatedShipment": {"ParcelData": [{"TrackID": "ABCD1234"}, {"TrackID": "EFGH5678"}], "PrintData": [{"Data": "JVBERg==", "LabelFormat": "PDF"}]}}
PARCEL = ParcelIdentifier(track_id="ABCD1234", shipment_reference="S-1")
PDF_OUTPUT = {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PDF"}}
MARK = "Erika-Marker"


def make_address(**changes: Any) -> Address:
    values: dict[str, Any] = {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    return Address(**(values | changes))


ADDRESS_WIRE = {"Name1": "Erika Example", "CountryCode": "AT", "ZIPCode": "1010", "City": "Vienna", "Street": "Sample Street 1"}


def make_shipment(**changes: Any) -> Shipment:
    values: dict[str, Any] = {
        "consignee": Consignee(address=make_address()),
        "parcels": (Parcel(weight=Decimal("2.5"), references=("P-1",)), Parcel(weight=Decimal(4), references=("P-2",))),
        "references": ("ORDER-1", "ORDER-1B"),
    }
    return Shipment(**(values | changes))


SHIPMENT_WIRE = {
    "Consignee": {"Address": ADDRESS_WIRE},
    "ShipmentUnit": [{"Weight": "2.5", "ShipmentUnitReference": ["P-1"]}, {"Weight": "4", "ShipmentUnitReference": ["P-2"]}],
    "Product": "PARCEL",
    "ShipmentReference": ["ORDER-1", "ORDER-1B"],
    "Shipper": {"ContactID": "1234567"},
    "Middleware": "lib_gls_api",
}


def _open_shops(client: GlsClient) -> list[str]:
    with client.open_parcel_shops("at") as shops:
        return [shop.shop_id for shop in shops]


Call = tuple["Callable[[GlsClient], object]", str, str, "list[tuple[str, str]]", object, object, tuple[str, ...]]

#: For each operation: the call, method, path, query and body expected, an answer, and the references.
CALLS: dict[str, Call] = {
    "create_shipment": (
        lambda gls: gls.create_shipment(make_shipment()),
        "POST",
        "/shipments",
        [],
        {"Shipment": SHIPMENT_WIRE, "PrintingOptions": PDF_OUTPUT},
        CREATED,
        ("ORDER-1", "ORDER-1B", "P-1", "P-2"),
    ),
    "validate_shipment": (
        lambda gls: gls.validate_shipment(make_shipment()),
        "POST",
        "/shipments/validate",
        [],
        {"Shipment": SHIPMENT_WIRE},
        {"success": True, "validationResult": {}},
        (),
    ),
    "cancel_parcel": (
        lambda gls: gls.cancel_parcel("ABCD1234"),
        "POST",
        "/shipments/cancel/ABCD1234",
        [],
        None,
        {"TrackID": "ABCD1234", "result": "CANCELLED"},
        ("ABCD1234",),
    ),
    "allowed_services": (
        lambda gls: gls.allowed_services(Place(country_code="AT", zip_code="1010"), Place(country_code="DE", zip_code="10115"), contact_id="ID-9"),
        "POST",
        "/shipments/allowedservices",
        [],
        {"Source": {"CountryCode": "AT", "ZIPCode": "1010"}, "Destination": {"CountryCode": "DE", "ZIPCode": "10115"}, "ContactID": "ID-9"},
        {"AllowedServices": [{"ServiceName": "service_tyre"}]},
        (),
    ),
    "end_of_day": (
        lambda gls: gls.end_of_day(DAY),
        "POST",
        "/shipments/endofday",
        [("date", "2027-01-04")],
        None,
        {"Shipments": [{"ShipmentUnit": [{"TrackID": "ABCD1234"}]}]},
        ("2027-01-04",),
    ),
    "update_parcel_weight": (
        lambda gls: gls.update_parcel_weight(PARCEL, weight=12),
        "POST",
        "/shipments/updateparcelweight",
        [],
        {"TrackID": "ABCD1234", "ShipmentReference": "S-1", "Weight": "12"},
        {"UpdatedWeight": "12.0"},
        ("ABCD1234", "S-1"),
    ),
    "reprint_parcel": (
        lambda gls: gls.reprint_parcel(
            PARCEL,
            created_on=DAY,
            printing=ReturnLabels.png(),
            custom_content=CustomContent(barcode="A"),
            return_options=ReturnOptions(routing_info=False),
        ),
        "POST",
        "/shipments/reprintparcel",
        [],
        {
            "TrackID": "ABCD1234",
            "ShipmentReference": "S-1",
            "CreationDate": "2027-01-04",
            "PrintingOptions": {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PNG"}},
            "CustomContent": {"Barcode": "A"},
            "ReturnOptions": {"ReturnPrintData": True, "ReturnRoutingInfo": False},
        },
        CREATED,
        ("ABCD1234", "S-1"),
    ),
    "find_parcels": (
        lambda gls: gls.find_parcels(date_from=DAY, date_to=DAY, parcel=PARCEL),
        "POST",
        "/tracking/parcels",
        [],
        {"TrackID": "ABCD1234", "ShipmentReference": "S-1", "DateFrom": "2027-01-04", "DateTo": "2027-01-04"},
        {"UnitItems": [{"TrackID": "ABCD1234"}]},
        (),
    ),
    "parcel_details": (
        lambda gls: gls.parcel_details(PARCEL),
        "POST",
        "/tracking/parceldetails",
        [],
        {"TrackID": "ABCD1234", "ShipmentReference": "S-1"},
        {"UnitDetail": {"TrackID": "ABCD1234"}},
        (),
    ),
    "proof_of_delivery": (
        lambda gls: gls.proof_of_delivery(PARCEL),
        "POST",
        "/tracking/parcelpod",
        [],
        {"TrackID": "ABCD1234", "ShipmentReference": "S-1"},
        {"PODItem": {"TrackID": "ABCD1234", "ImageData": "JVBERg=="}},
        (),
    ),
    "parcel_shop": (lambda gls: gls.parcel_shop("040-1"), "GET", "/parcelshop/040-1", [], None, {"ParcelShopID": "040-1"}, ()),
    "open_parcel_shops": (_open_shops, "GET", "/parcelshop/country/AT", [], None, {"ParcelShop": [{"ParcelShopID": "040-1"}]}, ()),
    "parcel_shops_near_address": (
        lambda gls: gls.parcel_shops_near_address(AddressSearch(country_code="AT", zip_code="1010")),
        "POST",
        "/parcelshop/address",
        [],
        {"CountryCode": "AT", "ZIPCode": "1010"},
        {"ParcelShop": [{"ParcelShopID": "040-1"}]},
        (),
    ),
    "parcel_shops_near_location": (
        lambda gls: gls.parcel_shops_near_location(LocationSearch(latitude=48.2, longitude=16.37)),
        "POST",
        "/parcelshop/distance",
        [],
        {"Latitude": "48.2", "Longitude": "16.37", "Distance": "30"},
        {"ParcelShop": [{"ParcelShopID": "040-1"}]},
        (),
    ),
    "order_pickup": (
        lambda gls: gls.order_pickup(PickupOrder(preferred_date=DAY, parcels=2)),
        "POST",
        "/sporadiccollection",
        [],
        {"ContactID": "1234567", "PreferredPickUpDate": "2027-01-04", "NumberOfParcels": 2, "Product": "PARCEL"},
        {"EstimatedPickUpDate": "2027-01-05"},
        ("1234567", "2027-01-04"),
    ),
}

WRITES = [spec.name for spec in OPERATIONS if not spec.repeatable]
READS = [spec.name for spec in OPERATIONS if spec.repeatable]


def _client(server: FakeServer, **changes: Any) -> GlsClient:
    return server.owns(create_client(make_settings(server, http={"max_retries": 0}, **changes)))


def test_operations_client_methods_and_this_table_are_the_same_set() -> None:
    public = {name for name in vars(GlsClient) if not name.startswith("_")} - {"close", "ship", "cancel_shipment"}  # these two call other operations

    assert public == {spec.name for spec in OPERATIONS} == set(CALLS)


@pytest.mark.parametrize("name", CALLS)
def test_each_operation_sends_what_gls_documents(name: str) -> None:
    call, method, path, query, body, reply, _ = CALLS[name]
    with running_server([answer(reply)]) as server:
        call(_client(server))

    (sent,) = server.requests
    assert (sent.method, sent.path, sent.query) == (method, PREFIX + path, query)
    assert (sent.json if sent.body else None) == body


def test_the_answers_come_back_as_models() -> None:
    def replies(request: Recorded) -> Behaviour:
        return next(answer(row[5]) for row in CALLS.values() if PREFIX + row[2] == request.path)

    with running_server(replies) as server:
        found = {name: row[0](_client(server)) for name, row in CALLS.items()}
    shown: dict[str, Any] = {
        name: getattr(found[name], attribute)
        for name, attribute in {
            "create_shipment": "track_ids",
            "validate_shipment": "valid",
            "cancel_parcel": "accepted",
            "allowed_services": "services",
            "end_of_day": "shipments",
            "reprint_parcel": "track_ids",
            "parcel_details": "track_id",
            "proof_of_delivery": "data",
            "parcel_shop": "shop_id",
            "order_pickup": "pickup_date",
        }.items()
    }

    assert shown.pop("end_of_day")[0].parcels[0].track_id == "ABCD1234"
    assert shown == {
        "create_shipment": ("ABCD1234", "EFGH5678"),
        "validate_shipment": True,
        "cancel_parcel": True,
        "allowed_services": (ServiceName.TYRE,),
        "reprint_parcel": ("ABCD1234", "EFGH5678"),
        "parcel_details": "ABCD1234",
        "proof_of_delivery": b"%PDF",
        "parcel_shop": "040-1",
        "order_pickup": date(2027, 1, 5),
    }
    assert found["update_parcel_weight"] == Decimal("12.0")
    assert found["open_parcel_shops"] == ["040-1"]
    for name, attribute in {"find_parcels": "track_id", "parcel_shops_near_address": "shop_id", "parcel_shops_near_location": "shop_id"}.items():
        rows: Any = found[name]
        assert type(rows) is tuple
        first: Any = found[name]
        assert getattr(first[0], attribute) in {"ABCD1234", "040-1"}


@pytest.mark.parametrize("name", WRITES)
def test_a_lost_write_names_what_to_look_up(name: str) -> None:
    call, *_, references = CALLS[name]
    with running_server([refusal(None, status=500)]) as server, pytest.raises(OutcomeUnknownError) as caught:
        call(_client(server))

    assert caught.value.references == references
    assert len(server.requests) == 1


#: What a 2xx answer can hold instead of the documented one.
BROKEN = {
    "empty": b"",
    "no json": b"<html>",
    "null": b"null",
    "list": b"[1]",
    "field missing": b'{"CreatedShipment": {"ParcelData": [{"ParcelNumber": "1"}]}, "Shipments": 7}',
    "infinity": b'{"UpdatedWeight": 1e400, "CreatedShipment": {"ParcelData": [{"TrackID": 1e400}]}, "Shipments": 1e400}',
    "bad label": b'{"CreatedShipment": {"ParcelData": [{"TrackID": "A"}], "PrintData": [{"Data": "!!"}]}, "Shipments": ["odd"]}',
    "deep": b'{"a":' * 5000,
}


@pytest.mark.parametrize("body", BROKEN.values(), ids=BROKEN)
@pytest.mark.parametrize("name", WRITES)
def test_a_write_with_an_unreadable_answer_was_carried_out(name: str, body: bytes, caplog: pytest.LogCaptureFixture) -> None:
    call, *_, references = CALLS[name]
    with running_server([Reply(body=body)] * 2) as server:
        client = _client(server)
        with caplog.at_level(logging.INFO, logger="lib_gls_api"), pytest.raises(CompletedButUnreadableError) as caught:
            call(client)

    assert len(server.requests) == 1
    assert (caught.value.operation, caught.value.outcome, caught.value.references, caught.value.body) == (name, Outcome.COMPLETED, references, body)
    assert caught.value.problems
    (line,) = [record for record in caplog.records if record.levelno >= logging.INFO]
    assert line.levelno == logging.WARNING
    assert all(text in line.getMessage() for text in (name, "completed", *references))


@pytest.mark.parametrize("name", [name for name in READS if name != "open_parcel_shops"])
def test_a_read_with_an_unreadable_answer_says_so(name: str) -> None:
    with running_server([Reply(body=b"[1]")]) as server, pytest.raises(UnreadableAnswerError) as caught:
        CALLS[name][0](_client(server))

    assert type(caught.value) is UnreadableAnswerError
    assert (caught.value.operation, caught.value.outcome) == (name, None)


def test_an_odd_optional_value_does_not_cost_the_track_id() -> None:
    body = b'{"CreatedShipment": {"ParcelData": [{"TrackID": "ABCD1234", "RoutingInfo": {"LastRoutingDate": 1e400}, "ParcelNumber": {}}]}}'
    with running_server([Reply(body=body)]) as server:
        assert _client(server).create_shipment(make_shipment()).track_ids == ("ABCD1234",)


@pytest.mark.parametrize(("name", "shown"), [("create_shipment", "ABCD1234, EFGH5678"), ("cancel_parcel", "ABCD1234"), ("end_of_day", "ABCD1234")])
def test_a_successful_write_is_one_info_line_with_its_track_ids(name: str, shown: str, caplog: pytest.LogCaptureFixture) -> None:
    with running_server([answer(CALLS[name][5])]) as server, caplog.at_level(logging.INFO, logger="lib_gls_api"):
        CALLS[name][0](_client(server))

    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [(logging.INFO, f"{name}: HTTP 200. TrackIDs: {shown}")]


@pytest.mark.parametrize("name", WRITES)
def test_no_successful_write_logs_a_reference(name: str, caplog: pytest.LogCaptureFixture) -> None:
    with running_server([answer(CALLS[name][5])]) as server, caplog.at_level(logging.DEBUG, logger="lib_gls_api"):
        CALLS[name][0](_client(server))

    assert not any(text in caplog.text for text in ("ORDER-1", "P-1", "S-1", "1234567,"))


def test_no_read_logs_above_debug(caplog: pytest.LogCaptureFixture) -> None:
    with running_server([answer(CALLS["parcel_details"][5])]) as server, caplog.at_level(logging.INFO, logger="lib_gls_api"):
        CALLS["parcel_details"][0](_client(server))

    assert caplog.records == []


# --- defaults and checks -----------------------------------------------------------------------


def _sent_shipment(shipment: Shipment, *, printing: Any = None, **settings: Any) -> dict[str, Any]:
    with running_server([answer(CREATED)]) as server:
        _client(server, **settings).create_shipment(shipment, printing=printing)
    return server.requests[0].json


def test_the_settings_fill_what_a_shipment_leaves_open() -> None:
    body = _sent_shipment(
        make_shipment(shipper=Shipper(alternative_address=make_address())),
        identifier="Desk 1",
        middleware="Shop",
        labels={"format": "ZEBRA", "template": "ZPL_300"},
    )

    assert body["Shipment"]["Shipper"] == {"ContactID": "1234567", "AlternativeShipperAddress": ADDRESS_WIRE}
    assert (body["Shipment"]["Identifier"], body["Shipment"]["Middleware"]) == ("Desk 1", "Shop")
    assert body["PrintingOptions"] == {"ReturnLabels": {"TemplateSet": "ZPL_300", "LabelFormat": "ZEBRA"}}


def test_a_shipment_keeps_what_it_says_itself() -> None:
    own = make_shipment(shipper=Shipper(contact_id="OWN"), identifier="Mine", middleware="Mine too")
    body = _sent_shipment(own, printing=DefaultPrinters(), identifier="Desk 1", middleware="Shop")

    assert body["Shipment"]["Shipper"] == {"ContactID": "OWN"}
    assert (body["Shipment"]["Identifier"], body["Shipment"]["Middleware"]) == ("Mine", "Mine too")
    assert body["PrintingOptions"] == {"UseDefault": "Default"}


def test_a_client_without_defaults_still_names_the_middleware() -> None:
    with running_server([answer(CREATED)]) as server:
        client = server.owns(GlsClient(create_transport(make_settings(server))))
        client.create_shipment(make_shipment(shipper=Shipper(contact_id="OWN")))

    assert server.requests[0].json["Shipment"]["Middleware"] == "lib_gls_api"


def test_the_general_answer_of_allowed_services_needs_no_contact_id() -> None:
    place = Place(country_code="AT", zip_code="1010")
    with running_server([answer({})]) as server:
        _client(server).allowed_services(place, place)

    assert "ContactID" not in server.requests[0].json


ZEBRA = ReturnLabels.of("ZEBRA")
CONTENT = CustomContent(barcode="A")

_REFUSED: list[tuple[str, Callable[[GlsClient], object], list[str]]] = [
    ("create contact", lambda gls: gls.create_shipment(make_shipment()), ["shipper.contact_id"]),
    ("validate contact", lambda gls: gls.validate_shipment(make_shipment()), ["shipper.contact_id"]),
    ("pickup contact", lambda gls: gls.order_pickup(PickupOrder(preferred_date=DAY, parcels=1)), ["contact_id"]),
    (
        "no reference",
        lambda gls: gls.create_shipment(make_shipment(references=(), parcels=(Parcel(weight=Decimal(1)),), shipper=Shipper(contact_id="A"))),
        ["references"],
    ),
    (
        "two at once",
        lambda gls: gls.create_shipment(make_shipment(services=(NamedService(name=ServiceName.T24),), shipper=Shipper(contact_id="A")), printing=ZEBRA),
        ["carrier", "printing.outputs.0.template"],
    ),
    (
        "validate carrier",
        lambda gls: gls.validate_shipment(make_shipment(services=(NamedService(name=ServiceName.T24),), shipper=Shipper(contact_id="A"))),
        ["carrier"],
    ),
    ("reprint zebra", lambda gls: gls.reprint_parcel(PARCEL, printing=ZEBRA), ["printing.outputs.0.template"]),
    ("content", lambda gls: gls.reprint_parcel(PARCEL, printing=ReturnLabels.zpl(dpi=200), custom_content=CONTENT), ["custom_content"]),
    ("days", lambda gls: gls.find_parcels(date_from=DAY, date_to=date(2027, 1, 3)), ["date_from"]),
    ("datetime", lambda gls: gls.find_parcels(date_from=datetime(2027, 1, 4, 12), date_to=DAY), ["date_from"]),
    ("end of day datetime", lambda gls: gls.end_of_day(datetime(2027, 1, 4, 12)), ["day"]),
    ("reprint datetime", lambda gls: gls.reprint_parcel(PARCEL, created_on=datetime(2027, 1, 4, 12)), ["created_on"]),
    ("track id", lambda gls: gls.cancel_parcel("../x"), ["track_id"]),
    ("empty track id", lambda gls: gls.cancel_parcel(""), ["track_id"]),
    ("shop id", lambda gls: gls.parcel_shop("a/b"), ["shop_id"]),
    ("country", lambda gls: gls.open_parcel_shops("AUT"), ["country_code"]),
    ("weight", lambda gls: gls.update_parcel_weight(PARCEL, weight="0.1"), ["weight"]),
    (
        "contact id",
        lambda gls: gls.allowed_services(Place(country_code="AT", zip_code="1"), Place(country_code="AT", zip_code="1"), contact_id="a;b"),
        ["contact_id"],
    ),
]
REFUSED = [pytest.param(call, fields, id=name) for name, call, fields in _REFUSED]


@pytest.mark.parametrize(("call", "fields"), REFUSED)
def test_a_request_that_cannot_work_is_not_sent(call: Callable[[GlsClient], object], fields: list[str]) -> None:
    with running_server([]) as server, pytest.raises(RequestValueError) as caught:
        call(_client(server, contact_id=None))

    assert server.requests == []
    assert [problem.field for problem in caught.value.problems] == fields
    assert caught.value.outcome is Outcome.NOT_SENT


def test_default_printers_take_custom_content() -> None:
    with running_server([answer(CREATED)]) as server:
        _client(server).create_shipment(make_shipment(), printing=DefaultPrinters(), custom_content=CONTENT, return_options=ReturnOptions())

    assert server.requests[0].json["CustomContent"] == {"Barcode": "A"}
    assert server.requests[0].json["ReturnOptions"] == {"ReturnPrintData": True, "ReturnRoutingInfo": True}


def test_a_refusal_of_a_read_keeps_its_class() -> None:
    with running_server([refusal("REFERENCED_OBJECT_NOT_FOUND")]) as server, pytest.raises(NotFoundError):
        _client(server).parcel_details(PARCEL)


# --- personal data -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        refusal("INVALID_FIELD_VALUE", "Shipment.Consignee.Address.Name1", MARK, message=f"{MARK} is wrong"),
        refusal(None, status=500, message=MARK),
        Reply(body=json.dumps({"CreatedShipment": {"ParcelData": [{"TrackID": {MARK: MARK}}]}}).encode()),
        Reply(body=json.dumps({"CreatedShipment": {"ParcelData": [{"TrackID": "A"}], "PrintData": [{"Data": f"!{MARK}"}]}}).encode()),
        Reply(body=MARK.encode()),
    ],
    ids=["refused", "unknown", "track id", "label", "no json"],
)
def test_no_error_repeats_personal_data(reply: Reply, caplog: pytest.LogCaptureFixture) -> None:
    shipment = make_shipment(consignee=Consignee(address=make_address(name1=MARK, street=MARK)))
    with running_server([reply]) as server, caplog.at_level(logging.DEBUG, logger="lib_gls_api"), pytest.raises(GlsError) as caught:
        _client(server).create_shipment(shipment)

    shown = "".join(traceback.format_exception(caught.value)) + str(caught.value) + repr(caught.value) + caplog.text
    assert MARK not in shown
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


# --- the list of a country ---------------------------------------------------------------------


def _shops(count: int) -> bytes:
    return json.dumps({"ParcelShop": [{"ParcelShopID": f"040-{index}", "Type": "SHOP"} for index in range(count)]}).encode()


def test_the_shops_of_a_country_are_read_one_by_one() -> None:
    with running_server([Reply(body=_shops(3))]) as server, _client(server).open_parcel_shops("AT") as shops:
        assert next(shops).type is ParcelShopType.SHOP
        assert [shop.shop_id for shop in shops] == ["040-1", "040-2"]
        assert list(shops) == []


def test_a_country_without_shops() -> None:
    with running_server([answer({})]) as server, _client(server).open_parcel_shops("AT") as shops:
        assert list(shops) == []


@pytest.mark.parametrize(
    ("body", "field"),
    [
        (_shops(3)[:-20], "ParcelShop"),
        (b'{"ParcelShop": [{"ParcelShopID": "1"}, {"ParcelShopID": "2"}, {"Type": "SHOP"}]}', "ParcelShop.2.ParcelShopID"),
        (b'{"ParcelShop": [{"ParcelShopID": "1"}, {"ParcelShopID": "2"}, {broken}]}', "ParcelShop.2"),
    ],
    ids=["cut", "no id", "broken"],
)
def test_a_list_that_breaks_raises_after_the_shops_before(body: bytes, field: str) -> None:
    seen: list[str] = []
    with running_server([Reply(body=body)]) as server, _client(server).open_parcel_shops("AT") as shops:
        with pytest.raises(UnreadableAnswerError) as caught:
            for shop in shops:
                seen.append(shop.shop_id)  # noqa: PERF401 - a comprehension would lose the shops when it raises
        # Reading on must not look like the end of a complete list.
        with pytest.raises(UnreadableAnswerError):
            next(shops)

    assert len(seen) == 2
    assert [problem.field for problem in caught.value.problems] == [field]
    assert caught.value.operation == "open_parcel_shops"


def test_one_shop_has_a_size_limit() -> None:
    body = json.dumps({"ParcelShop": [{"ParcelShopID": "1", "More": "x" * 2000}]}).encode()
    with running_server([Reply(body=body)]) as server:
        client = server.owns(create_client(make_settings(server, http={"max_shop_bytes": 1024})))
        with client.open_parcel_shops("AT") as shops, pytest.raises(UnreadableAnswerError, match="larger than 1024 bytes"):
            next(shops)


def test_the_stream_is_only_open_inside_its_block() -> None:
    with running_server([Reply(body=_shops(3))]) as server:
        stream = _client(server).open_parcel_shops("AT")
        assert server.requests == []
        with pytest.raises(RuntimeError, match="with"):
            next(stream)
        with stream as shops:
            next(shops)
        with pytest.raises(RuntimeError, match="with"):
            next(stream)


_MEASURE = """
import sys, tracemalloc
sys.path.insert(0, sys.argv[1])
from fake_gls import make_settings
from lib_gls_api import create_client

def read(client):
    with client.open_parcel_shops("AT") as shops:
        return sum(1 for _ in shops)

with create_client(make_settings(sys.argv[2])) as client:
    read(client)  # imports and caches are not what is measured
    tracemalloc.start()
    start = tracemalloc.get_traced_memory()[0]
    count = read(client)
    print(count, tracemalloc.get_traced_memory()[1] - start)
"""


def _rise(count: int) -> tuple[int, int]:
    """Read a list of ``count`` shops in a process of its own; return the shops and the memory it took."""
    padded = b", ".join(b'{"ParcelShopID": "040-%d", "More": "%s"}' % (index, b"x" * 950) for index in range(count))
    with running_server([Reply(body=_shops(1)), Reply(body=b'{"ParcelShop": [' + padded + b"]}")]) as server:
        script = [sys.executable, "-c", _MEASURE, str(Path(__file__).parent), server.url]
        done = subprocess.run(script, check=True, capture_output=True, encoding="utf-8", timeout=120)  # noqa: S603 - our own script
    found, rise = done.stdout.split()
    return int(found), int(rise)


def test_the_memory_does_not_grow_with_the_list() -> None:
    small, large = _rise(5_000), _rise(50_000)

    assert (small[0], large[0]) == (5_000, 50_000)
    assert large[1] < small[1] * 1.2


# --- builders ----------------------------------------------------------------------------------


def test_ship_builds_and_creates() -> None:
    with running_server([answer(CREATED)]) as server:
        created = _client(server).ship(make_address(), weights=["2.5", 4], reference="ORDER-1", services=[NamedService(name=ServiceName.FLEX_DELIVERY)])

    body = server.requests[0].json["Shipment"]
    assert created.track_ids == ("ABCD1234", "EFGH5678")
    assert body["ShipmentUnit"] == [{"Weight": "2.5"}, {"Weight": "4"}]
    assert (body["ShipmentReference"], body["Service"]) == (["ORDER-1"], [{"Service": {"ServiceName": "service_flexdelivery"}}])


def test_a_parcel_shipment_puts_the_parcel_services_on_every_parcel() -> None:
    cash = CashService(reason="R", amount=Decimal(5), currency="EUR")
    shipment = parcel_shipment(Consignee(address=make_address(), consignee_id="C"), weights=[1, 2.5], reference="R", parcel_services=[cash, ExWorksService()])

    assert shipment.consignee.consignee_id == "C"
    assert shipment.product is Product.PARCEL
    assert [(parcel.weight, parcel.services) for parcel in shipment.parcels] == [
        (Decimal(1), (cash, ExWorksService())),
        (Decimal("2.5"), (cash, ExWorksService())),
    ]


def test_a_shop_delivery() -> None:
    shipment = shop_delivery_shipment(make_address(), shop_id="040-1", weights=["1"], reference="R")

    assert shipment.services == (ShopDeliveryService(shop_id="040-1"),)


def test_a_shop_return() -> None:
    shipment = shop_return_shipment(make_address(), reference="R", weight="1.5", labels=2, qr=ReturnQrFormat.PNG)

    assert shipment.services == (ShopReturnService(labels=2, qr=ReturnQrFormat.PNG),)
    assert [parcel.weight for parcel in shipment.parcels] == [Decimal("1.5")]


def test_a_pickup_returns_or_ships() -> None:
    who = make_address(contact_person="Erika", phone="+43 1")
    back = pickup_shipment(who, pickup_date=DAY, weights=["1"], reference="R")
    on = pickup_shipment(who, pickup_date=DAY, weights=["1"], reference="R", deliver_to=make_address(name1="Other"))

    assert (back.services, back.shipper) == ((PickAndReturnService(pickup_date=DAY),), None)
    assert on.services == (PickAndShipService(pickup_date=DAY),)
    assert on.shipper == Shipper(alternative_address=make_address(name1="Other"))


@pytest.mark.parametrize("weights", [[], ["0.1"], "25", ["x"]], ids=["none", "light", "text", "word"])
def test_weights_that_cannot_be_are_refused(weights: Any) -> None:
    with pytest.raises(ValueError, match=r"weight|parcels"):
        parcel_shipment(make_address(), weights=weights, reference="R")


def test_a_blank_reference_is_refused() -> None:
    with pytest.raises(ValidationError, match="references"):
        parcel_shipment(make_address(), weights=["1"], reference=" ")


# --- the package -------------------------------------------------------------------------------


def test_closing_the_client_closes_the_transport() -> None:
    with running_server([answer(CALLS["parcel_details"][5])] * 2) as server:
        with create_client(make_settings(server)) as client:
            client.parcel_details(PARCEL)
        with pytest.raises(NetworkError, match="the client is closed"):
            client.parcel_details(PARCEL)


def test_the_defaults_are_a_plain_record() -> None:
    assert ClientDefaults() == ClientDefaults(contact_id=None, middleware="lib_gls_api", identifier=None, printing=ReturnLabels.pdf())


def test_everything_public_can_be_imported() -> None:
    import lib_gls_api

    assert sorted(lib_gls_api.__all__) == sorted(set(lib_gls_api.__all__))
    assert all(hasattr(lib_gls_api, name) for name in lib_gls_api.__all__)
    assert issubclass(ApiError, GlsError)
