"""Values at the edge: invisible characters, odd spellings, and settings no request could carry."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import Hangup, make_settings, running_server

from lib_gls_api import Address, OutcomeUnknownError, create_client, parcel_shipment
from lib_gls_api.client import ClientDefaults
from lib_gls_api.config import settings_from_section
from lib_gls_api.domain.errors import ConfigurationError
from lib_gls_api.domain.text import clean_text, loggable, printable
from lib_gls_api.models._base import checked_text, plain_number
from lib_gls_api.models.created import ParcelData
from lib_gls_api.models.operations import Cancellation
from lib_gls_api.models.services import NamedService

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

# Named by code point: the characters themselves would not show in this file.
ZERO_WIDTH_SPACE = chr(0x200B)
ZERO_WIDTH_JOINER = chr(0x200D)
RIGHT_TO_LEFT = chr(0x202E)
UNDECODED = chr(0xDCE9)  # what a byte that is not UTF-8 becomes in an environment variable


# --- characters that do not show ------------------------------------------------------------------


@pytest.mark.parametrize("text", [ZERO_WIDTH_SPACE, f" {ZERO_WIDTH_JOINER} ", RIGHT_TO_LEFT * 3])
def test_a_text_nobody_can_see_is_blank(text: str) -> None:
    with pytest.raises(ValueError, match="is blank"):
        checked_text(text)


def test_an_invisible_character_inside_a_name_is_kept() -> None:
    # A joined emoji and several scripts need them, so they are no reason to refuse a name.
    name = f"Erika{ZERO_WIDTH_JOINER}Example"

    assert (checked_text(name), clean_text(name)) == (name, name)


def test_a_reference_is_printable_in_the_log_and_in_the_message(caplog: pytest.LogCaptureFixture) -> None:
    reference = f"ORDER{RIGHT_TO_LEFT}1"
    to = Address(name1="Erika Example", street="Sample Street 1", zip_code="1010", city="Vienna", country_code="AT")
    shipment = parcel_shipment(to, weights=["2"], reference=reference)
    with (
        running_server([Hangup()]) as server,
        create_client(make_settings(server)) as gls,
        caplog.at_level(logging.INFO),
        pytest.raises(OutcomeUnknownError) as caught,
    ):
        gls.create_shipment(shipment)

    assert "References: ORDER?1" in caplog.text
    assert "References: ORDER?1" in str(caught.value)
    assert RIGHT_TO_LEFT not in caplog.text + str(caught.value)
    # The value a program looks the case up with is the one it sent.
    assert caught.value.references == (reference,)


def test_printable_cuts_only_where_it_is_told_to() -> None:
    long = "x" * 50

    assert (printable(f"{long}\n"), printable(long, longest=3), loggable(long)) == (f"{long}?", "xxx", "x" * 40)


# --- settings no request could carry --------------------------------------------------------------


@pytest.mark.parametrize("key", ["username", "password", "client_id", "client_secret"])
def test_a_login_value_that_is_not_utf8_is_refused_by_its_key(key: str) -> None:
    with pytest.raises(ConfigurationError) as caught:
        settings_from_section({key: f"Marker{UNDECODED}"})

    assert [problem.field for problem in caught.value.problems] == [f"gls.{key}"]
    assert "UTF-8" in str(caught.value)
    assert "Marker" not in str(caught.value)
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


@pytest.mark.parametrize("key", ["password_file", "client_secret_file", "ca_file"])
def test_a_path_with_a_nul_is_refused_by_its_key(key: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError) as caught:
        settings_from_section({key: f"{tmp_path}\0marker"})

    assert [problem.field for problem in caught.value.problems] == [f"gls.{key}"]
    assert "marker" not in str(caught.value)


@pytest.mark.parametrize("most", [0, -1])
def test_a_shop_limit_no_shop_fits_is_refused_at_once(most: int) -> None:
    with pytest.raises(ValueError, match="max_shop_bytes must be at least 1"):
        ClientDefaults(max_shop_bytes=most)


# --- spellings ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("express", "area", "expected"),
    [
        pytest.param({"CourierParcelNumber": "DATA"}, {"Kurier1D": "AREA"}, "DATA", id="ExpressData wins under its other name"),
        pytest.param({"Kurier1D": ""}, {"CourierParcelNumber": "AREA"}, "AREA", id="an empty value is a gap"),
        pytest.param({"Kurier1D": "", "CourierParcelNumber": "DATA"}, {}, "DATA", id="an empty name does not hide the other"),
        pytest.param({"KURIER1D": "DATA"}, {"courierparcelnumber": "AREA"}, "DATA", id="another letter case"),
    ],
)
def test_the_express_number_is_the_first_one_that_is_set(express: dict[str, str], area: dict[str, str], expected: str) -> None:
    parcel = ParcelData.model_validate({"TrackID": "ABCD1234", "ExpressData": express, "ExpressArea": area})

    assert parcel.express.barcode_1d == expected


def test_a_known_value_in_another_letter_case_is_the_known_one() -> None:
    answered = Cancellation.model_validate({"TrackID": "ABCD1234", "result": "cancelled"})
    unknown = Cancellation.model_validate({"TrackID": "ABCD1234", "result": "Parked"})

    assert answered.result == "CANCELLED"
    assert unknown.result == "Parked"


def test_a_service_name_is_sent_as_gls_spells_it() -> None:
    assert NamedService(name="Service_FlexDelivery").wire() == {"Service": {"ServiceName": "service_flexdelivery"}}


class _Measured(float):
    """A number of another library, whose representation is no plain number."""

    def __repr__(self) -> str:
        return f"Measured({float(self)})"

    def __round__(self, ndigits: Any = None) -> Any:
        return _Measured(super().__round__(ndigits))


def test_a_float_of_another_library_is_a_plain_number() -> None:
    value: Any = _Measured(2.5)

    assert plain_number(value) == "2.5"
