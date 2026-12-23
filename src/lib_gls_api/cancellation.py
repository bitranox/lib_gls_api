"""Cancelling several parcels: GLS takes one per request, so some can succeed and others not."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .application.handover import SendRecord
from .domain.errors import (
    AuthenticationError,
    BackendInactiveError,
    GlsError,
    Outcome,
    OutcomeUnknownError,
    PermissionDeniedError,
    ThrottledError,
    UnknownPathError,
)
from .domain.text import loggable

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from .models.operations import Cancellation

__all__ = ["FailedCancellation", "ShipmentCancellation", "cancel_each"]

_logger = logging.getLogger("lib_gls_api")

#: Refusals that every further parcel would meet too; repeating a wrong password can lock an account.
_REFUSES_ALL = (AuthenticationError, PermissionDeniedError, ThrottledError, BackendInactiveError, UnknownPathError)


@dataclass(frozen=True, slots=True)
class FailedCancellation:
    """A parcel without an answer that can be used; ``error.outcome`` says whether it may be cancelled.

    Attributes:
        track_id: The parcel.
        error: What went wrong.
        tried: False when no request was made for it, because an earlier failure would have hit it too.
    """

    track_id: str
    error: GlsError
    tried: bool = True


@dataclass(frozen=True, slots=True)
class ShipmentCancellation:
    """What became of each parcel of a cancelled shipment.

    Attributes:
        parcels: The answers GLS gave.
        failed: The parcels without an answer that can be used, and those never tried.
    """

    parcels: tuple[Cancellation, ...]
    failed: tuple[FailedCancellation, ...] = ()

    @property
    def accepted(self) -> bool:
        """Whether every parcel is cancelled, or GLS will cancel it."""
        return not self.failed and all(item.accepted for item in self.parcels)


def cancel_each(track_ids: Sequence[str], cancel: Callable[[str, SendRecord], Cancellation]) -> ShipmentCancellation:
    """Cancel the parcels one after the other.

    A failure that concerns one parcel does not stop the others. One that would hit them all does:
    no access, a wrong path, GLS too busy or in maintenance, no connection, or no answer in time.

    Args:
        track_ids: The parcels, each one once.
        cancel: Cancels one parcel, and keeps in the record whether its request was sent.

    Returns:
        What became of each.
    """
    found: dict[str, Cancellation | FailedCancellation] = {}
    records = {track_id: SendRecord() for track_id in track_ids}
    try:
        for track_id, record in records.items():
            try:
                found[track_id] = cancel(track_id, record)
            except GlsError as error:
                found[track_id] = FailedCancellation(track_id, error)
                if _hits_all(error):
                    found |= _not_tried([other for other in records if other not in found], error)
                    break
    except BaseException:
        # Ctrl-C and its kind go on unchanged; what is known by now would be lost with them.
        _log_interrupted(found, records)
        raise
    failed = tuple(item for item in found.values() if isinstance(item, FailedCancellation))
    return ShipmentCancellation(parcels=tuple(item for item in found.values() if not isinstance(item, FailedCancellation)), failed=failed)


def _hits_all(error: GlsError) -> bool:
    if isinstance(error, OutcomeUnknownError):
        return error.status is None  # no answer at all: a timeout or a broken connection
    return error.outcome == Outcome.NOT_SENT or isinstance(error, _REFUSES_ALL)


def _not_tried(track_ids: Sequence[str], cause: GlsError) -> dict[str, FailedCancellation]:
    text = f"cancel_parcel: not sent, because an earlier parcel failed in a way that would hit this one too ({type(cause).__name__})"
    return {track_id: FailedCancellation(track_id, GlsError(text, outcome=Outcome.NOT_SENT), tried=False) for track_id in track_ids}


def _log_interrupted(found: Mapping[str, Cancellation | FailedCancellation], records: Mapping[str, SendRecord]) -> None:
    groups: dict[str, list[str]] = {"Cancelled": [], "Not cancelled": [], "Not known": [], "Never sent": []}
    for track_id, record in records.items():
        item = found.get(track_id)
        if item is None:
            group = "Not known" if record.sent else "Never sent"
        elif isinstance(item, FailedCancellation):
            group = "Not cancelled" if item.error.outcome in {Outcome.REFUSED, Outcome.NOT_SENT} else "Not known"
        else:
            group = "Cancelled" if item.accepted else "Not cancelled"
        groups[group].append(loggable(track_id))
    _logger.warning("cancel_shipment: interrupted. %s", ". ".join(f"{name}: {', '.join(named) or 'none'}" for name, named in groups.items()))
