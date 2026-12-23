"""The command line against a real HTTP server: envelope, exit codes, files and refusals."""

from __future__ import annotations

import base64
import json
from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
import rich_click as click
from fake_gls import PREFIX, FakeServer, Reply, answer, make_settings, refusal, running_server
from lib_layered_config import InvalidFormatError

from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliContext, CliEnvironment
from lib_gls_api.cli.runner import COMMAND, Result, client_of, run

if TYPE_CHECKING:
    from pathlib import Path

    from lib_gls_api.config import GlsSettings

pytestmark = pytest.mark.os_agnostic

PDF = b"%PDF-1.4 label"
CREATED = {
    "CreatedShipment": {
        "ParcelData": [{"TrackID": "ABCD1234", "ParcelNumber": "123456789012"}],
        "PrintData": [{"Data": base64.b64encode(PDF).decode(), "LabelFormat": "PDF"}],
    }
}
REQUEST: dict[str, Any] = {
    "shipment": {
        "consignee": {"address": {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}},
        "parcels": [{"weight": "2.5"}],
        "references": ["ORDER-1"],
    }
}


def _run(server: FakeServer, *argv: str, **settings: Any) -> int:
    found = make_settings(server, http={"max_retries": 0}, **settings)
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: found))


def _request(tmp_path: Path, content: object = REQUEST) -> str:
    path = tmp_path / "request.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return str(path)


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    out = capsys.readouterr().out
    assert out.isascii()
    return json.loads(out)


def test_ship_saves_the_label_and_keeps_its_bytes_out_of_the_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer(CREATED)]) as server:
        code = _run(server, "ship", _request(tmp_path), "--out", str(tmp_path / "labels"), "--json")

    found = _envelope(capsys)
    label = tmp_path / "labels" / "ABCD1234-1.pdf"
    assert (code, found["ok"], found["command"], found["skipped"]) == (0, True, "ship", [])
    assert label.read_bytes() == PDF
    assert found["data"]["files"] == [str(label)]
    assert found["data"]["parcels"][0]["track_id"] == "ABCD1234"
    assert base64.b64encode(PDF).decode() not in json.dumps(found)


def test_ship_refuses_a_taken_stem_before_any_request(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "order-1.pdf").write_bytes(b"old")
    with running_server([]) as server:
        code = _run(server, "ship", _request(tmp_path), "--out", str(tmp_path), "--stem", "order", "--json")

    assert (code, server.requests) == (2, [])
    assert _envelope(capsys)["error"]["outcome"] == "not_sent"


def test_a_label_that_cannot_be_saved_still_names_the_parcel(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "ABCD1234-1.pdf").write_bytes(b"old")
    with running_server([answer(CREATED)]) as server:
        code = _run(server, "ship", _request(tmp_path), "--out", str(tmp_path), "--json")

    found = _envelope(capsys)
    assert (code, found["ok"], found["error"]["outcome"]) == (2, False, "completed")
    assert found["data"]["parcels"][0]["track_id"] == "ABCD1234"


def test_a_lost_answer_says_not_to_repeat(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([refusal(None, status=500)]) as server:
        code = _run(server, "ship", _request(tmp_path), "--out", str(tmp_path), "--json")

    error = _envelope(capsys)["error"]
    assert (code, error["outcome"], error["references"], error["operation"], error["status"]) == (2, "unknown", ["ORDER-1"], "create_shipment", 500)


def test_a_request_file_with_a_wrong_field_is_named_and_not_repeated(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = {"shipment": REQUEST["shipment"] | {"surprise": "Erika-Marker"}}
    with running_server([]) as server:
        code = _run(server, "validate", _request(tmp_path, broken), "--json")

    error = _envelope(capsys)["error"]
    assert (code, server.requests) == (2, [])
    assert "surprise" in error["message"]
    assert "Erika-Marker" not in error["message"]


@pytest.mark.parametrize(("success", "issues", "code"), [(True, [], 0), (False, [{"Rule": "ADDRESS_CITY_MANDATORY"}], 1)])
def test_validate_answers_yes_or_no(success: bool, issues: list[object], code: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"success": success, "validationResult": {"Issues": issues}})]) as server:
        assert _run(server, "validate", _request(tmp_path), "--json") == code

    assert _envelope(capsys)["ok"] is True


