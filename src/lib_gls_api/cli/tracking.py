"""The commands on parcels under way: track and proof of delivery."""

from __future__ import annotations

from pathlib import Path

import rich_click as click

from ..adapters.files import refuse_existing
from ..domain.enums import GlsErrorCode
from ..domain.errors import NotFoundError, WrongParcelStatusError
from ..labels import save_document
from ..typed_click import option
from .identifiers import identifier, identifier_options
from .runner import COMMAND, Result, client_of, day_of, json_option, run

__all__ = ["COMMANDS"]

_NOT_FOUND = (
    "GLS found no parcel. That does not prove that there is none: "
    "GLS may report a parcel only after its end of day, or a few days later. When in doubt, ask GLS"
)
_NO_PROOF = "GLS has no proof of delivery for this parcel"
_NOT_DELIVERED = "the parcel is not delivered yet, so there is no proof of delivery"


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
            with client_of(ctx, changes=False) as client:
                try:
                    return Result(client.parcel_details(parcel).model_dump(mode="json"))
                except NotFoundError:
                    return Result(no=True, warnings=[_NOT_FOUND])
        first, last = day_of(date_from), day_of(date_to or "")
        with client_of(ctx, changes=False) as client:
            try:
                found = client.find_parcels(date_from=first, date_to=last, parcel=parcel)
            except NotFoundError:
                found = ()  # GLS answers "no match" as an error too
        return Result([item.model_dump(mode="json") for item in found], no=not found, warnings=[] if found else [_NOT_FOUND])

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
        if not overwrite:
            try:
                refuse_existing(Path(target))
            except FileExistsError:
                raise click.UsageError("the file exists; pass --overwrite to replace it") from None
        with client_of(ctx, changes=False) as client:
            try:
                proof = client.proof_of_delivery(parcel)
            except NotFoundError as error:
                return Result(no=True, warnings=[_NO_PROOF if error.code == GlsErrorCode.NO_POD_IMAGE_FOUND else _NOT_FOUND])
            except WrongParcelStatusError:
                return Result(no=True, warnings=[_NOT_DELIVERED])
        return Result({"file": str(save_document(proof, target, overwrite=overwrite))})

    run(ctx, work, as_json=as_json)


COMMANDS = (track, pod)
