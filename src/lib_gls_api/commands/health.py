"""Prove that the URL, the prefix and the credentials work, without changing anything at GLS."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ..application.operations import HttpMethod, OperationRequest, OperationSpec
from ..client import GlsClient
from ..composition import create_transport
from ..domain.errors import ApiError, AuthenticationError, GlsError, PermissionDeniedError, UnexpectedResponseError, UnknownPathError

if TYPE_CHECKING:
    from ..adapters.transport import ShipItTransport
    from ..config import GlsSettings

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


def check_health(settings: GlsSettings) -> HealthReport:
    """Ask GLS for tomorrow's parcels, and the version page when its path is set.

    An answer of success counts, and so does a refusal that carries a GLS code other than an
    access refusal, because only an authenticated backend sends one. HTTP 401 is always an access
    refusal, whatever the code.

    Args:
        settings: The settings.

    Returns:
        The report.

    Raises:
        GlsError: The settings, the connection or the credentials do not work.
    """
    report = HealthReport()
    transport = create_transport(settings)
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
        if settings.info_path is not None:
            _add_info(report, transport, path=settings.info_path)
    return report


def _add_info(report: HealthReport, transport: ShipItTransport, *, path: str) -> None:
    spec = OperationSpec("info", method=HttpMethod.GET, path=path, repeatable=True, prefixed=False)
    try:
        answer = transport.call(OperationRequest(spec))
    except UnknownPathError:
        report.warnings.append("there is no version page; check info_path")
        report.skipped.append("info")
        return
    except GlsError as error:
        report.warnings.append(f"the version page cannot be read: {error}")
        report.skipped.append("info")
        return
    text = answer.body[: 4 * _LONGEST_INFO].decode("utf-8", errors="replace")[:_LONGEST_INFO]
    report.data["info"] = "".join(char if char.isprintable() else "?" for char in text).strip()
