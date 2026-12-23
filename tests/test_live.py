"""The real ShipIT test system: every operation of the client once, and what only GLS can answer.

Runs only with ``LIB_GLS_API_LIVE=1``. The settings (``.env`` or the environment) must then hold a
``base_url`` that names a sandbox or test system (see :mod:`live_guard`), or every test fails.
Run it with ``-rP``: where the documentation allows several answers, a test prints the one GLS gave.
"""

from __future__ import annotations

import os
import uuid
from contextlib import closing, contextmanager
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from live_guard import names_a_test_system
from live_report import what_gls_sent

from lib_gls_api import (
    Address,
    AddressSearch,
    ApiError,
    AuthenticationError,
    AuthMethod,
    GlsClient,
    GlsErrorCode,
    GlsSettings,
    HazardousGood,
    HazardousGoodsService,
    InvalidRequestError,
    LocationSearch,
    NotFoundError,
    ParcelIdentifier,
    PickupOrder,
    Place,
    ReturnLabels,
    Shipment,
    ShopFilter,
    ValidationRule,
    WrongParcelStatusError,
    create_client,
    create_transport,
    load_settings,
    parcel_shipment,
    save_labels,
)

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator
    from pathlib import Path

    from lib_gls_api import CreatedShipment

# One group: the end of day would close the parcels of a test that runs beside it.
pytestmark = [pytest.mark.integration, pytest.mark.local_only, pytest.mark.os_agnostic, pytest.mark.xdist_group("gls-live")]


_VIENNA = Place(country_code="AT", zip_code="1010")
_GRAZ = Place(country_code="AT", zip_code="8010")


@pytest.fixture(scope="module")
def settings() -> GlsSettings:
    if os.environ.get("LIB_GLS_API_LIVE") != "1":
        pytest.skip("set LIB_GLS_API_LIVE=1 to run against the GLS test system")
    found = load_settings()
    if not names_a_test_system(found.base_url or ""):
        pytest.fail("base_url does not name a sandbox or test system")
    return found


@pytest.fixture(scope="module")
def gls(settings: GlsSettings) -> Iterator[GlsClient]:
    """One client, and so one login, for all tests: a wrong key that each test tries again can lock the account."""
    with create_client(settings) as client:
        try:
            client.allowed_services(_VIENNA, _GRAZ)
        except AuthenticationError as error:
            error.add_note(what_gls_sent(error))
            raise  # no test runs, so none logs in again
        except ApiError:
            pass  # the login works; the test of this operation reports the rest
        yield client


def _receiver() -> Address:
    # A public building, so no private person's address is used.
    return Address(name1="Test Recipient", street="Rathausplatz", street_number="1", zip_code="1010", city="Wien", country_code="AT")


def _reference() -> str:
    return f"live-{uuid.uuid4().hex[:20]}"


def _shipment() -> Shipment:
    return parcel_shipment(_receiver(), weights=["2.5"], reference=_reference())


@contextmanager
def _created(gls: GlsClient, *, printing: ReturnLabels | None = None) -> Generator[CreatedShipment]:
    """Create a shipment of one parcel for the block, and cancel it afterwards."""
    created = gls.create_shipment(_shipment(), printing=printing or ReturnLabels.pdf())
    try:
        yield created
    finally:
        _cancel(gls, created)


def _cancel(gls: GlsClient, created: CreatedShipment) -> None:
    done = gls.cancel_shipment(created)
    assert done.accepted, (done, [what_gls_sent(item.error) for item in done.failed])


def _only_parcel(created: CreatedShipment) -> ParcelIdentifier:
    (track_id,) = created.track_ids
    return ParcelIdentifier(track_id=track_id)


# --- shipments -------------------------------------------------------------------------------


def test_a_shipment_from_validation_to_cancellation(gls: GlsClient, tmp_path: Path) -> None:
    shipment = _shipment()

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
    finally:
        _cancel(gls, created)


def test_ship_makes_one_parcel_for_each_weight(gls: GlsClient) -> None:
    reference = _reference()

    created = gls.ship(_receiver(), weights=["1", "2.5"], reference=reference)
    try:
        assert len(set(created.track_ids)) == 2, created.track_ids
        assert created.references == (reference,)
        assert created.documents
    finally:
        _cancel(gls, created)


@pytest.mark.parametrize(
    ("printing", "suffix"),
    [
        pytest.param(ReturnLabels.png(), ".png", id="PNG"),
        pytest.param(ReturnLabels.png_200(), ".png", id="PNG_200"),
        pytest.param(ReturnLabels.zpl(dpi=200), ".zpl", id="ZPL_200"),
        pytest.param(ReturnLabels.zpl(dpi=300), ".zpl", id="ZPL_300"),
    ],
)
def test_a_label_comes_in_the_format_asked_for(gls: GlsClient, printing: ReturnLabels, suffix: str) -> None:
    with _created(gls, printing=printing) as created:
        # The suffix follows the content of the file, not the format GLS declares.
        found = [(document.suffix, document.format, document.data[:20]) for document in created.documents]
        assert {item[0] for item in found} == {suffix}, found


