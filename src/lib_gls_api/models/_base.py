"""What every model shares: the text rule of requests, the tolerance of answers, reading and writing.

Requests are strict: an unknown field or a character GLS refuses fails before anything is sent.
Answers are tolerant: a parcel exists once GLS has answered, so an odd value beside its TrackID
must not cost the caller the TrackID.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import contextlib
import logging
import math
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from functools import cache
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, TypeVar, cast
from uuid import UUID

import pydantic_core
from pydantic import (
    AfterValidator,
    AliasChoices,
    AliasPath,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    FailFast,
    Field,
    PlainSerializer,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    model_validator,
)

from ..adapters.wire import read_json
from ..domain.errors import FieldProblem, RequestValueError, joined_problems, problem_line
from ..domain.text import first_forbidden, is_blank, shown_character

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

__all__ = [
    "Amount",
    "AnswerFormatError",
    "AnswerModel",
    "Base64Bytes",
    "Count",
    "CountryCode",
    "Flag",
    "Lenient",
    "LenientDate",
    "LenientDecimal",
    "LenientMoment",
    "LenientText",
    "LenientTexts",
    "Many",
    "RequestDate",
    "RequestModel",
    "Several",
    "Text10",
    "Text12",
    "Text20",
    "Text35",
    "Text40",
    "Text50",
    "Text80",
    "Text121",
    "Text160",
    "Text255",
    "TrackId",
    "Unread",
    "Weight",
    "WeightInput",
    "as_day",
    "as_fields",
    "as_items",
    "checked_text",
    "decoded_bytes",
    "first_filled",
    "from_caller",
    "known_or_text",
    "model_fields",
    "parse_answer",
    "plain_number",
    "problems_of",
    "read_answer",
    "read_value",
    "report_unread",
    "to_json_bytes",
    "wire_value",
]

_logger = logging.getLogger("lib_gls_api")

_M = TypeVar("_M", bound=BaseModel)
_A = TypeVar("_A", bound="AnswerModel")
_E = TypeVar("_E", bound=StrEnum)
_T = TypeVar("_T")

# --- requests ----------------------------------------------------------------------------------

_DECIMAL_TEXT = re.compile(r"[0-9]{1,12}(\.[0-9]{1,12})?")
_DATE_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_COUNTRY = re.compile(r"[A-Za-z]{2}")
_TRACK_ID = re.compile(r"[A-Za-z0-9]{1,8}")
_LARGEST_NUMBER = Decimal(10) ** 9


class RequestModel(BaseModel):
    """A part of a request; unknown fields are refused, and an error never repeats a value."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    def wire(self) -> dict[str, object]:
        """Return the JSON object GLS expects: its keys, no empty fields, no ``kind``.

        Returns:
            The object, made of the plain JSON types.
        """
        found: dict[str, object] = {}
        for name, field in type(self).model_fields.items():
            value: object = getattr(self, name)
            if name == "kind" or value is None or value == ():
                continue
            found[field.serialization_alias or name] = wire_value(value)
        return found


def from_caller(operation: str, build: Callable[[], _T], *, name: str) -> _T:
    """Return what ``build`` makes of the caller's values.

    Args:
        operation: The operation the values are for.
        build: Checks the values, or builds a model from them.
        name: What to call the value as a whole.

    Returns:
        What ``build`` returned.

    Raises:
        RequestValueError: A value cannot be sent; it is not repeated.
    """
    try:
        return build()
    except ValidationError as error:
        problems = problems_of(error, empty=name)
    # Raised outside the handler: the cause would keep the values.
    raise RequestValueError(operation, problems=problems)


def problems_of(error: ValidationError, *, empty: str, at: Sequence[str | int] = ()) -> list[FieldProblem]:
    """Return what is wrong with each field, without its value: ``str(error)`` would repeat it.

    Args:
        error: The refusal of a model.
        empty: Names the whole input, for a problem no field has.
        at: Where the checked value stands in the input.

    Returns:
        One problem per field.
    """
    lines = error.errors(include_url=False, include_input=False, include_context=False)
    return [problem_line((*at, *line["loc"]), message=line["msg"], empty=empty) for line in lines]


