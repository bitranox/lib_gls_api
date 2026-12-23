"""Answers become models: tolerant beside a TrackID, strict where a caller cannot do without."""

from __future__ import annotations

import base64
import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from lib_gls_api.domain.enums import CancellationResult, LabelFormat, ParcelShopType, ParcelStatus, ServiceName, Weekday
from lib_gls_api.models._base import AnswerFormatError, AnswerModel, read_answer
from lib_gls_api.models.created import CreatedShipment
from lib_gls_api.models.operations import AllowedServices, Cancellation, EndOfDayReport, ValidationReport, WeightUpdate
from lib_gls_api.models.parcelshops import ParcelShop, ParcelShops, TimeSpan
from lib_gls_api.models.pickups import PickupConfirmation
from lib_gls_api.models.tracking import ParcelDetails, ProofOfDelivery, TrackedParcels

pytestmark = pytest.mark.os_agnostic

PDF = b"%PDF-1.4 sample"
ADDRESS = {"Name1": "Erika Example, 2nd floor", "CountryCode": "AT", "ZIPCode": "1010", "City": "Vienna", "Street": "Sample Street 1", "eMail": "e@example.com"}


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _json(body: object) -> bytes:
    """Return the JSON text; Python writes infinity in a way JSON does not know."""
    return json.dumps(body).replace("Infinity", "1e400").encode()


def _created(**parcel: Any) -> CreatedShipment:
    return read_answer(CreatedShipment, _json({"CreatedShipment": {"ParcelData": [{"TrackID": "ABCD1234", **parcel}]}}), key="CreatedShipment")


FULL: dict[str, Any] = {
    "ShipmentReference": ["S-1"],
    "CustomerID": "C-1",
    "PickupLocation": "AT0100",
    "GDPR": ["line 1", "line 2"],
    "Nemonico": "NEM",
    "PrintData": [{"Data": _b64(PDF), "LabelFormat": "PDF", "QRFormat": "PNG"}, {"Data": _b64(b"^XA^XZ"), "LabelFormat": "NEWEST"}],
    "ParcelData": [
        {
            "TrackID": "ABCD1234",
            "ParcelNumber": "12345678901",
            "ExchangeParcelID": "EFGH5678",
            "PartnerParcelNumber": "PP",
            "ShipmentUnitReference": ["P-1"],
            "GlobalShipmentUnitId": "01890a5d-ac96-774b-bcce-b302099a8057",
            "Barcodes": {
                "Primary2D": "A  B  ",
                "Secondary2D": " C ",
                "Primary1D": "",
                "Primary1DPrint": True,
                "NDI1": "N1",
                "NDI2": "N2",
                "UniShip": "U",
            },
            "RoutingInfo": {
                "Tour": "0123",
                "InboundSortingFlag": "1",
                "FinalLocationCode": "AT 100",
                "PickupLocationCode": "AT 200",
                "HubLocation": "H",
                "LastRoutingDate": "1970-01-01",
                "GeoTour": "G",
                "LoadingArea": "L",
                "DispositionFlag": "D",
            },
            "ServiceArea": {"Service": [{"Header": "CASH", "Information": [{"Name": "Amount", "Value": "25,00"}, {}]}, {}]},
            "ExpressData": {"KurierAlternateDelivery": False, "Kurier1D": "K1", "KurierTourNumber": "K2"},
            "ExpressArea": {"Kurier1D": "other", "KurierImportStation": "K3"},
            "NDIArea": {
                "NDI1D": "1",
                "GBProductIdentifier": "2",
                "GBPostOffice1D": "3",
                "CHParcelNumber": "4",
                "CHPRI1D": "5",
                "CHSI1D": "6",
                "Route": "7",
                "RouteStation": "8",
            },
            "ItalianData": {"Barcode": "1", "Datamatrix": "2", "Depot": "3", "Tour": "4"},
            "BelgianLuxData": {"Sector": "1", "Block": "2", "ConsigneeType": "3"},
            "MondialRelayArea": {"MondialRelayNumber": "MR"},
            "HandlingInformation": "T LQ  X9",
        }
    ],
}