def test_cancel_parcel_cancels_one_parcel(gls: GlsClient) -> None:
    (track_id,) = gls.create_shipment(_shipment()).track_ids

    # No second try when this fails: GLS answers a second cancellation with a server error.
    done = gls.cancel_parcel(track_id)

    assert done.accepted, done
    assert done.track_id == track_id


def test_a_weight_changes_only_by_200_grams_or_more(gls: GlsClient) -> None:
    with _created(gls) as created:
        parcel = _only_parcel(created)

        assert gls.update_parcel_weight(parcel, weight="3") == Decimal(3)
        assert gls.update_parcel_weight(parcel, weight="3.1") == Decimal(3)


def test_a_reprint_makes_a_new_parcel_with_a_label(gls: GlsClient) -> None:
    created = in_use = gls.create_shipment(_shipment())
    try:
        # The reprint cancels the first parcel itself, so only the parcel in use is cancelled below.
        in_use = gls.reprint_parcel(_only_parcel(created), printing=ReturnLabels.pdf())
        assert len(in_use.parcels) == 1
        assert in_use.track_ids != created.track_ids
        assert [document.suffix for document in in_use.documents] == [".pdf"]
    finally:
        _cancel(gls, in_use)


def test_a_domestic_route_has_products(gls: GlsClient) -> None:
    found = gls.allowed_services(_VIENNA, _GRAZ)

    print("services:", ", ".join(map(str, found.services)) or "none")
    assert found.products, found


# --- the spelling of the request fields ------------------------------------------------------

#: What GLS says about a field it did not find; it names the field too.
_NOT_FOUND = {GlsErrorCode.MANDATORY_PARAMETER_NOT_SET, ValidationRule.ADDRESS_ZIPCODE_MANDATORY}


def _with_bad_email() -> Shipment:
    return parcel_shipment(_receiver().model_copy(update={"email": "not-an-address"}), weights=["2.5"], reference="live-email")


def _with_bad_zip_code() -> Shipment:
    return parcel_shipment(_receiver().model_copy(update={"zip_code": "00000"}), weights=["2.5"], reference="live-zip")


def _with_bad_hazard_number() -> Shipment:
    service = HazardousGoodsService(goods=(HazardousGood(number="99999999", weight=Decimal(1)),))
    return parcel_shipment(_receiver(), weights=["2.5"], reference="live-hazard", parcel_services=[service])


def _objections(gls: GlsClient, shipment: Shipment) -> list[tuple[str | None, str]]:
    """Return code and text of what GLS finds wrong; it says so in a report or in a refusal."""
    try:
        report = gls.validate_shipment(shipment)
    except InvalidRequestError as error:
        return [(error.code, f"{error.field} {error.gls_args} {error.gls_message}")]
    return [(issue.rule, f"{issue.location} {issue.parameters}") for issue in report.issues]


@pytest.mark.parametrize(
    ("shipment", "signs"),
    [
        pytest.param(_with_bad_email(), ("email", "not-an-address"), id="eMail"),
        # An unknown ZIP code may also show up as a route that does not exist.
        pytest.param(_with_bad_zip_code(), ("zipcode", "00000", "shipment_valid_routing"), id="ZIPCode"),
        pytest.param(_with_bad_hazard_number(), ("glshazno", "99999999"), id="GLSHazNo"),
    ],
)
def test_gls_reads_the_field(gls: GlsClient, shipment: Shipment, signs: tuple[str, ...]) -> None:
    # A server that ignores a key it does not know accepts the bad value, or calls the field
    # missing. The first test of this file shows that GLS finds nothing in a good shipment.
    objections = _objections(gls, shipment)

    print("GLS said:", objections)
    # Without a code it is the text of a parser, which can name a key just because it is unknown.
    assert not any(code in _NOT_FOUND for code, _ in objections), objections
    about_the_value = [f"{code} {text}".lower() for code, text in objections if code is not None]
    assert any(sign in text for text in about_the_value for sign in signs), objections


# --- tracking --------------------------------------------------------------------------------


def test_a_search_by_day_for_a_new_parcel(gls: GlsClient) -> None:
    with _created(gls) as created:
        (track_id,) = created.track_ids

        rows = gls.find_parcels(date_from=date.today(), date_to=date.today())

        # GLS says it finds a parcel only after its end of day, so a missing one is no failure.
        found = [row.shipment_references for row in rows if row.track_id == track_id]
        print("the new parcel is", "found" if found else "not found", "before the end of day")
        assert found in ([], [created.references]), found