@pytest.mark.parametrize(("result", "code"), [("CANCELLED", 0), ("SCANNED", 1)])
def test_cancel_answers_yes_or_no(result: str, code: int, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"TrackID": "ABCD1234", "result": result})]) as server:
        assert _run(server, "cancel", "ABCD1234") == code

    assert result in capsys.readouterr().out


@pytest.mark.parametrize(("held", "code"), [("12.00", 0), ("10", 1)])
def test_update_weight_says_whether_gls_took_it(held: str, code: int) -> None:
    with running_server([answer({"UpdatedWeight": held})]) as server:
        assert _run(server, "update-weight", "--track-id", "ABCD1234", "--weight", "12") == code


def test_allowed_services(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"AllowedServices": [{"ProductName": "PARCEL"}]})]) as server:
        assert _run(server, "allowed-services", "--from", "AT:1010", "--to", "DE:10115", "--json") == 0

    assert server.requests[0].json == {"Source": {"CountryCode": "AT", "ZIPCode": "1010"}, "Destination": {"CountryCode": "DE", "ZIPCode": "10115"}}
    assert _envelope(capsys)["data"]["products"] == ["PARCEL"]


def test_end_of_day_needs_a_yes(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([]) as server:
        assert _run(server, "end-of-day", "2027-01-04", "--json") == 2

    assert server.requests == []
    assert "--yes" in _envelope(capsys)["error"]["message"]


def test_pickup_sends_the_order(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"EstimatedPickUpDate": "2027-01-05"})]) as server:
        assert _run(server, "pickup", "--date", "2027-01-04", "--parcels", "2", "--json") == 0

    assert server.requests[0].json["NumberOfParcels"] == 2
    assert _envelope(capsys)["data"] == {"pickup_date": "2027-01-05"}


def test_reprint_saves_the_new_label(tmp_path: Path) -> None:
    with running_server([answer(CREATED)]) as server:
        assert _run(server, "reprint", "--track-id", "ABCD1234", "--out", str(tmp_path), "--format", "PNG") == 0

    assert server.requests[0].json["PrintingOptions"] == {"ReturnLabels": {"TemplateSet": "NONE", "LabelFormat": "PNG"}}
    assert (tmp_path / "ABCD1234-1.pdf").read_bytes() == PDF


def test_track_one_parcel_or_a_range_of_days(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"UnitDetail": {"TrackID": "ABCD1234"}}), answer({"UnitItems": []})]) as server:
        assert _run(server, "track", "--track-id", "ABCD1234", "--json") == 0
        assert _envelope(capsys)["data"]["track_id"] == "ABCD1234"
        assert _run(server, "track", "--from", "2027-01-01", "--to", "2027-01-04") == 1

    assert [sent.path for sent in server.requests] == [PREFIX + "/tracking/parceldetails", PREFIX + "/tracking/parcels"]


def test_track_with_only_one_day_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([]) as server:
        assert _run(server, "track", "--from", "2027-01-01", "--json") == 2

    assert server.requests == []
    assert _envelope(capsys)["ok"] is False


def test_pod_writes_the_file_or_answers_no(tmp_path: Path) -> None:
    proof = {"PODItem": {"TrackID": "ABCD1234", "ImageData": base64.b64encode(PDF).decode()}}
    target = tmp_path / "pod.pdf"
    with running_server([answer(proof), refusal("NO_POD_IMAGE_FOUND")]) as server:
        assert _run(server, "pod", "--track-id", "ABCD1234", "--out", str(target)) == 0
        assert _run(server, "pod", "--track-id", "ABCD1234", "--out", str(tmp_path / "other.pdf")) == 1

    assert target.read_bytes() == PDF
    assert not (tmp_path / "other.pdf").exists()


def test_the_shops_of_a_country_go_into_a_file_line_by_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "shops.jsonl"
    with running_server([answer({"ParcelShop": [{"ParcelShopID": "040-1"}, {"ParcelShopID": "040-2"}]})]) as server:
        assert _run(server, "parcelshops", "country", "AT", "--out", str(target), "--json") == 0

    assert [json.loads(line)["shop_id"] for line in target.read_text(encoding="utf-8").splitlines()] == ["040-1", "040-2"]
    assert _envelope(capsys)["data"] == {"shops": 2, "file": str(target)}


