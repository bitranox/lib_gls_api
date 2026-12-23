"""The fixed values of the ShipIT API, spelled on the wire as the members' values."""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "AuthMethod",
    "BarcodeContentType",
    "BarcodeType",
    "CancellationResult",
    "Carrier",
    "ConsigneeCategory",
    "ContentRatio",
    "GlsErrorCode",
    "Incoterm",
    "LabelFormat",
    "ParcelShopType",
    "ParcelStatus",
    "Product",
    "ReturnQrFormat",
    "ServiceName",
    "TemplateSet",
    "TokenAuthStyle",
    "ValidationRule",
    "Weekday",
]


class AuthMethod(StrEnum):
    """How the client identifies itself: ``basic`` on web backends, ``oauth2`` on ShipIT Farm."""

    BASIC = "basic"
    OAUTH2 = "oauth2"


class TokenAuthStyle(StrEnum):
    """Where the client credentials of a token request go: the header or the form."""

    BASIC = "basic"
    POST = "post"


class Product(StrEnum):
    """What is sent; GLS picks the final product from it, the weight and the addresses."""

    PARCEL = "PARCEL"
    EXPRESS = "EXPRESS"
    FREIGHT = "FREIGHT"


class Carrier(StrEnum):
    """A carrier that has to be named; the services T24 and T48 need Royal Mail."""

    ROYAL_MAIL = "ROYALMAIL"


class Incoterm(StrEnum):
    """Who pays duties and taxes for a parcel that crosses a customs border, as the code GLS gives it.

    Which codes apply depends on the destination. ``PICK_AND_SHIP`` is only for the services
    PickAndShip and PickAndReturn.
    """

    DDP = "10"
    DDP_VAT_PREPAID = "18"
    DAP = "20"
    DDP_VAT_UNPAID = "30"
    DAP_CLEARED = "40"
    DDP_SIMPLIFIED = "50"
    PICK_AND_SHIP = "60"


class ConsigneeCategory(StrEnum):
    """Whether the recipient is a private person or a business."""

    PRIVATE = "PRIVATE"
    BUSINESS = "BUSINESS"


class LabelFormat(StrEnum):
    """The file format of a label; ``ZEBRA`` is ZPL and ``QR`` a PNG of a QR code."""

    PDF = "PDF"
    PNG = "PNG"
    PNG_200 = "PNG_200"
    ZEBRA = "ZEBRA"
    QR = "QR"


class TemplateSet(StrEnum):
    """The label template: ``NONE`` for PDF, PNG and QR, a ZPL resolution for ``ZEBRA``."""

    NONE = "NONE"
    ZPL_200 = "ZPL_200"
    ZPL_300 = "ZPL_300"


class BarcodeType(StrEnum):
    """The symbology of the extra barcode of the custom content."""

    EAN_128 = "EAN_128"
    CODE_39 = "CODE_39"


class BarcodeContentType(StrEnum):
    """What fills the extra barcode when it is taken from the parcel."""

    TRACK_ID = "TRACK_ID"
    SHIPMENT_REFERENCE = "SHIPMENT_REFERENCE"


class ContentRatio(StrEnum):
    """How much of the custom area the content takes, in percent."""

    HALF = "50"
    THREE_QUARTERS = "75"
    FULL = "100"


class ReturnQrFormat(StrEnum):
    """The format of the QR code of a shop return."""

    PDF = "PDF"
    PNG = "PNG"
    ZPL = "ZPL"


