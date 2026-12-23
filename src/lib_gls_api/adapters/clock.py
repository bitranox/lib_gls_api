"""The real clock behind the :class:`~lib_gls_api.application.ports.Clock` port."""

from __future__ import annotations

import time

__all__ = ["SystemClock"]


class SystemClock:
    """Monotonic time and sleeping, from the operating system.

    Examples:
        >>> clock = SystemClock()
        >>> clock.monotonic() <= clock.monotonic()
        True
    """

    def monotonic(self) -> float:
        """Return :func:`time.monotonic`."""
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        """Sleep ``seconds`` (nothing for zero or less)."""
        if seconds > 0:
            time.sleep(seconds)
