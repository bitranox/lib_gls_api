"""Ordering a driver who picks parcels up."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field, model_validator

from ..domain.enums import Product
from ._base import Amount, AnswerModel, Count, Flag, RequestDate, RequestModel, Text20, Text255, as_day, as_fields

__all__ = ["PICKUP_PRODUCTS", "PickupConfirmation", "PickupOrder"]


#: GLS collects no freight.
PICKUP_PRODUCTS = (Product.PARCEL, Product.EXPRESS)


def _is_collected(product: Product) -> Product:
    if product not in PICKUP_PRODUCTS:
        raise ValueError(f"must be {' or '.join(PICKUP_PRODUCTS)}")
    return product


class PickupOrder(RequestModel):
    """An order for one pickup; a missing ``contact_id`` is filled in from the settings."""

    contact_id: Text20 | None = Field(default=None, serialization_alias="ContactID")
    preferred_date: RequestDate = Field(serialization_alias="PreferredPickUpDate")
    parcels: Count = Field(serialization_alias="NumberOfParcels")
    product: Annotated[Product, AfterValidator(_is_collected)] = Field(default=Product.PARCEL, serialization_alias="Product")
    total_weight: Amount | None = Field(default=None, serialization_alias="ExpectedTotalWeight")
    hazardous_goods: Flag | None = Field(default=None, serialization_alias="ContainsHazGoods")
    information: Text255 | None = Field(default=None, serialization_alias="AdditionalInformation")


class PickupConfirmation(AnswerModel):
    """The day GLS comes; it can differ from the day that was asked for."""

    pickup_date: Annotated[date, BeforeValidator(as_day)] = Field(validation_alias="EstimatedPickUpDate")

    @model_validator(mode="before")
    @classmethod
    def _either_key(cls, value: object) -> object:
        # GLS documents both names for the confirmed date.
        fields = as_fields(value, "EstimatedPickUpDate", "PreferredPickUpDate")
        if fields.get("EstimatedPickUpDate") is None and fields.get("PreferredPickUpDate") is not None:
            return {**fields, "EstimatedPickUpDate": fields["PreferredPickUpDate"]}
        return value
