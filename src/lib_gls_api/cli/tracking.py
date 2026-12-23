"""The commands on parcels under way: track and proof of delivery."""

from __future__ import annotations

from pathlib import Path

import rich_click as click

from ..domain.errors import NotFoundError, WrongParcelStatusError
from ..labels import save_document
from ..models.pickups import PickupOrder
from ..typed_click import option
from .identifiers import identifier, identifier_options
from .runner import COMMAND, Result, client_of, json_option, run

__all__ = ["COMMANDS"]


@click.command("track", **COMMAND)
@identifier_options
@option("--from", "date_from", default=None, metavar="DATE", help="First creation day of a list, YYYY-MM-DD")
@option("--to", "date_to", default=None, metavar="DATE", help="Last creation day of a list, YYYY-MM-DD")
@json_option
@click.pass_context
def track(ctx: click.Context, *, date_from: str | None, date_to: str | None, as_json: bool, **given: str | None) -> None:
    """Show one parcel with its history, or with --from and --to the parcels of those days."""

    def work() -> Result:
        parcel = identifier(given)
        if (date_from is None) != (date_to is None):
            raise click.UsageError("--from and --to go together")
        if date_from is None:
            if parcel is None:
                raise click.UsageError("name the parcel, or give --from and --to")
            with client_of(ctx) as client:
                try:
                    return Result(client.parcel_details(parcel).model_dump(mode="json"))
                except NotFoundError:
                    return Result(no=True)
        days = [PickupOrder.model_validate({"preferred_date": day, "parcels": 1}).preferred_date for day in (date_from, date_to)]
        with client_of(ctx) as client:
            found = client.find_parcels(date_from=days[0], date_to=days[1], parcel=parcel)
        return Result([item.model_dump(mode="json") for item in found], no=not found)

    run(ctx, work, as_json=as_json)


@click.command("pod", **COMMAND)
@identifier_options
@option("--out", "target", required=True, metavar="FILE", help="Where the proof of delivery goes")
@option("--overwrite", is_flag=True, default=False, help="Replace a file that exists")
@json_option
@click.pass_context
def pod(ctx: click.Context, *, target: str, overwrite: bool, as_json: bool, **given: str | None) -> None:
    """Save the proof of delivery of a delivered parcel."""

    def work() -> Result:
        parcel = identifier(given)
        if parcel is None:
            raise click.UsageError("name the parcel, for example with --track-id")
        if not overwrite and Path(target).exists():
            raise click.UsageError("the file exists; pass --overwrite to replace it")
        with client_of(ctx) as client:
            try:
                proof = client.proof_of_delivery(parcel)
            except (NotFoundError, WrongParcelStatusError):
                return Result(no=True)
        return Result({"file": str(save_document(proof, target, overwrite=overwrite))})

    run(ctx, work, as_json=as_json)


COMMANDS = (track, pod)
