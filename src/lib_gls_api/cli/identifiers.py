"""The options that name a parcel."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models.operations import ParcelIdentifier
from ..typed_click import option

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["identifier", "identifier_options"]

#: Option name and the field of ``ParcelIdentifier`` it fills.
_OPTIONS = (
    ("--track-id", "track_id"),
    ("--parcel-number", "parcel_number"),
    ("--shipment-reference", "shipment_reference"),
    ("--parcel-reference", "parcel_reference"),
    ("--partner-number", "partner_parcel_number"),
    ("--global-parcel-id", "global_parcel_id"),
    ("--global-shipment-id", "global_shipment_id"),
)


def identifier_options(command: Callable[..., Any]) -> Callable[..., Any]:
    """Give a command the options that name a parcel."""
    for flag, name in reversed(_OPTIONS):
        command = option(flag, name, default=None, metavar="TEXT", help="Names the parcel; several keys must all fit")(command)
    return command


def identifier(given: Mapping[str, str | None]) -> ParcelIdentifier | None:
    """Return the parcel the options name, or None when none is set."""
    found = {name: value for name, value in given.items() if value is not None}
    return ParcelIdentifier.model_validate(found) if found else None