@pytest.fixture
def full() -> CreatedShipment:
    return read_answer(CreatedShipment, json.dumps({"CreatedShipment": FULL}).encode(), key="CreatedShipment")


def test_a_created_shipment_has_everything_a_label_needs(full: CreatedShipment) -> None:
    parcel = full.parcels[0]

    assert (full.references, full.customer_id, full.pickup_location, full.gdpr_lines, full.mnemonic) == (("S-1",), "C-1", "AT0100", ("line 1", "line 2"), "NEM")
    assert full.track_ids == ("ABCD1234",)
    assert (parcel.parcel_number, parcel.exchange_track_id, parcel.partner_parcel_number, parcel.references) == ("12345678901", "EFGH5678", "PP", ("P-1",))
    assert parcel.global_id == "01890a5d-ac96-774b-bcce-b302099a8057"
    assert parcel.barcodes.model_dump() == {
        "primary_2d": "A  B  ",
        "secondary_2d": " C ",
        "primary_1d": "",
        "print_primary_1d": True,
        "ndi1": "N1",
        "ndi2": "N2",
        "uniship": "U",
    }
    assert parcel.routing.model_dump() == {
        "tour": "0123",
        "inbound_sorting_flag": "1",
        "final_location_code": "AT 100",
        "pickup_location_code": "AT 200",
        "hub_location": "H",
        "last_routing_date": date(1970, 1, 1),
        "geo_tour": "G",
        "loading_area": "L",
        "disposition_flag": "D",
    }
    assert [service.model_dump() for service in parcel.services] == [{"header": "CASH", "values": (("Amount", "25,00"),)}]
    assert list(parcel.partner_data.model_dump().values()) == ["1", "2", "3", "4", "5", "6", "7", "8"]
    assert list(parcel.italy.model_dump().values()) == ["1", "2", "3", "4"]
    assert list(parcel.benelux.model_dump().values()) == ["1", "2", "3"]
    assert parcel.mondial_relay_number == "MR"
    assert (parcel.handling_text, parcel.handling) == ("T LQ  X9", ("T", "LQ", "X9"))


def test_gaps_of_the_express_data_come_from_the_express_area(full: CreatedShipment) -> None:
    express = full.parcels[0].express

    assert (express.alternate_delivery, express.barcode_1d, express.tour_number, express.import_station) == (False, "K1", "K2", "K3")


def test_the_other_express_spelling_is_read_too() -> None:
    express = _created(ExpressData={"AlternateDelivery": True, "CourierParcelNumber": "1", "TourNumber": "2", "ImportStation": "3"}).parcels[0].express

    assert (express.alternate_delivery, express.barcode_1d, express.tour_number, express.import_station) == (True, "1", "2", "3")


def test_the_express_area_alone_is_enough() -> None:
    assert _created(ExpressArea={"Kurier1D": "K"}).parcels[0].express.barcode_1d == "K"


def test_files_know_their_format_and_suffix(full: CreatedShipment) -> None:
    pdf, zpl = full.documents

    assert (pdf.data, pdf.format, pdf.qr_format, pdf.suffix) == (PDF, LabelFormat.PDF, "PNG", ".pdf")
    assert pdf.format is LabelFormat.PDF
    assert (zpl.format, zpl.suffix) == ("NEWEST", ".zpl")
    assert "%PDF" not in repr(full)


def test_an_answer_can_be_stored_and_read_again(full: CreatedShipment) -> None:
    assert CreatedShipment.model_validate(full.model_dump()) == full
    assert CreatedShipment.model_validate_json(full.model_dump_json()) == full


ABSENT = ("Barcodes", "RoutingInfo", "ExpressData", "NDIArea", "ItalianData", "BelgianLuxData", "ServiceArea", "MondialRelayArea", "ExpressArea")


@pytest.mark.parametrize("odd", [None, "text", 7, [], {}, [1]], ids=repr)
@pytest.mark.parametrize("name", ABSENT)
def test_an_absent_or_odd_area_is_an_empty_one(name: str, odd: object) -> None:
    parcel = _created(**{name: odd}).parcels[0]

    assert parcel == _created().parcels[0]
    assert parcel.barcodes.primary_2d is None


