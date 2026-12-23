"""Reads what GLS says when it refuses a request.

A structured refusal has an empty body and is told in three headers: ``error`` (the code),
``message`` and ``args`` (a JSON array that starts with the field path for the codes about a
field). An unstructured one is the text of a Java exception in the body.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast

from ..domain.enums import GlsErrorCode
from ..domain.errors import Refusal
from .wire import read_json

if TYPE_CHECKING:
    from ..application.operations import RawResponse, SpooledResponse

__all__ = ["read_refusal"]

_KEPT_HEADER_CHARACTERS = 8192

_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_FIELD = re.compile(r"[A-Za-z0-9_.\[\]|]{1,200}")
_JAVA_TYPE = re.compile(r"Cannot deserialize value of type [`'\"]?([A-Za-z0-9_.$]{1,200})")

#: The codes whose first argument is the path of a field. Under any other code, a new one included,
#: the argument can be a value, so it is not repeated.
_CODES_WITH_FIELD = frozenset(
    {
        GlsErrorCode.INVALID_FIELD_VALUE,
        GlsErrorCode.MANDATORY_PARAMETER_NOT_SET,
        GlsErrorCode.INVALID_SERVICE_SELECTION,
        GlsErrorCode.NUMBER_EXCEEDS_LENGTH,
    }
)


def read_refusal(answer: RawResponse | SpooledResponse) -> Refusal:
    """Return what ``answer`` says; what cannot be read is left out.

    Args:
        answer: An answer that is not a success.

    Returns:
        The refusal.

    Examples:
        >>> from lib_gls_api.application.operations import RawResponse
        >>> headers = {"error": "INVALID_FIELD_VALUE", "args": '["Shipment.Product", "X"]', "message": "..."}
        >>> read_refusal(RawResponse(status=400, headers=headers, body=b"")).summary()
        'HTTP 400, INVALID_FIELD_VALUE, field Shipment.Product'
    """
    code = _code(answer.headers.get("error", ""))
    args = _args(answer.headers.get("args", ""))
    body = answer.body.decode("utf-8", errors="replace")
    message = answer.headers.get("message", "")[:_KEPT_HEADER_CHARACTERS]
    return Refusal(
        status=answer.status,
        code=code,
        field=_java_type(body) if code is None else _field(code, args),
        message=message or body,
        args=args,
    )


def _code(text: str) -> GlsErrorCode | str | None:
    if _CODE.fullmatch(text) is None:
        return None
    return GlsErrorCode(text) if text in frozenset(GlsErrorCode) else text


def _args(text: str) -> tuple[str, ...]:
    if len(text) > _KEPT_HEADER_CHARACTERS:
        return ()
    try:
        values = read_json(text)
    except ValueError:
        return ()
    if not isinstance(values, list):
        return ()
    return tuple(value if isinstance(value, str) else str(value) for value in cast("list[object]", values))


def _field(code: GlsErrorCode | str, args: tuple[str, ...]) -> str | None:
    if code not in _CODES_WITH_FIELD or not args or _FIELD.fullmatch(args[0]) is None:
        return None
    return args[0]


def _java_type(body: str) -> str | None:
    found = _JAVA_TYPE.search(body)
    if found is None:
        return None
    return re.split(r"[.$]", found.group(1).rstrip(".$"))[-1] or None
