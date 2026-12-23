"""An answer "not found" means that GLS looked and found nothing, and says that this proves little about a lost shipment."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from fake_gls import Behaviour, FakeServer, Hangup, Reply, answer, make_settings, refusal, running_server

from lib_gls_api import Address, OutcomeUnknownError, ParcelIdentifier, UnknownPathError, create_client
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

WEB_404 = Reply(status=404, body=b"<html>404 Not Found</html>")
NO_MATCH = refusal("INVALID_SHIPMENT_ID")
RANGE = ("track", "--from", "2027-01-01", "--to", "2027-01-04")
ONE = ("track", "--shipment-reference", "ORDER-1")
NOT_CLOSED = "end of day"


def _run(server: FakeServer, *argv: str) -> int:
    settings = make_settings(server, http={"max_retries": 0}, info_path="/info")
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: settings))


def test_a_404_without_a_gls_code_is_no_answer_about_a_parcel() -> None:
    with running_server([WEB_404]) as server, create_client(make_settings(server)) as gls, pytest.raises(UnknownPathError) as caught:
        gls.parcel_details(ParcelIdentifier(track_id="ABCD1234"))

    assert "base_url" in str(caught.value)
    assert "path_prefix" in str(caught.value)
    assert "html" not in str(caught.value)


def test_a_write_to_a_wrong_path_was_refused() -> None:
    with running_server([WEB_404]) as server, create_client(make_settings(server)) as gls, pytest.raises(UnknownPathError) as caught:
        gls.cancel_parcel("ABCD1234")

    assert caught.value.outcome == "refused"


def test_a_wrong_path_stops_the_cancellation_of_a_shipment() -> None:
    with running_server([WEB_404]) as server, create_client(make_settings(server)) as gls:
        done = gls.cancel_shipment(["ABCD1234", "WXYZ5678"])

    assert (len(server.requests), [item.tried for item in done.failed]) == (1, [True, False])


@pytest.mark.parametrize(
    "argv",
    [ONE, RANGE, ("pod", "--track-id", "ABCD1234", "--out", "OUT"), ("parcelshops", "get", "040-1"), ("health",)],
    ids=["track", "range", "pod", "shop", "health"],
)
def test_a_wrong_path_is_an_error_in_every_command(argv: tuple[str, ...], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([WEB_404]) as server:
        assert _run(server, *(str(tmp_path / "pod.pdf") if item == "OUT" else item for item in argv), "--json") == 2

    error = json.loads(capsys.readouterr().out)["error"]
    assert (error["type"], "path_prefix" in error["message"]) == ("UnknownPathError", True)


def test_a_missing_version_page_names_its_own_key(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({}), WEB_404]) as server:
        assert _run(server, "health") == 0

    err = capsys.readouterr().err
    assert "info_path" in err
    assert "path_prefix" not in err


@pytest.mark.parametrize(
    ("argv", "reply"),
    [(ONE, NO_MATCH), (RANGE, NO_MATCH), (RANGE, answer({"UnitItems": []}))],
    ids=["one parcel", "range refused", "range empty"],
)
def test_track_says_why_a_parcel_can_be_missing(argv: tuple[str, ...], reply: Behaviour, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([reply]) as server:
        assert _run(server, *argv, "--json") == 1

    captured = capsys.readouterr()
    assert json.loads(captured.out)["ok"] is True
    assert NOT_CLOSED in captured.err


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (NO_MATCH, NOT_CLOSED),
        (refusal("NO_POD_IMAGE_FOUND", status=404), "no proof of delivery"),
        (refusal("WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION"), "not delivered"),
    ],
    ids=["no parcel", "no picture", "under way"],
)
def test_pod_says_why_there_is_none(reply: Behaviour, why: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([reply]) as server:
        assert _run(server, "pod", "--track-id", "ABCD1234", "--out", str(tmp_path / "pod.pdf")) == 1

    assert why in capsys.readouterr().err


def test_a_lost_create_says_that_finding_nothing_proves_nothing() -> None:
    to = Address(name1="Erika Example", street="Sample Street", zip_code="1010", city="Vienna", country_code="AT")
    with running_server([Hangup(), Hangup()]) as server, create_client(make_settings(server)) as gls:
        with pytest.raises(OutcomeUnknownError, match="finding no parcel does not prove that there is none"):
            gls.ship(to, weights=["2"], reference="ORDER-1")
        with pytest.raises(OutcomeUnknownError) as cancelled:
            gls.cancel_parcel("ABCD1234")

    assert "finding no parcel" not in str(cancelled.value)