def wire_value(value: object) -> object:
    """Return ``value`` as GLS expects it in JSON.

    Args:
        value: The value of a field that is set.

    Returns:
        A plain JSON value.

    Raises:
        TypeError: No field of a request has this type.

    Examples:
        >>> wire_value(Decimal("1E+1")), wire_value(date(2026, 12, 1)), wire_value(b"abc")
        ('10', '2026-12-01', 'YWJj')
    """
    if isinstance(value, RequestModel):
        return value.wire()
    if isinstance(value, tuple):
        return [wire_value(item) for item in cast("tuple[object, ...]", value)]
    if isinstance(value, (bool, int)):
        return value
    return _wire_text(value)


def _wire_text(value: object) -> str:
    found: str | None = None
    if isinstance(value, (str, UUID)):
        found = str(value)
    elif isinstance(value, (Decimal, float)):
        found = plain_number(value)
    elif isinstance(value, date):
        found = value.isoformat()
    elif isinstance(value, bytes):
        found = _base64_text(value)
    if found is None:
        raise TypeError(f"no JSON form for a {type(value).__name__}")
    return found


def plain_number(value: Decimal | float) -> str:
    """Return a number in plain notation, never with an exponent.

    Args:
        value: A finite number of ordinary size; a float is rounded to 10 decimals.

    Returns:
        The text.

    Examples:
        >>> plain_number(Decimal("12.50")), plain_number(48.2), plain_number(1e-05)
        ('12.50', '48.2', '0.00001')
    """
    return format(value if isinstance(value, Decimal) else Decimal(repr(round(float(value), 10))), "f")


def to_json_bytes(tree: Mapping[str, object]) -> bytes:
    """Return a JSON object as UTF-8.

    Args:
        tree: Plain JSON values, as :func:`wire_value` returns them.

    Returns:
        The text.

    Examples:
        >>> to_json_bytes({"Weight": "2.5"})
        b'{"Weight":"2.5"}'
    """
    return pydantic_core.to_json(tree)


def checked_text(text: str) -> str:
    """Return ``text`` when GLS accepts it in a text field.

    Args:
        text: The text.

    Returns:
        The same text.

    Raises:
        ValueError: It is blank or holds a character GLS refuses; the message names the character.

    Examples:
        >>> checked_text("Sample Street 1")
        'Sample Street 1'
        >>> checked_text("Example, Erika")
        Traceback (most recent call last):
        ...
        ValueError: holds ',', which GLS refuses (clean_text replaces it)
    """
    if is_blank(text):
        raise ValueError("is blank")
    refused = first_forbidden(text)
    if refused is not None:
        raise ValueError(f"holds {shown_character(refused)}, which GLS refuses (clean_text replaces it)")
    return text


_CHECKED = AfterValidator(checked_text)

Text10 = Annotated[str, Field(max_length=10), _CHECKED]
Text12 = Annotated[str, Field(max_length=12), _CHECKED]
Text20 = Annotated[str, Field(max_length=20), _CHECKED]
Text35 = Annotated[str, Field(max_length=35), _CHECKED]
Text40 = Annotated[str, Field(max_length=40), _CHECKED]
Text50 = Annotated[str, Field(max_length=50), _CHECKED]
Text80 = Annotated[str, Field(max_length=80), _CHECKED]
Text121 = Annotated[str, Field(max_length=121), _CHECKED]
Text160 = Annotated[str, Field(max_length=160), _CHECKED]
Text255 = Annotated[str, Field(max_length=255), _CHECKED]


def _country_code(text: str) -> str:
    if _COUNTRY.fullmatch(text) is None:
        raise ValueError("must be the two letters of ISO 3166")
    return text.upper()


def is_track_id(text: str) -> bool:
    """Return whether ``text`` is what a request accepts as a TrackID."""
    return _TRACK_ID.fullmatch(text) is not None


def _track_id(text: str) -> str:
    if not is_track_id(text):
        raise ValueError("must be 1 to 8 letters and digits")
    return text


