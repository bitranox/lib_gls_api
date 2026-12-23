"""Parcel shops: how to search them, and where and when they are open."""

from __future__ import annotations

import re
from datetime import time
from typing import TYPE_CHECKING, Annotated, ClassVar

from pydantic import AliasPath, BeforeValidator, Field, ValidationInfo, field_validator

from ..domain.enums import ParcelShopType, Weekday
from ._base import (
    AnswerModel,
    CountryCode,
    Lenient,
    LenientDate,
    Many,
    RequestModel,
    Several,
    Text10,
    Text40,
    Text50,
    as_fields,
    as_items,
    known_or_text,
    report_unread,
)
from .addresses import AddressPart, AddressRecord

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["DEFAULT_KM", "AddressSearch", "ClosedPeriod", "LocationSearch", "OpeningDay", "ParcelShop", "ParcelShops", "ShopFilter", "TimeSpan"]

_FARTHEST_KM = 50
_MOST_SHOPS = 100
DEFAULT_KM = 30
_WHOLE_NUMBER = re.compile(r"-?[0-9]{1,12}")
_HOUR = 3_600_000
_DAY = 24 * _HOUR


class ShopFilter(RequestModel):
    """Narrows a search; ``partner_ids`` names the shop networks to look in."""

    distance_km: Annotated[int, Field(strict=True, ge=0, le=_FARTHEST_KM)] | None = Field(default=None, serialization_alias="Distance")
    max_shops: Annotated[int, Field(strict=True, ge=1, le=_MOST_SHOPS)] | None = Field(default=None, serialization_alias="MaxNumberOfShops")
    shop_type: ParcelShopType | None = Field(default=None, serialization_alias="ParcelShopType")
    partner_ids: Annotated[tuple[Text50, ...], Field(max_length=100)] = Field(default=(), serialization_alias="PartnerIDs")

    def wire(self) -> dict[str, object]:
        """Return the keys of the filter; GLS wants the numbers as text."""
        return {key: str(value) if isinstance(value, int) else value for key, value in super().wire().items()}


class _Search(RequestModel):
    filter: ShopFilter = ShopFilter()

    def wire(self) -> dict[str, object]:
        """Return the search with its filter written flat into it."""
        found = super().wire()
        found.pop("filter")
        return {**found, **self.filter.wire()}


class AddressSearch(_Search):
    """Shops near an address, or near a ZIP code when no street is given."""

    country_code: CountryCode = Field(serialization_alias="CountryCode")
    zip_code: Text10 = Field(serialization_alias="ZIPCode")
    street: Text40 | None = Field(default=None, serialization_alias="Street")
    street_number: Text40 | None = Field(default=None, serialization_alias="StreetNumber")
    city: Text40 | None = Field(default=None, serialization_alias="City")
    province: Text40 | None = Field(default=None, serialization_alias="Province")


class LocationSearch(_Search):
    """Shops near a point; the filter must say how far to look.

    Examples:
        >>> LocationSearch(latitude=48.2, longitude=16.37).wire()
        {'Latitude': '48.2', 'Longitude': '16.37', 'Distance': '30'}
    """

    latitude: Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)] = Field(serialization_alias="Latitude")
    longitude: Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)] = Field(serialization_alias="Longitude")
    filter: ShopFilter = ShopFilter(distance_km=DEFAULT_KM)

    @field_validator("filter")
    @classmethod
    def _says_how_far(cls, value: ShopFilter) -> ShopFilter:
        if value.distance_km is None:
            raise ValueError("needs distance_km")
        return value


class TimeSpan(AnswerModel):
    """From ``start`` to ``end``, in the local time of the shop; an ``end`` of 00:00 is midnight."""

    start: time
    end: time


def _milliseconds(value: object) -> int | None:
    """Return the milliseconds since midnight; GLS counts them from 01:00."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    if isinstance(value, str):
        if _WHOLE_NUMBER.fullmatch(value) is None:
            return None
        value = int(value)
    found = value + _HOUR
    return found if 0 <= found <= _DAY else None


def _clock_time(milliseconds: int) -> time:
    seconds, rest = divmod(milliseconds % _DAY, 1000)
    return time(seconds // 3600, seconds // 60 % 60, seconds % 60, rest * 1000)


def _spans(value: object, info: ValidationInfo) -> Iterator[object]:
    for item in (row for block in as_items(value) for row in as_items(as_fields(block, "OpeningHours").get("OpeningHours", block))):
        fields = as_fields(item, "From", "To")
        if isinstance(item, TimeSpan) or "start" in fields:  # from a model or its dump
            yield item
            continue
        start, end = _milliseconds(fields.get("From")), _milliseconds(fields.get("To"))
        if start is None or end is None:
            report_unread(info, "time span(s) that cannot be read; left out")
        elif start != end:  # a span without length is how GLS writes "no break"
            yield {"start": _clock_time(start), "end": _clock_time(end)}


def _all_spans(value: object, info: ValidationInfo) -> list[object]:
    return list(_spans(value, info))


_TimeSpans = Annotated[Several[TimeSpan], BeforeValidator(_all_spans)]


class OpeningDay(AnswerModel):
    """The opening hours of one day of the week."""

    day: Annotated[Weekday | str | None, BeforeValidator(known_or_text(Weekday)), Lenient] = Field(default=None, validation_alias="DayOfWeek")
    open: _TimeSpans = Field(default=(), validation_alias="OpeningHours")
    breaks: _TimeSpans = Field(default=(), validation_alias="Breaks")


class ClosedPeriod(AnswerModel):
    """The days a shop is closed, both included."""

    start: LenientDate = Field(default=None, validation_alias="StartDate")
    end: LenientDate = Field(default=None, validation_alias="EndDate")


_Coordinate = Annotated[Annotated[float, Field(allow_inf_nan=False)] | None, Lenient]


class ParcelShop(AnswerModel):
    """A parcel shop or locker."""

    shop_id: Annotated[str, Field(min_length=1)] = Field(validation_alias="ParcelShopID")
    type: Annotated[ParcelShopType | str | None, BeforeValidator(known_or_text(ParcelShopType)), Lenient] = Field(default=None, validation_alias="Type")
    address: AddressPart = Field(default=AddressRecord(), validation_alias="Address")
    latitude: _Coordinate = Field(default=None, validation_alias=AliasPath("Location", "Latitude"))
    longitude: _Coordinate = Field(default=None, validation_alias=AliasPath("Location", "Longitude"))
    distance_km: _Coordinate = Field(default=None, validation_alias="AirlineDistance")
    opening_hours: Annotated[Several[OpeningDay], Many] = Field(default=(), validation_alias="WorkingDay")
    holidays: Annotated[Several[ClosedPeriod], Many] = Field(default=(), validation_alias="Holidays")


class ParcelShops(AnswerModel):
    """The answer of a search."""

    list_key: ClassVar[str | None] = "ParcelShop"

    shops: Annotated[Several[ParcelShop], Many] = Field(default=(), validation_alias="ParcelShop")
