"""What GLS carried out must reach the caller: odd bytes in an answer, a full disk, a stalled refusal."""

from __future__ import annotations

import base64
import errno
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fake_gls import PASSWORD, PREFIX, Reply, Trickle, answer, make_settings, refusal, running_server

from lib_gls_api import create_client
from lib_gls_api.adapters.files import atomic_create, atomic_write
from lib_gls_api.domain.errors import ApiError, ServerError
from lib_gls_api.models._base import AnswerFormatError, parse_answer

HOLDS_TRACK_ID = b'{"TrackID": "ABCD1234", "result": "CANCELLED", "name": "%s"}'
CREATED = {
    "CreatedShipment": {
        "ParcelData": [{"TrackID": "ABCD1234"}],
        "PrintData": [{"Data": base64.b64encode(b"%PDF-1.4").decode(), "LabelFormat": "PDF"}],
    }
}
REQUEST = {
    "shipment": {
        "consignee": {"address": {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}},
        "parcels": [{"weight": "2.5"}],
        "references": ["ORDER-1"],
    }
}


@pytest.mark.os_agnostic
@pytest.mark.parametrize(
    ("raw", "text"),
    [
        pytest.param(b"M\xfcller", "M\ufffdller", id="latin-1"),
        pytest.param(rb"a\ud83db", "a\ufffdb", id="lone-high-surrogate"),
        pytest.param(rb"a\uDE00b", "a\ufffdb", id="lone-low-surrogate"),
        pytest.param(rb"\ud83d\ude00 \ud83d", "\U0001f600 \ufffd", id="a-pair-is-kept"),
        pytest.param(rb"\\ud83d \ud83d", "\\ud83d \ufffd", id="an-escaped-backslash-is-kept"),
    ],
)
def test_an_undecodable_character_costs_only_itself(raw: bytes, text: str) -> None:
    assert parse_answer(HOLDS_TRACK_ID % raw) == {"TrackID": "ABCD1234", "result": "CANCELLED", "name": text}


@pytest.mark.os_agnostic
def test_a_byte_order_mark_is_skipped() -> None:
    assert parse_answer(b'\xef\xbb\xbf{"a": 1}') == {"a": 1}


@pytest.mark.os_agnostic
@pytest.mark.parametrize("body", [b"", b"{", b'{"a": NaN}', b"\xef\xbb\xbf", b'{"a": "\xfc"', b"<html>\xfc</html>"])
def test_what_is_no_json_stays_unreadable(body: bytes) -> None:
    with pytest.raises(AnswerFormatError):
        parse_answer(body)


@pytest.mark.os_agnostic
def test_a_cancellation_with_an_odd_byte_is_read() -> None:
    with running_server([Reply(body=HOLDS_TRACK_ID % b"\xfc")]) as server:
        found = server.owns(create_client(make_settings(server))).cancel_parcel("ABCD1234")
    assert found.track_id == "ABCD1234"


@pytest.mark.os_agnostic
def test_a_refusal_whose_body_stalls_keeps_its_status() -> None:
    stalled = Trickle(status=400, headers={"error": "INVALID_SHIPMENT_ID", "message": "refused"})
    with running_server([stalled]) as server:
        client = server.owns(create_client(make_settings(server, http={"request_timeout": 0.6})))
        with pytest.raises(ApiError) as caught:
            client.cancel_parcel("ABCD1234")
    assert (caught.value.status, caught.value.code) == (400, "INVALID_SHIPMENT_ID")


@pytest.mark.os_agnostic
def test_a_server_error_whose_body_stalls_keeps_its_status() -> None:
    # Asked once only: the caller has waited the full time already.
    with running_server([Trickle(status=503), answer({})]) as server:
        client = server.owns(create_client(make_settings(server, http={"request_timeout": 0.6})))
        with pytest.raises(ServerError) as caught:
            client.parcel_shop("AT-1")
        assert len(server.requests) == 1
    assert caught.value.status == 503


@pytest.mark.os_agnostic
def test_a_download_whose_refusal_stalls_is_asked_for_once() -> None:
    with running_server([Trickle(status=503), answer({"ParcelShop": []})]) as server:
        client = server.owns(create_client(make_settings(server, http={"shop_list_timeout": 0.6})))
        with pytest.raises(ServerError), client.open_parcel_shops("AT"):
            pytest.fail("the block must not run")
        assert len(server.requests) == 1


