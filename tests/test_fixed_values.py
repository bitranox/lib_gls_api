"""Every value GLS fixes is an enum member; where GLS may add one, a new text passes as it is."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, get_args

import pytest
from click.testing import CliRunner
from fake_gls import answer, make_settings, running_server
from pydantic import ValidationError

import lib_gls_api
from lib_gls_api import (
    Address,
    AllowedServices,
    Carrier,
    ClosedShipment,
    Consignee,
    Incoterm,
    LabelFormat,
    NamedService,
    Parcel,
    ParcelDetails,
    ParcelService,
    PickupOrder,
    Product,
    ServiceName,
    Shipment,
    ShipmentService,
    ValidationIssue,
    ValidationRule,
    create_client,
)
from lib_gls_api.cli import cli
from lib_gls_api.domain import enums
from lib_gls_api.models._base import read_answer

if TYPE_CHECKING:
    from enum import StrEnum

pytestmark = pytest.mark.os_agnostic

TO = Address(name1="Erika Example", street="Sample Street 1", zip_code="1010", city="Vienna", country_code="AT")
CLASSES: list[Any] = [kind for kind in (*get_args(ParcelService), *get_args(ShipmentService)) if kind is not NamedService]
OWN_CLASS = {
    "CASH": "service_cash",
    "ADDON_LIABILITY": "service_addonliability",
    "HAZARDOUS_GOODS": "service_hazardousgoods",
    "LIMITED_QUANTITIES": "service_limitedquantities",
    "EX_WORKS": "service_exworks",
    "SHOP_DELIVERY": "service_shopdelivery",
    "SHOP_RETURN": "service_shopreturn",
    "INTERCOMPANY": "service_intercompany",
    "EXCHANGE": "service_exchange",
    "DELIVERY_AT_WORK": "service_deliveryatwork",
    "DEPOSIT": "service_deposit",
    "IDENT_PIN": "service_identpin",
    "IDENT": "service_ident",
    "PICK_AND_SHIP": "service_pickandship",
    "PICK_AND_RETURN": "service_pickandreturn",
}
INCOTERMS = {
    "DDP": "10",
    "DDP_VAT_PREPAID": "18",
    "DAP": "20",
    "DDP_VAT_UNPAID": "30",
    "DAP_CLEARED": "40",
    "DDP_SIMPLIFIED": "50",
    "PICK_AND_SHIP": "60",
}
RULES = [
    "ADDRESS_ZIPCODE_MANDATORY",
    "ADDRESS_CITY_MANDATORY",
    "SHIPMENT_VALID_ROUTING",
    "ARTICLES_DESTINATION_EXCLUSIONS",
    "ARTICLE_COMBINATIONS",
    "ARTICLES_PRODUCT_MAX_COD",
    "COMMON",
]


def _shipment(**values: Any) -> Shipment:
    return Shipment.model_validate({"consignee": Consignee(address=TO), "parcels": [Parcel.model_validate({"weight": "2"})]} | values)


def test_each_service_class_has_its_member_and_no_member_is_left_over() -> None:
    assert {kind.service_name for kind in CLASSES} == {ServiceName[name] for name in OWN_CLASS}
    assert {name: ServiceName[name].value for name in OWN_CLASS} == OWN_CLASS
    assert all(isinstance(kind.service_name, ServiceName) for kind in CLASSES)
    for name in set(ServiceName) - {kind.service_name for kind in CLASSES}:
        assert NamedService(name=name).name is name


@pytest.mark.parametrize("kind", CLASSES, ids=lambda kind: kind.__name__)
def test_a_service_with_a_class_is_not_booked_by_name(kind: Any) -> None:
    for name in (kind.service_name, kind.service_name.value):
        with pytest.raises(ValidationError, match=rf"use {kind.__name__}\b"):
            NamedService(name=name)


def test_the_allowed_services_are_members_and_a_new_name_stays_text() -> None:
    rows = [{"ProductName": "PARCEL"}, {"ProductName": "PALLET"}, *({"ServiceName": name} for name in (*OWN_CLASS.values(), "service_pickpack"))]
    found = read_answer(AllowedServices, json.dumps({"AllowedServices": rows}).encode())

    assert [type(item) for item in found.products] == [Product, str]
    assert found.services == (*(ServiceName[name] for name in OWN_CLASS), "service_pickpack")
    assert [type(item) for item in found.services] == [ServiceName] * len(OWN_CLASS) + [str]
    assert AllowedServices.model_validate_json(found.model_dump_json()) == found


@pytest.mark.parametrize("kind", [ParcelDetails, ClosedShipment])
@pytest.mark.parametrize(("text", "expected"), [("EXPRESS", Product.EXPRESS), ("PALLET", "PALLET"), (7, None), (None, None)])
def test_the_product_of_an_answer(kind: Any, text: object, expected: object) -> None:
    found = kind.model_validate({"Product": text}).product

    assert (found, type(found)) == (expected, type(expected))


def test_the_services_of_a_parcel_are_members_and_a_display_name_stays_text() -> None:
    found = ParcelDetails.model_validate(
        {"Service": [{"Cash": {"ServiceName": "service_cash"}}], "ShipmentService": [{"Service": {"ServiceName": "FlexDeliveryService"}}]}
    )

    assert [type(name) for name in found.service_names] == [ServiceName, str]
    assert found.service_names == (ServiceName.CASH, "FlexDeliveryService")
    assert ParcelDetails.model_validate(found.model_dump()) == found


def test_the_carrier() -> None:
    assert _shipment(carrier="ROYALMAIL").carrier is Carrier.ROYAL_MAIL
    assert (_shipment(carrier="OTHER").carrier, type(_shipment(carrier="OTHER").carrier)) == ("OTHER", str)
    with running_server([answer({"success": True})]) as server, create_client(make_settings(server)) as gls:
        gls.validate_shipment(_shipment(carrier=Carrier.ROYAL_MAIL, services=[NamedService(name=ServiceName.T24)], shipper={"contact_id": "A"}))
    assert json.loads(server.requests[0].body)["Shipment"]["Carrier"] == "ROYALMAIL"


def test_the_incoterms() -> None:
    assert {member.name: member.value for member in Incoterm} == INCOTERMS
    assert _shipment(incoterm="18").incoterm is Incoterm.DDP_VAT_PREPAID
    assert (_shipment(incoterm="99").incoterm, _shipment(incoterm=Incoterm.DAP).wire()["IncotermCode"]) == ("99", "20")


def test_the_rules_of_a_validation() -> None:
    assert [rule.value for rule in ValidationRule] == RULES
    assert ValidationIssue.model_validate({"Rule": "COMMON"}).rule is ValidationRule.COMMON
    assert [ValidationIssue.model_validate({"Rule": rule}).rule for rule in ("NEW_RULE", None, 7)] == ["NEW_RULE", None, None]


def test_a_pickup_is_for_parcels_or_express() -> None:
    assert [PickupOrder(preferred_date=date(2027, 1, 5), parcels=1, product=product).product for product in (Product.PARCEL, Product.EXPRESS)] == [
        Product.PARCEL,
        Product.EXPRESS,
    ]
    with pytest.raises(ValidationError, match="must be PARCEL or EXPRESS"):
        PickupOrder(preferred_date=date(2027, 1, 5), parcels=1, product=Product.FREIGHT)


def test_the_pickup_command_offers_what_the_order_accepts() -> None:
    result = CliRunner().invoke(cli, ["pickup", "--date", "2027-01-05", "--parcels", "1", "--product", "FREIGHT"])

    assert result.exit_code == 2
    assert "FREIGHT" in result.output
    assert "'PARCEL'" in result.output


def _documented(kind: type[StrEnum], page: str) -> set[str]:
    return {member.name for member in kind if re.search(rf"\b{kind.__name__}\.{member.name}\b", page)}


@pytest.mark.parametrize("kind", [Product, ServiceName, LabelFormat, Incoterm])
def test_the_page_lists_every_value(kind: type[StrEnum]) -> None:
    page = (Path(__file__).parents[1] / "docs" / "shipments.md").read_text(encoding="utf-8")

    assert _documented(kind, page) | (set(OWN_CLASS) if kind is ServiceName else set()) == {member.name for member in kind}
    assert kind is not ServiceName or all(f"`{item.__name__}" in page for item in CLASSES)


def test_every_enum_is_exported() -> None:
    assert set(enums.__all__) <= set(lib_gls_api.__all__)
