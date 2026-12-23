"""Every error the library raises, and what each says about a write.

All derive from :class:`GlsError`. Its ``outcome`` answers the question a caller has after a
failed write (create, cancel, end of day, weight change, reprint, pickup): was it carried out?

No message, ``repr()`` or log line holds a value GLS sent back, because GLS repeats names and
addresses in its refusals; that text is in ``gls_message`` and ``gls_args`` only.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .enums import GlsErrorCode

__all__ = [
    "AmbiguousParcelError",
    "ApiError",
    "AuthenticationError",
    "BackendInactiveError",
    "CompletedButUnreadableError",
    "ConfigurationError",
    "EndOfDayIncompleteError",
    "FieldProblem",
    "GlsError",
    "InvalidRequestError",
    "NetworkError",
    "NotFoundError",
    "Outcome",
    "OutcomeUnknownError",
    "PermissionDeniedError",
    "Refusal",
    "RequestTimeoutError",
    "RequestValueError",
    "SendState",
    "ServerError",
    "ThrottledError",
    "UnexpectedResponseError",
    "UnknownPathError",
    "WrongParcelStatusError",
    "joined_problems",
    "problem_line",
]

#: How many field problems a message names; the rest are counted.
_SHOWN_PROBLEMS = 5


class SendState(StrEnum):
    """Whether a failed exchange can have delivered its request."""

    NOT_SENT = "not_sent"
    MAYBE_SENT = "maybe_sent"


class Outcome(StrEnum):
    """What is known about a write after an error: was it carried out?"""

    NOT_SENT = "not_sent"
    REFUSED = "refused"
    UNKNOWN = "unknown"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class FieldProblem:
    """One thing wrong with a request, a setting or an answer; never holds the value.

    Attributes:
        field: The dotted path of the field.
        message: What is wrong with it.

    Examples:
        >>> str(FieldProblem(field="shipper.contact_id", message="is not set"))
        'shipper.contact_id: is not set'
    """

    field: str
    message: str

    def __str__(self) -> str:
        """Return ``<field>: <message>``."""
        return f"{self.field}: {self.message}"


def _printable(text: str) -> str:
    return "".join(char if char.isprintable() else "?" for char in text[:300])


def problem_line(location: Sequence[str | int], *, message: str, empty: str) -> FieldProblem:
    """Return the problem at ``location``, with both texts printable and bounded.

    A location part can be a JSON key from outside, so it is not trusted either.

    Args:
        location: Field names and item indexes from the outside in.
        message: What is wrong.
        empty: What stands for an empty location (the whole value).

    Returns:
        The problem.

    Examples:
        >>> str(problem_line(("parcels", 0, "weight"), message="Field required", empty="<body>"))
        'parcels.0.weight: Field required'
    """
    return FieldProblem(field=_printable(".".join(str(part) for part in location)) or empty, message=_printable(message))


def joined_problems(problems: Sequence[FieldProblem]) -> str:
    """Return the first problems as one text, and how many more there are.

    Args:
        problems: The problems.

    Returns:
        The text.
    """
    shown = "; ".join(str(problem) for problem in problems[:_SHOWN_PROBLEMS])
    hidden = len(problems) - _SHOWN_PROBLEMS
    return f"{shown}; and {hidden} more" if hidden > 0 else shown


@dataclass(frozen=True, slots=True, repr=False)
class Refusal:
    """What GLS said when it refused a request.

    Attributes:
        status: The HTTP status.
        code: The GLS error code: a :class:`GlsErrorCode` when it is a documented one, other
            text as it came, None when GLS sent none.
        field: The path of the field GLS names, or None.
        message: GLS's own text. It can repeat names and addresses.
        args: GLS's arguments to that text; the same warning holds.

    Examples:
        >>> Refusal(status=400, code=None, field=None, message="Erika Example lives elsewhere")
        Refusal(status=400, code=None, field=None)
    """

    status: int
    code: GlsErrorCode | str | None = None
    field: str | None = None
    message: str = ""
    args: tuple[str, ...] = ()

    def __repr__(self) -> str:
        """Leave out the texts that can hold personal data."""
        code = None if self.code is None else str(self.code)
        return f"Refusal(status={self.status}, code={code!r}, field={self.field!r})"

    def summary(self) -> str:
        """Return status, code and field for a message.

        Examples:
            >>> Refusal(status=400, code="INVALID_FIELD_VALUE", field="Shipment.Product").summary()
            'HTTP 400, INVALID_FIELD_VALUE, field Shipment.Product'
        """
        parts = [f"HTTP {self.status}"]
        if self.code is not None:
            parts.append(str(self.code))
        if self.field is not None:
            parts.append(f"field {self.field}")
        return ", ".join(parts)


def _rebuilt(kind: type[GlsError], args: tuple[object, ...], state: dict[str, object]) -> GlsError:
    error = kind.__new__(kind)
    error.args = args
    error.__dict__.update(state)
    return error


class GlsError(Exception):
    """The base of every error of this library.

    Attributes:
        outcome: What is known about a write after this error. For an operation that changes
            nothing at GLS it is None, or ``NOT_SENT`` when the library refuses a value or the
            configuration.
    """

    def __init__(self, message: str, *, outcome: Outcome | None = None) -> None:
        """Create the error.

        Args:
            message: The message; it holds no secret, and no personal data unless a reference of
                the caller does.
            outcome: What is known about a write, or None.
        """
        super().__init__(message)
        self.outcome = outcome

    def __reduce__(self) -> tuple[object, ...]:
        """Support pickling: an error of a lost shipment must survive a process pool."""
        return _rebuilt, (type(self), self.args, dict(self.__dict__))


class ConfigurationError(GlsError, ValueError):
    """The configuration lacks a value or holds one that is not valid; names keys, never values."""

    def __init__(self, message: str, *, problems: Sequence[FieldProblem] = ()) -> None:
        """Create the error.

        Args:
            message: What was being configured.
            problems: What is wrong, key by key.
        """
        super().__init__(f"{message}: {joined_problems(problems)}" if problems else message, outcome=Outcome.NOT_SENT)
        self.problems = tuple(problems)


class RequestValueError(GlsError, ValueError):
    """The request breaks a rule the library checks itself; nothing was sent.

    Attributes:
        operation: The operation that was called.
        problems: What is wrong, field by field.

    Examples:
        >>> error = RequestValueError("order_pickup", problems=[FieldProblem(field="contact_id", message="is not set")])
        >>> str(error), error.outcome.value
        ('order_pickup: nothing was sent: contact_id: is not set', 'not_sent')
    """

    def __init__(self, operation: str, *, problems: Sequence[FieldProblem]) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            problems: What is wrong, field by field.
        """
        super().__init__(f"{operation}: nothing was sent: {joined_problems(problems)}", outcome=Outcome.NOT_SENT)
        self.operation = operation
        self.problems = tuple(problems)


