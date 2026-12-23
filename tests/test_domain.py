"""The domain: text rule, URL rule, credentials, errors, and which refusal becomes which error."""

from __future__ import annotations

import copy
import pickle

import pytest

from lib_gls_api.domain.credentials import AccessToken, BasicCredentials, OAuthCredentials
from lib_gls_api.domain.enums import GlsErrorCode, ServiceName
from lib_gls_api.domain.errors import (
    ApiError,
    CompletedButUnreadableError,
    ConfigurationError,
    EndOfDayIncompleteError,
    FieldProblem,
    GlsError,
    NetworkError,
    Outcome,
    OutcomeUnknownError,
    Refusal,
    RequestTimeoutError,
    RequestValueError,
    UnexpectedResponseError,
)
from lib_gls_api.domain.refusals import CODE_ERRORS, refusal_error
from lib_gls_api.domain.text import FORBIDDEN_CHARACTERS, clean_text, first_forbidden
from lib_gls_api.domain.urls import is_https_or_loopback

pytestmark = pytest.mark.os_agnostic

PROBLEM = FieldProblem(field="a.b", message="is wrong")
PRIVATE = "Erika-Private-Marker"
REFUSED = Refusal(status=400, code=GlsErrorCode.INVALID_FIELD_VALUE, field="Shipment.Product", message=PRIVATE, args=(PRIVATE,))


@pytest.mark.parametrize("char", [*sorted(FORBIDDEN_CHARACTERS), *map(chr, (0, 9, 10, 0x7F, 0x9B, 0x2028, 0xD800))], ids=lambda char: f"U{ord(char):04X}")
def test_a_refused_character_is_found_and_cleaned(char: str) -> None:
    assert first_forbidden(f"ab{char}cd") == char
    assert clean_text(f"ab{char}cd") == "ab cd"


@pytest.mark.parametrize("text", ["Straße 1/2", "O'Neil & Co.", "Łódź", "東京", chr(0x1F600), "e" + chr(0x301), "a#b*c+d-e_f:g"])
def test_ordinary_text_of_any_alphabet_is_left_alone(text: str) -> None:
    assert first_forbidden(text) is None
    assert clean_text(text) == text


def test_cleaning_never_shortens_by_more_than_the_blanks_it_collapses() -> None:
    assert clean_text("x" * 500 + "," + "y" * 500) == "x" * 500 + " " + "y" * 500
    assert clean_text("a,b", replacement="") == "ab"


def test_a_replacement_gls_refuses_is_itself_refused() -> None:
    with pytest.raises(ValueError, match="replacement holds ';'"):
        clean_text("a,b", replacement=";")


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://gls.example.com", True),
        ("http://127.0.0.1:8080", True),
        ("http://[::1]:8080", True),
        ("http://localhost", True),
        ("http://gls.example.com", False),
        ("http://127.0.0.1.example.com", False),
        ("ftp://gls.example.com", False),
        ("https://", False),
        ("", False),
    ],
)
def test_plain_http_goes_to_this_machine_only(url: str, allowed: bool) -> None:
    assert is_https_or_loopback(url) is allowed


@pytest.mark.parametrize(
    "secret",
    [
        BasicCredentials(username="user-mark", password="pass-mark"),
        OAuthCredentials(client_id="user-mark", client_secret="pass-mark"),
        AccessToken("pass-mark", renew_at=1.0),
    ],
    ids=["basic", "oauth", "token"],
)
def test_a_credential_never_shows_itself(secret: object) -> None:
    for text in (repr(secret), str(secret), f"{secret}", f"{[secret]}"):
        assert "mark" not in text


ERRORS: list[GlsError] = [
    ConfigurationError("bad", problems=[PROBLEM]),
    RequestValueError("ship", problems=[PROBLEM]),
    refusal_error("ship", refusal=REFUSED, outcome=Outcome.REFUSED),
    EndOfDayIncompleteError("end_of_day", refusal=REFUSED, track_ids=["ABCD1234"]),
    RequestTimeoutError("track", seconds=60.0),
    NetworkError("track", reason="ConnectError"),
    UnexpectedResponseError("track", problems=[PROBLEM]),
    CompletedButUnreadableError("ship", problems=[PROBLEM], references=["R1"], body=PRIVATE.encode()),
    OutcomeUnknownError("ship", references=["R1"], reason="HTTP 500", refusal=REFUSED, hint="A hint."),
]


@pytest.mark.parametrize("error", ERRORS, ids=lambda error: type(error).__name__)
def test_an_error_survives_pickling_and_copying_with_every_attribute(error: GlsError) -> None:
    # S301: the bytes were made on this line.
    for twin in (pickle.loads(pickle.dumps(error)), copy.copy(error)):  # noqa: S301
        assert type(twin) is type(error)
        assert str(twin) == str(error)
        assert vars(twin) == vars(error)


