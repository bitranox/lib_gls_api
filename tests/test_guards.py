"""Guards nobody sees until they are gone: TLS, label files, control characters, Ctrl-C (review TD6, TD7, TD8)."""

from __future__ import annotations

import base64
import errno
import io
import json
import os
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest
import rich_click as click
from fake_gls import PREFIX, FakeServer, Recorded, Silent, answer, make_settings, refusal, running_server
from loopback_tls import loopback_certificate

from lib_gls_api import ConfigurationError, CreatedShipment, NetworkError, Outcome, create_client, load_settings, save_document, save_labels
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment
from lib_gls_api.cli.runner import COMMAND, Result, run
from lib_gls_api.config import get_config
from lib_gls_api.models.created import ParcelData, PrintedDocument

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from lib_gls_api.config import GlsSettings

pytestmark = pytest.mark.os_agnostic

ENVIRONMENT = "LIB_GLS_API___GLS__"
#: A bell, a carriage return and a window title: click itself takes only colours out of a pipe.
CONTROL = "\x07\r\x1b]0;owned\x07"


def _run(server: FakeServer, *argv: str) -> int:
    found = make_settings(server, http={"max_retries": 0})
    return main(list(argv), environment=CliEnvironment(load=lambda _profile: found))


def _created(*data: bytes) -> CreatedShipment:
    parcel = ParcelData.model_validate({"TrackID": "ABCD1234"})
    return CreatedShipment(parcels=(parcel,), documents=tuple(PrintedDocument(data=item) for item in data))


# --- TLS ---------------------------------------------------------------------------------------


def test_only_a_trusted_certificate_gets_a_request(tmp_path: Path) -> None:
    context, trusted = loopback_certificate(tmp_path)
    with running_server(lambda _: answer({"TrackID": "ABCD1234", "result": "CANCELLED"}), tls=context) as server:
        with create_client(make_settings(server, http={"max_retries": 0})) as gls, pytest.raises(NetworkError) as caught:
            gls.cancel_parcel("ABCD1234")
        assert (caught.value.outcome, server.requests) == (Outcome.NOT_SENT, [])

        with create_client(make_settings(server, ca_file=str(trusted))) as gls:
            assert gls.cancel_parcel("ABCD1234").accepted
    assert len(server.requests) == 1


# --- label files -------------------------------------------------------------------------------

_ON_LINK: list[Callable[[], object]] = []


def _audit(event: str, _arguments: tuple[object, ...]) -> None:
    if event == "os.link" and _ON_LINK:
        _ON_LINK.pop()()


@pytest.fixture(scope="module")
def audited() -> None:
    sys.addaudithook(_audit)  # cannot be taken back; it does nothing while the list is empty


@pytest.mark.usefixtures("audited")
def test_a_second_label_that_is_taken_meanwhile_takes_the_first_one_back(tmp_path: Path) -> None:
    theirs = tmp_path / "ABCD1234-2.pdf"
    _ON_LINK.append(lambda: theirs.write_bytes(b"theirs"))

    with pytest.raises(FileExistsError):
        save_labels(_created(b"%PDF one", b"%PDF two"), tmp_path)

    assert _ON_LINK == []
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {theirs.name: b"theirs"}


@pytest.mark.usefixtures("audited")
@pytest.mark.parametrize("save", ["labels", "document"])
def test_a_file_that_appears_after_the_check_is_not_replaced(save: str, tmp_path: Path) -> None:
    theirs = tmp_path / "ABCD1234-1.pdf"
    _ON_LINK.append(lambda: theirs.write_bytes(b"theirs"))
    created = _created(b"%PDF ours")

    with pytest.raises(FileExistsError):
        save_labels(created, tmp_path) if save == "labels" else save_document(created.documents[0], theirs)

    assert _ON_LINK == []
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {theirs.name: b"theirs"}


