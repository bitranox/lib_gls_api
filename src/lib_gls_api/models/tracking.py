"""Where parcels are, and the proof that one was delivered."""

from __future__ import annotations

from typing import Annotated, ClassVar

from pydantic import BeforeValidator, Field, model_validator

from ..domain.enums import ParcelStatus, Product, ServiceName
from ._base import (
    AnswerModel,
    Base64Bytes,
    Lenient,
    LenientDecimal,
    LenientMoment,
    LenientText,
    LenientTexts,
    Many,
    Several,
    as_fields,
    as_items,
    known_or_text,
)
from .addresses import ConsigneePart, ConsigneeRecord, ShipperPart, ShipperRecord

__all__ = ["ParcelDetails", "ProofOfDelivery", "TrackedParcel", "TrackedParcels", "TrackingEvent"]


class TrackedParcel(AnswerModel):
    """One row of a parcel search."""

    track_id: LenientText = Field(default=None, validation_alias="TrackID")
    parcel_number: LenientText = Field(default=None, validation_alias="ParcelNumber")
    partner_parcel_number: LenientText = Field(default=None, validation_alias="PartnerParcelNumber")
    shipment_references: LenientTexts = Field(default=(), validation_alias="ShipmentReference")
    parcel_references: LenientTexts = Field(default=(), validation_alias="ShipmentUnitReference")
    global_id: LenientText = Field(default=None, validation_alias="GlobalShipmentUnitId")
    created_at: LenientMoment = Field(default=None, validation_alias="InitialDate")
    status: Annotated[ParcelStatus | str | None, BeforeValidator(known_or_text(ParcelStatus)), Lenient] = Field(default=None, validation_alias="Status")


class TrackedParcels(AnswerModel):
    """The answer of a parcel search."""

    list_key: ClassVar[str | None] = "UnitItems"

    parcels: Annotated[Several[TrackedParcel], Many] = Field(default=(), validation_alias="UnitItems")


class TrackingEvent(AnswerModel):
    """One step of a parcel's way."""

    at: LenientMoment = Field(default=None, validation_alias="Date")
    location_code: LenientText = Field(default=None, validation_alias="LocationCode")
    location: LenientText = Field(default=None, validation_alias="Location")
    country: LenientText = Field(default=None, validation_alias="Country")
    status_code: LenientText = Field(default=None, validation_alias="StatusCode")
    description: LenientText = Field(default=None, validation_alias="Description")


def _service_names(fields: dict[str, object]) -> list[str]:
    """Return the names of the parcel services, then of the shipment services."""
    elements = [*as_items(fields.get("Service")), *as_items(fields.get("ShipmentService"))]
    names = [as_fields(inner, "ServiceName").get("ServiceName") for element in elements for inner in as_fields(element).values()]
    return [name for name in names if isinstance(name, str)]


class ParcelDetails(AnswerModel):
    """One parcel with its history, in the order GLS sent it."""

    track_id: LenientText = Field(default=None, validation_alias="TrackID")
    shipment_references: LenientTexts = Field(default=(), validation_alias="ShipmentReference")
    parcel_references: LenientTexts = Field(default=(), validation_alias="ShipmentUnitReference")
    global_id: LenientText = Field(default=None, validation_alias="GlobalShipmentUnitId")
    weight: LenientDecimal = Field(default=None, validation_alias="Weight")
    product: Annotated[Product | str | None, BeforeValidator(known_or_text(Product)), Lenient] = Field(default=None, validation_alias="Product")
    consignee: ConsigneePart = Field(default=ConsigneeRecord(), validation_alias="Consignee")
    shipper: ShipperPart = Field(default=ShipperRecord(), validation_alias="Shipper")
    service_names: Several[Annotated[ServiceName | str, BeforeValidator(known_or_text(ServiceName))]] = ()
    delivered_at: LenientMoment = Field(default=None, validation_alias="DeliveryDate")
    signature: LenientText = Field(default=None, validation_alias="Signature")
    history: Annotated[Several[TrackingEvent], Many] = Field(default=(), validation_alias="History")

    @model_validator(mode="before")
    @classmethod
    def _name_the_services(cls, value: object) -> object:
        fields = as_fields(value, "Service", "ShipmentService")
        if "Service" not in fields and "ShipmentService" not in fields:
            return value
        return {**fields, "service_names": _service_names(fields)}


class ProofOfDelivery(AnswerModel):
    """The proof that a parcel was delivered, as a PDF."""

    track_id: LenientText = Field(default=None, validation_alias="TrackID")
    data: Annotated[Base64Bytes, Field(min_length=1)] = Field(validation_alias="ImageData", repr=False)
