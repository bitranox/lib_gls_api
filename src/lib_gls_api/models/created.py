"""A created shipment: the TrackIDs, the files, and the data for a label of one's own."""

from __future__ import annotations

import logging
from typing import Annotated, Any, cast

from pydantic import AliasChoices, AliasPath, BeforeValidator, Field, computed_field, field_validator, model_validator

from ..domain.enums import LabelFormat
from ._base import AnswerModel, Lenient, LenientDate, LenientText, Many, as_fields, as_items, decoded_bytes, known_or_text

__all__ = [
    "Barcodes",
    "BeneluxData",
    "CreatedShipment",
    "ExpressData",
    "ItalianData",
    "ParcelData",
    "PartnerData",
    "PrintedDocument",
    "RoutingInfo",
    "ServiceInfo",
]

_logger = logging.getLogger("lib_gls_api")

_Texts = Annotated[tuple[str, ...], Many]
_OptionalFlag = Annotated[bool | None, Lenient]


def file_suffix(data: bytes) -> str:
    """Return the file name ending that fits the content.

    The declared format does not decide it, because documents such as receipts are always PDF.

    Args:
        data: The file.

    Returns:
        ``.pdf``, ``.png``, ``.zpl`` or ``.bin``.

    Examples:
        >>> file_suffix(b"%PDF-1.4"), file_suffix(b" ^XA^XZ"), file_suffix(b"?")
        ('.pdf', '.zpl', '.bin')
    """
    if data.startswith(b"%PDF"):
        return ".pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:1024].lstrip().startswith((b"^XA", b"~")):
        return ".zpl"
    return ".bin"


class PrintedDocument(AnswerModel):
    """One file: a label, or a document that goes with the shipment."""

    data: Annotated[bytes, BeforeValidator(decoded_bytes)] = Field(validation_alias="Data", repr=False)
    format: Annotated[LabelFormat | str | None, BeforeValidator(known_or_text(LabelFormat)), Lenient] = Field(default=None, validation_alias="LabelFormat")
    qr_format: LenientText = Field(default=None, validation_alias="QRFormat")

    @property
    def suffix(self) -> str:
        """The file name ending that fits the content."""
        return file_suffix(self.data)


class Barcodes(AnswerModel):
    """The contents of the barcodes; blanks inside and at the end belong to them."""

    primary_2d: LenientText = Field(default=None, validation_alias="Primary2D")
    secondary_2d: LenientText = Field(default=None, validation_alias="Secondary2D")
    primary_1d: LenientText = Field(default=None, validation_alias="Primary1D")
    print_primary_1d: _OptionalFlag = Field(default=None, validation_alias="Primary1DPrint")
    ndi1: LenientText = Field(default=None, validation_alias="NDI1")
    ndi2: LenientText = Field(default=None, validation_alias="NDI2")
    uniship: LenientText = Field(default=None, validation_alias="UniShip")


class RoutingInfo(AnswerModel):
    """The routing data printed on a label; a ``last_routing_date`` in 1970 is a placeholder."""

    tour: LenientText = Field(default=None, validation_alias="Tour")
    inbound_sorting_flag: LenientText = Field(default=None, validation_alias="InboundSortingFlag")
    final_location_code: LenientText = Field(default=None, validation_alias="FinalLocationCode")
    pickup_location_code: LenientText = Field(default=None, validation_alias="PickupLocationCode")
    hub_location: LenientText = Field(default=None, validation_alias="HubLocation")
    last_routing_date: LenientDate = Field(default=None, validation_alias="LastRoutingDate")
    geo_tour: LenientText = Field(default=None, validation_alias="GeoTour")
    loading_area: LenientText = Field(default=None, validation_alias="LoadingArea")
    disposition_flag: LenientText = Field(default=None, validation_alias="DispositionFlag")


class ExpressData(AnswerModel):
    """The values of an express parcel, under either of the two spellings GLS uses."""

    alternate_delivery: _OptionalFlag = Field(default=None, validation_alias=AliasChoices("KurierAlternateDelivery", "AlternateDelivery"))
    barcode_1d: LenientText = Field(default=None, validation_alias=AliasChoices("Kurier1D", "CourierParcelNumber"))
    tour_number: LenientText = Field(default=None, validation_alias=AliasChoices("KurierTourNumber", "TourNumber"))
    import_station: LenientText = Field(default=None, validation_alias=AliasChoices("KurierImportStation", "ImportStation"))
    latest_delivery_time: LenientText = Field(default=None, validation_alias=AliasChoices("KurierLatestDeliveryTime", "LatestDeliveryTime"))


class PartnerData(AnswerModel):
    """The values of a parcel handed to a national partner, in Great Britain and Switzerland."""

    ndi_1d: LenientText = Field(default=None, validation_alias="NDI1D")
    gb_product_identifier: LenientText = Field(default=None, validation_alias="GBProductIdentifier")
    gb_post_office_1d: LenientText = Field(default=None, validation_alias="GBPostOffice1D")
    ch_parcel_number: LenientText = Field(default=None, validation_alias="CHParcelNumber")
    ch_pri_1d: LenientText = Field(default=None, validation_alias="CHPRI1D")
    ch_si_1d: LenientText = Field(default=None, validation_alias="CHSI1D")
    route: LenientText = Field(default=None, validation_alias="Route")
    route_station: LenientText = Field(default=None, validation_alias="RouteStation")