@pytest.mark.os_agnostic
@pytest.mark.parametrize("write", [atomic_write, atomic_create])
def test_a_file_is_on_the_disk_before_it_gets_its_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write: object) -> None:
    target = tmp_path / "label.pdf"
    synced: list[tuple[int, bool]] = []
    real = os.fsync

    def fsync(handle: int) -> None:
        synced.append((os.fstat(handle).st_size, target.exists()))
        real(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    assert callable(write)
    write(target, chunks=[b"label"])
    assert synced[0] == (5, False)
    assert target.read_bytes() == b"label"


@pytest.mark.os_agnostic
def test_a_copied_file_is_on_the_disk_before_its_source_is_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    synced: list[int] = []
    real = os.fsync

    def fsync(handle: int) -> None:
        synced.append(os.fstat(handle).st_size)
        real(handle)

    def no_links(_source: object, _target: object) -> None:
        raise PermissionError(errno.EPERM, "no links here")

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "link", no_links)
    atomic_create(tmp_path / "label.pdf", chunks=[b"label"])
    assert synced[:2] == [5, 5]


def _command(url: str, *argv: str, stdout: int, home: Path, stderr: int = subprocess.PIPE) -> subprocess.CompletedProcess[str]:
    key = "LIB_GLS_API___GLS__"
    settings = {"BASE_URL": url, "PATH_PREFIX": PREFIX, "AUTH": "basic", "USERNAME": "shop", "PASSWORD": PASSWORD, "CONTACT_ID": "1234567"}
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home), **{key + name: value for name, value in settings.items()}}
    argv = (sys.executable, "-m", "lib_gls_api", *argv)
    return subprocess.run(argv, stdout=stdout, stderr=stderr, encoding="utf-8", env=env, cwd=home, timeout=60, check=False)  # noqa: S603 - this package's own command line


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs a device that is always full")
@pytest.mark.os_posix
@pytest.mark.parametrize("as_json", [True, False])
def test_a_shipment_is_named_when_its_result_cannot_be_written(tmp_path: Path, as_json: bool) -> None:
    request = tmp_path / "request.json"
    request.write_text(json.dumps(REQUEST), encoding="utf-8")
    argv = ["ship", str(request), "--out", str(tmp_path / "labels"), *(["--json"] if as_json else [])]
    full = os.open("/dev/full", os.O_WRONLY)
    try:
        with running_server([answer(CREATED)]) as server:
            done = _command(server.url, *argv, stdout=full, home=tmp_path)
    finally:
        os.close(full)
    assert done.returncode == 2, done.stderr
    assert "do not repeat" in done.stderr
    assert "ABCD1234" in done.stderr
    assert "Traceback" not in done.stderr


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs a device that is always full")
@pytest.mark.os_posix
def test_a_warning_nobody_can_read_does_not_cost_the_result(tmp_path: Path) -> None:
    request = tmp_path / "request.json"
    request.write_text(json.dumps(REQUEST), encoding="utf-8")
    without_a_label = {"CreatedShipment": {key: value for key, value in CREATED["CreatedShipment"].items() if key != "PrintData"}}
    full = os.open("/dev/full", os.O_WRONLY)
    try:
        with running_server([answer(without_a_label), answer(without_a_label)]) as server:
            argv = ("ship", str(request), "--out", str(tmp_path / "labels"), "--json")
            heard = _command(server.url, *argv, stdout=subprocess.PIPE, home=tmp_path)
            unheard = _command(server.url, *argv, stdout=subprocess.PIPE, stderr=full, home=tmp_path)
    finally:
        os.close(full)
    assert "warning:" in heard.stderr
    assert (unheard.returncode, unheard.stdout) == (0, heard.stdout)
    assert "ABCD1234" in unheard.stdout


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="needs a device that is always full")
@pytest.mark.os_posix
def test_a_search_whose_result_cannot_be_written_is_an_error(tmp_path: Path) -> None:
    full = os.open("/dev/full", os.O_WRONLY)
    try:
        with running_server([refusal("REFERENCED_OBJECT_NOT_FOUND", status=404)]) as server:
            done = _command(server.url, "parcelshops", "get", "AT-1", "--json", stdout=full, home=tmp_path)
    finally:
        os.close(full)
    assert done.returncode == 2, done.stderr
    assert "cannot be written" in done.stderr
    assert "do not repeat" not in done.stderr
