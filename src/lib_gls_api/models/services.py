"""The services of a parcel and of a shipment.

GLS writes a service as an object with one key that names it, holding an object with the
``ServiceName``. Each class here knows both. ``kind`` tells the classes apart when a request is
read from JSON; it is never sent.
"""

from __future__ import annotations

import re
from typing import Annotated, ClassVar, Literal

from pydantic import AfterValidator, BeforeValidator, Field

from ..domain.enums import ReturnQrFormat, ServiceName
from ._base import (
    Amount,
    Count,
    CountryCode,
    RequestDate,
    RequestModel,
    Text35,
    Text40,
    Text50,
    Text121,
    Text160,
    Text255,
    checked_text,
    known_or_text,
)
from .addresses import Address

__all__ = [
    "AddonLiabilityService",
    "CashService",
    "DeliveryAtWorkService",
    "DepositService",
    "ExWorksService",
    "ExchangeService",
    "HazardousGood",
    "HazardousGoodsService",
    "IdentPinService",
    "IdentService",
    "IntercompanyService",
    "LimitedQuantitiesService",
    "NamedService",
    "ParcelService",
    "PickAndReturnService",
    "PickAndShipService",
    "ShipmentService",
    "ShopDeliveryService",
    "ShopReturnService",
]

_PIN = re.compile(r"[0-9]{4}")
_CURRENCY = re.compile(r"[A-Za-z]{3}")
_SHOP_ID = re.compile(r"[A-Za-z0-9_-]{1,50}")


def _currency(text: str) -> str:
    if _CURRENCY.fullmatch(text) is None:
        raise ValueError("must be the three letters of ISO 4217")
    return text.upper()


def _pin(text: str) -> str:
    if _PIN.fullmatch(text) is None:
        raise ValueError("must be 4 digits")
    return text


def _shop_id(text: str) -> str:
    if _SHOP_ID.fullmatch(text) is None:
        raise ValueError("must be 1 to 50 letters, digits, - or _")
    return text


Currency = Annotated[str, AfterValidator(_currency)]
ShopId = Annotated[str, AfterValidator(_shop_id)]


class _Service(RequestModel):
    """A service with a key of its own."""

    wire_key: ClassVar[str]
    service_name: ClassVar[ServiceName]

    def wire(self) -> dict[str, object]:
        """Return the one-key object of the service."""
        return {self.wire_key: {"ServiceName": self.service_name.value, **super().wire()}}


# --- parcel services ---------------------------------------------------------------------------


class CashService(_Service):
    """The driver collects ``amount`` from the recipient; limits depend on the country."""

    wire_key: ClassVar[str] = "Cash"
    service_name: ClassVar[ServiceName] = ServiceName.CASH

    kind: Literal["cash"] = "cash"
    reason: Text160 = Field(serialization_alias="Reason")
    amount: Amount = Field(serialization_alias="Amount")
    currency: Currency = Field(serialization_alias="Currency")


class AddonLiabilityService(_Service):
    """A higher liability for the parcel."""

    wire_key: ClassVar[str] = "AddonLiability"
    service_name: ClassVar[ServiceName] = ServiceName.ADDON_LIABILITY

    kind: Literal["addon_liability"] = "addon_liability"
    amount: Amount = Field(serialization_alias="Amount")
    currency: Currency = Field(serialization_alias="Currency")
    content: Text255 | None = Field(default=None, serialization_alias="ParcelContent")


class HazardousGood(RequestModel):
    """One dangerous substance: the number GLS gives it, and its weight in kilograms."""

    number: Annotated[str, Field(max_length=8), AfterValidator(checked_text)] = Field(serialization_alias="GLSHazNo")
    weight: Amount = Field(serialization_alias="Weight")


class HazardousGoodsService(_Service):
    """The parcel holds dangerous goods."""

    wire_key: ClassVar[str] = "HazardousGoods"
    service_name: ClassVar[ServiceName] = ServiceName.HAZARDOUS_GOODS

    kind: Literal["hazardous_goods"] = "hazardous_goods"
    goods: tuple[HazardousGood, ...] = Field(min_length=1, max_length=5, serialization_alias="HazardousGood")


class LimitedQuantitiesService(_Service):
    """The parcel holds dangerous goods in limited quantities; ``weight`` is their weight."""

    wire_key: ClassVar[str] = "LimitedQuantities"
    service_name: ClassVar[ServiceName] = ServiceName.LIMITED_QUANTITIES

    kind: Literal["limited_quantities"] = "limited_quantities"
    weight: Amount | None = Field(default=None, serialization_alias="Weight")


class ExWorksService(_Service):
    """The recipient pays the transport."""

    wire_key: ClassVar[str] = "ExWorks"
    service_name: ClassVar[ServiceName] = ServiceName.EX_WORKS

    kind: Literal["ex_works"] = "ex_works"


# --- shipment services -------------------------------------------------------------------------


class ShopDeliveryService(_Service):
    """Delivery to a parcel shop in the recipient's country; the recipient's address stays required."""

    wire_key: ClassVar[str] = "ShopDelivery"
    service_name: ClassVar[ServiceName] = ServiceName.SHOP_DELIVERY

    kind: Literal["shop_delivery"] = "shop_delivery"
    shop_id: ShopId = Field(serialization_alias="ParcelShopID")


class ShopReturnService(_Service):
    """Return labels only: the consignee hands the parcel in at a shop."""

    wire_key: ClassVar[str] = "ShopReturn"
    service_name: ClassVar[ServiceName] = ServiceName.SHOP_RETURN

    kind: Literal["shop_return"] = "shop_return"
    labels: Count = Field(default=1, serialization_alias="NumberOfLabels")
    qr: ReturnQrFormat | None = Field(default=None, serialization_alias="ReturnQR")