@pytest.mark.parametrize(
    ("sent", "path"),
    [
        ({"RoutingInfo": {"LastRoutingDate": "soon"}}, "last_routing_date"),
        ({"RoutingInfo": {"LastRoutingDate": 1e400}}, "last_routing_date"),
        ({"Barcodes": {"Primary1DPrint": "perhaps"}}, "print_primary_1d"),
        ({"Barcodes": {"Primary2D": {"odd": 1}}}, "primary_2d"),
        ({"ParcelNumber": ["1"]}, "parcel_number"),
    ],
    ids=["date", "infinity", "flag", "object", "list"],
)
def test_an_unreadable_value_costs_only_itself(sent: dict[str, Any], path: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="lib_gls_api"):
        created = _created(**sent)

    assert created.track_ids == ("ABCD1234",)
    assert created.parcels[0] == _created().parcels[0]
    assert [record.getMessage() for record in caplog.records] == [f"GLS sent 1 value(s) that cannot be read; {path} is None"]


def test_a_number_where_text_belongs_becomes_text() -> None:
    assert _created(ParcelNumber=12345678901).parcels[0].parcel_number == "12345678901"


def test_a_single_entry_and_null_are_read_as_lists() -> None:
    body = {"ParcelData": {"TrackID": "ABCD1234", "ShipmentUnitReference": "P-1"}, "ShipmentReference": "S-1", "PrintData": None, "GDPR": None}
    created = read_answer(CreatedShipment, json.dumps(body).encode())

    assert (created.references, created.parcels[0].references, created.documents, created.gdpr_lines) == (("S-1",), ("P-1",), (), ())


@pytest.mark.parametrize("data", [None, "", "missing"])
def test_a_print_file_without_data_is_left_out(data: str | None, caplog: pytest.LogCaptureFixture) -> None:
    entry = {"LabelFormat": "PDF"} | ({} if data == "missing" else {"Data": data})
    created = read_answer(CreatedShipment, json.dumps({"ParcelData": [{"TrackID": "A"}], "PrintData": [entry, {"Data": _b64(PDF)}]}).encode())

    assert [document.data for document in created.documents] == [PDF]
    assert "without data" in caplog.text


def test_the_other_small_answers() -> None:
    report = read_answer(
        ValidationReport,
        b'{"success": false, "validationResult": {"Issues": [{"Rule": "COMMON", "Location": "Shipment.Product", "Parameters": ["a", "b"]}]}}',
    )
    cancelled = read_answer(Cancellation, b'{"TrackID": "ABCD1234", "result": "CANCELLATION_PENDING"}')
    rows = [{"ProductName": "PARCEL"}, {"ServiceName": "service_tyre"}, {"ServiceName": "service_new"}, {}]
    allowed = read_answer(AllowedServices, _json({"AllowedServices": rows}))

    assert not report.valid
    assert [(issue.rule, issue.location, issue.parameters) for issue in report.issues] == [("COMMON", "Shipment.Product", ("a", "b"))]
    assert read_answer(ValidationReport, b'{"success": true, "validationResult": {}}').issues == ()
    assert (cancelled.track_id, cancelled.result) == ("ABCD1234", CancellationResult.CANCELLATION_PENDING)
    assert cancelled.result is CancellationResult.CANCELLATION_PENDING
    assert (allowed.products, allowed.services) == (("PARCEL",), (ServiceName.TYRE, "service_new"))
    assert read_answer(AllowedServices, b"{}") == AllowedServices()
    assert read_answer(WeightUpdate, b'{"UpdatedWeight": "12.0"}').weight == Decimal("12.0")
    assert read_answer(WeightUpdate, b'{"UpdatedWeight": 12.5}').weight == Decimal("12.5")


