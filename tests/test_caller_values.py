"""A value the caller got wrong is a GlsError that says nothing was sent, whichever way the shipment is made."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import make_settings, running_server

from lib_gls_api import (
    Address,
    GlsError,
    Outcome,
    PickupOrder,
    RequestValueError,
    create_client,
    parcel_shipment,
    pickup_shipment,
    shop_delivery_shipment,
    shop_return_shipment,
)
from lib_gls_api.client import ClientDefaults, GlsClient
from lib_gls_api.composition import create_transport

if TYPE_CHECKING:
    from collections.abc import Callable

    from lib_gls_api import Shipment

pytestmark = pytest.mark.os_agnostic

MARK = "Erika-Marker"
TO = Address(name1=MARK, street="Sample Street 1", zip_code="1010", city="Vienna", country_code="AT")
GOOD: dict[str, Any] = {"weights": ["2"], "reference": "ORDER-1"}

BAD: list[Any] = [
    pytest.param({"weights": ["2", "0.05"]}, "parcels.1.weight", id="light parcel"),
    pytest.param({"weights": [MARK]}, "parcels.0.weight", id="weight text"),
    pytest.param({"weights": []}, "parcels", id="no parcel"),
    pytest.param({"weights": "25"}, "weights", id="one text"),
    pytest.param({"reference": f"{MARK};B"}, "references.0", id="reference"),
    pytest.param({"reference": ""}, "references.0", id="empty reference"),
]


@pytest.mark.parametrize(("changes", "field"), BAD)
def test_ship_reports_a_bad_value_as_not_sent(changes: dict[str, Any], field: str) -> None:
    with running_server([]) as server, create_client(make_settings(server)) as gls, pytest.raises(GlsError) as caught:
        gls.ship(TO, **(GOOD | changes))

    assert isinstance(caught.value, RequestValueError)
    assert (caught.value.outcome, caught.value.operation) == (Outcome.NOT_SENT, "create_shipment")
    assert caught.value.problems[0].field == field
    assert MARK not in str(caught.value)
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)
    assert server.requests == []


BUILDERS: list[Any] = [
    pytest.param(lambda: parcel_shipment(TO, weights=["2"], reference="A;B"), "references.0", id="parcel"),
    pytest.param(lambda: shop_delivery_shipment(TO, shop_id="", weights=["2"], reference="A"), "shop_id", id="shop delivery"),
    pytest.param(lambda: shop_return_shipment(TO, reference="A", weight="2", labels=0), "labels", id="shop return"),
    pytest.param(lambda: pickup_shipment(TO, pickup_date=date(2027, 1, 5), weights=["0"], reference="A"), "parcels.0.weight", id="pick and return"),
    pytest.param(lambda: pickup_shipment(TO, pickup_date=date(2027, 1, 5), weights=["2"], reference="A;B", deliver_to=TO), "references.0", id="pick and ship"),
]


@pytest.mark.parametrize(("build", "field"), BUILDERS)
def test_a_builder_reports_a_bad_value_like_the_client(build: Callable[[], Shipment], field: str) -> None:
    with pytest.raises(RequestValueError) as caught:
        build()

    assert caught.value.problems[0].field == field
    assert (caught.value.outcome, caught.value.__context__) == (Outcome.NOT_SENT, None)


@pytest.mark.parametrize("operation", ["create_shipment", "validate_shipment"])
def test_a_default_that_cannot_be_sent_is_reported_the_same_way(operation: str) -> None:
    shipment = parcel_shipment(TO, weights=["2"], reference="ORDER-1")
    with running_server([]) as server:
        gls = GlsClient(create_transport(make_settings(server)), defaults=ClientDefaults(contact_id="1" * 21))
        with gls, pytest.raises(RequestValueError) as caught:
            getattr(gls, operation)(shipment)

    assert (caught.value.operation, [problem.field for problem in caught.value.problems]) == (operation, ["contact_id"])
    assert server.requests == []


def test_a_default_contact_is_checked_for_a_pickup_too() -> None:
    order = PickupOrder(preferred_date=date(2027, 1, 5), parcels=1)
    with running_server([]) as server:
        gls = GlsClient(create_transport(make_settings(server)), defaults=ClientDefaults(contact_id="1" * 21))
        with gls, pytest.raises(RequestValueError) as caught:
            gls.order_pickup(order)

    assert [problem.field for problem in caught.value.problems] == ["contact_id"]
    assert server.requests == []