def test_the_details_of_a_new_parcel(gls: GlsClient) -> None:
    with _created(gls) as created:
        parcel = _only_parcel(created)
        try:
            found = gls.parcel_details(parcel).track_id
        except NotFoundError as error:
            # GLS does not say whether a parcel can be looked up before its end of day.
            print("before the end of day:", what_gls_sent(error))
            assert error.code == GlsErrorCode.INVALID_SHIPMENT_ID, what_gls_sent(error)
        else:
            print("before the end of day: found")
            assert found == parcel.track_id


def test_a_new_parcel_has_no_proof_of_delivery(gls: GlsClient) -> None:
    with _created(gls) as created:
        with pytest.raises((WrongParcelStatusError, NotFoundError)) as refused:
            gls.proof_of_delivery(_only_parcel(created))

        print(what_gls_sent(refused.value))
        # Not delivered, no proof stored, or not to be found before the end of day.
        documented = {GlsErrorCode.WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION, GlsErrorCode.NO_POD_IMAGE_FOUND, GlsErrorCode.INVALID_SHIPMENT_ID}
        assert refused.value.code in documented, what_gls_sent(refused.value)


# --- parcel shops ----------------------------------------------------------------------------


def test_parcel_shops_near_a_point(gls: GlsClient) -> None:
    shops = gls.parcel_shops_near_location(LocationSearch(latitude=48.2104, longitude=16.3567))

    assert shops
    assert gls.parcel_shop(shops[0].shop_id).shop_id == shops[0].shop_id


# GLS calls the street mandatory in one place and not in another.
@pytest.mark.parametrize("street", ["Rathausplatz", None], ids=["with a street", "without a street"])
def test_parcel_shops_near_an_address(gls: GlsClient, street: str | None) -> None:
    search = AddressSearch(country_code="AT", zip_code="1010", city="Wien", street=street, filter=ShopFilter(max_shops=3))

    shops = gls.parcel_shops_near_address(search)

    assert 1 <= len(shops) <= 3, [shop.shop_id for shop in shops]


def test_the_parcel_shops_of_a_country(gls: GlsClient) -> None:
    with gls.open_parcel_shops("AT") as shops:
        countries = {shop.address.country_code for shop in shops}

    assert countries == {"AT"}


# --- last: what cannot be taken back ---------------------------------------------------------


def _weekday_ahead() -> date:
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=7 - day.weekday() if day.weekday() >= 5 else 0)


def test_a_pickup_is_confirmed_with_a_day(gls: GlsClient) -> None:
    # A pickup cannot be cancelled: each run leaves one order in the test system.
    order = PickupOrder(preferred_date=_weekday_ahead(), parcels=1, total_weight=Decimal("2.5"), hazardous_goods=False, information="Automated test")

    confirmed = gls.order_pickup(order)

    print("asked for", order.preferred_date, "and got", confirmed.pickup_date)
    # GLS may move the day.
    assert confirmed.pickup_date >= date.today()


def test_the_end_of_day_reports_the_parcel(gls: GlsClient) -> None:
    # This closes the day for every shipper the user can access, and cannot be undone.
    today = date.today()
    # Without a date GLS ships on the next working day, and the parcel could belong to that one.
    created = gls.create_shipment(_shipment().model_copy(update={"shipping_date": today}))
    try:
        report = gls.end_of_day(today)
        closed = [(shipment.shipping_date, parcel.track_id) for shipment in report.shipments for parcel in shipment.parcels]
        assert set(created.track_ids) <= {track_id for _, track_id in closed}, closed
    finally:
        # GLS does not say whether a closed parcel can still be cancelled.
        done = gls.cancel_shipment(created)
        print("cancelled after the end of day:", done.accepted, done.parcels, [what_gls_sent(item.error) for item in done.failed])


@pytest.mark.usefixtures("gls")  # while the right secret is refused too, this would prove nothing
def test_a_wrong_client_secret_is_refused(settings: GlsSettings) -> None:
    if settings.auth is not AuthMethod.OAUTH2:
        pytest.skip("only oauth2 has a client secret")
    if not names_a_test_system(settings.token_url or ""):
        pytest.fail("token_url does not name a sandbox or test system")
    # Repeated wrong logins can lock an account, so exactly one is made: without retries, and
    # without a call, which asks for a second token when GLS refuses the first.
    changes = {"client_secret": f"wrong-{uuid.uuid4().hex}", "client_secret_file": None, "http": settings.http.model_copy(update={"max_retries": 0})}
    transport = create_transport(GlsSettings.model_validate(dict(settings) | changes))

    with closing(transport), pytest.raises(AuthenticationError) as refused:
        transport.authenticator.authorization()

    print(what_gls_sent(refused.value))
    # The two statuses OAuth2 has for it (RFC 6749, 5.2); GLS documents none.
    assert refused.value.status in {400, 401}, what_gls_sent(refused.value)
