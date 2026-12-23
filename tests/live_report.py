"""Shows what GLS sent when a live test fails.

The library keeps GLS's own text out of every message, because it can repeat names and addresses.
The live tests send only made-up data, and without that text a failure could not be understood.
"""

from __future__ import annotations

from lib_gls_api import ApiError, CompletedButUnreadableError, GlsError

__all__ = ["add_what_gls_sent", "what_gls_sent"]

_SHOWN_BYTES = 2000


def what_gls_sent(error: GlsError) -> str:
    """Return the error with the texts its message leaves out."""
    if isinstance(error, ApiError):
        return f"HTTP {error.status}, code {error.code}, field {error.field}, text {error.gls_message!r}, args {error.gls_args}"
    if isinstance(error, CompletedButUnreadableError):
        return f"{error}: {error.body[:_SHOWN_BYTES]!r}"
    return str(error)


def add_what_gls_sent(error: BaseException) -> None:
    """Add GLS's text to every library error behind a failure; a failed cancellation hides the first one."""
    found: BaseException | None = error
    while found is not None:
        if isinstance(found, GlsError):
            found.add_note(f"GLS sent: {what_gls_sent(found)}")
        found = found.__context__
