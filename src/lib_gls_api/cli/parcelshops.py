"""The commands on parcel shops."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import rich_click as click

from ..adapters.files import atomic_create, atomic_write, refuse_existing
from ..domain.enums import ParcelShopType
from ..domain.errors import NotFoundError
from ..models.parcelshops import DEFAULT_KM, AddressSearch, LocationSearch
from ..typed_click import PLAIN_FLOAT, PLAIN_INT, argument, option
from .context import CLICK_CONTEXT_SETTINGS
from .runner import COMMAND, Result, client_of, json_option, run

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from ..client import ParcelShopStream

__all__ = ["parcelshops"]


@click.group("parcelshops", context_settings=CLICK_CONTEXT_SETTINGS)
def parcelshops() -> None:
    """Find parcel shops."""


@parcelshops.command("get", **COMMAND)
@argument("shop_id", metavar="SHOP_ID")
@json_option
@click.pass_context
def get(ctx: click.Context, *, shop_id: str, as_json: bool) -> None:
    """Show one parcel shop."""

    def work() -> Result:
        with client_of(ctx, changes=False) as client:
            try:
                return Result(client.parcel_shop(shop_id).model_dump(mode="json"))
            except NotFoundError:
                return Result(no=True)

    run(ctx, work, as_json=as_json)


def _lines(shops: ParcelShopStream, count: list[int]) -> Iterator[bytes]:
    for shop in shops:
        count[0] += 1
        yield json.dumps(shop.model_dump(mode="json"), ensure_ascii=True).encode("ascii") + b"\n"


@parcelshops.command("country", **COMMAND)
@argument("country_code", metavar="CC")
@option("--out", "target", required=True, metavar="FILE", help="A file with one shop per line (JSON)")
@option("--overwrite", is_flag=True, default=False, help="Replace a file that exists")
@json_option
@click.pass_context
def country(ctx: click.Context, *, country_code: str, target: str, overwrite: bool, as_json: bool) -> None:
    """Save every parcel shop of a country."""

    def work() -> Result:
        path = Path(target)
        if not overwrite:
            refuse_existing(path)
        count = [0]
        with client_of(ctx, changes=False) as client, client.open_parcel_shops(country_code) as shops:
            path.parent.mkdir(parents=True, exist_ok=True)
            write = atomic_write if overwrite else atomic_create
            write(path, chunks=_lines(shops, count))
        return Result({"shops": count[0], "file": target}, no=count[0] == 0)

    run(ctx, work, as_json=as_json)


def _filter_options(command: Callable[..., Any]) -> Callable[..., Any]:
    for decorator in reversed(
        (
            option("--distance", "distance_km", type=PLAIN_INT, default=None, help="Farthest distance in kilometres"),
            option("--max", "max_shops", type=PLAIN_INT, default=None, help="Most shops to return"),
            option("--type", "shop_type", type=click.Choice([str(item) for item in ParcelShopType]), default=None),
            option("--partner", "partner_ids", multiple=True, help="A shop network; may be repeated"),
        )
    ):
        command = decorator(command)
    return command


_FILTER_NAMES = ("distance_km", "max_shops", "shop_type", "partner_ids")


def _search_fields(given: dict[str, object]) -> dict[str, object]:
    """Return the fields of a search, the filter options gathered under ``filter``."""
    fields = {name: value for name, value in given.items() if name not in _FILTER_NAMES and value is not None}
    chosen = {name: given[name] for name in _FILTER_NAMES if given[name] not in (None, ())}
    return fields | {"filter": chosen}


@parcelshops.command("address", **COMMAND)
@option("--country", "country_code", required=True, metavar="CC")
@option("--zip", "zip_code", required=True)
@option("--street", default=None)
@option("--street-number", default=None)
@option("--city", default=None)
@option("--province", default=None)
@_filter_options
@json_option
@click.pass_context
def address(ctx: click.Context, *, as_json: bool, **given: object) -> None:
    """Show the parcel shops near an address."""

    def work() -> Result:
        search = AddressSearch.model_validate(_search_fields(given))
        with client_of(ctx, changes=False) as client:
            found = client.parcel_shops_near_address(search)
        return Result([shop.model_dump(mode="json") for shop in found], no=not found)

    run(ctx, work, as_json=as_json)


@parcelshops.command("near", **COMMAND)
@option("--latitude", type=PLAIN_FLOAT, required=True)
@option("--longitude", type=PLAIN_FLOAT, required=True)
@_filter_options
@json_option
@click.pass_context
def near(ctx: click.Context, *, as_json: bool, **given: object) -> None:
    """Show the parcel shops near a point; without --distance those within 30 km."""

    def work() -> Result:
        given["distance_km"] = given["distance_km"] if given["distance_km"] is not None else DEFAULT_KM
        search = LocationSearch.model_validate(_search_fields(given))
        with client_of(ctx, changes=False) as client:
            found = client.parcel_shops_near_location(search)
        return Result([shop.model_dump(mode="json") for shop in found], no=not found)

    run(ctx, work, as_json=as_json)
