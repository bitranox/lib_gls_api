"""The command line is the only holder of the label bytes, so it keeps each file it could save and names what is missing."""

from __future__ import annotations

import base64
import json
import shutil
import sys
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest
from fake_gls import Behaviour, Recorded, answer, make_settings, running_server

from lib_gls_api import CreatedShipment, save_labels
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment
from lib_gls_api.commands.labels import Expected, LabelsNotSavedError, LabelTarget

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

TRACKS = ("AAAA0001", "BBBB0002", "CCCC0003")
SMALL = b"%PDF-1.7 small"
BIG = b"%PDF-1.7 " + b"x" * 300_000


def _created(*files: bytes, tracks: tuple[str, ...] = TRACKS) -> dict[str, Any]:
    printed = [{"Data": base64.b64encode(data).decode(), "LabelFormat": "PDF"} for data in files]
    return {"CreatedShipment": {"ParcelData": [{"TrackID": track} for track in tracks], "PrintData": printed}}


def _request(folder: Path) -> str:
    address = {"name1": "Erika Example", "street": "Sample Street", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    shipment = {"consignee": {"address": address}, "parcels": [{"weight": "2"}] * 3, "references": ["ORDER-1"]}
    path = folder / "request.json"
    path.write_text(json.dumps({"shipment": shipment}), encoding="utf-8")
    return str(path)


def _ship(tmp_path: Path, reply: Behaviour, *options: str) -> int:
    with running_server([reply]) as server:
        settings = make_settings(server)
        argv = ["ship", _request(tmp_path), "--out", str(tmp_path / "labels"), "--json", *options]
        return main(argv, environment=CliEnvironment(load=lambda _profile: settings))


def _taken(tmp_path: Path, name: str) -> None:
    """Put a folder where a label should go: neither a new file nor a replaced one can be made there."""
    (tmp_path / "labels" / name).mkdir(parents=True)


@pytest.mark.parametrize("options", [(), ("--overwrite",)], ids=["new files", "overwrite"])
def test_the_labels_that_were_saved_stay_and_the_others_are_named(options: tuple[str, ...], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _taken(tmp_path, "AAAA0001-2.pdf")
    if options:
        (tmp_path / "labels" / "AAAA0001-1.pdf").write_bytes(b"old")

    assert _ship(tmp_path, answer(_created(SMALL, SMALL, SMALL)), *options) == 2

    found = json.loads(capsys.readouterr().out)
    saved = [tmp_path / "labels" / f"AAAA0001-{number}.pdf" for number in (1, 3)]
    assert found["data"]["files"] == [str(path) for path in saved]
    assert [path.read_bytes() for path in saved] == [SMALL, SMALL]
    message = found["error"]["message"]
    assert (found["error"]["outcome"], "1 of 3 label files" in message) == ("completed", True)
    assert "reprint --track-id BBBB0002" in message
    assert "AAAA0001 " not in message
    assert "CCCC0003" not in message


def test_when_files_and_parcels_differ_in_number_every_parcel_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _taken(tmp_path, "AAAA0001-2.pdf")

    assert _ship(tmp_path, answer(_created(SMALL, SMALL))) == 2

    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert [track for track in TRACKS if f"reprint --track-id {track}" in message] == list(TRACKS)
    assert "look at the saved files first" in message


def test_a_file_that_cannot_be_read_leaves_the_places_unknown(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _taken(tmp_path, "AAAA0001-2.pdf")
    created = _created(SMALL, SMALL, SMALL, SMALL)
    created["CreatedShipment"]["PrintData"][0]["Data"] = "?"  # three files for three parcels are left, but not one for each

    assert _ship(tmp_path, answer(created)) == 2

    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert [track for track in TRACKS if f"reprint --track-id {track}" in message] == list(TRACKS)
    assert "1 label file(s) from GLS cannot be read" in message


def test_when_no_label_was_saved_every_parcel_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reply = answer(_created(SMALL, SMALL, SMALL))

    def folder_goes_away(_: Recorded) -> Behaviour:
        shutil.rmtree(tmp_path / "labels")
        (tmp_path / "labels").write_bytes(b"")
        return reply

    with running_server(folder_goes_away) as server:
        settings = make_settings(server)
        argv = ["ship", _request(tmp_path), "--out", str(tmp_path / "labels"), "--json"]
        assert main(argv, environment=CliEnvironment(load=lambda _profile: settings)) == 2

    found = json.loads(capsys.readouterr().out)
    assert [track for track in TRACKS if f"reprint --track-id {track}" in found["error"]["message"]] == list(TRACKS)
    assert (found["data"]["files"], [item["track_id"] for item in found["data"]["parcels"]]) == ([], list(TRACKS))


def test_any_failure_after_the_answer_still_names_the_parcels_and_the_saved_files(tmp_path: Path) -> None:
    good = CreatedShipment.model_validate(_created(SMALL, tracks=("AAAA0001",))["CreatedShipment"])
    odd = CreatedShipment.model_construct(parcels=good.parcels, documents=good.documents, unreadable_parcels=object())
    target = LabelTarget(str(tmp_path), stem=None, overwrite=False, operation="ship")

    with pytest.raises(LabelsNotSavedError) as caught:
        target.keep(lambda: odd, expected=Expected())

    assert caught.value.outcome == "completed"
    assert caught.value.data == {"track_ids": ["AAAA0001"], "files": [str(tmp_path / "AAAA0001-1.pdf")]}


@contextmanager
def _files_no_longer_than(size: int) -> Generator[None]:
    """Let a write past ``size`` bytes fail, as on a full disk."""
    assert sys.platform != "win32"
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


@pytest.mark.os_posix
def test_a_disk_that_fills_up_costs_only_the_labels_that_do_not_fit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with _files_no_longer_than(100_000):
        assert _ship(tmp_path, answer(_created(SMALL, SMALL, BIG))) == 2

    found = json.loads(capsys.readouterr().out)
    assert sorted(path.name for path in (tmp_path / "labels").iterdir()) == ["AAAA0001-1.pdf", "AAAA0001-2.pdf"]
    assert len(found["data"]["files"]) == 2
    assert "reprint --track-id CCCC0003" in found["error"]["message"]


@pytest.mark.os_posix
def test_the_library_still_saves_all_or_nothing(tmp_path: Path) -> None:
    created = CreatedShipment.model_validate(_created(SMALL, SMALL, BIG)["CreatedShipment"])
    with _files_no_longer_than(100_000), pytest.raises(OSError, match="too large"):
        save_labels(created, tmp_path)

    assert list(tmp_path.iterdir()) == []