CountryCode = Annotated[str, AfterValidator(_country_code)]
TrackId = Annotated[str, AfterValidator(_track_id)]


def _day(value: object) -> date:
    # Without this, pydantic reads a number as seconds since 1970 and cuts the time off a datetime.
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and _DATE_TEXT.fullmatch(value):
        return date.fromisoformat(value)
    raise ValueError("must be a date, as text YYYY-MM-DD")


RequestDate = Annotated[date, BeforeValidator(_day)]


def _decimal(value: object) -> Decimal:
    """Return a positive number that keeps every digit; a float is rounded to 10 decimals first."""
    if isinstance(value, float) and math.isfinite(value) and value < _LARGEST_NUMBER:
        value = plain_number(value)
    if isinstance(value, str) and _DECIMAL_TEXT.fullmatch(value):
        return Decimal(value)
    if isinstance(value, int) and not isinstance(value, bool) and value < _LARGEST_NUMBER:
        return Decimal(value)
    # The size is checked before anything formats it: 1E+999999999 is a short Decimal and a long text.
    if isinstance(value, Decimal) and value.is_finite() and value.adjusted() < _LARGEST_NUMBER.adjusted():
        return value
    raise ValueError("must be a plain number such as 12.50, below 1000000000")


def _two_decimals(value: Decimal) -> Decimal:
    if value <= 0:
        raise ValueError("must be above 0")
    cents = round(value, 2)
    if cents != value:
        raise ValueError("may have at most 2 decimals")
    # 1.500 has two decimals and a zero too many; 2 and 2.5 stay as they are.
    return cents if len(str(value)) > len(str(cents)) else value


def _heavy_enough(value: Decimal) -> Decimal:
    if value <= Decimal("0.10"):
        raise ValueError("must be above 0.10 kg")
    return value


#: A positive number with at most 2 decimals: money, or the weight of a part.
Amount = Annotated[Decimal, BeforeValidator(_decimal), AfterValidator(_two_decimals)]
#: The weight of a parcel in kilograms.
Weight = Annotated[Decimal, BeforeValidator(_decimal), AfterValidator(_two_decimals), AfterValidator(_heavy_enough)]
Count = Annotated[int, Field(strict=True, ge=1, le=999_999)]
Flag = Annotated[bool, Field(strict=True)]


#: A weight in kilograms; a float is rounded to 10 decimals first, so 0.1 + 0.2 is 0.3.
WeightInput = Decimal | float | str


# --- both --------------------------------------------------------------------------------------


def known_or_text(kind: type[_E], *, check: Callable[[str], str] | None = None) -> Callable[[object], _E | str]:
    """Return a validator for a field that holds a known value or any other text.

    A plain pydantic union of the enum and ``str`` returns text for the known values too.

    Args:
        kind: The known values; another letter case is the same value.
        check: Applied to a text that is no known value.

    Returns:
        The validator, for ``BeforeValidator``.
    """
    members = {member.value.casefold(): member for member in kind}

    def read(value: object) -> _E | str:
        if not isinstance(value, str):
            raise ValueError("must be a text")
        found = members.get(value.casefold())
        if found is not None:
            return found
        return str(value) if check is None else check(str(value))

    return read


_NO_BLANKS = dict.fromkeys(map(ord, " \t\n\r\v\f"))


def decoded_bytes(value: object) -> bytes:
    """Return the bytes of a base64 text; bytes are returned as they are.

    Args:
        value: The text; line breaks inside are fine.

    Returns:
        The bytes.

    Raises:
        ValueError: It is neither.

    Examples:
        >>> decoded_bytes("YWJj")
        b'abc'
    """
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        # First as it came: a copy without the line breaks takes the size of the label once more.
        with contextlib.suppress(ValueError):
            return binascii.a2b_base64(value, strict_mode=True)
        with contextlib.suppress(ValueError):
            return binascii.a2b_base64(value.translate(_NO_BLANKS), strict_mode=True)
    raise ValueError("is not base64")


