"""A shipment, its parcels, and how its labels are made."""

from __future__ import annotations

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BeforeValidator, Field

from ..domain.enums import BarcodeContentType, BarcodeType, Carrier, ContentRatio, Incoterm, LabelFormat, Product, TemplateSet
from ._base import Base64Bytes, Flag, RequestDate, RequestModel, Text40, Text50, Weight, checked_text, known_or_text
from .addresses import Address, Consignee, Shipper
from .services import ParcelService, ShipmentService

__all__ = [
    "CustomContent",
    "DefaultPrinters",
    "LabelOutput",
    "NamedPrinters",
    "Parcel",
    "PrintingOptions",
    "ReturnLabels",
    "ReturnOptions",
    "Shipment",
]

_MOST_REFERENCES = 100
_LARGEST_LOGO = 1024 * 1024
_IMAGE_STARTS = (b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"\x89PNG\r\n\x1a\n")
_TIME_ORDERED = 7
_INCOTERM = re.compile(r"[0-9]{2}")


def _is_incoterm(text: str) -> str:
    if _INCOTERM.fullmatch(text) is None:
        raise ValueError("must be two digits, such as 10")
    return text


def _is_uuid7(value: UUID) -> UUID:
    if value.version != _TIME_ORDERED:
        raise ValueError("must be a UUID of version 7")
    return value


def _is_logo(data: bytes) -> bytes:
    if len(data) > _LARGEST_LOGO:
        raise ValueError("must not be larger than 1 MiB")
    if not data.startswith(_IMAGE_STARTS):
        raise ValueError("must be a JPG, GIF or PNG image")
    return data


def _is_printer(text: str) -> str:
    # A printer can be a Windows path, so the backslash and the other refused characters stay.
    if not text.strip() or not text.isprintable():
        raise ValueError("is blank or holds a character that does not print")
    return text


def _known_check(text: str) -> str:
    if len(text) > 40:  # noqa: PLR2004 - the length of the other codes
        raise ValueError("must not be longer than 40 characters")
    return checked_text(text)


References = Annotated[tuple[Text40, ...], Field(max_length=_MOST_REFERENCES)]
_PrinterName = Annotated[str, Field(max_length=255), AfterValidator(_is_printer)]


class Parcel(RequestModel):
    """One parcel. ``weight`` is in kilograms, above 0.10, with at most 2 decimals.

    ``global_id`` is a UUID of version 7 the customer chooses; GLS must have allowed that.

    Examples:
        >>> from decimal import Decimal
        >>> Parcel(weight=Decimal("2.5"), references=("PARCEL-1",)).wire()
        {'Weight': '2.5', 'ShipmentUnitReference': ['PARCEL-1']}
    """

    weight: Weight = Field(serialization_alias="Weight")
    references: References = Field(default=(), serialization_alias="ShipmentUnitReference")
    note1: Text50 | None = Field(default=None, serialization_alias="Note1")
    note2: Text50 | None = Field(default=None, serialization_alias="Note2")
    global_id: Annotated[UUID, AfterValidator(_is_uuid7)] | None = Field(default=None, serialization_alias="GlobalShipmentUnitId")
    partner_parcel_number: Text50 | None = Field(default=None, serialization_alias="PartnerParcelNumber")
    services: tuple[Annotated[ParcelService, Field(discriminator="kind")], ...] = Field(default=(), serialization_alias="Service")


class Shipment(RequestModel):
    """What is sent to whom.

    A missing ``shipper.contact_id``, ``identifier`` or ``middleware`` is filled in from the
    settings. ``return_address`` is where an undeliverable parcel goes; ``incoterm`` is needed
    when the parcel crosses a customs border.
    """

    consignee: Consignee = Field(serialization_alias="Consignee")
    parcels: tuple[Parcel, ...] = Field(min_length=1, max_length=150, serialization_alias="ShipmentUnit")
    product: Annotated[Product | str, BeforeValidator(known_or_text(Product, check=_known_check))] = Field(
        default=Product.PARCEL, serialization_alias="Product"
    )
    references: References = Field(default=(), serialization_alias="ShipmentReference")
    services: tuple[Annotated[ShipmentService, Field(discriminator="kind")], ...] = Field(default=(), serialization_alias="Service")
    shipper: Shipper | None = Field(default=None, serialization_alias="Shipper")
    shipping_date: RequestDate | None = Field(default=None, serialization_alias="ShippingDate")
    return_address: Address | None = Field(default=None, serialization_alias="Return")
    incoterm: Annotated[Incoterm | str, BeforeValidator(known_or_text(Incoterm, check=_is_incoterm))] | None = Field(
        default=None, serialization_alias="IncotermCode"
    )
    identifier: Text40 | None = Field(default=None, serialization_alias="Identifier")
    middleware: Text40 | None = Field(default=None, serialization_alias="Middleware")
    express_alternative_delivery: Flag | None = Field(default=None, serialization_alias="ExpressAltDeliveryAllowed")
    carrier: Annotated[Carrier | str, BeforeValidator(known_or_text(Carrier, check=_known_check))] | None = Field(default=None, serialization_alias="Carrier")

    def wire(self) -> dict[str, object]:
        """Return the JSON object GLS expects."""
        found = super().wire()
        if self.return_address is not None:
            found["Return"] = {"Address": self.return_address.wire()}
        return found


