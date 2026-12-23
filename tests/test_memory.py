"""An answer takes memory in proportion to its size, whatever is wrong with it (review PF1, PF2, PF3)."""

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any, cast
lazy from collections.abc import Iterator, Sequence

import pytest
from fake_gls import answer, make_settings, running_server
from pydantic import BeforeValidator
from test_client import CALLS

from lib_gls_api import CompletedButUnreadableError, Outcome, UnexpectedResponseError, create_client
from lib_gls_api.models import _base, created, operations, parcelshops, pickups, tracking
from lib_gls_api.models._base import AnswerFormatError, AnswerModel, read_answer
from lib_gls_api.models.created import CreatedShipment
from lib_gls_api.models.tracking import TrackedParcels

PEAK = Path(__file__).with_name("peak_memory.py")
CREATE = "create_shipment"

# How many times its own size an answer may take. Measured up to 13 times;
# without the bound it was 757 times.
MOST = 20


def _growth(case: str, mib: int) -> float:
    done = subprocess.run([sys.executable, str(PEAK), case, str(mib)], capture_output=True, encoding="utf-8", check=True, timeout=120)  # noqa: S603 - our own program
    return float(done.stdout)


@pytest.mark.parametrize("mib", [1, 4])
@pytest.mark.parametrize(
    "case", ["rows, wrong type", "rows, empty", "rows, as many as allowed", "files, wrong type", "files, empty", "days, wrong type", "days, empty"]
)
def test_entries_that_do_not_fit_cost_memory_in_proportion(case: str, mib: int) -> None:
    assert _growth(case, mib) < MOST


@pytest.mark.parametrize("mib", [16, 32])
@pytest.mark.parametrize("case", ["label", "label in lines"])
def test_a_label_is_held_as_text_and_as_file_only(case: str, mib: int) -> None:
    # The text of the JSON, for lines the text without them, and the file.
    assert _growth(case, mib) < (2.0 if case == "label" else 3.1)


# --- the shape ---------------------------------------------------------------------------------


def _answer_models() -> Iterator[type[AnswerModel]]:
    for module in (created, operations, parcelshops, pickups, tracking):
        for kind in vars(module).values():
            if isinstance(kind, type) and issubclass(kind, AnswerModel) and kind is not AnswerModel:
                yield kind


def _tuple_schemas(schema: object) -> Iterator[dict[str, Any]]:
    """Every tuple of any length pydantic validates inside ``schema``, however deep; a pair is none."""
    if isinstance(schema, dict):
        node = cast("dict[str, Any]", schema)
        if node.get("type") == "tuple" and "variadic_item_index" in node:
            yield node
        for key, value in node.items():
            if key != "computed_fields":  # what we give out, not what GLS sends
                yield from _tuple_schemas(value)
    elif isinstance(schema, list | tuple):
        for value in cast("Sequence[object]", schema):
            yield from _tuple_schemas(value)


def test_every_list_of_an_answer_stops_at_its_first_bad_entry() -> None:
    lists = [(kind.__name__, schema) for kind in _answer_models() for schema in _tuple_schemas(kind.__pydantic_core_schema__)]

    assert len(lists) > 15
    assert [where for where, schema in lists if not schema.get("fail_fast")] == []


# --- what an error and the log say -------------------------------------------------------------


def test_a_created_shipment_with_many_bad_entries_names_its_references() -> None:
    body = {"CreatedShipment": {"ParcelData": [0] * 5000}}
    with running_server([answer(body)]) as server, create_client(make_settings(server)) as gls, pytest.raises(CompletedButUnreadableError) as caught:
        CALLS[CREATE][0](gls)

    assert (caught.value.outcome, caught.value.references) == (Outcome.COMPLETED, ("ORDER-1", "ORDER-1B", "P-1", "P-2"))
    assert len(caught.value.problems) == 1


def test_an_answer_of_nothing_but_empty_objects_is_refused() -> None:
    with pytest.raises(AnswerFormatError, match="more objects than an answer of its size can have"):
        read_answer(TrackedParcels, json.dumps({"UnitItems": [{}] * 20_000}).encode())