class IntercompanyService(_Service):
    """Return labels from the consignee to ``address``."""

    wire_key: ClassVar[str] = "Intercompany"
    service_name: ClassVar[ServiceName] = ServiceName.INTERCOMPANY

    kind: Literal["intercompany"] = "intercompany"
    address: Address = Field(serialization_alias="Address")
    labels: Count = Field(default=1, serialization_alias="NumberOfLabels")
    expected_weight: Amount | None = Field(default=None, serialization_alias="ExpectedWeight")


class ExchangeService(_Service):
    """The driver delivers a parcel and takes another one to ``address``."""

    wire_key: ClassVar[str] = "Exchange"
    service_name: ClassVar[ServiceName] = ServiceName.EXCHANGE

    kind: Literal["exchange"] = "exchange"
    address: Address = Field(serialization_alias="Address")
    expected_weight: Amount | None = Field(default=None, serialization_alias="ExpectedWeight")


class DeliveryAtWorkService(_Service):
    """Delivery to a person at a workplace."""

    wire_key: ClassVar[str] = "DeliveryAtWork"
    service_name: ClassVar[ServiceName] = ServiceName.DELIVERY_AT_WORK

    kind: Literal["delivery_at_work"] = "delivery_at_work"
    recipient: Text40 = Field(serialization_alias="RecipientName")
    building: Text40 = Field(serialization_alias="Building")
    floor: Text40 = Field(serialization_alias="Floor")
    alternate_recipient: Text40 | None = Field(default=None, serialization_alias="AlternateRecipientName")
    room: Text40 | None = Field(default=None, serialization_alias="Room")
    phone: Text35 | None = Field(default=None, serialization_alias="Phonenumber")


class DepositService(_Service):
    """The driver leaves the parcel at ``place``."""

    wire_key: ClassVar[str] = "Deposit"
    service_name: ClassVar[ServiceName] = ServiceName.DEPOSIT

    kind: Literal["deposit"] = "deposit"
    place: Text121 = Field(serialization_alias="PlaceOfDeposit")


class IdentPinService(_Service):
    """The recipient proves a PIN; PIN and birth date are kept out of ``repr``."""

    wire_key: ClassVar[str] = "IdentPin"
    service_name: ClassVar[ServiceName] = ServiceName.IDENT_PIN

    kind: Literal["ident_pin"] = "ident_pin"
    pin: Annotated[str, AfterValidator(_pin)] = Field(serialization_alias="PIN", repr=False)
    birthdate: RequestDate | None = Field(default=None, serialization_alias="Birthdate", repr=False)


class IdentService(_Service):
    """The driver checks the recipient's identity document."""

    wire_key: ClassVar[str] = "Ident"
    service_name: ClassVar[ServiceName] = ServiceName.IDENT

    kind: Literal["ident"] = "ident"
    birthdate: RequestDate = Field(serialization_alias="Birthdate", repr=False)
    first_name: Text40 = Field(serialization_alias="Firstname")
    last_name: Text40 = Field(serialization_alias="Lastname")
    nationality: CountryCode

    def wire(self) -> dict[str, object]:
        """Return the service with the nationality as an object of its own."""
        inner = RequestModel.wire(self)
        inner.pop("nationality")
        return {self.wire_key: {"ServiceName": self.service_name.value, **inner, "Nationality": {"CountryCode": self.nationality}}}


class PickAndShipService(_Service):
    """GLS picks a parcel up at the consignee and takes it to the shipper's alternative address."""

    wire_key: ClassVar[str] = "PickAndShip"
    service_name: ClassVar[ServiceName] = ServiceName.PICK_AND_SHIP

    kind: Literal["pick_and_ship"] = "pick_and_ship"
    pickup_date: RequestDate = Field(serialization_alias="PickupDate")


class PickAndReturnService(_Service):
    """GLS picks a parcel up at the consignee and takes it to the shipper."""

    wire_key: ClassVar[str] = "PickAndReturn"
    service_name: ClassVar[ServiceName] = ServiceName.PICK_AND_RETURN

    kind: Literal["pick_and_return"] = "pick_and_return"
    pickup_date: RequestDate = Field(serialization_alias="PickupDate")


_OWN_CLASS = {kind.service_name: kind.__name__ for kind in _Service.__subclasses__()}


def _has_no_class(name: ServiceName | str) -> ServiceName | str:
    own = _OWN_CLASS.get(name) if isinstance(name, ServiceName) else None
    if own is not None:
        raise ValueError(f"has a class of its own: use {own}")
    return name


class NamedService(RequestModel):
    """A service booked by its name alone; a name this library does not know is sent as it is.

    A service with a class of its own, such as ``CashService``, is refused here.

    Examples:
        >>> NamedService(name=ServiceName.FLEX_DELIVERY).wire()
        {'Service': {'ServiceName': 'service_flexdelivery'}}
    """

    kind: Literal["named"] = "named"
    name: Annotated[ServiceName | Text50, BeforeValidator(known_or_text(ServiceName)), AfterValidator(_has_no_class)]

    def wire(self) -> dict[str, object]:
        """Return the one-key object of the service."""
        return {"Service": {"ServiceName": str(self.name)}}


ParcelService = CashService | AddonLiabilityService | HazardousGoodsService | LimitedQuantitiesService | ExWorksService

ShipmentService = (
    ShopDeliveryService
    | ShopReturnService
    | IntercompanyService
    | ExchangeService
    | DeliveryAtWorkService
    | DepositService
    | IdentPinService
    | IdentService
    | PickAndShipService
    | PickAndReturnService
    | NamedService
)