class ApiError(GlsError):
    """GLS, or the token URL, answered with an error.

    Attributes:
        operation: The operation that was called; ``token_request`` for the token URL.
        status: The HTTP status.
        code: The GLS error code, or None; a documented one is a :class:`GlsErrorCode`.
        field: The path of the field GLS names, or None.
        gls_message: GLS's own text. It can hold names, addresses and contact IDs, so it is in
            neither ``str()``, ``repr()`` nor the log. Do not log it either.
        gls_args: The arguments of that text; the same warning holds.
    """

    def __init__(self, operation: str, *, refusal: Refusal, outcome: Outcome | None = None, detail: str = "") -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            refusal: What GLS said.
            outcome: What is known about a write, or None.
            detail: The library's own words, added to the message.
        """
        message = f"{operation}: GLS refused the request ({refusal.summary()})"
        super().__init__(f"{message}: {detail}" if detail else message, outcome=outcome)
        self.operation = operation
        self.status = refusal.status
        self.code = refusal.code
        self.field = refusal.field
        self.gls_message = refusal.message
        self.gls_args = refusal.args


class InvalidRequestError(ApiError):
    """GLS refused the content of the request."""


class AuthenticationError(ApiError):
    """GLS refused the credentials or the token (401), or the token URL gave no usable token."""


class PermissionDeniedError(ApiError):
    """The user may not do this, or may not use this shipper."""


class NotFoundError(ApiError):
    """GLS says: no such parcel, parcel shop, proof of delivery or contact ID.

    A parcel that has not been through the end of day can be reported as not found, so this is
    no evidence that a parcel was never created.
    """


class UnknownPathError(ApiError):
    """The server answered 404 without an error code of GLS, so there is probably no ShipIT at this address."""

    def __init__(self, operation: str, *, refusal: Refusal, outcome: Outcome | None = None) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            refusal: What the server said.
            outcome: What is known about a write, or None.
        """
        super().__init__(operation, refusal=refusal, outcome=outcome, detail="no error code of GLS came with it; check base_url and path_prefix")


class AmbiguousParcelError(ApiError):
    """The identifiers match more than one parcel."""


class WrongParcelStatusError(ApiError):
    """The parcel is not in the status the operation needs, such as not delivered yet."""


