"""What the command line says and refuses, so that nobody acts on a wrong reading of it."""

from __future__ import annotations

import base64
import json
import sys
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import FakeServer, answer, make_settings, running_server

from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

LABEL = {"Data": base64.b64encode(b"%PDF-1.7").decode(), "LabelFormat": "PDF"}


def _run(server: FakeServer, *argv: str) -> int:
    settings = make_settings(server)
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: settings))


def _created(*tracks: str, labels: int) -> dict[str, Any]:
    return {"CreatedShipment": {"ParcelData": [{"TrackID": track} for track in tracks], "PrintData": [LABEL] * labels}}


def _ship(folder: Path, reply: dict[str, Any], *options: str, parcels: int = 2) -> int:
    address = {"name1": "Erika Example", "street": "Sample Street", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    shipment = {"consignee": {"address": address}, "parcels": [{"weight": "2"}] * parcels, "references": ["ORDER-1"]}
    request = folder / "request.json"
    request.write_text(json.dumps({"shipment": shipment}), encoding="utf-8")
    with running_server([answer(reply)]) as server:
        return _run(server, "ship", str(request), "--out", str(folder / "labels"), *options)


def test_labels_of_an_earlier_run_beside_the_new_ones_are_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    labels = tmp_path / "labels"
    labels.mkdir()
    for name in ("order-1.pdf", "order-2.pdf", "order-3.pdf", "order-x.pdf", "other-3.pdf"):
        (labels / name).write_bytes(b"old")

    assert _ship(tmp_path, _created("AAAA0001", "BBBB0002", labels=2), "--stem", "order", "--overwrite") == 0

    said = capsys.readouterr().err
    assert "order-3.pdf" in said
    assert [name for name in ("order-1.pdf", "order-2.pdf", "order-x.pdf", "other-3.pdf") if name in said] == []
    assert (labels / "order-3.pdf").read_bytes() == b"old"


def test_a_track_id_that_is_none_is_not_put_into_a_command_to_copy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _ship(tmp_path, _created("$(touch pwned);x", labels=0), parcels=1) == 0
    said = capsys.readouterr().err
    assert "GLS sent no label" in said
    assert "--track-id $(" not in said


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(("pickup", "--date", "2030-01-02", "--parcels", "1_0"), id="parcels-underscore"),
        pytest.param(("pickup", "--date", "2030-01-02", "--parcels", "\u0665"), id="parcels-arabic-digit"),
        pytest.param(("parcelshops", "near", "--latitude", "4_8.2", "--longitude", "16"), id="latitude"),
        pytest.param(("parcelshops", "near", "--latitude", "48", "--longitude", "nan"), id="longitude-nan"),
        pytest.param(("parcelshops", "near", "--latitude", "48", "--longitude", "16", "--max", "1_0"), id="max"),
        pytest.param(("parcelshops", "near", "--latitude", "48", "--longitude", "16", "--distance", " 5"), id="distance"),
    ],
)
def test_a_number_is_read_only_when_it_is_written_plainly(argv: tuple[str, ...], capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({})]) as server:
        assert _run(server, *argv, "--json") == 2
        assert server.requests == []
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "UsageError"


def test_plain_numbers_are_read(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"ParcelShop": []})]) as server:
        assert _run(server, "parcelshops", "near", "--latitude", "-48.25", "--longitude", "16", "--max", "7") == 1, capsys.readouterr().err
        assert "-48.25" in json.dumps(server.requests[0].json)


@pytest.mark.parametrize(("given", "sent"), [("+16.37", 16.37), ("16.", 16.0), (".5", 0.5), ("1e1", 10.0), ("16.3712345678901234567", 16.3712345679)])
def test_a_coordinate_may_be_written_as_python_reads_it(given: str, sent: float) -> None:
    with running_server([answer({"ParcelShop": []})]) as server:
        assert _run(server, "parcelshops", "near", "--latitude", "48", "--longitude", given, "--max", "+7") == 1
        assert str(sent) in json.dumps(server.requests[0].json)


@pytest.mark.skipif(sys.platform == "win32", reason="making a link needs a privilege there")
@pytest.mark.parametrize("command", [("parcelshops", "country", "AT"), ("pod", "--track-id", "ABCD1234")], ids=["country", "pod"])
def test_a_link_to_nowhere_is_a_file_that_exists_before_gls_is_asked(command: tuple[str, ...], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "shops.jsonl"
    target.symlink_to(tmp_path / "gone")
    with running_server([answer({"ParcelShop": []})]) as server:
        assert _run(server, *command, "--out", str(target)) == 2
        assert server.requests == []
    assert "the file exists" in capsys.readouterr().err


def test_a_shop_id_that_is_none_is_refused_in_words(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({})]) as server:
        assert _run(server, "parcelshops", "get", "../x") == 2
    assert "must be 1 to 50 letters, digits, - or _" in capsys.readouterr().err