def _base64_text(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


#: Bytes that are base64 in JSON, in the alphabet GLS uses. pydantic's own setting writes the other one.
Base64Bytes = Annotated[bytes, BeforeValidator(decoded_bytes), PlainSerializer(_base64_text, when_used="json")]


# --- answers -----------------------------------------------------------------------------------

#: How many objects an answer may have: so many whatever its size, and one more for so many bytes.
#: An empty object takes 2 bytes in JSON and hundreds as a model; a row of GLS takes about 100.
_FREE_OBJECTS = 10_000
_BYTES_PER_OBJECT = 64

_Entry = TypeVar("_Entry")

#: The type of a list in an answer. It stops at the first entry that does not fit: pydantic keeps
#: hundreds of bytes for each one.
Several = Annotated[tuple[_Entry, ...], FailFast()]


class Unread:
    """Counts what could not be read in one answer, so that the log has one line for each kind of it."""

    def __init__(self) -> None:
        """Start with nothing."""
        self._counts: Counter[str] = Counter()

    def add(self, what: str, count: int) -> None:
        """Count ``what`` once more, or ``count`` times."""
        self._counts[what] += count

    def log(self) -> None:
        """Write the lines."""
        for what, count in self._counts.items():
            _log_unread(what, count)


def _log_unread(what: str, count: int) -> None:
    _logger.warning("GLS sent %d %s", count, what)


def report_unread(info: ValidationInfo, what: str, *, count: int = 1) -> None:
    """Count what a validator leaves out; outside of :func:`read_value` it is logged at once.

    Args:
        info: What pydantic gave the validator.
        what: What cannot be read, and what becomes of it; no values.
        count: How many.
    """
    unread: object = info.context
    if isinstance(unread, Unread):
        unread.add(what, count)
    else:
        _log_unread(what, count)


class AnswerFormatError(ValueError):
    """An answer does not have the documented form.

    Attributes:
        problems: What does not fit; no values.
    """

    def __init__(self, problems: Sequence[FieldProblem]) -> None:
        """Create the error."""
        super().__init__(joined_problems(problems))
        self.problems = tuple(problems)


class AnswerModel(BaseModel):
    """A part of an answer; unknown fields are ignored, no text is changed.

    It can be built from its own ``model_dump()`` too, so an answer can be stored and read again.
    """

    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True, validate_by_name=True, validate_by_alias=True)

    #: The list the whole answer consists of. GLS may leave it out when it is empty, but an answer that holds
    #: something else instead is an error page or another format, and must not read as "nothing found".
    list_key: ClassVar[str | None] = None

    @model_validator(mode="before")
    @classmethod
    def _keys_in_any_case(cls, value: object) -> object:
        """Give each key the spelling this model reads: GLS's samples and specification differ."""
        return model_fields(cls, cast("dict[str, object]", value)) if isinstance(value, dict) else value


def model_fields(model: type[BaseModel], fields: dict[str, object]) -> dict[str, object]:
    """Return a JSON object with each key in the spelling ``model`` reads.

    Args:
        model: The model.
        fields: The JSON object.

    Returns:
        A new object; the entries below an ``AliasPath`` are spelled for it too.
    """
    found = _spelled(fields, _known_keys(model))
    for outer, inner in _known_paths(model).items():
        if isinstance(found.get(outer), dict):
            found[outer] = _spelled(cast("dict[str, object]", found[outer]), inner)
    return found


def first_filled(model: type[BaseModel], *areas: dict[str, object]) -> dict[str, object]:
    """Return one JSON object for ``model`` out of several that may hold the same values.

    Args:
        model: The model.
        *areas: The JSON objects; an earlier one wins.

    Returns:
        A new object with each value that is set, under one key per field.
    """
    found: dict[str, object] = {}
    spelled = [model_fields(model, area) for area in areas]
    for name, field in model.model_fields.items():
        keys = [*_alias_keys(field.validation_alias), name]
        filled = (area[key] for area in spelled for key in keys if area.get(key) not in (None, ""))
        with contextlib.suppress(StopIteration):
            found[keys[0]] = next(filled)
    return found