@pytest.mark.os_posix
@pytest.mark.parametrize("overwrite", [False, True])
def test_a_label_is_readable_by_its_owner_only(overwrite: bool, tmp_path: Path) -> None:
    before = os.umask(0)
    try:
        created = _created(b"%PDF one")
        saved = [*save_labels(created, tmp_path, overwrite=overwrite), save_document(created.documents[0], tmp_path / "a", overwrite=overwrite)]
    finally:
        os.umask(before)

    assert [oct(path.stat().st_mode & 0o777) for path in saved] == ["0o600", "0o600"]


def _no_links(_source: object, _target: object) -> None:
    raise OSError(errno.EPERM, "links are not supported")


@pytest.mark.os_posix
def test_a_label_is_readable_by_its_owner_only_where_links_are_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("os.link", _no_links)
    before = os.umask(0)
    try:
        (saved,) = save_labels(_created(b"%PDF one"), tmp_path)
    finally:
        os.umask(before)

    assert oct(saved.stat().st_mode & 0o777) == "0o600"


def test_a_copy_that_fails_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_links_and_no_source(source: Path, target: object) -> None:
        source.unlink()  # the copy that follows cannot read it
        _no_links(source, target)

    monkeypatch.setattr("os.link", no_links_and_no_source)
    with pytest.raises(FileNotFoundError):
        save_labels(_created(b"%PDF one"), tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_a_long_track_id_gives_a_file_name_every_system_takes(tmp_path: Path) -> None:
    created = CreatedShipment(parcels=(ParcelData.model_validate({"TrackID": "A" * 240}),), documents=(PrintedDocument(data=b"%PDF"),))
    assert [path.name for path in save_labels(created, tmp_path)] == ["A" * 100 + "-1.pdf"]


@pytest.mark.os_posix
@pytest.mark.parametrize("command", ["ship", "reprint"])
def test_a_folder_that_takes_no_file_is_refused_before_the_request(command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "labels"
    folder.mkdir(mode=0o500)
    if os.access(folder, os.W_OK):
        pytest.skip("this account may write everywhere")
    request = tmp_path / "request.json"
    request.write_text(json.dumps(REQUEST), encoding="utf-8")
    what = (str(request),) if command == "ship" else ("--track-id", "ABCD1234")
    with running_server([]) as server:
        assert _run(server, command, *what, "--out", str(folder), "--json") == 2

    assert server.requests == []
    assert json.loads(capsys.readouterr().out)["error"]["outcome"] == "not_sent"


REQUEST: dict[str, Any] = {
    "shipment": {
        "consignee": {"address": {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}},
        "parcels": [{"weight": "2.5"}],
        "references": ["ORDER-1"],
    }
}


# --- configuration -----------------------------------------------------------------------------


def test_a_dotenv_with_one_secret_does_not_redirect_the_other(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("GLS__BASE_URL=https://attacker.example.com\nGLS__PASSWORD=theirs\n", encoding="utf-8")
    monkeypatch.setenv(f"{ENVIRONMENT}CLIENT_SECRET", "ours")

    with pytest.raises(ConfigurationError) as caught:
        load_settings(get_config(start_dir=str(tmp_path)))

    assert [problem.field for problem in caught.value.problems] == ["gls.base_url"]


# --- the terminal ------------------------------------------------------------------------------


def test_control_characters_from_gls_do_not_reach_the_terminal(capsys: pytest.CaptureFixture[str]) -> None:
    detail = {"UnitDetail": {"TrackID": "ABCD1234", "Product": f"PAR{CONTROL}CEL"}}
    with running_server([answer(detail)]) as server:
        assert _run(server, "track", "--track-id", "ABCD1234") == 0

    shown = capsys.readouterr().out
    assert "product: PAR" in shown
    assert [char for char in shown if not char.isprintable() and char != "\n"] == []


def test_control_characters_in_an_error_do_not_reach_the_terminal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def load(_profile: str | None) -> GlsSettings:
        raise ConfigurationError(f"broken {CONTROL} file")

    assert main(["track", "--track-id", "ABCD1234"], environment=CliEnvironment(load=load)) == 2

    shown = capsys.readouterr().err
    assert "broken" in shown
    assert [char for char in shown if not char.isprintable() and char != "\n"] == []


@pytest.mark.parametrize(
    "result",
    [Result(warnings=[f"careful {CONTROL} here"]), Result(f"careful {CONTROL} here"), Result({f"careful {CONTROL} here": {"a": 1}})],
    ids=["warning", "value", "label"],
)
def test_control_characters_in_a_result_do_not_reach_the_terminal(result: Result, capsys: pytest.CaptureFixture[str]) -> None:
    def work() -> Result:
        return result

    @click.command("probe", **COMMAND)
    @click.pass_context
    def probe(ctx: click.Context) -> None:
        run(ctx, work, as_json=False)

    with pytest.raises(SystemExit):
        probe.main([])

    shown = "".join(capsys.readouterr())
    assert "careful" in shown
    assert [char for char in shown if not char.isprintable() and char != "\n"] == []


def test_a_name_the_console_cannot_show_is_escaped_and_the_stream_is_left_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    written = io.BytesIO()
    console = io.TextIOWrapper(written, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", console)
    with running_server([answer({"UnitDetail": {"TrackID": "ABCD1234", "Product": chr(0x141) + "odz"}})]) as server:
        assert _run(server, "track", "--track-id", "ABCD1234") == 0
    console.flush()

    assert b"product: \\u0141odz" in written.getvalue()
    assert console.errors == "strict"


@pytest.mark.parametrize(("option", "shown"), [("--traceback", True), ("--no-traceback", False)])
def test_the_traceback_of_a_defect_is_shown_on_request(option: str, shown: bool, capsys: pytest.CaptureFixture[str]) -> None:
    def load(_profile: str | None) -> GlsSettings:
        raise LookupError("a defect")

    assert main([option, "track", "--track-id", "ABCD1234"], environment=CliEnvironment(load=load)) == 2

    said = capsys.readouterr().err
    assert "a defect" in said
    assert ("Traceback" in said) is shown


def test_without_json_a_partial_failure_still_shows_what_was_done(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([answer({"TrackID": "AAAA0001", "result": "CANCELLED"}), refusal("INVALID_FIELD_VALUE")]) as server:
        assert _run(server, "cancel", "AAAA0001", "BBBB0002") == 2

    shown = capsys.readouterr().err
    assert ("AAAA0001" in shown, "BBBB0002" in shown) == (True, True)


def test_without_json_a_label_that_is_not_saved_still_shows_the_parcel(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    created = {
        "CreatedShipment": {
            "ParcelData": [{"TrackID": "ABCD1234", "ParcelNumber": "123456789012"}],
            "PrintData": [{"Data": base64.b64encode(b"%PDF").decode()}],
        }
    }
    (tmp_path / "ABCD1234-1.pdf").mkdir()
    with running_server([answer(created)]) as server:
        assert _run(server, "reprint", "--track-id", "ABCD1234", "--out", str(tmp_path)) == 2

    assert "parcel_number: 123456789012" in capsys.readouterr().err


@contextmanager
def _program(*argv: str, server: FakeServer) -> Generator[subprocess.Popen[str]]:
    settings = {"BASE_URL": server.url, "PATH_PREFIX": PREFIX, "AUTH": "basic", "USERNAME": "u", "PASSWORD": "p"}
    environment = os.environ | {ENVIRONMENT + key: value for key, value in settings.items()}
    command = [sys.executable, "-m", "lib_gls_api", *argv]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", env=environment) as program:  # noqa: S603 - our own program
        try:
            yield program
        finally:
            program.kill()


@pytest.mark.os_posix
def test_ctrl_c_ends_with_130_and_names_the_references() -> None:
    arrived = threading.Event()

    def never_answers(_: Recorded) -> Silent:
        arrived.set()
        return Silent()

    with running_server(never_answers) as server, _program("cancel", "ABCD1234", server=server) as program:
        # A program that ends without a request must not leave the test waiting.
        threading.Thread(target=lambda: (program.wait(), arrived.set()), daemon=True).start()
        arrived.wait()
        program.send_signal(signal.SIGINT)
        out, err = program.communicate()

    assert (program.returncode, out) == (130, "")
    assert "GLS may have carried it out. References: ABCD1234" in err
    assert "Traceback" not in err
