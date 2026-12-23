"""What a program that uses the library can write with names of the package root alone."""

from __future__ import annotations

import inspect
import json
import logging
import re
from contextlib import nullcontext
from datetime import date
from typing import TYPE_CHECKING

import pytest
from fake_gls import answer, make_settings, refusal, running_server

import lib_gls_api
from lib_gls_api import (
    ClientOverrides,
    Clock,
    GlsClient,
    GlsTransport,
    HttpMethod,
    NotFoundError,
    OperationRequest,
    OperationSpec,
    RawResponse,
    Refusal,
    SendRecord,
    create_client,
)
from lib_gls_api.cli import main
from lib_gls_api.cli.context import CliEnvironment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager

pytestmark = pytest.mark.os_agnostic


class _OwnTransport:
    """A transport a caller wrote: it answers out of memory."""

    def __init__(self) -> None:
        self.asked: list[OperationSpec] = []

    def call(self, request: OperationRequest, *, record: SendRecord | None = None) -> RawResponse:
        del record
        self.asked.append(request.spec)
        if request.spec.method is HttpMethod.GET:
            raise NotFoundError(request.spec.name, refusal=Refusal(status=404))
        return RawResponse(status=200, headers={}, body=b'{"UnitItems": [{"TrackID": "ABCD1234"}]}')

    def download(self, request: OperationRequest) -> AbstractContextManager[Iterable[bytes]]:
        self.asked.append(request.spec)
        return nullcontext([b""])

    def close(self) -> None:
        """Nothing is open."""


def test_a_transport_of_ones_own_needs_only_the_package_root() -> None:
    transport = _OwnTransport()
    as_port: GlsTransport = transport

    client = GlsClient(as_port)
    found = client.find_parcels(date_from=date(2027, 1, 4), date_to=date(2027, 1, 5))
    with pytest.raises(NotFoundError):
        client.parcel_shop("SHOP-1")

    assert [parcel.track_id for parcel in found] == ["ABCD1234"]
    assert [spec.name for spec in transport.asked] == ["find_parcels", "parcel_shop"]


@pytest.mark.parametrize("port", [GlsTransport.call, GlsTransport.download, ClientOverrides, Clock.sleep])
def test_every_type_a_seam_names_is_exported(port: Callable[..., object]) -> None:
    annotations = " ".join(str(annotation) for annotation in inspect.get_annotations(port).values())
    named = set(re.findall(r"\b[A-Z]\w+", annotations)) - {"None", "Iterable", "Callable", "AbstractContextManager"}

    assert named <= set(lib_gls_api.__all__)


@pytest.mark.parametrize(("closed", "end"), [(300, "T0299"), (301, "T0299 and 1 more")])
def test_the_log_line_of_a_closed_day_names_at_most_300_parcels(closed: int, end: str, caplog: pytest.LogCaptureFixture) -> None:
    units = [{"TrackID": f"T{number:04}"} for number in range(closed)]
    with (
        running_server([answer({"Shipments": [{"ShipmentUnit": units}]})]) as server,
        create_client(make_settings(server)) as gls,
        caplog.at_level(logging.INFO, logger="lib_gls_api"),
    ):
        report = gls.end_of_day(date(2027, 1, 4))

    lines = [record.getMessage() for record in caplog.records if "TrackIDs:" in record.getMessage()]
    assert [line.rsplit(", ", 1)[1] for line in lines] == [end]
    # The report still names every parcel.
    assert len(report.shipments[0].parcels) == closed


def test_the_json_error_of_an_unfinished_day_lists_the_open_parcels(capsys: pytest.CaptureFixture[str]) -> None:
    with running_server([refusal("COULD_NOT_TRANSMIT", "ABCD1234", "WXYZ5678")]) as server:
        settings = make_settings(server)
        code = main(["end-of-day", "2027-01-04", "--yes", "--json"], environment=CliEnvironment(load=lambda _profile: settings))

    assert code == 2
    assert json.loads(capsys.readouterr().out)["error"]["track_ids"] == ["ABCD1234", "WXYZ5678"]