@pytest.mark.parametrize("error", ERRORS, ids=lambda error: type(error).__name__)
def test_no_error_shows_what_gls_sent(error: GlsError) -> None:
    assert PRIVATE not in str(error)
    assert PRIVATE not in repr(error)


def test_the_builtin_bases_let_ordinary_handlers_work() -> None:
    assert issubclass(ConfigurationError, ValueError)
    assert issubclass(RequestValueError, ValueError)
    assert issubclass(RequestTimeoutError, TimeoutError)
    assert issubclass(NetworkError, ConnectionError)


def test_a_refusal_names_operation_status_code_and_field() -> None:
    error = refusal_error("create_shipment", refusal=REFUSED, outcome=Outcome.REFUSED)
    assert str(error) == "create_shipment: GLS refused the request (HTTP 400, INVALID_FIELD_VALUE, field Shipment.Product)"
    assert (error.gls_message, error.gls_args, error.outcome) == (PRIVATE, (PRIVATE,), Outcome.REFUSED)


def test_a_long_list_of_problems_is_counted_not_printed() -> None:
    error = RequestValueError("ship", problems=[PROBLEM] * 9)
    assert str(error).endswith("; and 4 more")
    assert len(error.problems) == 9


def test_every_documented_code_has_an_error() -> None:
    assert set(CODE_ERRORS) == set(GlsErrorCode)


@pytest.mark.parametrize(
    ("status", "code", "name"),
    [
        (400, "INVALID_FIELD_VALUE", "InvalidRequestError"),
        (400, "MANDATORY_PARAMETER_NOT_SET", "InvalidRequestError"),
        (400, "INVALID_SERVICE_SELECTION", "InvalidRequestError"),
        (400, "NUMBER_EXCEEDS_LENGTH", "InvalidRequestError"),
        (400, "ACCESS_TO_SHIPPER_DENIED", "PermissionDeniedError"),
        (400, "COULD_NOT_TRANSMIT", "EndOfDayIncompleteError"),
        (400, "MORE_THAN_ONE_RESULT", "AmbiguousParcelError"),
        (400, "INVALID_SHIPMENT_ID", "NotFoundError"),
        (400, "INVALID_PARCELSHOP_ID", "NotFoundError"),
        (400, "REFERENCED_OBJECT_NOT_FOUND", "NotFoundError"),
        (404, "NO_POD_IMAGE_FOUND", "NotFoundError"),
        (400, "WRONG_SHIPMENT_UNIT_STATUS_FOR_ACTION", "WrongParcelStatusError"),
        (500, "INVALID_SHIPMENT_ID", "NotFoundError"),
        (400, "SOMETHING_NEW", "InvalidRequestError"),
        (403, "SOMETHING_NEW", "PermissionDeniedError"),
        (400, None, "InvalidRequestError"),
        (401, None, "AuthenticationError"),
        (403, None, "PermissionDeniedError"),
        (404, None, "UnknownPathError"),
        (404, "SOMETHING_NEW", "NotFoundError"),
        (408, None, "ServerError"),
        (422, None, "InvalidRequestError"),
        (302, None, "InvalidRequestError"),
        (429, None, "ThrottledError"),
        (490, None, "BackendInactiveError"),
        (500, None, "ServerError"),
        (503, None, "ServerError"),
    ],
)
def test_the_code_decides_before_the_status(status: int, code: str | None, name: str) -> None:
    known = GlsErrorCode(code) if code in set(GlsErrorCode) else code
    error = refusal_error("op", refusal=Refusal(status=status, code=known), outcome=None)
    assert type(error).__name__ == name
    assert isinstance(error, ApiError)


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("ABCD1234", "WXYZ5678"), ("ABCD1234", "WXYZ5678")),
        (("ABCD1234, WXYZ5678",), ("ABCD1234", "WXYZ5678")),
        (("[ABCD1234, WXYZ5678]",), ("ABCD1234", "WXYZ5678")),
        (("could not transmit", "ABCD1234"), ("ABCD1234",)),
        ((), ()),
        (("",), ()),
    ],
)
def test_an_incomplete_end_of_day_names_the_parcels_and_stays_unknown(args: tuple[str, ...], expected: tuple[str, ...]) -> None:
    error = refusal_error("end_of_day", refusal=Refusal(status=400, code=GlsErrorCode.COULD_NOT_TRANSMIT, args=args), outcome=Outcome.REFUSED)
    assert isinstance(error, EndOfDayIncompleteError)
    assert error.track_ids == expected
    assert error.outcome is Outcome.UNKNOWN


def test_there_are_21_services_by_name_and_15_with_a_class() -> None:
    assert len(ServiceName) == 21 + 15
    assert all(member.value.startswith("service_") for member in ServiceName)