class LabelOutput(RequestModel):
    """One file format of the labels; ``ZEBRA`` needs a ZPL template, the others take ``NONE``."""

    format: Annotated[LabelFormat | str, BeforeValidator(known_or_text(LabelFormat, check=_known_check))] = Field(serialization_alias="LabelFormat")
    template: Annotated[TemplateSet | str, BeforeValidator(known_or_text(TemplateSet, check=_known_check))] = Field(
        default=TemplateSet.NONE, serialization_alias="TemplateSet"
    )


class ReturnLabels(RequestModel):
    """GLS returns the label data; the only choice on a system GLS hosts.

    Examples:
        >>> (ReturnLabels.pdf() + ReturnLabels.zpl(dpi=200)).wire()["ReturnLabels"][1]
        {'LabelFormat': 'ZEBRA', 'TemplateSet': 'ZPL_200'}
    """

    kind: Literal["return_labels"] = "return_labels"
    outputs: tuple[LabelOutput, ...] = Field(min_length=1, max_length=2)

    @classmethod
    def of(cls, label_format: LabelFormat | str, *, template: TemplateSet | str = TemplateSet.NONE) -> ReturnLabels:
        """Return labels in one format."""
        return cls(outputs=(LabelOutput(format=label_format, template=template),))

    @classmethod
    def pdf(cls) -> ReturnLabels:
        """Return PDF labels."""
        return cls.of(LabelFormat.PDF)

    @classmethod
    def png(cls) -> ReturnLabels:
        """Return PNG labels."""
        return cls.of(LabelFormat.PNG)

    @classmethod
    def png_200(cls) -> ReturnLabels:
        """Return PNG labels for printers with 200 dpi."""
        return cls.of(LabelFormat.PNG_200)

    @classmethod
    def zpl(cls, *, dpi: Literal[200, 300]) -> ReturnLabels:
        """Return ZPL labels for a printer with ``dpi`` dots per inch."""
        return cls.of(LabelFormat.ZEBRA, template={200: TemplateSet.ZPL_200, 300: TemplateSet.ZPL_300}[dpi])

    @classmethod
    def qr(cls) -> ReturnLabels:
        """Return a QR code instead of a label; GLS allows it only in some countries."""
        return cls.of(LabelFormat.QR)

    def __add__(self, other: ReturnLabels) -> ReturnLabels:
        """Return both outputs; GLS makes at most two."""
        return ReturnLabels(outputs=self.outputs + other.outputs)

    def wire(self) -> dict[str, object]:
        """Return the JSON object: one output as an object, two as a list."""
        outputs = [output.wire() for output in self.outputs]
        return {"ReturnLabels": outputs[0] if len(outputs) == 1 else outputs}


class DefaultPrinters(RequestModel):
    """A local GLS installation prints on its default printers."""

    kind: Literal["default_printers"] = "default_printers"

    def wire(self) -> dict[str, object]:
        """Return the JSON object."""
        return {"UseDefault": "Default"}


class NamedPrinters(RequestModel):
    """A local GLS installation prints on the named printers."""

    kind: Literal["named_printers"] = "named_printers"
    label_printer: _PrinterName = Field(serialization_alias="LabelPrinter")
    document_printer: _PrinterName | None = Field(default=None, serialization_alias="DocumentPrinter")

    def wire(self) -> dict[str, object]:
        """Return the JSON object."""
        return {"DefinePrinter": super().wire()}


PrintingOptions = ReturnLabels | DefaultPrinters | NamedPrinters


class ReturnOptions(RequestModel):
    """What the answer holds: the label files, and the routing data for a label of one's own."""

    print_data: Flag = Field(default=True, serialization_alias="ReturnPrintData")
    routing_info: Flag = Field(default=True, serialization_alias="ReturnRoutingInfo")


class CustomContent(RequestModel):
    """The customer's own part of a PDF or PNG label.

    ``logo`` is a JPG, GIF or PNG image; in JSON it is base64. The extra barcode shows
    ``barcode``, or with ``barcode_content`` a value of the parcel.
    """

    logo: Annotated[Base64Bytes, AfterValidator(_is_logo)] | None = Field(default=None, serialization_alias="CustomerLogo", repr=False)
    barcode: Text40 | None = Field(default=None, serialization_alias="Barcode")
    barcode_content: BarcodeContentType | None = Field(default=None, serialization_alias="BarcodeContentType")
    barcode_type: BarcodeType | None = Field(default=None, serialization_alias="BarcodeType")
    content_ratio: ContentRatio | None = Field(default=None, serialization_alias="ContentRatio")
    hide_shipper_address: Flag | None = Field(default=None, serialization_alias="HideShipperAddress")
