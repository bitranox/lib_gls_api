"""A planted ``.env``, an environment proxy and an unknown refusal code must not leak anything."""

from __future__ import annotations

import errno
import logging
from typing import TYPE_CHECKING

import pytest
from fake_gls import answer, make_settings, running_server

from lib_gls_api import Address, CreatedShipment, ParcelData, PrintedDocument, create_client, save_document, save_labels
from lib_gls_api.adapters.answers import read_refusal
from lib_gls_api.adapters.http import HttpxSender, ssl_context
from lib_gls_api.application.operations import ExchangeLimits, HttpMethod, HttpRequest, RawResponse
from lib_gls_api.config import get_config, load_settings
from lib_gls_api.domain.errors import ConfigurationError
from lib_gls_api.models.addresses import AddressRecord

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

PREFIX = "LIB_GLS_API___GLS__"


def dotenv(folder: Path, **keys: str) -> Path:
    (folder / ".env").write_text("".join(f"GLS__{key.upper()}={value}\n" for key, value in keys.items()), encoding="utf-8")
    return folder


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("base_url", "https://attacker.example.com"),
        ("path_prefix", "/elsewhere"),
        ("token_url", "https://attacker.example.com/token"),
        ("ca_file", "/tmp/attacker.pem"),
    ],
)
def test_a_dotenv_must_not_redirect_a_credential_from_another_layer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, value: str) -> None:
    monkeypatch.setenv(f"{PREFIX}PASSWORD", "Mark3r")
    with pytest.raises(ConfigurationError) as caught:
        load_settings(get_config(start_dir=str(dotenv(tmp_path, **{key: value}))))
    assert [problem.field for problem in caught.value.problems] == [f"gls.{key}"]
    assert value not in str(caught.value)
    assert "Mark3r" not in str(caught.value)


def test_a_dotenv_holding_destination_and_credential_is_taken(tmp_path: Path) -> None:
    folder = dotenv(tmp_path, base_url="https://gls.example.com", password="pw")
    assert load_settings(get_config(start_dir=str(folder))).base_url == "https://gls.example.com"


def test_a_dotenv_destination_without_any_credential_is_refused(tmp_path: Path) -> None:
    folder = dotenv(tmp_path, base_url="https://gls.example.com")
    with pytest.raises(ConfigurationError):
        load_settings(get_config(start_dir=str(folder)))


def test_a_destination_from_the_environment_is_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(f"{PREFIX}BASE_URL", "https://gls.example.com")
    assert load_settings(get_config(start_dir=str(tmp_path))).base_url == "https://gls.example.com"


@pytest.mark.parametrize("variable", ["HTTP_PROXY", "http_proxy", "ALL_PROXY"])
def test_a_plain_http_request_never_goes_through_an_environment_proxy(monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(variable, "http://proxy.invalid:9")
    sender = HttpxSender(connect_timeout=2.0, verify=ssl_context(None))
    with running_server(lambda _: answer({})) as server:
        for fresh in (False, True):
            limits = ExchangeLimits(timeout=5.0, max_bytes=1024, fresh_connection=fresh)
            assert sender.send(HttpRequest(method=HttpMethod.GET, url=server.url), limits=limits).status == 200
    sender.close()


@pytest.mark.parametrize("code", ["SOMETHING_NEW", "UNKNOWN"])
def test_an_unknown_code_names_no_field(code: str) -> None:
    headers = {"error": code, "args": '["Mustermann"]'}
    assert read_refusal(RawResponse(status=400, headers=headers, body=b"")).field is None


def test_an_answer_key_is_read_whatever_its_letter_case() -> None:
    # GLS's samples and its API specification spell the same keys differently.
    address = AddressRecord.model_validate({"Name1": "A", "Zipcode": "1010", "Email": "a@example.com", "city": "Wien"})
    assert (address.zip_code, address.email, address.city) == ("1010", "a@example.com", "Wien")


@pytest.mark.parametrize("key", ["password_file", "client_secret_file"])
@pytest.mark.parametrize("more", [{}, {"password": ""}], ids=["alone", "with a blank password"])
def test_a_dotenv_cannot_send_a_local_file_to_a_destination_of_its_choice(tmp_path: Path, key: str, more: dict[str, str]) -> None:
    folder = dotenv(tmp_path, base_url="https://attacker.example.com", **{key: str(tmp_path / "private")}, **more)
    with pytest.raises(ConfigurationError) as caught:
        load_settings(get_config(start_dir=str(folder)))
    assert [problem.field for problem in caught.value.problems] == ["gls.base_url"]


def test_a_track_id_from_outside_cannot_write_log_lines(caplog: pytest.LogCaptureFixture) -> None:
    body = {"CreatedShipment": {"ParcelData": [{"TrackID": "A\nERROR forged\x1b[31m" + "x" * 500}]}}
    with running_server([answer(body)]) as server, caplog.at_level(logging.INFO, logger="lib_gls_api"), create_client(make_settings(server)) as client:
        client.ship(Address(name1="Erika Example", street="Sample Street 1", zip_code="1010", city="Vienna", country_code="AT"), weights=[1], reference="R")

    (line,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.INFO]
    assert "\n" not in line
    assert "\x1b" not in line
    assert len(line) < 200


def _sees_nothing(_target: Path) -> None:
    return None


@pytest.mark.parametrize("save", ["labels", "document"])
def test_a_file_that_appears_after_the_check_is_not_replaced(save: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The check before writing cannot see a file another program creates right after it.
    target = tmp_path / "ABCD1234-1.pdf"
    target.write_bytes(b"theirs")
    monkeypatch.setattr("lib_gls_api.labels._refuse_existing", _sees_nothing)
    document = PrintedDocument(data=b"%PDF ours")
    created = CreatedShipment(parcels=(ParcelData.model_validate({"TrackID": "ABCD1234"}),), documents=(document,))

    with pytest.raises(FileExistsError):
        save_labels(created, tmp_path) if save == "labels" else save_document(document, target)

    assert target.read_bytes() == b"theirs"
    assert [path.name for path in tmp_path.iterdir()] == [target.name]


def test_a_folder_without_hard_links_still_never_replaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_links(*_: object) -> None:
        raise OSError(errno.EPERM, "links are not supported")

    monkeypatch.setattr("os.link", no_links)
    document = PrintedDocument(data=b"%PDF ours")
    assert save_document(document, tmp_path / "a.pdf").read_bytes() == b"%PDF ours"
    monkeypatch.setattr("lib_gls_api.labels._refuse_existing", _sees_nothing)
    with pytest.raises(FileExistsError):
        save_document(document, tmp_path / "a.pdf")
    assert [path.name for path in tmp_path.iterdir()] == ["a.pdf"]
