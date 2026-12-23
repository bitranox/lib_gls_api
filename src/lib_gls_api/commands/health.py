"""Prove that the URL, the prefix and the credentials work, without changing anything at GLS."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ..application.operations import OperationRequest, version_page
from ..client import GlsClient
from ..domain.errors import ApiError, AuthenticationError, GlsError, PermissionDeniedError, UnexpectedResponseError, UnknownPathError
from ..domain.text import printable

if TYPE_CHECKING:
    from ..application.ports import GlsTransport

__all__ = ["HealthReport", "check_health"]

_LONGEST_INFO = 200
_UNAUTHORIZED = 401


class HealthReport:
    """What a health check found.

    Attributes:
        data: What to show.
        warnings: What could not be checked, in words.
        skipped: The names of those checks.
    """

    def __init__(self) -> None:
        """Start a report of a backend that answered."""
        self.data: dict[str, object] = {"reached": True}
        self.warnings: list[str] = []
        self.skipped: list[str] = []


def check_health(transport: GlsTransport, *, info_path: str | None) -> HealthReport:
    """Ask GLS for tomorrow's parcels, and the version page when its path is set.

    An answer of success counts, and so does a refusal that carries a GLS code other than an
    access refusal, because only an authenticated backend sends one. HTTP 401 is always an access
    refusal, whatever the code.

    Args:
        transport: The transport; it is closed afterwards.
        info_path: The path of the version page, or None to leave it out.

    Returns:
        The report.

    Raises:
        GlsError: The connection or the credentials do not work.
    """
    report = HealthReport()
    with GlsClient(transport) as client:
        tomorrow = datetime.now(tz=UTC).astimezone().date() + timedelta(days=1)
        try:
            client.find_parcels(date_from=tomorrow, date_to=tomorrow)
        except UnexpectedResponseError:
            report.warnings.append("GLS answered, but the answer cannot be read")
        except ApiError as error:
            if error.code is None or error.status == _UNAUTHORIZED or isinstance(error, (AuthenticationError, PermissionDeniedError)):
                raise
            report.data["refusal_code"] = str(error.code)
        if info_path is not None:
            _add_info(report, transport, path=info_path)
    return report


def _add_info(report: HealthReport, transport: GlsTransport, *, path: str) -> None:
    try:
        answer = transport.call(OperationRequest(version_page(path)))
    except UnknownPathError:
        report.warnings.append("there is no version page; check info_path")
        report.skipped.append("info")
        return
    except GlsError as error:
        report.warnings.append(f"the version page cannot be read: {error}")
        report.skipped.append("info")
        return
    text = answer.body[: 4 * _LONGEST_INFO].decode("utf-8", errors="replace")[:_LONGEST_INFO]
    report.data["info"] = printable(text).strip()