def test_a_broken_shop_list_leaves_the_old_file(tmp_path: Path) -> None:
    target = tmp_path / "shops.jsonl"
    target.write_text("old", encoding="utf-8")
    with running_server([Reply(body=b'{"ParcelShop": [{"ParcelShopID": "040-1"}, {')]) as server:
        assert _run(server, "parcelshops", "country", "AT", "--out", str(target), "--overwrite") == 2

    assert target.read_text(encoding="utf-8") == "old"
    assert [path.name for path in tmp_path.iterdir()] == ["shops.jsonl"]


def test_shops_near_a_point_and_one_shop_that_is_not_there(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"ParcelShop": [{"ParcelShopID": "040-1"}]}), refusal("REFERENCED_OBJECT_NOT_FOUND")]) as server:
        assert _run(server, "parcelshops", "near", "--latitude", "48.2", "--longitude", "16.37", "--max", "3", "--json") == 0
        assert _envelope(capsys)["data"][0]["shop_id"] == "040-1"
        assert _run(server, "parcelshops", "get", "040-9") == 1

    assert server.requests[0].json == {"Latitude": "48.2", "Longitude": "16.37", "Distance": "30", "MaxNumberOfShops": "3"}


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (answer({}), 0),
        (refusal("REFERENCED_OBJECT_NOT_FOUND"), 0),
        (refusal(None, status=401), 2),
        (refusal("INVALID_FIELD_VALUE", status=401), 2),
        (refusal("SOMETHING_NEW", status=401), 2),
        (refusal(None, status=404), 2),
    ],
    ids=["answered", "refused by the backend", "wrong login", "wrong login with a code", "wrong login with a new code", "wrong path"],
)
def test_health_passes_only_when_an_authenticated_backend_answered(reply: Reply, code: int) -> None:
    with running_server([reply]) as server:
        assert _run(server, "health") == code


@pytest.mark.parametrize("day", ["0", "86400", "1766448000", "2027-01-04T00:00:00", "2027-01-04T00:00:00Z", " 2027-01-04", "2027-1-4", "2027-02-30"])
@pytest.mark.parametrize(
    "argv",
    [
        ("end-of-day", "DAY", "--yes"),
        ("track", "--from", "DAY", "--to", "DAY"),
        ("reprint", "--track-id", "ABCD1234", "--out", "OUT", "--created-on", "DAY"),
        ("pickup", "--date", "DAY", "--parcels", "1"),
    ],
    ids=["end-of-day", "track", "reprint", "pickup"],
)
def test_a_day_is_a_date_and_nothing_else(argv: tuple[str, ...], day: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({})]) as server:
        assert _run(server, *(part.replace("DAY", day).replace("OUT", str(tmp_path)) for part in argv), "--json") == 2

    assert server.requests == []
    message = _envelope(capsys)["error"]["message"]
    if (argv[0], day) == ("pickup", "2027-02-30"):  # a pickup says what Python says of 30 February, and that differs by version
        with pytest.raises(ValueError, match="day") as no_such_day:
            date.fromisoformat(day)
        assert str(no_such_day.value) in message
    else:
        assert "must be a date" in message
        assert "YYYY-MM-DD" in message


@pytest.mark.parametrize(
    ("argv", "reply"),
    [
        (("pod", "--track-id", "ABCD1234", "--out", "FILE/x.pdf"), {"PODItem": {"TrackID": "ABCD1234", "ImageData": "JVBERg=="}}),
        (("parcelshops", "country", "AT", "--out", "FILE/x.jsonl"), {"ParcelShop": [{"ParcelShopID": "040-1"}]}),
    ],
    ids=["pod", "country"],
)
def test_a_read_that_cannot_be_saved_has_no_outcome(argv: tuple[str, ...], reply: object, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "file").write_bytes(b"")
    with running_server([answer(reply)]) as server:
        assert _run(server, *(part.replace("FILE", str(tmp_path / "file")) for part in argv), "--json") == 2

    assert len(server.requests) == 1
    assert "outcome" not in _envelope(capsys)["error"]


