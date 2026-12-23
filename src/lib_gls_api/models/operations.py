"""How a parcel is named, and the small answers of the shipment operations."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, ClassVar
from uuid import UUID

from pydantic import AliasPath, BeforeValidator, Field, model_validator

from ..domain.enums import CancellationResult, Product, ServiceName, ValidationRule
from ._base import (
    AnswerModel,
    Lenient,
    LenientDate,
    LenientDecimal,
    LenientText,
    LenientTexts,
    Many,
    RequestModel,
    Several,
    Text12,
    Text40,
    Text50,
    TrackId,
    as_fields,
    as_items,
    known_or_text,
)
from .addresses import ConsigneePart, ConsigneeRecord, ShipperPart, ShipperRecord

if TYPE_CHECKING:
    from typing import Self

__all__ = [
    "AllowedServices",
    "Cancellation",
    "ClosedParcel",
    "ClosedShipment",
    "EndOfDayReport",
    "ParcelIdentifier",
    "ValidationIssue",
    "ValidationReport",
    "WeightUpdate",
]

_ACCEPTED = frozenset({CancellationResult.CANCELLED, CancellationResult.CANCELLATION_PENDING})


class ParcelIdentifier(RequestModel):
    """Names a parcel; several keys together must all fit.

    The operations on one parcel fail when none or more than one parcel matches.

    Examples:
        >>> ParcelIdentifier(track_id="ABCD1234").wire()
        {'TrackID': 'ABCD1234'}
    """

    track_id: TrackId | None = Field(default=None, serialization_alias="TrackID")
    parcel_number: Text12 | None = Field(default=None, serialization_alias="ParcelNumber")
    shipment_reference: Text40 | None = Field(default=None, serialization_alias="ShipmentReference")
    parcel_reference: Text40 | None = Field(default=None, serialization_alias="ShipmentUnitReference")
    partner_parcel_number: Text50 | None = Field(default=None, serialization_alias="PartnerParcelNumber")
    global_parcel_id: UUID | None = Field(default=None, serialization_alias="GlobalShipmentUnitId")
    global_shipment_id: UUID | None = Field(default=None, serialization_alias="GlobalShipmentId")

    @model_validator(mode="after")
    def _one_key(self) -> Self:
        if not self.references:
            raise ValueError("at least one key is needed")
        return self

    @property
    def references(self) -> tuple[str, ...]:
        """Every key that is set, as text."""
        return tuple(str(value) for value in self.wire().values())


class ValidationIssue(AnswerModel):
    """One thing GLS found wrong; ``rule`` is an open set."""

    rule: Annotated[ValidationRule | str | None, BeforeValidator(known_or_text(ValidationRule)), Lenient] = Field(default=None, validation_alias="Rule")
    location: LenientText = Field(default=None, validation_alias="Location")
    parameters: LenientTexts = Field(default=(), validation_alias="Parameters")


def _issues(value: object) -> list[object]:
    return [item for item in as_items(value) if isinstance(item, (dict, ValidationIssue))]


class ValidationReport(AnswerModel):
    """What GLS thinks of a shipment it did not create."""

    valid: bool = Field(validation_alias="success")
    issues: Annotated[Several[ValidationIssue], BeforeValidator(_issues)] = Field(default=(), validation_alias=AliasPath("validationResult", "Issues"))


class Cancellation(AnswerModel):
    """What became of a cancellation."""

    track_id: LenientText = Field(default=None, validation_alias="TrackID")
    result: Annotated[CancellationResult | str, BeforeValidator(known_or_text(CancellationResult))]

    @property
    def accepted(self) -> bool:
        """Whether the parcel is cancelled, or GLS will cancel it."""
        return self.result in _ACCEPTED


class AllowedServices(AnswerModel):
    """The products and services a route could have; GLS does not check that the route exists."""

    list_key: ClassVar[str | None] = "AllowedServices"

    products: Several[Annotated[Product | str, BeforeValidator(known_or_text(Product))]] = ()
    services: Several[Annotated[ServiceName | str, BeforeValidator(known_or_text(ServiceName))]] = ()

    @model_validator(mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        fields = as_fields(value, "AllowedServices")
        if "AllowedServices" not in fields:
            return value
        rows = [as_fields(item, "ProductName", "ServiceName") for item in as_items(fields["AllowedServices"])]
        return {
            "products": [row["ProductName"] for row in rows if isinstance(row.get("ProductName"), str)],
            "services": [row["ServiceName"] for row in rows if isinstance(row.get("ServiceName"), str)],
        }


class ClosedParcel(AnswerModel):
    """A parcel in the report of the end of day."""

    track_id: LenientText = Field(default=None, validation_alias="TrackID")
    parcel_number: LenientText = Field(default=None, validation_alias="ParcelNumber")
    weight: LenientDecimal = Field(default=None, validation_alias="Weight")
    references: LenientTexts = Field(default=(), validation_alias="ShipmentUnitReference")
    global_id: LenientText = Field(default=None, validation_alias="GlobalShipmentUnitId")


class ClosedShipment(AnswerModel):
    """A shipment in the report of the end of day."""

    shipping_date: LenientDate = Field(default=None, validation_alias="ShippingDate")
    product: Annotated[Product | str | None, BeforeValidator(known_or_text(Product)), Lenient] = Field(default=None, validation_alias="Product")
    consignee: ConsigneePart = Field(default=ConsigneeRecord(), validation_alias="Consignee")
    shipper: ShipperPart = Field(default=ShipperRecord(), validation_alias="Shipper")
    parcels: Annotated[Several[ClosedParcel], Many] = Field(default=(), validation_alias="ShipmentUnit")


class EndOfDayReport(AnswerModel):
    """The shipments the end of day closed."""

    list_key: ClassVar[str | None] = "Shipments"

    shipments: Annotated[Several[ClosedShipment], Many] = Field(default=(), validation_alias="Shipments")


class WeightUpdate(AnswerModel):
    """The weight GLS now holds."""

    weight: Decimal = Field(validation_alias="UpdatedWeight")
