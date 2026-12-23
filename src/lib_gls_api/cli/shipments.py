"""The commands on shipments: ship, validate, cancel, reprint, weight, services, end of day, pickup."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import rich_click as click

from ..commands.cancel import cancel_all
from ..commands.labels import Expected, LabelTarget
from ..commands.requests import read_request
from ..domain.enums import Product
from ..models.addresses import Place
from ..models.pickups import PICKUP_PRODUCTS, PickupOrder
from ..models.shipments import ReturnLabels
from ..typed_click import PLAIN_INT, argument, option
from .identifiers import identifier, identifier_options
from .runner import COMMAND, Result, client_of, day_of, json_option, run

if TYPE_CHECKING:
    from typing import BinaryIO

    from ..models.operations import ParcelIdentifier

__all__ = ["COMMANDS"]

_OUT = option("--out", "directory", required=True, metavar="DIR", help="Where the label files go")
_STEM = option("--stem", default=None, metavar="NAME", help="Start of each file name; the TrackID when not given")
_OVERWRITE = option("--overwrite", is_flag=True, default=False, help="Replace files that exist")
_REQUEST = argument("request", type=click.File("rb"), metavar="REQUEST")


def _named(given: dict[str, str | None]) -> ParcelIdentifier:
    found = identifier(given)
    if found is None:
        raise click.UsageError("name the parcel, for example with --track-id")
    return found


@click.command("ship", **COMMAND)
@_REQUEST
@_OUT
@_STEM
@_OVERWRITE
@json_option
@click.pass_context
def ship(ctx: click.Context, *, request: BinaryIO, directory: str, as_json: bool, **files: object) -> None:
    """Create the shipment of a JSON REQUEST ('-' reads stdin) and save its labels."""

    def work() -> Result:
        asked = read_request(request, operation="ship")
        stem = files["stem"]
        target = LabelTarget(directory, stem=None if stem is None else str(stem), overwrite=bool(files["overwrite"]), operation="ship")
        with client_of(ctx, changes=True) as client:
            data, missing = target.keep(
                lambda: client.create_shipment(
                    asked.shipment, printing=asked.printing, custom_content=asked.custom_content, return_options=asked.return_options
                ),
                expected=Expected.of(asked),
            )
        return Result(data, warnings=missing)

    run(ctx, work, as_json=as_json)


@click.command("validate", **COMMAND)
@_REQUEST
@json_option
@click.pass_context
def validate(ctx: click.Context, *, request: BinaryIO, as_json: bool) -> None:
    """Ask GLS what is wrong with the shipment of a JSON REQUEST; nothing is created.

    Ends with 1 when GLS calls it not valid or lists an issue.
    """

    def work() -> Result:
        asked = read_request(request, operation="validate")
        with client_of(ctx, changes=False) as client:
            report = client.validate_shipment(asked.shipment)
        return Result(report.model_dump(mode="json"), no=not report.valid or bool(report.issues))

    run(ctx, work, as_json=as_json)


@click.command("cancel", **COMMAND)
@argument("track_ids", metavar="TRACK_ID...", nargs=-1, required=True)
@json_option
@click.pass_context
def cancel(ctx: click.Context, *, track_ids: tuple[str, ...], as_json: bool) -> None:
    """Cancel parcels; give every TrackID of a shipment to cancel all of it.

    An exchange has a second parcel with a TrackID of its own, shown as exchange_track_id.
    """

    def work() -> Result:
        with client_of(ctx, changes=True) as client:
            data, accepted = cancel_all(client, track_ids)
        return Result(data, no=not accepted)

    run(ctx, work, as_json=as_json)


@click.command("reprint", **COMMAND)
@identifier_options
@_OUT
@_STEM
@_OVERWRITE
@option("--created-on", default=None, metavar="DATE", help="The day the parcel was created, YYYY-MM-DD")
@option("--format", "label_format", default=None, metavar="F", help="Label format, such as PDF, PNG or ZEBRA")
@option("--template", default=None, metavar="T", help="Label template, such as ZPL_200; needs --format")
@json_option
@click.pass_context
def reprint(ctx: click.Context, *, directory: str, as_json: bool, **given: str | None) -> None:
    """Cancel the label of a parcel, make a new one and save it."""

    def work() -> Result:
        stem, overwrite = given.pop("stem"), bool(given.pop("overwrite"))
        created_on, label_format, template = given.pop("created_on"), given.pop("label_format"), given.pop("template")
        parcel = _named(given)
        day = None if created_on is None else day_of(created_on)
        if template is not None and label_format is None:
            raise click.UsageError("--template needs --format")
        printing = None if label_format is None else ReturnLabels.of(label_format, template=template or "NONE")
        target = LabelTarget(directory, stem=stem, overwrite=overwrite, operation="reprint")
        with client_of(ctx, changes=True) as client:
            data, missing = target.keep(lambda: client.reprint_parcel(parcel, created_on=day, printing=printing), expected=Expected())
        return Result(data, warnings=missing)

    run(ctx, work, as_json=as_json)


@click.command("update-weight", **COMMAND)
@identifier_options
@option("--weight", required=True, metavar="KG", help="The new weight in kilograms")
@json_option
@click.pass_context
def update_weight(ctx: click.Context, *, weight: str, as_json: bool, **given: str | None) -> None:
    """Set the weight of a parcel.

    Ends with 1 when GLS holds another weight afterwards: it ignores a change below 0.2 kg.
    """

    def work() -> Result:
        parcel = _named(given)
        with client_of(ctx, changes=True) as client:
            held = client.update_parcel_weight(parcel, weight=weight)
        return Result({"weight": str(held)}, no=held != Decimal(weight.strip()))

    run(ctx, work, as_json=as_json)


def _place(text: str) -> Place:
    country, separator, zip_code = text.partition(":")
    if not separator:
        raise click.UsageError("give a place as COUNTRY:ZIP, such as AT:1010")
    return Place.model_validate({"country_code": country, "zip_code": zip_code})


@click.command("allowed-services", **COMMAND)
@option("--from", "source", required=True, metavar="CC:ZIP", help="Where the parcel starts")
@option("--to", "destination", required=True, metavar="CC:ZIP", help="Where it goes")
@option("--contact-id", default=None, help="Ask what this shipper may book; without it the general answer")
@json_option
@click.pass_context
def allowed_services(ctx: click.Context, *, source: str, destination: str, contact_id: str | None, as_json: bool) -> None:
    """List the products and services a route could have."""

    def work() -> Result:
        places = _place(source), _place(destination)
        with client_of(ctx, changes=False) as client:
            found = client.allowed_services(*places, contact_id=contact_id)
        return Result(found.model_dump(mode="json"), no=not (found.products or found.services))

    run(ctx, work, as_json=as_json)


@click.command("end-of-day", **COMMAND)
@argument("day", metavar="DATE")
@option("--yes", is_flag=True, default=False, help="Really close the day")
@json_option
@click.pass_context
def end_of_day(ctx: click.Context, *, day: str, yes: bool, as_json: bool) -> None:
    """Close DATE (YYYY-MM-DD) for every shipper this login can use."""

    def work() -> Result:
        if not yes:
            raise click.UsageError("this closes the day for every shipper this login can use and cannot be undone; pass --yes")
        closed = day_of(day)
        with client_of(ctx, changes=True) as client:
            return Result(client.end_of_day(closed).model_dump(mode="json"))

    run(ctx, work, as_json=as_json)


@click.command("pickup", **COMMAND)
@option("--date", "preferred_date", required=True, metavar="DATE", help="The wished day, YYYY-MM-DD")
@option("--parcels", type=PLAIN_INT, required=True, help="How many parcels")
@option("--product", type=click.Choice([str(item) for item in PICKUP_PRODUCTS]), default=str(Product.PARCEL), show_default=True)
@option("--weight", "total_weight", default=None, metavar="KG", help="Weight of all parcels together")
@option("--hazardous", "hazardous_goods", is_flag=True, default=False, help="The parcels hold hazardous goods")
@option("--information", default=None, help="A note for GLS")
@option("--contact-id", default=None, help="The shipper; from the settings when not given")
@json_option
@click.pass_context
def pickup(ctx: click.Context, *, as_json: bool, **order: object) -> None:
    """Order a driver to collect parcels."""

    def work() -> Result:
        wanted = {key: value for key, value in order.items() if value is not None}
        wanted["hazardous_goods"] = wanted.get("hazardous_goods") or None
        asked = PickupOrder.model_validate(wanted)
        with client_of(ctx, changes=True) as client:
            return Result(client.order_pickup(asked).model_dump(mode="json"))

    run(ctx, work, as_json=as_json)


COMMANDS = (ship, validate, cancel, reprint, update_weight, allowed_services, end_of_day, pickup)