@pytest.mark.parametrize(("changes", "outcome"), [(True, "unknown"), (False, None)])
def test_a_local_failure_after_the_client_was_opened(changes: bool, outcome: str | None, capsys: pytest.CaptureFixture[str]) -> None:
    @click.command("probe", **COMMAND)
    @click.pass_context
    def probe(ctx: click.Context) -> None:
        def work() -> Result:
            with client_of(ctx, changes=changes):
                raise OSError("the disk is full")

        run(ctx, work, as_json=True)

    with running_server([]) as server:
        found = make_settings(server)
        with pytest.raises(SystemExit) as caught:
            probe.main([], obj=CliContext(environment=CliEnvironment(load=lambda _profile: found)))

    assert caught.value.code == 2
    assert _envelope(capsys)["error"].get("outcome") == outcome


def test_health_shows_the_version_page(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({}), Reply(body=b"ShipIT 1.0\x1b[31m")]) as server:
        assert _run(server, "health", "--json", info_path="/info") == 0

    assert server.requests[1].path == "/info"
    assert _envelope(capsys)["data"]["info"] == "ShipIT 1.0?[31m"


def test_a_usage_error_uses_the_envelope(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([]) as server:
        assert _run(server, "pickup", "--json") == 2

    found = _envelope(capsys)
    assert (found["ok"], found["command"], found["error"]["type"]) == (False, "pickup", "UsageError")


def test_without_json_an_error_is_one_line_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([refusal("INVALID_FIELD_VALUE", "Shipment.Product", "x")]) as server:
        assert _run(server, "cancel", "ABCD1234") == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: cancel_parcel: ")
    assert "Traceback" not in captured.err


def test_a_failure_after_the_answer_never_reads_as_not_sent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "ABCD1234-1.pdf").mkdir()
    with running_server([answer(CREATED)]) as server:
        code = _run(server, "ship", _request(tmp_path), "--out", str(tmp_path), "--json")

    found = _envelope(capsys)
    assert (code, found["error"]["outcome"]) == (2, "completed")
    assert found["data"]["parcels"][0]["track_id"] == "ABCD1234"
    assert "reprint --track-id ABCD1234" in found["error"]["message"]


@pytest.mark.parametrize(
    ("argv", "field"),
    [
        (("end-of-day", "2027-13-01", "--yes"), "day"),
        (("allowed-services", "--from", "AUSTRIA-Marker:1010", "--to", "DE:10115"), "country_code"),
        (("track", "--from", "yesterday-Marker", "--to", "2027-01-04"), "day"),
        (("parcelshops", "near", "--latitude", "480", "--longitude", "16"), "latitude"),
    ],
)
def test_a_bad_value_names_the_field_and_is_not_repeated(argv: tuple[str, ...], field: str, capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([]) as server:
        assert _run(server, *argv, "--json") == 2

    error = _envelope(capsys)["error"]
    assert (server.requests, error["outcome"]) == ([], "not_sent")
    assert field in error["message"]
    assert "Marker" not in error["message"]
    assert "validation error" not in error["message"]


def test_tracking_accepts_days_in_the_past() -> None:
    with running_server([answer({"UnitItems": []})]) as server:
        assert _run(server, "track", "--from", "2020-01-01", "--to", "2020-01-02") == 1


def test_a_broken_config_file_is_an_error_not_a_no(capsys: pytest.CaptureFixture[str]) -> None:
    def broken(_profile: str | None) -> GlsSettings:
        raise InvalidFormatError("config.toml is not valid TOML")

    assert main(["health", "--json"], environment=CliEnvironment(load=broken)) == 2

    error = _envelope(capsys)["error"]
    assert (error["outcome"], "config.toml" in error["message"]) == ("not_sent", True)


def test_shops_near_an_address(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"ParcelShop": [{"ParcelShopID": "040-1"}]})]) as server:
        assert _run(server, "parcelshops", "address", "--country", "AT", "--zip", "1010", "--max", "2", "--json") == 0

    assert _envelope(capsys)["data"][0]["shop_id"] == "040-1"
