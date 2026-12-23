"""Which error a refusal of GLS becomes: the code decides before the status."""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import TYPE_CHECKING

from .enums import GlsErrorCode
from .errors import (
    AmbiguousParcelError,
    ApiError,
    AuthenticationError,
    BackendInactiveError,
    EndOfDayIncompleteError,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    ServerError,
    ThrottledError,
    UnknownPathError,
    WrongParcelStatusError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .errors import Outcome, Refusal

__all__ = ["CODE_ERRORS", "STATUS_ERRORS", "refusal_error"]

#: The error of each documented code. ``COULD_NOT_TRANSMIT`` is listed for completeness; it is
#: built with the TrackIDs GLS names.
CODE_ERRORS: Mapping[GlsErrorCode, type[ApiError]] = MappingProxyType(
    {
        GlsErrorCode.INVALID_FIELD_VALUE: InvalidRequestError,
        GlsErrorCode.MANDATORY_PARAMETER_NOT_SET: InvalidRequestError,
        GlsErrorCode.INVALID_SERVICE_SELECTION: InvalidRequestError,
        GlsErrorCode.NUMBER_EXCEEDS_LENGTH: InvalidRequestError,
        GlsErrorCode.ACCESS_TO_SHIPPER_DENIED: PermissionDeniedError,
        GlsErrorCode.COULD_NOT_TRANSMIT: EndOfDayIncompleteError,
        GlsErrorCode.MORE_THAN_ONE_RESULT: AmbiguousParcelError,
        GlsErrorCode.INVALID_SHIPMENT_ID: NotFoundError,
        GlsErrorCode.INVALID_PARCELSHOP_ID: NotFoundError,
        GlsErrorCode.REFERENCED_OBJECT_NOT_FOUND: NotFoundError,
        GlsErrorCode.NO_POD_IMAGE_FOUND: NotFoundError,
        GlsErrorCode.WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION: WrongParcelStatusError,
    }
)

#: The error of a status, for a refusal without a documented code.
STATUS_ERRORS: Mapping[int, type[ApiError]] = MappingProxyType(
    {
        401: AuthenticationError,
        403: PermissionDeniedError,
        404: UnknownPathError,
        408: ServerError,
        429: ThrottledError,
        490: BackendInactiveError,
    }
)

_SERVER_ERRORS = range(500, 600)
_NOT_FOUND = 404
#: What separates several TrackIDs in one argument, should GLS put them there.
_BETWEEN_TRACK_IDS = re.compile(r"[\s,;\[\]]+")
_TRACK_ID = re.compile(r"[A-Za-z0-9]{8}")


def _track_ids(args: Sequence[str]) -> tuple[str, ...]:
    """Return the TrackIDs in ``args``: entries that hold nothing else, so no word of a sentence counts."""
    found: list[str] = []
    for text in args:
        parts = [part for part in _BETWEEN_TRACK_IDS.split(text) if part]
        if all(_TRACK_ID.fullmatch(part) for part in parts):
            found.extend(parts)
    return tuple(found)


def _error_class(refusal: Refusal) -> type[ApiError]:
    if isinstance(refusal.code, GlsErrorCode):
        return CODE_ERRORS[refusal.code]
    if refusal.status in _SERVER_ERRORS:
        return ServerError
    if refusal.code is not None and refusal.status == _NOT_FOUND:
        return NotFoundError  # a code this library does not know, but from GLS
    return STATUS_ERRORS.get(refusal.status, InvalidRequestError)


def refusal_error(operation: str, *, refusal: Refusal, outcome: Outcome | None) -> ApiError:
    """Return the error for a refusal.

    Args:
        operation: The operation that was called.
        refusal: What GLS said.
        outcome: What is known about a write, or None; an incomplete end of day is always unknown.

    Returns:
        The error to raise.

    Examples:
        >>> from lib_gls_api.domain.errors import Refusal
        >>> type(refusal_error("parcel_details", refusal=Refusal(status=400, code=GlsErrorCode.INVALID_SHIPMENT_ID), outcome=None)).__name__
        'NotFoundError'
    """
    kind = _error_class(refusal)
    if kind is EndOfDayIncompleteError:
        return EndOfDayIncompleteError(operation, refusal=refusal, track_ids=_track_ids(refusal.args))
    return kind(operation, refusal=refusal, outcome=outcome)
