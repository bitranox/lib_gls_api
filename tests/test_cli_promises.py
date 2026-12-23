"""What docs/cli.md promises about exit codes, existing files and the health check."""

from __future__ import annotations

import base64
import json
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import FakeServer, Reply, answer, make_settings, refusal, running_server

from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

PDF = b"%PDF-1.4 proof"
PROOF = {"PODItem": {"TrackID": "ABCD1234", "ImageData": base64.b64encode(PDF).decode()}}
POD = ("pod", "--track-id", "ABCD1234", "--out")
COUNTRY = ("parcelshops", "country", "AT", "--out")
NOTHING: dict[str, object] = {}


def _run(server: FakeServer, *argv: str, **settings: Any) -> int:
    found = make_settings(server, http={"max_retries": 0}, **settings)
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: found))


def _data(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    return json.loads(capsys.readouterr().out)


def test_validate_answers_no_when_gls_lists_an_issue_of_a_valid_shipment(tmp_path: Path) -> None:
    address = {"name1": "Example", "street": "Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"shipment": {"consignee": {"address": address}, "parcels": [{"weight": "1"}], "references": ["A"]}}), encoding="utf-8")
    with running_server([answer({"success": True, "validationResult": {"Issues": [{"Rule": "ADDRESS_CITY_MANDATORY"}]}})]) as server:
        assert _run(server, "validate", str(request)) == 1


@pytest.mark.parametrize(
    ("argv", "reply"),
    [
        pytest.param(("track", "--track-id", "ABCD1234"), refusal("REFERENCED_OBJECT_NOT_FOUND"), id="track"),
        pytest.param(("allowed-services", "--from", "AT:1010", "--to", "DE:10115"), answer({"AllowedServices": []}), id="allowed-services"),
        pytest.param((*POD, "unused.pdf"), refusal("WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION"), id="pod-not-delivered"),
    ],
)
def test_nothing_found_is_a_no(argv: tuple[str, ...], reply: Reply, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([reply]) as server:
        assert _run(server, *argv, "--json") == 1

    assert _data(capsys)["ok"] is True


def test_a_country_without_a_shop_is_a_no(tmp_path: Path) -> None:
    with running_server([answer({"ParcelShop": []})]) as server:
        assert _run(server, *COUNTRY, str(tmp_path / "shops.jsonl")) == 1


@pytest.mark.parametrize("command", [POD, COUNTRY], ids=["pod", "country"])
def test_an_existing_file_is_kept_and_nothing_is_asked(command: tuple[str, ...], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "kept"
    target.write_bytes(b"old")
    with running_server([answer({**PROOF, "ParcelShop": ()})]) as server:
        assert _run(server, *command, str(target), "--json") == 2

    assert (server.requests, target.read_bytes()) == ([], b"old")
    # Only a usage error needs no outcome to say that nothing was sent.
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["type"] == "UsageError" or error["outcome"] == "not_sent"


def test_pod_replaces_a_file_when_told_to(tmp_path: Path) -> None:
    target = tmp_path / "pod.pdf"
    target.write_bytes(b"old")
    with running_server([answer(PROOF)]) as server:
        assert _run(server, *POD, str(target), "--overwrite") == 0

    assert target.read_bytes() == PDF


@pytest.mark.parametrize(("size", "said"), [(8 * 1024 * 1024, "Input should be"), (8 * 1024 * 1024 + 1, "is larger than 8388608 bytes")])
def test_a_request_file_may_have_8_mebibytes(size: int, said: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    request = tmp_path / "request.json"
    request.write_bytes(b"[]".ljust(size))
    with running_server([]) as server:
        assert _run(server, "validate", str(request), "--json") == 2

    assert server.requests == []
    assert said in _data(capsys)["error"]["message"]


def test_cancel_tells_of_the_first_of_several_failures(capsys: pytest.CaptureFixture[str]) -> None:
    replies = [refusal("REFERENCED_OBJECT_NOT_FOUND"), refusal("WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION")]
    with running_server(replies) as server:
        assert _run(server, "cancel", "ABCD1234", "ABCD1235", "--json") == 2

    found = _data(capsys)
    assert "REFERENCED_OBJECT_NOT_FOUND" in found["error"]["message"]
    assert "WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION" not in found["error"]["message"]
    assert [item["track_id"] for item in found["data"]["failed"]] == ["ABCD1234", "ABCD1235"]


def test_health_fails_when_the_login_may_not_use_the_contact() -> None:
    with running_server([refusal("ACCESS_TO_SHIPPER_DENIED", status=403)]) as server:
        assert _run(server, "health") == 2


def test_health_shows_the_code_of_a_refusal_that_proves_the_login(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([refusal("REFERENCED_OBJECT_NOT_FOUND")]) as server:
        assert _run(server, "health", "--json") == 0

    assert _data(capsys)["data"] == {"reached": True, "refusal_code": "REFERENCED_OBJECT_NOT_FOUND"}


def test_health_warns_when_the_answer_cannot_be_read(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([Reply(body=b"<html>")]) as server:
        assert _run(server, "health") == 0

    assert capsys.readouterr().err == "warning: GLS answered, but the answer cannot be read\n"


@pytest.mark.parametrize(("status", "said"), [(404, "there is no version page"), (500, "the version page cannot be read")])
def test_health_skips_a_version_page_that_fails(status: int, said: str, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer(NOTHING), refusal(None, status=status)]) as server:
        assert _run(server, "health", "--json", info_path="/info") == 0

    shown = capsys.readouterr()
    assert json.loads(shown.out)["skipped"] == ["info"]
    assert said in shown.err


def test_health_asks_for_the_parcels_of_tomorrow() -> None:
    def tomorrow() -> date:
        return datetime.now(tz=UTC).astimezone().date() + timedelta(days=1)

    before = tomorrow()
    with running_server([answer(NOTHING)]) as server:
        assert _run(server, "health") == 0
    after = tomorrow()

    asked = {server.requests[0].json["DateFrom"], server.requests[0].json["DateTo"]}
    # Midnight may pass in between.
    assert asked in ({before.isoformat()}, {after.isoformat()})
