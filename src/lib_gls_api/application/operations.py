"""The 15 operations of the ShipIT API, and the plain values one call passes between the layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from ..domain.errors import SendState

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import TracebackType
    from typing import BinaryIO, Self

__all__ = [
    "ALLOWED_SERVICES",
    "CANCEL_PARCEL",
    "CREATE_SHIPMENT",
    "END_OF_DAY",
    "FIND_PARCELS",
    "OPEN_PARCEL_SHOPS",
    "OPERATIONS",
    "ORDER_PICKUP",
    "PARCEL_DETAILS",
    "PARCEL_SHOP",
    "PARCEL_SHOPS_NEAR_ADDRESS",
    "PARCEL_SHOPS_NEAR_LOCATION",
    "PROOF_OF_DELIVERY",
    "REPRINT_PARCEL",
    "UPDATE_PARCEL_WEIGHT",
    "VALIDATE_SHIPMENT",
    "ExchangeFailedError",
    "ExchangeLimits",
    "FailureKind",
    "HttpMethod",
    "HttpRequest",
    "OperationRequest",
    "OperationSpec",
    "RawResponse",
    "SpooledResponse",
    "version_page",
]


class HttpMethod(StrEnum):
    """The HTTP methods the API uses."""

    GET = "GET"
    POST = "POST"


@dataclass(frozen=True, slots=True)
class OperationSpec:
    """One operation of the API.

    Attributes:
        name: The name in this library, which is the client's method name.
        method: The HTTP method.
        path: The path below the prefix; ``{name}`` stands for a path value.
        repeatable: Whether the request may be sent again after GLS may have received it. The
            HTTP method does not say this, because GLS uses POST for reads.
        prefixed: Whether the path is below the configured path prefix.
    """

    name: str
    method: HttpMethod
    path: str
    repeatable: bool
    prefixed: bool = True


CREATE_SHIPMENT = OperationSpec("create_shipment", method=HttpMethod.POST, path="/shipments", repeatable=False)
VALIDATE_SHIPMENT = OperationSpec("validate_shipment", method=HttpMethod.POST, path="/shipments/validate", repeatable=True)
CANCEL_PARCEL = OperationSpec("cancel_parcel", method=HttpMethod.POST, path="/shipments/cancel/{track_id}", repeatable=False)
ALLOWED_SERVICES = OperationSpec("allowed_services", method=HttpMethod.POST, path="/shipments/allowedservices", repeatable=True)
END_OF_DAY = OperationSpec("end_of_day", method=HttpMethod.POST, path="/shipments/endofday", repeatable=False)
UPDATE_PARCEL_WEIGHT = OperationSpec("update_parcel_weight", method=HttpMethod.POST, path="/shipments/updateparcelweight", repeatable=False)
REPRINT_PARCEL = OperationSpec("reprint_parcel", method=HttpMethod.POST, path="/shipments/reprintparcel", repeatable=False)
FIND_PARCELS = OperationSpec("find_parcels", method=HttpMethod.POST, path="/tracking/parcels", repeatable=True)
PARCEL_DETAILS = OperationSpec("parcel_details", method=HttpMethod.POST, path="/tracking/parceldetails", repeatable=True)
PROOF_OF_DELIVERY = OperationSpec("proof_of_delivery", method=HttpMethod.POST, path="/tracking/parcelpod", repeatable=True)
PARCEL_SHOP = OperationSpec("parcel_shop", method=HttpMethod.GET, path="/parcelshop/{shop_id}", repeatable=True)
OPEN_PARCEL_SHOPS = OperationSpec("open_parcel_shops", method=HttpMethod.GET, path="/parcelshop/country/{country_code}", repeatable=True)
PARCEL_SHOPS_NEAR_ADDRESS = OperationSpec("parcel_shops_near_address", method=HttpMethod.POST, path="/parcelshop/address", repeatable=True)
PARCEL_SHOPS_NEAR_LOCATION = OperationSpec("parcel_shops_near_location", method=HttpMethod.POST, path="/parcelshop/distance", repeatable=True)
ORDER_PICKUP = OperationSpec("order_pickup", method=HttpMethod.POST, path="/sporadiccollection", repeatable=False)


def version_page(path: str) -> OperationSpec:
    """Return the request for the version page of the backend, which stands outside the API's path.

    Args:
        path: Where the page is; GLS documents no path for it, so the caller sets it.
    """
    return OperationSpec("info", method=HttpMethod.GET, path=path, repeatable=True, prefixed=False)


#: Every operation; the client has one method of the same name for each.
OPERATIONS: tuple[OperationSpec, ...] = (
    CREATE_SHIPMENT,
    VALIDATE_SHIPMENT,
    CANCEL_PARCEL,
    ALLOWED_SERVICES,
    END_OF_DAY,
    UPDATE_PARCEL_WEIGHT,
    REPRINT_PARCEL,
    FIND_PARCELS,
    PARCEL_DETAILS,
    PROOF_OF_DELIVERY,
    PARCEL_SHOP,
    OPEN_PARCEL_SHOPS,
    PARCEL_SHOPS_NEAR_ADDRESS,
    PARCEL_SHOPS_NEAR_LOCATION,
    ORDER_PICKUP,
)


@dataclass(frozen=True, slots=True)
class OperationRequest:
    """One call of an operation, before it has a URL.

    Attributes:
        spec: The operation.
        path_values: The values of the path's placeholders.
        query: The query parameters.
        body: The JSON body, or None. It holds personal data.
        references: What a person needs to look the case up at GLS after a lost answer.
    """

    spec: OperationSpec
    path_values: tuple[tuple[str, str], ...] = ()
    query: tuple[tuple[str, str], ...] = ()
    body: bytes | None = field(default=None, repr=False)
    references: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """One HTTP request as it is sent; its headers and body stay out of ``repr()``."""

    method: HttpMethod
    url: str
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    body: bytes | None = field(default=None, repr=False)


_SUCCESSES = range(200, 300)


@dataclass(frozen=True, slots=True)
class RawResponse:
    """An answer read whole.

    Attributes:
        status: The HTTP status.
        headers: The headers, their names in lower case. GLS puts refused values into them.
        body: The body; the first few KiB of it when the status is not a success.
        late: Whether the body of a refusal did not arrive in time, so that ``body`` is empty.
    """

    status: int
    headers: Mapping[str, str] = field(repr=False)
    body: bytes = field(repr=False)
    late: bool = False

    @property
    def succeeded(self) -> bool:
        """Whether the status is 2xx."""
        return self.status in _SUCCESSES


@dataclass(frozen=True, slots=True)
class SpooledResponse:
    """An answer whose body went into a temporary file, which leaving the ``with`` block deletes.

    Attributes:
        status: The HTTP status.
        headers: The headers, their names in lower case.
        body: The first few KiB of the body when the status is not a success, else empty.
        file: The body of a success, positioned at its start.
        late: Whether the body of a refusal did not arrive in time, so that ``body`` is empty.
    """

    status: int
    headers: Mapping[str, str] = field(repr=False)
    body: bytes = field(repr=False)
    file: BinaryIO = field(repr=False)
    late: bool = False

    @property
    def succeeded(self) -> bool:
        """Whether the status is 2xx."""
        return self.status in _SUCCESSES

    def close(self) -> None:
        """Delete the temporary file."""
        self.file.close()

    def __enter__(self) -> Self:
        """Return the answer."""
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        """Delete the temporary file."""
        self.close()


@dataclass(frozen=True, slots=True)
class ExchangeLimits:
    """What one exchange may take.

    Attributes:
        timeout: Seconds from the start to the last byte of the answer.
        max_bytes: The most bytes of a successful answer that are read, after decompression.
        fresh_connection: Send on a new connection. On a kept one that the server has just closed,
            a request fails in a way that looks as if it might have been received.
    """

    timeout: float
    max_bytes: int
    fresh_connection: bool = False


class FailureKind(StrEnum):
    """Why an exchange gave no usable answer."""

    CONNECTION = "connection"
    DEADLINE = "deadline"
    OVERSIZED = "oversized"
    #: The request could not be sent from here, and could not be a moment later either.
    UNSENDABLE = "unsendable"


class ExchangeFailedError(Exception):
    """An exchange gave no usable answer. Internal: the transport turns it into a library error.

    Attributes:
        kind: What went wrong.
        state: Whether the request can have reached the server.
        reason: The failure in words that hold nothing of the request.
        seconds: For a missed deadline, how long it was.
        body: For an answer above the size limit, what was read of it.
    """

    def __init__(self, reason: str, *, kind: FailureKind, state: SendState = SendState.MAYBE_SENT, seconds: float = 0.0, body: bytes = b"") -> None:
        """Create the failure.

        Args:
            reason: The failure in words that hold nothing of the request.
            kind: What went wrong.
            state: Whether the request can have reached the server.
            seconds: For a missed deadline, how long it was.
            body: What was read of an answer above the size limit.
        """
        super().__init__(reason)
        self.kind = kind
        self.state = state
        self.reason = reason
        self.seconds = seconds
        self.body = body
