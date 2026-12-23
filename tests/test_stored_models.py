"""A model with bytes in it can be written as JSON and read again, by this library and by any base64 reader."""

from __future__ import annotations

import base64
import importlib
import json
import pkgutil
from typing import TYPE_CHECKING, Any, cast

import pytest
from pydantic import BaseModel

from lib_gls_api import models
from lib_gls_api.models.created import CreatedShipment, PrintedDocument
from lib_gls_api.models.shipments import CustomContent
from lib_gls_api.models.tracking import ProofOfDelivery

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.os_agnostic

#: Its base64 text holds "+" and "/", which another alphabet writes as "-" and "_".
ODD = b"\xfb\xef\xbe\xff"
PNG = b"\x89PNG\r\n\x1a\n" + ODD * 3
SAMPLES: list[Any] = [
    pytest.param(PrintedDocument(data=ODD), "data", ODD, id="label"),
    pytest.param(ProofOfDelivery(data=ODD), "data", ODD, id="proof"),
    pytest.param(CustomContent(logo=PNG), "logo", PNG, id="logo"),
]


@pytest.mark.parametrize(("model", "field", "data"), SAMPLES)
def test_bytes_survive_json(model: BaseModel, field: str, data: bytes) -> None:
    text = model.model_dump_json()

    assert base64.b64decode(json.loads(text)[field], validate=True) == data
    assert json.loads(text) == model.model_dump(mode="json")
    assert type(model).model_validate_json(text) == model
    assert type(model).model_validate(model.model_dump(mode="json")) == model
    assert model.model_dump()[field] == data


def test_a_created_shipment_with_a_binary_label_is_read_from_its_json() -> None:
    created = CreatedShipment.model_validate({"ParcelData": [{"TrackID": "A"}], "PrintData": [{"Data": base64.b64encode(ODD).decode()}]})

    assert CreatedShipment.model_validate_json(created.model_dump_json()).documents[0].data == ODD


def _model_kinds() -> Iterator[type[BaseModel]]:
    for found in pkgutil.iter_modules(models.__path__):
        module = importlib.import_module(f"{models.__name__}.{found.name}")
        for value in cast("dict[str, object]", vars(module)).values():
            if isinstance(value, type) and issubclass(value, BaseModel):
                yield value


def test_every_field_that_holds_bytes_is_covered_here() -> None:
    holding = {(kind.__name__, name) for kind in _model_kinds() for name, field in kind.model_fields.items() if "bytes" in repr(field.annotation)}

    assert holding == {(type(sample.values[0]).__name__, sample.values[1]) for sample in SAMPLES}