def _spelled(fields: dict[str, object], known: dict[str, str]) -> dict[str, object]:
    """Return ``fields`` with the keys in ``known`` spelled as there; the documented spelling wins over another."""
    found: dict[str, object] = {}
    for key, item in fields.items():
        name = known.get(key.casefold(), key)
        if key == name or name not in found:
            found[name] = item
    return found


@cache
def _known_keys(model: type[BaseModel]) -> dict[str, str]:
    """Return every key ``model`` reads, by its casefolded form; the first spelling wins."""
    keys: dict[str, str] = {}
    for name, field in model.model_fields.items():
        for key in (*_alias_keys(field.validation_alias), name):
            keys.setdefault(key.casefold(), key)
    return keys


@cache
def _known_paths(model: type[BaseModel]) -> dict[str, dict[str, str]]:
    """Return the keys ``model`` reads one level below another key, by that key."""
    paths: dict[str, dict[str, str]] = {}
    for field in model.model_fields.values():
        if isinstance(field.validation_alias, AliasPath):
            outer, inner = (str(part) for part in field.validation_alias.path)
            paths.setdefault(outer, {})[inner.casefold()] = inner
    return paths


def _alias_keys(alias: str | AliasPath | AliasChoices | None) -> list[str]:
    if alias is None:
        return []
    if isinstance(alias, str):
        return [alias]
    if isinstance(alias, AliasPath):
        return [str(alias.path[0])]
    return [key for choice in alias.choices for key in _alias_keys(choice)]


def _lenient(value: object, handler: ValidatorFunctionWrapHandler, info: ValidationInfo) -> Any:
    if value is None:
        return None
    try:
        return handler(value)
    except (ValueError, ArithmeticError):
        report_unread(info, f"value(s) that cannot be read; {info.field_name} is None")
        return None


#: An unreadable value becomes None, with a warning that names the field.
Lenient = WrapValidator(_lenient)


_NO_MEMORY = "needs more memory than there is"


