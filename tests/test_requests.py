"""What each request looks like on the wire, and what is refused before anything is sent."""

from __future__ import annotations

import base64
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError

from lib_gls_api.domain.enums import (
    BarcodeContentType,
    BarcodeType,
    ConsigneeCategory,
    ContentRatio,
    LabelFormat,
    ParcelShopType,
    Product,
    ReturnQrFormat,
    ServiceName,
    TemplateSet,
)
from lib_gls_api.models import addresses, operations, parcelshops, pickups, services, shipments
from lib_gls_api.models._base import Weight
from lib_gls_api.models.addresses import Address, Consignee, Place, Shipper
from lib_gls_api.models.checks import printing_problems, reference_problems, shipment_problems
from lib_gls_api.models.operations import ParcelIdentifier
from lib_gls_api.models.parcelshops import AddressSearch, LocationSearch, ShopFilter
from lib_gls_api.models.pickups import PickupOrder
from lib_gls_api.models.services import (
    AddonLiabilityService,
    CashService,
    DeliveryAtWorkService,
    DepositService,
    ExchangeService,
    ExWorksService,
    HazardousGood,
    HazardousGoodsService,
    IdentPinService,
    IdentService,
    IntercompanyService,
    LimitedQuantitiesService,
    NamedService,
    PickAndReturnService,
    PickAndShipService,
    ShopDeliveryService,
    ShopReturnService,
)
from lib_gls_api.models.shipments import (
    CustomContent,
    DefaultPrinters,
    LabelOutput,
    NamedPrinters,
    Parcel,
    ReturnLabels,
    ReturnOptions,
    Shipment,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from lib_gls_api.models._base import RequestModel

pytestmark = pytest.mark.os_agnostic

UUID7 = UUID("01890a5d-ac96-774b-bcce-b302099a8057")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
ADDRESS_WIRE = {"Name1": "Erika Example", "CountryCode": "AT", "ZIPCode": "1010", "City": "Vienna", "Street": "Sample Street 1"}


def make_address(**changes: Any) -> Address:
    values: dict[str, Any] = {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    return Address(**(values | changes))


def make_shipment(**changes: Any) -> Shipment:
    values: dict[str, Any] = {"consignee": Consignee(address=make_address()), "parcels": (Parcel(weight=Decimal("2.5")),), "references": ("ORDER-1",)}
    return Shipment(**(values | changes))


def _named(name: ServiceName | str) -> dict[str, object]:
    return {"Service": {"ServiceName": str(name)}}


SERVICES: list[tuple[str, RequestModel, dict[str, object]]] = [
    (
        "cash",
        CashService(reason="Order 1", amount=Decimal("25.00"), currency="eur"),
        {"Cash": {"ServiceName": "service_cash", "Reason": "Order 1", "Amount": "25.00", "Currency": "EUR"}},
    ),
    (
        "addon_liability",
        AddonLiabilityService(amount=Decimal(100), currency="EUR", content="Books"),
        {"AddonLiability": {"ServiceName": "service_addonliability", "Amount": "100", "Currency": "EUR", "ParcelContent": "Books"}},
    ),
    (
        "hazardous_goods",
        HazardousGoodsService(goods=(HazardousGood(number="123", weight=Decimal("0.05")),)),
        {"HazardousGoods": {"ServiceName": "service_hazardousgoods", "HazardousGood": [{"GLSHazNo": "123", "Weight": "0.05"}]}},
    ),
    (
        "limited_quantities",
        LimitedQuantitiesService(weight=Decimal("1.5")),
        {"LimitedQuantities": {"ServiceName": "service_limitedquantities", "Weight": "1.5"}},
    ),
    ("ex_works", ExWorksService(), {"ExWorks": {"ServiceName": "service_exworks"}}),
    ("shop_delivery", ShopDeliveryService(shop_id="040-1_A"), {"ShopDelivery": {"ServiceName": "service_shopdelivery", "ParcelShopID": "040-1_A"}}),
    (
        "shop_return",
        ShopReturnService(labels=2, qr=ReturnQrFormat.PNG),
        {"ShopReturn": {"ServiceName": "service_shopreturn", "NumberOfLabels": 2, "ReturnQR": "PNG"}},
    ),
    (
        "intercompany",
        IntercompanyService(address=make_address(), expected_weight=Decimal(3)),
        {"Intercompany": {"ServiceName": "service_intercompany", "Address": ADDRESS_WIRE, "NumberOfLabels": 1, "ExpectedWeight": "3"}},
    ),
    (
        "exchange",
        ExchangeService(address=make_address(), expected_weight=Decimal(3)),
        {"Exchange": {"ServiceName": "service_exchange", "Address": ADDRESS_WIRE, "ExpectedWeight": "3"}},
    ),
    (
        "delivery_at_work",
        DeliveryAtWorkService(recipient="Erika", building="B", floor="3", alternate_recipient="Max", room="12", phone="+43 1 0"),
        {
            "DeliveryAtWork": {
                "ServiceName": "service_deliveryatwork",
                "RecipientName": "Erika",
                "AlternateRecipientName": "Max",
                "Building": "B",
                "Floor": "3",
                "Room": "12",
                "Phonenumber": "+43 1 0",
            }
        },
    ),
    ("deposit", DepositService(place="Garage"), {"Deposit": {"ServiceName": "service_deposit", "PlaceOfDeposit": "Garage"}}),
    (
        "ident_pin",
        IdentPinService(pin="0123", birthdate=date(1990, 1, 2)),
        {"IdentPin": {"ServiceName": "service_identpin", "PIN": "0123", "Birthdate": "1990-01-02"}},
    ),
    (
        "ident",
        IdentService(birthdate=date(1990, 1, 2), first_name="Erika", last_name="Example", nationality="at"),
        {
            "Ident": {
                "ServiceName": "service_ident",
                "Birthdate": "1990-01-02",
                "Firstname": "Erika",
                "Lastname": "Example",
                "Nationality": {"CountryCode": "AT"},
            }
        },
    ),
    ("pick_and_ship", PickAndShipService(pickup_date=date(2027, 1, 4)), {"PickAndShip": {"ServiceName": "service_pickandship", "PickupDate": "2027-01-04"}}),
    (
        "pick_and_return",
        PickAndReturnService(pickup_date=date(2027, 1, 4)),
        {"PickAndReturn": {"ServiceName": "service_pickandreturn", "PickupDate": "2027-01-04"}},
    ),
    ("named", NamedService(name=ServiceName.SATURDAY), _named("service_Saturday")),
    ("named_unknown", NamedService(name="service_pickpack"), _named("service_pickpack")),
]


@pytest.mark.parametrize(("service", "wire"), [row[1:] for row in SERVICES], ids=[row[0] for row in SERVICES])
def test_a_service_is_an_object_with_one_key(service: RequestModel, wire: dict[str, object]) -> None:
    assert service.wire() == wire


def test_every_service_class_is_in_the_table() -> None:
    kinds = {name for name in services.__all__ if name.endswith("Service")} - {"ParcelService", "ShipmentService"}

    assert {type(row[1]).__name__ for row in SERVICES} == kinds


WITH_A_CLASS = {getattr(row[1], "service_name", None) for row in SERVICES}


@pytest.mark.parametrize("name", [name for name in ServiceName if name not in WITH_A_CLASS])
def test_every_named_service_keeps_its_spelling(name: ServiceName) -> None:
    service = NamedService.model_validate({"name": name.value})

    assert service.name is name
    assert service.wire() == _named(name.value)


def test_a_full_shipment_has_exactly_the_documented_keys() -> None:
    address = make_address(
        name2="c/o Example",
        name3="Floor 2",
        province="Vienna",
        street_number="1",
        email="erika@example.com",
        contact_person="Erika",
        phone="+43 1 000",
        mobile="+43 660 000",
    )
    shipment = Shipment(
        consignee=Consignee(address=address, consignee_id="C-1", cost_center="CC", category=ConsigneeCategory.PRIVATE),
        parcels=(
            Parcel(
                weight=Decimal("2.50"),
                references=("P-1", "P-2"),
                note1="Note 1",
                note2="Note 2",
                global_id=UUID7,
                partner_parcel_number="PP",
                services=(ExWorksService(),),
            ),
        ),
        product=Product.EXPRESS,
        references=("S-1", "S-2"),
        services=(NamedService(name=ServiceName.BY_1200), DepositService(place="Garage")),
        shipper=Shipper(contact_id="ID-1", address=make_address(), alternative_address=make_address(name1="Other")),
        shipping_date=date(2027, 1, 4),
        return_address=make_address(),
        incoterm="10",
        identifier="Desk 1",
        middleware="Shop",
        express_alternative_delivery=False,
        carrier="ROYALMAIL",
    )

    assert shipment.wire() == {
        "ShipmentReference": ["S-1", "S-2"],
        "ShippingDate": "2027-01-04",
        "IncotermCode": "10",
        "Identifier": "Desk 1",
        "Middleware": "Shop",
        "Product": "EXPRESS",
        "ExpressAltDeliveryAllowed": False,
        "Carrier": "ROYALMAIL",
        "Consignee": {
            "ConsigneeID": "C-1",
            "CostCenter": "CC",
            "Category": "PRIVATE",
            "Address": {
                **ADDRESS_WIRE,
                "Name2": "c/o Example",
                "Name3": "Floor 2",
                "Province": "Vienna",
                "StreetNumber": "1",
                "eMail": "erika@example.com",
                "ContactPerson": "Erika",
                "FixedLinePhonenumber": "+43 1 000",
                "MobilePhoneNumber": "+43 660 000",
            },
        },
        "Shipper": {"ContactID": "ID-1", "Address": ADDRESS_WIRE, "AlternativeShipperAddress": {**ADDRESS_WIRE, "Name1": "Other"}},
        "Return": {"Address": ADDRESS_WIRE},
        "ShipmentUnit": [
            {
                "ShipmentUnitReference": ["P-1", "P-2"],
                "Weight": "2.50",
                "Note1": "Note 1",
                "Note2": "Note 2",
                "GlobalShipmentUnitId": str(UUID7),
                "PartnerParcelNumber": "PP",
                "Service": [{"ExWorks": {"ServiceName": "service_exworks"}}],
            }
        ],
        "Service": [_named("service_1200"), {"Deposit": {"ServiceName": "service_deposit", "PlaceOfDeposit": "Garage"}}],
    }


def test_what_is_not_set_is_not_sent() -> None:
    assert make_shipment().wire() == {
        "ShipmentReference": ["ORDER-1"],
        "Product": "PARCEL",
        "Consignee": {"Address": ADDRESS_WIRE},
        "ShipmentUnit": [{"Weight": "2.5"}],
    }


PRINTING: list[tuple[str, RequestModel, dict[str, object]]] = [
    ("pdf", ReturnLabels.pdf(), {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PDF"}}),
    ("png", ReturnLabels.png(), {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PNG"}}),
    ("png_200", ReturnLabels.png_200(), {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PNG_200"}}),
    ("zpl200", ReturnLabels.zpl(dpi=200), {"ReturnLabels": {"TemplateSet": "ZPL_200", "LabelFormat": "ZEBRA"}}),
    ("zpl300", ReturnLabels.zpl(dpi=300), {"ReturnLabels": {"TemplateSet": "ZPL_300", "LabelFormat": "ZEBRA"}}),
    (
        "two",
        ReturnLabels.pdf() + ReturnLabels.qr(),
        {"ReturnLabels": [{"TemplateSet": "NONE", "LabelFormat": "PDF"}, {"TemplateSet": "NONE", "LabelFormat": "QR"}]},
    ),
    (
        "unknown",
        ReturnLabels(outputs=(LabelOutput(format="NEW", template="ZPL_600"),)),
        {"ReturnLabels": {"TemplateSet": "ZPL_600", "LabelFormat": "NEW"}},
    ),
    ("default", DefaultPrinters(), {"UseDefault": "Default"}),
    (
        "named",
        NamedPrinters(label_printer="\\\\server\\Label, big (1)", document_printer="Office"),
        {"DefinePrinter": {"LabelPrinter": "\\\\server\\Label, big (1)", "DocumentPrinter": "Office"}},
    ),
]


@pytest.mark.parametrize(("printing", "wire"), [row[1:] for row in PRINTING], ids=[row[0] for row in PRINTING])
def test_printing_options_hold_one_key(printing: RequestModel, wire: dict[str, object]) -> None:
    assert printing.wire() == wire


CONTENT: list[tuple[str, dict[str, Any], dict[str, object]]] = [
    ("logo", {"logo": PNG}, {"CustomerLogo": base64.b64encode(PNG).decode()}),
    ("logo_text", {"logo": base64.b64encode(PNG).decode()}, {"CustomerLogo": base64.b64encode(PNG).decode()}),
    ("barcode", {"barcode": "ABC"}, {"Barcode": "ABC"}),
    ("barcode_content", {"barcode_content": BarcodeContentType.TRACK_ID}, {"BarcodeContentType": "TRACK_ID"}),
    ("barcode_type", {"barcode_type": BarcodeType.CODE_39}, {"BarcodeType": "CODE_39"}),
    ("content_ratio", {"content_ratio": ContentRatio.THREE_QUARTERS}, {"ContentRatio": "75"}),
    ("hide_shipper_address", {"hide_shipper_address": True}, {"HideShipperAddress": True}),
]


@pytest.mark.parametrize(("fields", "wire"), [row[1:] for row in CONTENT], ids=[row[0] for row in CONTENT])
def test_custom_content(fields: dict[str, Any], wire: dict[str, object]) -> None:
    assert CustomContent(**fields).wire() == wire


def test_every_custom_content_field_is_in_the_table() -> None:
    assert {name for row in CONTENT for name in row[1]} == set(CustomContent.model_fields)


def test_return_options_are_json_booleans() -> None:
    assert ReturnOptions(print_data=False).wire() == {"ReturnPrintData": False, "ReturnRoutingInfo": True}


def test_a_parcel_identifier_names_every_key() -> None:
    identifier = ParcelIdentifier(
        track_id="ABCD1234",
        parcel_number="12345678901",
        shipment_reference="S-1",
        parcel_reference="P-1",
        partner_parcel_number="PP",
        global_parcel_id=UUID7,
        global_shipment_id=UUID7,
    )

    assert identifier.wire() == {
        "TrackID": "ABCD1234",
        "ParcelNumber": "12345678901",
        "ShipmentReference": "S-1",
        "ShipmentUnitReference": "P-1",
        "PartnerParcelNumber": "PP",
        "GlobalShipmentUnitId": str(UUID7),
        "GlobalShipmentId": str(UUID7),
    }
    assert identifier.references == ("ABCD1234", "12345678901", "S-1", "P-1", "PP", str(UUID7), str(UUID7))


def test_a_parcel_identifier_needs_one_key() -> None:
    with pytest.raises(ValidationError, match="at least one"):
        ParcelIdentifier()


def test_a_place() -> None:
    assert Place(country_code="de", zip_code="10115").wire() == {"CountryCode": "DE", "ZIPCode": "10115"}


def test_an_address_search_writes_the_filter_flat_and_its_numbers_as_text() -> None:
    search = AddressSearch(
        country_code="AT",
        zip_code="1010",
        street="Sample Street",
        street_number="1",
        city="Vienna",
        province="Vienna",
        filter=ShopFilter(distance_km=0, max_shops=5, shop_type=ParcelShopType.LOCKER, partner_ids=("040", "041")),
    )

    assert search.wire() == {
        "CountryCode": "AT",
        "ZIPCode": "1010",
        "Street": "Sample Street",
        "StreetNumber": "1",
        "City": "Vienna",
        "Province": "Vienna",
        "Distance": "0",
        "MaxNumberOfShops": "5",
        "ParcelShopType": "LOCKER",
        "PartnerIDs": ["040", "041"],
    }
    assert AddressSearch(country_code="AT", zip_code="1010").wire() == {"CountryCode": "AT", "ZIPCode": "1010"}


def test_a_location_search_writes_coordinates_without_an_exponent() -> None:
    assert LocationSearch(latitude=48.2082, longitude=-0.00001).wire() == {"Latitude": "48.2082", "Longitude": "-0.00001", "Distance": "30"}


def test_a_location_search_needs_a_distance() -> None:
    with pytest.raises(ValidationError, match="distance_km"):
        LocationSearch(latitude=48.2, longitude=16.3, filter=ShopFilter(max_shops=3))


def test_a_pickup_order() -> None:
    full = PickupOrder(
        preferred_date=date(2027, 1, 4),
        parcels=3,
        product=Product.EXPRESS,
        total_weight=Decimal("12.5"),
        hazardous_goods=False,
        information="Ring twice",
        contact_id="ID-1",
    )

    assert full.wire() == {
        "ContactID": "ID-1",
        "PreferredPickUpDate": "2027-01-04",
        "NumberOfParcels": 3,
        "Product": "EXPRESS",
        "ExpectedTotalWeight": "12.5",
        "ContainsHazGoods": False,
        "AdditionalInformation": "Ring twice",
    }
    assert PickupOrder(preferred_date=date(2027, 1, 4), parcels=1).wire() == {"PreferredPickUpDate": "2027-01-04", "NumberOfParcels": 1, "Product": "PARCEL"}


def _search(**changes: Any) -> AddressSearch:
    return AddressSearch(country_code="AT", zip_code="1010", **changes)


def _limits() -> list[Any]:
    """Return each limited text field: how to set it, and the most characters it takes."""
    identifier = ParcelIdentifier
    rows: list[tuple[str, Callable[[str], Any], int]] = [
        *((f"address.{name}", lambda text, name=name: make_address(**{name: text}), 40) for name in _FORTY),
        ("address.zip_code", lambda text: make_address(zip_code=text), 10),
        ("address.email", lambda text: make_address(email=text), 80),
        ("consignee.consignee_id", lambda text: Consignee(address=make_address(), consignee_id=text), 40),
        ("consignee.cost_center", lambda text: Consignee(address=make_address(), cost_center=text), 80),
        ("shipper.contact_id", lambda text: Shipper(contact_id=text), 20),
        ("place.zip_code", lambda text: Place(country_code="AT", zip_code=text), 10),
        ("parcel.note1", lambda text: Parcel(weight=Decimal(1), note1=text), 50),
        ("parcel.note2", lambda text: Parcel(weight=Decimal(1), note2=text), 50),
        ("parcel.partner_parcel_number", lambda text: Parcel(weight=Decimal(1), partner_parcel_number=text), 50),
        ("parcel.references", lambda text: Parcel(weight=Decimal(1), references=(text,)), 40),
        ("shipment.references", lambda text: make_shipment(references=(text,)), 40),
        ("shipment.identifier", lambda text: make_shipment(identifier=text), 40),
        ("shipment.middleware", lambda text: make_shipment(middleware=text), 40),
        ("shipment.product", lambda text: make_shipment(product=text), 40),
        ("shipment.carrier", lambda text: make_shipment(carrier=text), 40),
        ("output.format", lambda text: LabelOutput(format=text), 40),
        ("output.template", lambda text: LabelOutput(format=LabelFormat.PDF, template=text), 40),
        ("content.barcode", lambda text: CustomContent(barcode=text), 40),
        ("cash.reason", lambda text: CashService(reason=text, amount=Decimal(1), currency="EUR"), 160),
        ("liability.content", lambda text: AddonLiabilityService(amount=Decimal(1), currency="EUR", content=text), 255),
        ("hazardous.number", lambda text: HazardousGood(number=text, weight=Decimal(1)), 8),
        ("work.recipient", lambda text: DeliveryAtWorkService(recipient=text, building="B", floor="1"), 40),
        ("work.building", lambda text: DeliveryAtWorkService(recipient="E", building=text, floor="1"), 40),
        ("work.floor", lambda text: DeliveryAtWorkService(recipient="E", building="B", floor=text), 40),
        ("work.room", lambda text: DeliveryAtWorkService(recipient="E", building="B", floor="1", room=text), 40),
        ("work.alternate", lambda text: DeliveryAtWorkService(recipient="E", building="B", floor="1", alternate_recipient=text), 40),
        ("work.phone", lambda text: DeliveryAtWorkService(recipient="E", building="B", floor="1", phone=text), 35),
        ("deposit.place", lambda text: DepositService(place=text), 121),
        ("ident.first_name", lambda text: IdentService(birthdate=date(1990, 1, 1), first_name=text, last_name="E", nationality="AT"), 40),
        ("ident.last_name", lambda text: IdentService(birthdate=date(1990, 1, 1), first_name="E", last_name=text, nationality="AT"), 40),
        ("named.name", lambda text: NamedService(name=text), 50),
        ("identifier.parcel_number", lambda text: identifier(parcel_number=text), 12),
        ("identifier.shipment_reference", lambda text: identifier(shipment_reference=text), 40),
        ("identifier.parcel_reference", lambda text: identifier(parcel_reference=text), 40),
        ("identifier.partner_parcel_number", lambda text: identifier(partner_parcel_number=text), 50),
        *((f"search.{name}", lambda text, name=name: _search(**{name: text}), 40) for name in ("street", "street_number", "city", "province")),
        ("filter.partner_ids", lambda text: ShopFilter(partner_ids=(text,)), 50),
        ("pickup.information", lambda text: PickupOrder(preferred_date=date(2027, 1, 4), parcels=1, information=text), 255),
        ("pickup.contact_id", lambda text: PickupOrder(preferred_date=date(2027, 1, 4), parcels=1, contact_id=text), 20),
    ]
    return [pytest.param(build, most, id=name) for name, build, most in rows]


_FORTY = ("name1", "name2", "name3", "province", "city", "street", "street_number", "contact_person", "phone", "mobile")


@pytest.mark.parametrize(("build", "most"), _limits())
def test_a_text_field_takes_its_maximum_and_no_more(build: Callable[[str], Any], most: int) -> None:
    build("x" * most)

    with pytest.raises(ValidationError):
        build("x" * (most + 1))


@pytest.mark.parametrize(("build", "most"), _limits())
def test_a_text_field_refuses_what_gls_refuses(build: Callable[[str], Any], most: int) -> None:
    for text in ("a;b", "a\\b", "a\nb", " ", ""):
        with pytest.raises(ValidationError):
            build(text)


def test_a_refused_character_is_named_and_the_value_is_not() -> None:
    with pytest.raises(ValidationError) as caught:
        make_address(name1="Marker, Erika")

    assert "name1" in str(caught.value)
    assert "','" in str(caught.value)
    assert "Marker" not in str(caught.value)


def test_a_length_counts_characters_not_bytes() -> None:
    text = chr(0x1F4E6) * 40

    assert make_address(name1=text).wire()["Name1"] == text


def test_an_unknown_field_is_refused() -> None:
    with pytest.raises(ValidationError, match="zipcode"):
        make_address(zipcode="1010")


def test_a_parcel_service_does_not_fit_a_shipment() -> None:
    with pytest.raises(ValidationError):
        make_shipment(services=(ExWorksService(),))


def test_pin_and_birth_date_stay_out_of_repr() -> None:
    pin = IdentPinService(pin="4711", birthdate=date(1990, 1, 2))
    ident = IdentService(birthdate=date(1990, 1, 2), first_name="E", last_name="E", nationality="AT")

    assert "4711" not in repr(pin)
    assert "1990" not in repr(pin) + repr(ident)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("0.11", "0.11"),
        (Decimal("12.50"), "12.50"),
        (2, "2"),
        (2.5, "2.5"),
        (Decimal("1.500"), "1.50"),
        (Decimal("1E+3"), "1000"),
        (0.30000000000000004, "0.3"),
    ],
)
def test_a_weight_is_sent_in_plain_notation(value: Any, text: str) -> None:
    assert Parcel(weight=value).wire() == {"Weight": text}
    assert format(TypeAdapter[Decimal](Weight).validate_python(value), "f") == text


@pytest.mark.parametrize(
    "value",
    ["0.10", 0.1, 0, -1, "1.234", "1E+3", "NaN", float("nan"), float("inf"), Decimal("NaN"), Decimal("1E+999999"), True, "", "1,5", chr(0x0662), 1e12, None],
    ids=str,
)
def test_a_weight_gls_would_refuse_is_refused(value: Any) -> None:
    with pytest.raises(ValidationError):
        Parcel(weight=value)
    with pytest.raises(ValueError, match=r"must|may"):
        TypeAdapter(Weight).validate_python(value)


def test_a_huge_whole_number_is_refused_without_being_printed() -> None:
    with pytest.raises(ValidationError):
        Parcel.model_validate({"weight": 10**5000})


@pytest.mark.parametrize("value", [0, 1700000000, "1700000000", datetime(2027, 1, 4, 12), "2027-01-04T00:00:00", "2027-02-30", True], ids=str)
def test_a_date_is_a_date_or_iso_text(value: Any) -> None:
    assert make_shipment(shipping_date="2027-01-04").shipping_date == date(2027, 1, 4)

    with pytest.raises(ValidationError):
        make_shipment(shipping_date=value)


REFUSED: list[Any] = [
    pytest.param(lambda: make_shipment(parcels=()), id="no parcel"),
    pytest.param(lambda: make_shipment(parcels=(Parcel(weight=Decimal(1)),) * 151), id="151 parcels"),
    pytest.param(lambda: make_shipment(references=("R",) * 101), id="101 references"),
    pytest.param(lambda: make_shipment(incoterm="1"), id="incoterm"),
    pytest.param(lambda: make_shipment(incoterm=chr(0x0662) * 2), id="incoterm digits"),
    pytest.param(lambda: Parcel(weight=Decimal(1), global_id=UUID("9f1c1d0e-6f0a-4c39-8b4e-0c1d5a0f7f11")), id="uuid 4"),
    pytest.param(lambda: make_address(country_code="AUT"), id="country"),
    pytest.param(lambda: make_address(country_code="1A"), id="country digits"),
    pytest.param(lambda: CashService(reason="R", amount=Decimal(0), currency="EUR"), id="no money"),
    pytest.param(lambda: CashService(reason="R", amount=Decimal("1.001"), currency="EUR"), id="3 decimals"),
    pytest.param(lambda: CashService(reason="R", amount=Decimal(1), currency="EURO"), id="currency"),
    pytest.param(lambda: HazardousGoodsService(goods=()), id="no goods"),
    pytest.param(lambda: HazardousGoodsService(goods=(HazardousGood(number="1", weight=Decimal(1)),) * 6), id="6 goods"),
    pytest.param(lambda: ShopDeliveryService(shop_id="a/b"), id="shop id"),
    pytest.param(lambda: ShopDeliveryService(shop_id="a" * 51), id="long shop id"),
    pytest.param(lambda: ShopReturnService(labels=0), id="no labels"),
    pytest.param(lambda: IdentPinService(pin="123"), id="3 digits"),
    pytest.param(lambda: IdentPinService(pin="1234\n"), id="pin newline"),
    pytest.param(lambda: ReturnLabels(outputs=()), id="no output"),
    pytest.param(lambda: ReturnLabels.pdf() + ReturnLabels.png() + ReturnLabels.qr(), id="3 outputs"),
    pytest.param(lambda: NamedPrinters(label_printer="a\nb"), id="printer newline"),
    pytest.param(lambda: NamedPrinters(label_printer="a" * 256), id="long printer"),
    pytest.param(lambda: CustomContent(logo=b"BM123"), id="bitmap"),
    pytest.param(lambda: CustomContent(logo=PNG + bytes(1024 * 1024)), id="big logo"),
    pytest.param(lambda: CustomContent.model_validate({"logo": "!!"}), id="logo no base64"),
    pytest.param(lambda: CustomContent.model_validate({"hide_shipper_address": "yes"}), id="flag text"),
    pytest.param(lambda: ParcelIdentifier(track_id="ABCD-123"), id="track id"),
    pytest.param(lambda: ParcelIdentifier(track_id="ABCD12345"), id="long track id"),
    pytest.param(lambda: ShopFilter(distance_km=51), id="51 km"),
    pytest.param(lambda: ShopFilter(distance_km=-1), id="-1 km"),
    pytest.param(lambda: ShopFilter(max_shops=0), id="0 shops"),
    pytest.param(lambda: ShopFilter(max_shops=101), id="101 shops"),
    pytest.param(lambda: LocationSearch(latitude=90.1, longitude=0), id="latitude"),
    pytest.param(lambda: LocationSearch(latitude=0, longitude=-180.1), id="longitude"),
    pytest.param(lambda: LocationSearch(latitude=float("nan"), longitude=0), id="nan"),
    pytest.param(lambda: PickupOrder(preferred_date=date(2027, 1, 4), parcels=0), id="0 parcels"),
    pytest.param(lambda: PickupOrder(preferred_date=date(2027, 1, 4), parcels=1_000_000), id="a million parcels"),
    pytest.param(lambda: PickupOrder(preferred_date=date(2027, 1, 4), parcels=1, total_weight=Decimal(0)), id="0 kg"),
]


@pytest.mark.parametrize("build", REFUSED)
def test_a_value_outside_its_rule_is_refused(build: Callable[[], object]) -> None:
    with pytest.raises(ValidationError):
        build()


def test_150_parcels_and_100_references_fit() -> None:
    shipment = make_shipment(parcels=(Parcel(weight=Decimal(1)),) * 150, references=("R",) * 100)

    assert len(shipment.parcels) == 150


def test_a_request_is_read_from_json_by_kind() -> None:
    shipment = Shipment.model_validate_json(
        '{"consignee": {"address": {"name1": "E", "street": "S 1", "zip_code": "1", "city": "C", "country_code": "AT"}},'
        '"parcels": [{"weight": "2.5", "services": [{"kind": "cash", "reason": "R", "amount": "5", "currency": "EUR"}]}],'
        '"services": [{"kind": "named", "name": "service_flexdelivery"}, {"kind": "shop_delivery", "shop_id": "1"}]}'
    )

    assert [type(service) for service in shipment.services] == [NamedService, ShopDeliveryService]
    assert isinstance(shipment.parcels[0].services[0], CashService)


def _pick_up(**changes: Any) -> Shipment:
    who = Consignee(address=make_address(contact_person="E", phone="+43 1"))
    service = PickAndShipService(pickup_date=date(2027, 1, 4))
    return make_shipment(**({"consignee": who, "services": (service,), "shipper": Shipper(alternative_address=make_address())} | changes))


PROBLEMS: list[Any] = [
    pytest.param(lambda: make_shipment(services=(NamedService(name=ServiceName.T24),)), ["carrier"], id="t24"),
    pytest.param(lambda: make_shipment(services=(NamedService(name=ServiceName.T48),), carrier="OTHER"), ["carrier"], id="t48"),
    pytest.param(lambda: make_shipment(services=(NamedService(name=ServiceName.T48),), carrier="ROYALMAIL"), [], id="t48 royal mail"),
    pytest.param(
        lambda: make_shipment(services=(NamedService(name=ServiceName.TYRE),), parcels=(Parcel(weight=Decimal(4)), Parcel(weight=Decimal(3)))),
        ["parcels.1.weight"],
        id="light tyre",
    ),
    pytest.param(_pick_up, [], id="pick and ship"),
    pytest.param(lambda: _pick_up(shipper=None), ["shipper.alternative_address"], id="nowhere to ship"),
    pytest.param(
        lambda: _pick_up(consignee=Consignee(address=make_address()), services=(PickAndReturnService(pickup_date=date(2027, 1, 4)),), shipper=None),
        ["consignee.address.contact_person", "consignee.address.phone"],
        id="nobody to ask",
    ),
    pytest.param(make_shipment, [], id="plain"),
]


@pytest.mark.parametrize(("build", "fields"), PROBLEMS)
def test_services_that_do_not_fit_the_shipment(build: Callable[[], Shipment], fields: list[str]) -> None:
    assert [problem.field for problem in shipment_problems(build())] == fields


def test_a_reference_on_the_shipment_or_a_parcel_is_enough() -> None:
    assert reference_problems(make_shipment()) == ()
    assert reference_problems(make_shipment(references=(), parcels=(Parcel(weight=Decimal(1)), Parcel(weight=Decimal(1), references=("P",))))) == ()
    assert [problem.field for problem in reference_problems(make_shipment(references=()))] == ["references"]


def test_label_outputs_gls_cannot_make() -> None:
    zebra = ReturnLabels.pdf() + ReturnLabels.of(LabelFormat.ZEBRA)
    content = CustomContent(barcode="A")

    assert [problem.field for problem in printing_problems(zebra, None)] == ["printing.outputs.1.template"]
    assert [problem.field for problem in printing_problems(ReturnLabels.zpl(dpi=200), content)] == ["custom_content"]
    assert printing_problems(ReturnLabels.zpl(dpi=200) + ReturnLabels.png(), content) == ()
    assert printing_problems(DefaultPrinters(), content) == ()
    assert printing_problems(ReturnLabels.of(LabelFormat.ZEBRA, template=TemplateSet.ZPL_300), None) == ()


def test_every_module_lists_what_it_exports() -> None:
    for module in (addresses, operations, parcelshops, pickups, services, shipments):
        assert all(hasattr(module, name) for name in module.__all__)