@pytest.mark.parametrize(("result", "accepted"), [("CANCELLED", True), ("CANCELLATION_PENDING", True), ("SCANNED", False), ("LATER", False)])
def test_a_cancellation_is_accepted_when_done_or_pending(result: str, accepted: bool) -> None:
    assert read_answer(Cancellation, json.dumps({"result": result}).encode()).accepted is accepted


def test_the_end_of_day_lists_the_closed_shipments() -> None:
    shipment = {
        "ShippingDate": "2027-01-04",
        "Product": "PARCEL",
        "Consignee": {"ConsigneeID": "C", "CostCenter": "CC", "Category": "PRIVATE", "Address": ADDRESS},
        "Shipper": {"ContactID": "ID", "AlternativeShipperAddress": ADDRESS},
        "ShipmentUnit": [{"TrackID": "A", "ParcelNumber": "1", "Weight": "2.5", "GlobalShipmentUnitId": "G", "ShipmentUnitReference": ["P"]}],
    }
    closed = read_answer(EndOfDayReport, json.dumps({"Shipments": [shipment]}).encode()).shipments[0]
    parcel = closed.parcels[0]

    assert (closed.shipping_date, closed.product) == (date(2027, 1, 4), "PARCEL")
    assert (closed.consignee.consignee_id, closed.consignee.cost_center, closed.consignee.category) == ("C", "CC", "PRIVATE")
    assert (closed.consignee.address.name1, closed.consignee.address.email) == ("Erika Example, 2nd floor", "e@example.com")
    assert (closed.shipper.contact_id, closed.shipper.alternative_address.city, closed.shipper.address.city) == ("ID", "Vienna", None)
    assert (parcel.track_id, parcel.parcel_number, parcel.weight, parcel.global_id, parcel.references) == ("A", "1", Decimal("2.5"), "G", ("P",))
    assert read_answer(EndOfDayReport, b"{}").shipments == ()


def test_tracked_parcels() -> None:
    row = {
        "TrackID": "ABCD1234",
        "ParcelNumber": "1",
        "PartnerParcelNumber": "PP",
        "ShipmentReference": "S",
        "ShipmentUnitReference": ["P", "Q"],
        "GlobalShipmentUnitId": "G",
        "InitialDate": "2027-01-04T10:30:00.000+01:00",
        "Status": "HUB",
    }
    found = read_answer(TrackedParcels, json.dumps({"UnitItems": [row, {"Status": "LOST"}]}).encode()).parcels

    assert (found[0].track_id, found[0].parcel_number, found[0].partner_parcel_number, found[0].global_id) == ("ABCD1234", "1", "PP", "G")
    assert (found[0].shipment_references, found[0].parcel_references) == (("S",), ("P", "Q"))
    assert found[0].created_at == datetime(2027, 1, 4, 10, 30, tzinfo=timezone(timedelta(hours=1)))
    assert found[0].status is ParcelStatus.HUB
    assert (found[1].status, found[1].track_id) == ("LOST", None)
    assert read_answer(TrackedParcels, b"{}").parcels == ()


def test_parcel_details_keep_the_history_in_the_order_sent() -> None:
    unit = {
        "TrackID": "ABCD1234",
        "ShipmentReference": ["S"],
        "ShipmentUnitReference": ["P"],
        "GlobalShipmentUnitId": "G",
        "Weight": 2.5,
        "Product": "PARCEL",
        "Consignee": {"Address": ADDRESS},
        "Shipper": {"ContactID": "ID"},
        "Service": [{"Cash": {"ServiceName": "service_cash"}}],
        "ShipmentService": [{"Service": {"ServiceName": "service_flexdelivery"}, "Deposit": {"ServiceName": "service_deposit"}}, {}, "odd"],
        "DeliveryDate": "2027-01-05T09:00:00+01:00",
        "Signature": "EXAMPLE",
        "History": [
            {"Date": "2027-01-05T09:00:00+01:00", "LocationCode": "AT1", "Location": "Vienna", "Country": "AT", "StatusCode": "3.0", "Description": "Done"},
            {"Date": "never"},
        ],
    }
    details = read_answer(ParcelDetails, json.dumps({"UnitDetail": unit}).encode(), key="UnitDetail")
    first, second = details.history

    assert (details.track_id, details.shipment_references, details.parcel_references, details.global_id) == ("ABCD1234", ("S",), ("P",), "G")
    assert (details.weight, details.product, details.signature) == (Decimal("2.5"), "PARCEL", "EXAMPLE")
    assert (details.consignee.address.city, details.shipper.contact_id) == ("Vienna", "ID")
    assert details.service_names == ("service_cash", "service_flexdelivery", "service_deposit")
    assert details.delivered_at == first.at == datetime(2027, 1, 5, 9, tzinfo=timezone(timedelta(hours=1)))
    assert (first.location_code, first.location, first.country, first.status_code, first.description) == ("AT1", "Vienna", "AT", "3.0", "Done")
    assert second.at is None
    assert ParcelDetails.model_validate_json(details.model_dump_json()) == details