def _as_text(value: object) -> object:
    return str(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value


def as_day(value: object) -> object:
    """Return the day of an ISO date; a time after it is dropped.

    Args:
        value: The text, or a date.

    Returns:
        The day.

    Raises:
        ValueError: It is neither.

    Examples:
        >>> as_day("2026-12-01T10:00:00+01:00")
        datetime.date(2026, 12, 1)
    """
    if isinstance(value, str) and _DATE_TEXT.fullmatch(value[:10]) and value[10:11] in {"", "T", " "}:
        return date.fromisoformat(value[:10])
    if isinstance(value, date):
        return value
    raise ValueError("is not a date")


LenientText = Annotated[str | None, BeforeValidator(_as_text), Lenient]


def _as_moment(value: object) -> object:
    # Text only: pydantic reads a bare number as seconds since 1970.
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value
    raise ValueError("is not a date with a time")


LenientDate = Annotated[date | None, BeforeValidator(as_day), Lenient]
LenientMoment = Annotated[datetime | None, BeforeValidator(_as_moment), Lenient]
LenientDecimal = Annotated[Decimal | None, Lenient]


def as_items(value: object) -> list[object]:
    """Return the entries of a list GLS may also send as null or as its single entry.

    Args:
        value: The JSON value.

    Returns:
        The entries that are not null.

    Examples:
        >>> as_items(None), as_items("A"), as_items(["A", None])
        ([], ['A'], ['A'])
    """
    items = cast("list[object]", value) if isinstance(value, (list, tuple)) else [value]
    return [item for item in items if item is not None]


Many = BeforeValidator(as_items)


def _texts(value: object, info: ValidationInfo) -> list[str]:
    """Return the entries that are texts or numbers; the others are left out, with one warning."""
    items = [_as_text(item) for item in as_items(value)]
    found = [item for item in items if isinstance(item, str)]
    if len(found) < len(items):
        report_unread(info, f"text(s) that cannot be read; {info.field_name} is without them", count=len(items) - len(found))
    return found


#: A list of texts in which an unreadable entry costs only itself.
LenientTexts = Annotated[Several[str], BeforeValidator(_texts)]


def as_fields(value: object, *names: str) -> dict[str, object]:
    """Return a JSON object, or an empty one for anything else.

    A validator that looks at a key before the model does must name it here: GLS's letter case varies.

    Args:
        value: The JSON value.
        *names: The keys to give this spelling.

    Returns:
        Its fields.

    Examples:
        >>> as_fields({"trackId": "A"}, "TrackID"), as_fields("text")
        ({'TrackID': 'A'}, {})
    """
    return _spelled(cast("dict[str, object]", value), {name.casefold(): name for name in names}) if isinstance(value, dict) else {}


def read_value(kind: type[_M], value: object, *, at: Sequence[str | int] = (), unread: Unread | None = None) -> _M:
    """Return ``value`` as a model.

    Args:
        kind: The model.
        value: A JSON value.
        at: Where the value stands in the answer.
        unread: Counts what is left out; the caller logs it. Without it, it is logged here.

    Returns:
        The model.

    Raises:
        AnswerFormatError: It does not fit.
    """
    counted = unread or Unread()
    try:
        return kind.model_validate(value, context=counted)
    except ValidationError as error:
        problems = problems_of(error, empty="<answer>", at=at)
    except (ArithmeticError, RecursionError) as error:
        problems = [problem_line(at, message=f"cannot be read ({type(error).__name__})", empty="<answer>")]
    except MemoryError:
        problems = [problem_line(at, message=_NO_MEMORY, empty="<answer>")]
    finally:
        if unread is None:
            counted.log()
    raise AnswerFormatError(problems)


def parse_answer(body: bytes, *, at: str = "<answer>") -> object:
    """Return the JSON value of an answer, or of a part of one.

    Args:
        body: The JSON text.
        at: Where the text stands in the answer.

    Returns:
        The value.

    Raises:
        AnswerFormatError: The text is no JSON, or would take far more memory than its size.

    A byte that is no UTF-8 and half of a surrogate pair read as U+FFFD: they stand in a name or a
    message, and refusing them would lose the TrackIDs beside them.
    """
    # A brace inside a text counts too; no answer of GLS has that many.
    if body.count(b"{") > _FREE_OBJECTS + len(body) // _BYTES_PER_OBJECT:
        problem = "holds more objects than an answer of its size can have"
    else:
        try:
            return read_repaired(body)
        except ValueError:
            problem = "is not JSON"
        except MemoryError:
            problem = _NO_MEMORY
    raise AnswerFormatError([FieldProblem(field=at, message=problem)])


#: Group 1 is half of a pair; an escaped backslash and a whole pair are matched so that neither
#: is taken apart.
_SURROGATE = re.compile(r"\\\\|\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|(\\u[dD][89a-fA-F][0-9a-fA-F]{2})")


def read_repaired(body: bytes) -> object:
    """Return the value of a JSON text; what is no UTF-8 in it reads as U+FFFD.

    Raises:
        ValueError: The text is no JSON.
    """
    try:
        return read_json(body)
    except ValueError:
        pass
    text = body.removeprefix(codecs.BOM_UTF8).decode("utf-8", errors="replace")
    return read_json(_SURROGATE.sub(lambda found: "\\ufffd" if found[1] else found[0], text).encode("utf-8"))


def read_answer(kind: type[_A], body: bytes, *, key: str | None = None) -> _A:
    """Return the body of an answer as a model.

    Args:
        kind: The model.
        body: The JSON text.
        key: The one field of the outer object that holds the model, or None for the object itself.

    Returns:
        The model.

    Raises:
        AnswerFormatError: The body is no JSON, no object, or does not fit the model; or it holds something,
            but not the list the model is about.
    """
    value = parse_answer(body)
    if not isinstance(value, dict):
        raise AnswerFormatError([FieldProblem(field="<answer>", message="is not a JSON object")])
    if value and kind.list_key is not None and kind.list_key not in as_fields(cast("object", value), kind.list_key):
        raise AnswerFormatError([FieldProblem(field=kind.list_key, message="is missing")])
    if key is None:
        return read_value(kind, cast("object", value))
    inner = as_fields(cast("object", value), key).get(key)
    if inner is None:
        raise AnswerFormatError([FieldProblem(field=key, message="is missing")])
    return read_value(kind, inner, at=(key,))
