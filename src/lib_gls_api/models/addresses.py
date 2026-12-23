"""Addresses, and the parties of a shipment."""

from __future__ import annotations

from typing import Annotated

from pydantic import AliasChoices, BeforeValidator, Field

from ..domain.enums import ConsigneeCategory
from ._base import AnswerModel, CountryCode, LenientText, RequestModel, Text10, Text20, Text40, Text80, as_fields

__all__ = ["Address", "AddressPart", "AddressRecord", "Consignee", "ConsigneePart", "ConsigneeRecord", "Place", "Shipper", "ShipperPart", "ShipperRecord"]


class Address(RequestModel):
    """A postal address in a request.

    No text is ever shortened or repaired: a name that is too long or holds a comma is refused
    here, before anything is sent. :func:`lib_gls_api.clean_text` replaces such characters.

    Examples:
        >>> address = Address(name1="Erika Example", street="Sample Street 1", zip_code="1010", city="Vienna", country_code="at")
        >>> address.country_code
        'AT'
    """

    name1: Text40 = Field(serialization_alias="Name1")
    name2: Text40 | None = Field(default=None, serialization_alias="Name2")
    name3: Text40 | None = Field(default=None, serialization_alias="Name3")
    country_code: CountryCode = Field(serialization_alias="CountryCode")
    province: Text40 | None = Field(default=None, serialization_alias="Province")
    zip_code: Text10 = Field(serialization_alias="ZIPCode")
    city: Text40 = Field(serialization_alias="City")
    street: Text40 = Field(serialization_alias="Street")
    street_number: Text40 | None = Field(default=None, serialization_alias="StreetNumber")
    email: Text80 | None = Field(default=None, serialization_alias="eMail")
    contact_person: Text40 | None = Field(default=None, serialization_alias="ContactPerson")
    phone: Text40 | None = Field(default=None, serialization_alias="FixedLinePhonenumber")
    mobile: Text40 | None = Field(default=None, serialization_alias="MobilePhoneNumber")


class Consignee(RequestModel):
    """The recipient; with a return service, where the parcel is picked up or handed in."""

    address: Address = Field(serialization_alias="Address")
    consignee_id: Text40 | None = Field(default=None, serialization_alias="ConsigneeID")
    cost_center: Text80 | None = Field(default=None, serialization_alias="CostCenter")
    category: ConsigneeCategory | None = Field(default=None, serialization_alias="Category")


class Shipper(RequestModel):
    """The sender: the contact ID GLS gave to the account.

    ``address`` is only for countries where GLS assigns no contact ID of the customer's own;
    ``alternative_address`` replaces the sender address printed on the label.
    """

    contact_id: Text20 | None = Field(default=None, serialization_alias="ContactID")
    address: Address | None = Field(default=None, serialization_alias="Address")
    alternative_address: Address | None = Field(default=None, serialization_alias="AlternativeShipperAddress")


class Place(RequestModel):
    """A country and a ZIP code."""

    country_code: CountryCode = Field(serialization_alias="CountryCode")
    zip_code: Text10 = Field(serialization_alias="ZIPCode")


class AddressRecord(AnswerModel):
    """An address in an answer, as GLS sent it."""

    name1: LenientText = Field(default=None, validation_alias="Name1")
    name2: LenientText = Field(default=None, validation_alias="Name2")
    name3: LenientText = Field(default=None, validation_alias="Name3")
    country_code: LenientText = Field(default=None, validation_alias="CountryCode")
    province: LenientText = Field(default=None, validation_alias="Province")
    zip_code: LenientText = Field(default=None, validation_alias="ZIPCode")
    city: LenientText = Field(default=None, validation_alias="City")
    street: LenientText = Field(default=None, validation_alias="Street")
    street_number: LenientText = Field(default=None, validation_alias="StreetNumber")
    email: LenientText = Field(default=None, validation_alias=AliasChoices("eMail", "EMail"))
    contact_person: LenientText = Field(default=None, validation_alias="ContactPerson")
    phone: LenientText = Field(default=None, validation_alias="FixedLinePhonenumber")
    mobile: LenientText = Field(default=None, validation_alias="MobilePhoneNumber")


def _address(value: object) -> object:
    return value if isinstance(value, AddressRecord) else as_fields(value)


#: An address that is absent or no object is an empty one, so its fields can always be read.
AddressPart = Annotated[AddressRecord, BeforeValidator(_address)]


class ConsigneeRecord(AnswerModel):
    """The recipient in an answer, as GLS sent it."""

    address: AddressPart = Field(default=AddressRecord(), validation_alias="Address")
    consignee_id: LenientText = Field(default=None, validation_alias="ConsigneeID")
    cost_center: LenientText = Field(default=None, validation_alias="CostCenter")
    category: LenientText = Field(default=None, validation_alias="Category")


class ShipperRecord(AnswerModel):
    """The sender in an answer, as GLS sent it."""

    contact_id: LenientText = Field(default=None, validation_alias="ContactID")
    address: AddressPart = Field(default=AddressRecord(), validation_alias="Address")
    alternative_address: AddressPart = Field(default=AddressRecord(), validation_alias="AlternativeShipperAddress")


def _consignee(value: object) -> object:
    return value if isinstance(value, ConsigneeRecord) else as_fields(value)


def _shipper(value: object) -> object:
    return value if isinstance(value, ShipperRecord) else as_fields(value)


ConsigneePart = Annotated[ConsigneeRecord, BeforeValidator(_consignee)]
ShipperPart = Annotated[ShipperRecord, BeforeValidator(_shipper)]