class EndOfDayIncompleteError(ApiError):
    """The end of day failed for some parcels; the others may have been transmitted.

    Attributes:
        track_ids: The TrackIDs GLS names as not transmitted.
    """

    def __init__(self, operation: str, *, refusal: Refusal, track_ids: Sequence[str]) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            refusal: What GLS said.
            track_ids: The TrackIDs that were not transmitted.
        """
        named = ", ".join(track_ids) or "GLS names none"
        super().__init__(operation, refusal=refusal, outcome=Outcome.UNKNOWN, detail=f"parcels not transmitted: {named}; the others may be closed")
        self.track_ids = tuple(track_ids)


class ThrottledError(ApiError):
    """GLS answered 429: too many requests."""


class BackendInactiveError(ApiError):
    """GLS answered 490: the backend is marked inactive, as during maintenance."""


class ServerError(ApiError):
    """GLS failed (5xx, or 408) on an operation that changes nothing, also after the retries."""


class RequestTimeoutError(GlsError, TimeoutError):
    """No complete answer arrived in time. For a write, nothing was sent.

    Attributes:
        operation: The operation that was called.
    """

    def __init__(self, operation: str, *, seconds: float, outcome: Outcome | None = None) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            seconds: The limit that passed.
            outcome: What is known about the write that needed this request, or None.
        """
        unsent = f"nothing was sent, too little was left of {seconds:g} seconds"
        super().__init__(f"{operation}: {unsent if outcome == Outcome.NOT_SENT else f'no complete answer within {seconds:g} seconds'}", outcome=outcome)
        self.operation = operation


class NetworkError(GlsError, ConnectionError):
    """The connection to GLS failed. For a write, nothing was sent.

    Attributes:
        operation: The operation that was called.
    """

    def __init__(self, operation: str, *, reason: str, outcome: Outcome | None = None) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            reason: The kind of failure.
            outcome: What is known about a write, or None.
        """
        super().__init__(f"{operation}: the connection failed ({reason})", outcome=outcome)
        self.operation = operation


class UnexpectedResponseError(GlsError):
    """GLS answered with success, but the answer does not fit.

    Attributes:
        operation: The operation that was called.
        problems: What does not fit, field by field.
    """

    def __init__(self, operation: str, *, problems: Sequence[FieldProblem]) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            problems: What does not fit.
        """
        super().__init__(f"{operation}: the answer cannot be read: {joined_problems(problems)}")
        self.operation = operation
        self.problems = tuple(problems)


class CompletedButUnreadableError(UnexpectedResponseError):
    """GLS carried the write out, but its answer cannot be read. Do not repeat the write.

    Attributes:
        references: What names the case at GLS: shipment and parcel references, or identifiers.
        body: The bytes of the answer, up to ``max_answer_bytes``. They hold personal data.
    """

    def __init__(self, operation: str, *, problems: Sequence[FieldProblem], references: Sequence[str], body: bytes) -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            problems: What does not fit.
            references: What names the case at GLS.
            body: The bytes of the answer.
        """
        super().__init__(operation, problems=problems)
        self.args = (f"{operation}: GLS carried this out, but its answer cannot be read: {joined_problems(problems)}. Do not repeat it",)
        self.outcome = Outcome.COMPLETED
        self.references = tuple(references)
        self.body = body


class OutcomeUnknownError(GlsError):
    """It is not known whether GLS carried the write out. Do not simply repeat it.

    A second create is a second paid parcel. The library decides nothing here: a person or the
    calling program must, for example after looking the references up. Finding nothing does not
    prove that nothing was made.

    Attributes:
        operation: The operation that was called.
        references: What names the case at GLS: shipment and parcel references, or identifiers.
        reason: Why the outcome is not known.
        status: The HTTP status, when an answer arrived.
        code: The GLS error code, when the answer had one.

    Examples:
        >>> print(OutcomeUnknownError("create_shipment", references=["ORDER-1"], reason="no complete answer within 60 seconds"))
        create_shipment: it is not known whether GLS carried this out (no complete answer within 60 seconds). References: ORDER-1. \
Do not repeat it before a person or your program has checked
    """

    def __init__(self, operation: str, *, references: Sequence[str], reason: str, refusal: Refusal | None = None, hint: str = "") -> None:
        """Create the error.

        Args:
            operation: The operation that was called.
            references: What names the case at GLS.
            reason: Why the outcome is not known.
            refusal: What GLS answered, when an answer arrived.
            hint: What helps to find out, such as a possible cause.
        """
        named = ", ".join(references) or "none given"
        added = f". {hint}" if hint else ""
        super().__init__(
            f"{operation}: it is not known whether GLS carried this out ({reason}). References: {named}. "
            f"Do not repeat it before a person or your program has checked{added}",
            outcome=Outcome.UNKNOWN,
        )
        self.operation = operation
        self.references = tuple(references)
        self.reason = reason
        self.status = None if refusal is None else refusal.status
        self.code = None if refusal is None else refusal.code
