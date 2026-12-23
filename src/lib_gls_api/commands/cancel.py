"""Cancel several parcels and say what became of each, also when some failed."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..domain.errors import Outcome
from .partial import PartialError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..client import GlsClient

__all__ = ["NotAllCancelledError", "cancel_all"]


class NotAllCancelledError(PartialError):
    """A parcel's cancellation failed; ``data`` names every parcel, ``outcome`` is the first failure's."""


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
        "failed": [{"track_id": item.track_id, "message": str(item.error), "outcome": item.error.outcome} for item in done.failed],
    }
    if not done.failed:
        return data, done.accepted
    first = done.failed[0].error
    more = f"; and {len(done.failed) - 1} more not cancelled" if len(done.failed) > 1 else ""
    raise NotAllCancelledError(data, message=f"{first}{more}", outcome=first.outcome or Outcome.UNKNOWN)