@pytest.mark.parametrize("count", [9_000, 40_000])
def test_a_long_list_of_ordinary_rows_is_read(count: int) -> None:
    row = {"TrackID": "ABCD1234", "InitialDate": "2026-12-01T10:00:00", "Status": "DELIVERED"} if count > 9_000 else {}

    assert len(read_answer(TrackedParcels, json.dumps({"UnitItems": [row] * count}).encode()).parcels) == count


def _shops(count: int) -> bytes:
    shop: dict[str, Any] = {"ParcelShopID": "1", "AirlineDistance": "far", "WorkingDay": [{"OpeningHours": [{"From": "x", "To": "y"}] * 3}]}
    return json.dumps({"ParcelShop": [shop] * count}).encode()


SAID = ["GLS sent {} value(s) that cannot be read; distance_km is None", "GLS sent {} time span(s) that cannot be read; left out"]


def test_the_log_counts_the_unreadable_values_of_an_answer(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="lib_gls_api"):
        read_answer(parcelshops.ParcelShops, _shops(50))

    assert sorted(caplog.messages) == [SAID[1].format(150), SAID[0].format(50)]


def test_the_log_counts_the_unreadable_values_of_a_country_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="lib_gls_api")
    with running_server([answer(json.loads(_shops(50)))]) as server, create_client(make_settings(server)) as gls, gls.open_parcel_shops("AT") as shops:
        assert len(list(shops)) == 50

    assert sorted(caplog.messages) == [SAID[1].format(150), SAID[0].format(50)]


# --- no memory left ----------------------------------------------------------------------------


def _no_memory(_: object) -> object:
    raise MemoryError


class Hungry(AnswerModel):
    """An answer that cannot be held."""

    value: Annotated[object, BeforeValidator(_no_memory)] = None


def test_an_answer_that_does_not_fit_into_memory_is_unreadable() -> None:
    with pytest.raises(AnswerFormatError, match="needs more memory than there is"):
        read_answer(Hungry, b'{"value": 1}')


_WITHOUT_MEMORY = """
import resource, sys
sys.path.insert(0, {tests!r})
from fake_gls import make_settings
from lib_gls_api import GlsError, create_client
from test_client import CALLS

with create_client(make_settings({url!r})) as gls:
    used = int(open("/proc/self/statm").read().split()[0]) * resource.getpagesize()
    resource.setrlimit(resource.RLIMIT_AS, (used + {room}, used + {room}))
    try:
        CALLS["create_shipment"][0](gls)
    except GlsError as error:
        print(type(error).__name__, error.outcome.value, *error.references)
"""


def test_a_write_whose_answer_does_not_fit_into_memory_was_carried_out() -> None:
    label = {"CreatedShipment": {"ParcelData": [{"TrackID": "ABCD1234"}], "PrintData": [{"Data": "A" * 60_000_000}]}}
    with running_server([answer(label)]) as server:
        program = _WITHOUT_MEMORY.format(tests=str(PEAK.parent), url=server.url, room=110_000_000)
        done = subprocess.run([sys.executable, "-c", program], capture_output=True, encoding="utf-8", check=False, timeout=120)  # noqa: S603 - our own program

    assert (done.stdout, done.returncode) == ("CompletedButUnreadableError completed ORDER-1 ORDER-1B P-1 P-2\n", 0), done.stderr


def test_a_read_says_so_too() -> None:
    rows: list[dict[str, str]] = [{}] * 20_000
    with running_server([answer({"UnitItems": rows})]) as server, create_client(make_settings(server)) as gls, pytest.raises(UnexpectedResponseError):
        CALLS["find_parcels"][0](gls)


def test_the_line_breaks_of_base64_are_left_out() -> None:
    assert _base.decoded_bytes("YW\r\nJj\n") == b"abc"
    assert read_answer(CreatedShipment, b'{"ParcelData":[{"TrackID":"A"}],"PrintData":[{"Data":"YW\\r\\nJj"}]}').documents[0].data == b"abc"
