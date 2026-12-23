"""Cancel several parcels and say what became of each, also when some failed."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from ..domain.errors import Outcome
from .partial import PartialError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..cancellation import FailedCancellation, ShipmentCancellation
    from ..client import GlsClient

__all__ = ["NotAllCancelledError", "cancel_all"]


class NotAllCancelledError(PartialError):
    """A parcel's cancellation failed; ``data`` names every parcel, ``outcome`` speaks for all of them."""


def cancel_all(client: GlsClient, track_ids: Sequence[str]) -> tuple[dict[str, object], bool]:
    """Cancel every parcel.

    Args:
        client: The client.
        track_ids: The parcels.

    Returns:
        What became of each, and whether all are cancelled or pending.

    Raises:
        NotAllCancelledError: A request failed; its ``data`` names every parcel.
    """
    done = client.cancel_shipment(track_ids)
    data: dict[str, object] = {
        "parcels": [item.model_dump(mode="json") for item in done.parcels],
        "failed": [{"track_id": item.track_id, "message": str(item.error), "outcome": item.error.outcome, "tried": item.tried} for item in done.failed],
    }
    if not done.failed:
        return data, done.accepted
    raise NotAllCancelledError(data, message=f"{done.failed[0].error}; {_counted(done)}", outcome=_outcome(done))


def _state(item: FailedCancellation) -> str:
    if not item.tried:
        return "not tried"
    return "not cancelled" if item.error.outcome in {Outcome.REFUSED, Outcome.NOT_SENT} else "not known"


def _counted(done: ShipmentCancellation) -> str:
    found = Counter(_state(item) for item in done.failed)
    found.update("cancelled" if item.accepted else "not cancelled" for item in done.parcels)
    return ", ".join(f"{found[state]} {state}" for state in ("cancelled", "not cancelled", "not known", "not tried"))


def _outcome(done: ShipmentCancellation) -> Outcome:
    """Return what is known of all: the state that asks for the most care wins."""
    found = {item.error.outcome or Outcome.UNKNOWN for item in done.failed}
    # An answer such as "already scanned" changed nothing, like a refusal.
    found |= {Outcome.COMPLETED if item.accepted else Outcome.REFUSED for item in done.parcels}
    return next(state for state in (Outcome.UNKNOWN, Outcome.COMPLETED, Outcome.REFUSED, Outcome.NOT_SENT) if state in found)
