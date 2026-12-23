"""The real ShipIT test system. Creates a parcel, reads it back and cancels it.

Runs only with ``LIB_GLS_API_LIVE=1``. The settings (``.env`` or the environment) must then hold a
``base_url`` that names a sandbox or test system (see :mod:`live_guard`), or every test fails.
"""

from __future__ import annotations

import os
import uuid
from datetime import date
from typing import TYPE_CHECKING

import pytest
from live_guard import names_a_test_system

from lib_gls_api import (
    Address,
    GlsClient,
    LocationSearch,
    ParcelIdentifier,
    ReturnLabels,
    create_client,
    load_settings,
    parcel_shipment,
    save_labels,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

pytestmark = [pytest.mark.integration, pytest.mark.local_only, pytest.mark.os_agnostic]


@pytest.fixture
def gls() -> Iterator[GlsClient]:
    if os.environ.get("LIB_GLS_API_LIVE") != "1":
        pytest.skip("set LIB_GLS_API_LIVE=1 to run against the GLS test system")
    settings = load_settings()
    if not names_a_test_system(settings.base_url or ""):
        pytest.fail("base_url does not name a sandbox or test system")
    with create_client(settings) as client:
        yield client


def _receiver() -> Address:
    # A public building, so no private person's address is used.
    return Address(name1="Test Recipient", street="Rathausplatz", street_number="1", zip_code="1010", city="Wien", country_code="AT")


def test_a_shipment_from_validation_to_cancellation(gls: GlsClient, tmp_path: Path) -> None:
    reference = f"live-{uuid.uuid4().hex[:20]}"
    shipment = parcel_shipment(_receiver(), weights=["2.5"], reference=reference)

    report = gls.validate_shipment(shipment)
    found = [(issue.rule, issue.location) for issue in report.issues]
    assert (report.valid, found) == (True, [])

    created = gls.create_shipment(shipment, printing=ReturnLabels.pdf())
    try:
        (parcel,) = created.parcels
        (label, *_) = save_labels(created, tmp_path)
        assert label.read_bytes().startswith(b"%PDF")
        assert parcel.barcodes.primary_2d
        assert parcel.routing.tour
        today = gls.find_parcels(date_from=date.today(), date_to=date.today())
        assert parcel.track_id in {item.track_id for item in today}
        assert gls.parcel_details(ParcelIdentifier(track_id=parcel.track_id)).track_id == parcel.track_id
    finally:
        assert gls.cancel_shipment(created).accepted


def test_gls_reads_the_email_field(gls: GlsClient) -> None:
    # A server that ignores a key it does not know would accept this shipment: then the name of
    # the field is wrong. The test above shows that GLS finds nothing in a good shipment.
    address = _receiver().model_copy(update={"email": "not-an-address"})

    report = gls.validate_shipment(parcel_shipment(address, weights=["2.5"], reference="live-email"))

    assert any("email" in (issue.location or "").lower() for issue in report.issues), report.issues


def test_parcel_shops_near_a_point(gls: GlsClient) -> None:
    shops = gls.parcel_shops_near_location(LocationSearch(latitude=48.2104, longitude=16.3567))

    assert shops
    assert gls.parcel_shop(shops[0].shop_id).shop_id == shops[0].shop_id