def test_a_proof_of_delivery_keeps_its_bytes_out_of_repr() -> None:
    proof = read_answer(ProofOfDelivery, json.dumps({"PODItem": {"TrackID": "A", "ImageData": _b64(PDF)}}).encode(), key="PODItem")

    assert (proof.track_id, proof.data) == ("A", PDF)
    assert "%PDF" not in repr(proof)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"EstimatedPickUpDate": "2027-01-05", "PreferredPickUpDate": "2027-01-04"}, date(2027, 1, 5)),
        ({"PreferredPickUpDate": "2027-01-04"}, date(2027, 1, 4)),
        ({"EstimatedPickUpDate": None, "PreferredPickUpDate": "2027-01-04"}, date(2027, 1, 4)),
        ({"EstimatedPickUpDate": "2027-01-05T00:00:00+01:00"}, date(2027, 1, 5)),
    ],
    ids=["both", "preferred", "null", "with time"],
)
def test_the_pickup_date(body: dict[str, Any], expected: date) -> None:
    assert read_answer(PickupConfirmation, json.dumps(body).encode()).pickup_date == expected


def _span(start: object, end: object) -> dict[str, object]:
    return {"From": start, "To": end}


def _shop(**changes: Any) -> dict[str, Any]:
    return {"ParcelShopID": "040-1", **changes}


def test_a_parcel_shop() -> None:
    body = _shop(
        Type="LOCKER",
        Location={"Latitude": "48.2", "Longitude": "16.37"},
        Address=ADDRESS,
        AirlineDistance="1.2345678901234567",
        Holidays=[{"StartDate": "2027-01-01", "EndDate": "2027-01-06"}],
        WorkingDay=[
            {
                "DayOfWeek": "MON",
                "OpeningHours": {"OpeningHours": [_span(28800000, 61200000)]},
                "Breaks": {"OpeningHours": [_span(-3600000, -3600000), _span("39600000", "43200000")]},
            }
        ],
    )
    shop = read_answer(ParcelShop, json.dumps(body).encode())
    day = shop.opening_hours[0]

    assert (shop.shop_id, shop.type, shop.address.city) == ("040-1", ParcelShopType.LOCKER, "Vienna")
    assert (shop.latitude, shop.longitude, shop.distance_km) == (48.2, 16.37, pytest.approx(1.2345678901234567))
    assert [(period.start, period.end) for period in shop.holidays] == [(date(2027, 1, 1), date(2027, 1, 6))]
    assert day.day is Weekday.MONDAY
    assert day.open == (TimeSpan(start=time(9), end=time(18)),)
    assert day.breaks == (TimeSpan(start=time(12), end=time(13)),)
    assert ParcelShop.model_validate_json(shop.model_dump_json()) == shop


