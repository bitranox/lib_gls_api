"""The request file of ``ship`` and ``validate``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..domain.errors import FieldProblem, RequestValueError, problem_line
from ..models.shipments import CustomContent, PrintingOptions, ReturnOptions, Shipment

if TYPE_CHECKING:
    from typing import BinaryIO

__all__ = ["ShipRequest", "read_request"]

#: 150 parcels and a logo of 1 MiB fit several times over.
_MOST_BYTES = 8 * 1024 * 1024
_PIECE_BYTES = 64 * 1024


class ShipRequest(BaseModel):
    """What a request file holds; only ``shipment`` is required."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    shipment: Shipment
    printing: Annotated[PrintingOptions, Field(discriminator="kind")] | None = None
    custom_content: CustomContent | None = None
    return_options: ReturnOptions | None = None


def read_request(stream: BinaryIO, *, operation: str) -> ShipRequest:
    """Return the request a stream holds.

    Args:
        stream: The JSON text.
        operation: The command, for the error.

    Returns:
        The request.

    Raises:
        RequestValueError: It is too large or does not fit; no value is repeated.
    """
    data = bytearray()
    while piece := stream.read(_PIECE_BYTES):
        data += piece
        if len(data) > _MOST_BYTES:
            raise RequestValueError(operation, problems=[FieldProblem(field="<request>", message=f"is larger than {_MOST_BYTES} bytes")])
    try:
        return ShipRequest.model_validate_json(bytes(data))
    except ValidationError as error:
        problems = [
            problem_line(line["loc"], message=line["msg"], empty="<request>")
            for line in error.errors(include_url=False, include_input=False, include_context=False)
        ]
    raise RequestValueError(operation, problems=problems)