class ItalianData(AnswerModel):
    """The values of a parcel to Italy."""

    barcode: LenientText = Field(default=None, validation_alias="Barcode")
    datamatrix: LenientText = Field(default=None, validation_alias="Datamatrix")
    depot: LenientText = Field(default=None, validation_alias="Depot")
    tour: LenientText = Field(default=None, validation_alias="Tour")


class BeneluxData(AnswerModel):
    """The values of a parcel to Belgium or Luxembourg."""

    sector: LenientText = Field(default=None, validation_alias="Sector")
    block: LenientText = Field(default=None, validation_alias="Block")
    consignee_type: LenientText = Field(default=None, validation_alias="ConsigneeType")


def _information(value: object) -> list[tuple[str, str]]:
    """Return the name and value of each entry; GLS also sends empty objects."""
    found: list[tuple[str, str]] = []
    for item in as_items(value):
        if isinstance(item, (list, tuple)):  # from model_dump()
            found.append(cast("tuple[str, str]", tuple(cast("list[str]", item))))
            continue
        fields = as_fields(item)
        if fields:
            found.append((_shown(fields.get("Name")), _shown(fields.get("Value"))))
    return found


def _shown(value: object) -> str:
    return "" if value is None else str(value)


class ServiceInfo(AnswerModel):
    """The lines a service prints on the label, already formatted for the country: print, do not parse."""

    header: LenientText = Field(default=None, validation_alias="Header")
    values: Annotated[tuple[tuple[str, str], ...], BeforeValidator(_information)] = Field(default=(), validation_alias="Information")


def _objects(value: object) -> list[object]:
    """Return the entries that are JSON objects and not empty."""
    return [item for item in as_items(value) if item != {} and isinstance(item, (dict, AnswerModel))]


class ParcelData(AnswerModel):
    """One created parcel: its TrackID, and everything a label of one's own needs."""

    track_id: Annotated[str, Field(min_length=1)] = Field(validation_alias="TrackID")
    parcel_number: LenientText = Field(default=None, validation_alias="ParcelNumber")
    exchange_track_id: LenientText = Field(default=None, validation_alias="ExchangeParcelID")
    partner_parcel_number: LenientText = Field(default=None, validation_alias="PartnerParcelNumber")
    references: _Texts = Field(default=(), validation_alias="ShipmentUnitReference")
    global_id: LenientText = Field(default=None, validation_alias="GlobalShipmentUnitId")
    barcodes: Barcodes = Field(default=Barcodes(), validation_alias="Barcodes")
    routing: RoutingInfo = Field(default=RoutingInfo(), validation_alias="RoutingInfo")
    services: Annotated[tuple[ServiceInfo, ...], BeforeValidator(_objects)] = Field(default=(), validation_alias=AliasPath("ServiceArea", "Service"))
    express: ExpressData = Field(default=ExpressData(), validation_alias="ExpressData")
    partner_data: PartnerData = Field(default=PartnerData(), validation_alias="NDIArea")
    italy: ItalianData = Field(default=ItalianData(), validation_alias="ItalianData")
    benelux: BeneluxData = Field(default=BeneluxData(), validation_alias="BelgianLuxData")
    mondial_relay_number: LenientText = Field(default=None, validation_alias=AliasPath("MondialRelayArea", "MondialRelayNumber"))
    handling_text: LenientText = Field(default=None, validation_alias="HandlingInformation")

    @model_validator(mode="before")
    @classmethod
    def _one_express_area(cls, value: Any) -> Any:
        """Fill the gaps of ``ExpressData`` from ``ExpressArea``."""
        fields = as_fields(value)
        area = as_fields(fields.get("ExpressArea"))
        if not area:
            return value
        data = {key: item for key, item in as_fields(fields.get("ExpressData")).items() if item not in (None, "")}
        return {**fields, "ExpressData": {**area, **data}}

    @field_validator("barcodes", "routing", "express", "partner_data", "italy", "benelux", mode="before")
    @classmethod
    def _object_or_empty(cls, value: object) -> object:
        # An absent or odd area is an empty one, so parcel.barcodes.primary_2d never fails.
        return value if isinstance(value, AnswerModel) else as_fields(value)

    @computed_field
    @property
    def handling(self) -> tuple[str, ...]:
        """The symbols of the handling information; print also the ones you do not know."""
        return tuple((self.handling_text or "").split())


def _files(value: object) -> list[object]:
    """Return the entries that hold a file; GLS may send one without."""
    found: list[object] = []
    for item in as_items(value):
        fields = as_fields(item)  # empty for anything but an object, which the model then judges
        if fields and not (fields.get("Data") or fields.get("data")):
            _logger.warning("GLS sent a print file without data; it is left out")
            continue
        found.append(item)
    return found


class CreatedShipment(AnswerModel):
    """What GLS created. The number of files says nothing about the number of parcels."""

    parcels: Annotated[tuple[ParcelData, ...], Many] = Field(default=(), validation_alias="ParcelData")
    documents: Annotated[tuple[PrintedDocument, ...], BeforeValidator(_files)] = Field(default=(), validation_alias="PrintData")
    references: _Texts = Field(default=(), validation_alias="ShipmentReference")
    customer_id: LenientText = Field(default=None, validation_alias="CustomerID")
    pickup_location: LenientText = Field(default=None, validation_alias="PickupLocation")
    gdpr_lines: _Texts = Field(default=(), validation_alias="GDPR")
    mnemonic: LenientText = Field(default=None, validation_alias="Nemonico")

    @property
    def track_ids(self) -> tuple[str, ...]:
        """The TrackID of each parcel."""
        return tuple(parcel.track_id for parcel in self.parcels)