class ServiceName(StrEnum):
    """The technical names of the services.

    The last 15 have a class of their own, such as ``CashService`` for ``CASH``; the others are
    booked by name, with ``NamedService``.

    Examples:
        >>> ServiceName.FLEX_DELIVERY.value
        'service_flexdelivery'
    """

    FLEX_DELIVERY = "service_flexdelivery"
    PRIVATE_DELIVERY = "service_privatedelivery"
    SIGNATURE = "service_signature"
    ADDRESSEE_ONLY = "service_addresseeonly"
    GUARANTEED_24 = "service_guaranteed24"
    COMPLETE_DELIVERY = "service_completedeliveryconsignment"
    DOCUMENT_RETURN = "service_documentreturn"
    INBOUND = "service_inbound"
    PHARMA = "service_pharma"
    TYRE = "service_tyre"
    T24 = "service_t24"
    T48 = "service_t48"
    BY_0800 = "service_0800"
    BY_0900 = "service_0900"
    BY_1000 = "service_1000"
    BY_1200 = "service_1200"
    BY_1300 = "service_1300"
    SATURDAY_0900 = "service_saturday_0900"
    SATURDAY_1000 = "service_saturday_1000"
    SATURDAY_1200 = "service_saturday_1200"
    SATURDAY = "service_Saturday"
    CASH = "service_cash"
    ADDON_LIABILITY = "service_addonliability"
    HAZARDOUS_GOODS = "service_hazardousgoods"
    LIMITED_QUANTITIES = "service_limitedquantities"
    EX_WORKS = "service_exworks"
    SHOP_DELIVERY = "service_shopdelivery"
    SHOP_RETURN = "service_shopreturn"
    INTERCOMPANY = "service_intercompany"
    EXCHANGE = "service_exchange"
    DELIVERY_AT_WORK = "service_deliveryatwork"
    DEPOSIT = "service_deposit"
    IDENT_PIN = "service_identpin"
    IDENT = "service_ident"
    PICK_AND_SHIP = "service_pickandship"
    PICK_AND_RETURN = "service_pickandreturn"


class ValidationRule(StrEnum):
    """The rules GLS names when it finds a shipment wrong; an answer can carry others."""

    ADDRESS_ZIPCODE_MANDATORY = "ADDRESS_ZIPCODE_MANDATORY"
    ADDRESS_CITY_MANDATORY = "ADDRESS_CITY_MANDATORY"
    SHIPMENT_VALID_ROUTING = "SHIPMENT_VALID_ROUTING"
    ARTICLES_DESTINATION_EXCLUSIONS = "ARTICLES_DESTINATION_EXCLUSIONS"
    ARTICLE_COMBINATIONS = "ARTICLE_COMBINATIONS"
    ARTICLES_PRODUCT_MAX_COD = "ARTICLES_PRODUCT_MAX_COD"
    COMMON = "COMMON"


class CancellationResult(StrEnum):
    """What became of a cancellation: done, to be retried by GLS, or too late."""

    CANCELLED = "CANCELLED"
    CANCELLATION_PENDING = "CANCELLATION_PENDING"
    SCANNED = "SCANNED"


class ParcelStatus(StrEnum):
    """Where a parcel is."""

    DATA_RECEIVED = "DATA_RECEIVED"
    PICKUP = "PICKUP"
    HUB = "HUB"
    IN_DELIVERY = "IN_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class ParcelShopType(StrEnum):
    """The kind of a parcel shop."""

    LOCKER = "LOCKER"
    SHOP = "SHOP"
    SHOPINSHOP = "SHOPINSHOP"
    KEEPER = "KEEPER"


class Weekday(StrEnum):
    """A day in the opening hours of a parcel shop."""

    MONDAY = "MON"
    TUESDAY = "TUE"
    WEDNESDAY = "WED"
    THURSDAY = "THU"
    FRIDAY = "FRI"
    SATURDAY = "SAT"
    SUNDAY = "SUN"


class GlsErrorCode(StrEnum):
    """The refusal codes GLS documents; an answer can carry others."""

    INVALID_FIELD_VALUE = "INVALID_FIELD_VALUE"
    MANDATORY_PARAMETER_NOT_SET = "MANDATORY_PARAMETER_NOT_SET"
    INVALID_SERVICE_SELECTION = "INVALID_SERVICE_SELECTION"
    NUMBER_EXCEEDS_LENGTH = "NUMBER_EXCEEDS_LENGTH"
    ACCESS_TO_SHIPPER_DENIED = "ACCESS_TO_SHIPPER_DENIED"
    COULD_NOT_TRANSMIT = "COULD_NOT_TRANSMIT"
    MORE_THAN_ONE_RESULT = "MORE_THAN_ONE_RESULT"
    INVALID_SHIPMENT_ID = "INVALID_SHIPMENT_ID"
    INVALID_PARCELSHOP_ID = "INVALID_PARCELSHOP_ID"
    REFERENCED_OBJECT_NOT_FOUND = "REFERENCED_OBJECT_NOT_FOUND"
    NO_POD_IMAGE_FOUND = "NO_POD_IMAGE_FOUND"
    WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION = "WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION"