@pytest.mark.parametrize(
    ("start", "end", "expected", "warned"),
    [
        (-3600000, 82800000, [(time(0), time(0))], False),
        (28800000, 28800000, [], False),
        (-3600001, 28800000, [], True),
        (28800000, 82800001, [], True),
        ("noon", 28800000, [], True),
        (None, 28800000, [], True),
        (1e400, 28800000, [], True),
        (10**400, 28800000, [], True),
    ],
    ids=["whole day", "none", "too early", "too late", "text", "null", "infinity", "huge"],
)
def test_opening_hours_at_the_edges(start: object, end: object, expected: list[Any], warned: bool, caplog: pytest.LogCaptureFixture) -> None:
    body = _shop(WorkingDay=[{"DayOfWeek": "SUN", "OpeningHours": {"OpeningHours": [_span(start, end)]}}])

    day = read_answer(ParcelShop, _json(body)).opening_hours[0]

    assert [(span.start, span.end) for span in day.open] == expected
    assert bool(caplog.records) is warned


def test_a_bare_parcel_shop_is_enough() -> None:
    shop = read_answer(ParcelShop, b'{"ParcelShopID": "1", "Location": {"Latitude": "1e400", "Longitude": "x"}, "WorkingDay": null}')

    assert (shop.type, shop.latitude, shop.longitude, shop.opening_hours, shop.holidays, shop.address.city) == (None, None, None, (), (), None)


def test_a_list_of_parcel_shops() -> None:
    assert [shop.shop_id for shop in read_answer(ParcelShops, json.dumps({"ParcelShop": [_shop(), _shop()]}).encode()).shops] == ["040-1", "040-1"]
    assert read_answer(ParcelShops, b"{}").shops == ()


REQUIRED: list[Any] = [
    pytest.param(CreatedShipment, {"ParcelData": [{"ParcelNumber": "1"}]}, "ParcelData.0.TrackID", id="track id"),
    pytest.param(CreatedShipment, {"ParcelData": [{"TrackID": ""}]}, "ParcelData.0.TrackID", id="empty track id"),
    pytest.param(CreatedShipment, {"ParcelData": ["odd"]}, "ParcelData.0", id="parcel text"),
    pytest.param(CreatedShipment, {"ParcelData": []}, "ParcelData", id="no parcel"),
    pytest.param(CreatedShipment, {"PrintData": []}, "ParcelData", id="parcels missing"),
    pytest.param(Cancellation, {"TrackID": "A"}, "result", id="cancel result"),
    pytest.param(ValidationReport, {}, "success", id="success"),
    pytest.param(ValidationReport, {"success": "maybe"}, "success", id="success text"),
    pytest.param(WeightUpdate, {}, "UpdatedWeight", id="weight"),
    pytest.param(WeightUpdate, {"UpdatedWeight": 1e400}, "UpdatedWeight", id="infinite weight"),
    pytest.param(PickupConfirmation, {}, "EstimatedPickUpDate", id="pickup date"),
    pytest.param(PickupConfirmation, {"EstimatedPickUpDate": "soon"}, "EstimatedPickUpDate", id="pickup date text"),
    pytest.param(ProofOfDelivery, {"TrackID": "A"}, "ImageData", id="proof"),
    pytest.param(ProofOfDelivery, {"ImageData": ""}, "ImageData", id="empty proof"),
    pytest.param(ParcelShop, {}, "ParcelShopID", id="shop id"),
]


@pytest.mark.parametrize(("kind", "body", "field"), REQUIRED)
def test_a_value_a_caller_cannot_do_without_is_required(kind: type[AnswerModel], body: dict[str, Any], field: str) -> None:
    with pytest.raises(AnswerFormatError) as caught:
        read_answer(kind, _json(body))

    assert [problem.field for problem in caught.value.problems] == [field]


@pytest.mark.parametrize("body", [b"", b"no json", b"null", b"[]", b'"text"', b"NaN", b'{"CreatedShipment": null}', b"{}", b"\xff\xfe"], ids=repr)
def test_a_body_that_is_no_object_or_lacks_its_key_is_refused(body: bytes) -> None:
    with pytest.raises(AnswerFormatError):
        read_answer(CreatedShipment, body, key="CreatedShipment")


def test_an_error_names_the_field_and_not_the_value() -> None:
    with pytest.raises(AnswerFormatError) as caught:
        read_answer(CreatedShipment, b'{"ParcelData": [{"TrackID": {"Marker": 1}}]}')

    assert "TrackID" in str(caught.value)
    assert "Marker" not in str(caught.value)
