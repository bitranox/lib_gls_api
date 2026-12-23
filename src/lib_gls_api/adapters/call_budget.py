"""The whole-call budget: one limit on the token requests, attempts and waits of a single call.

The open budget is held in a context variable, because the token request sits behind the
:class:`~lib_gls_api.application.ports.Authenticator` port, whose methods take no budget.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

    from ..application.ports import Clock

__all__ = ["CallBudget", "active_budget", "call_budget"]

_ACTIVE: ContextVar[CallBudget | None] = ContextVar("lib_gls_api_call_budget", default=None)


@dataclass(frozen=True, slots=True)
class CallBudget:
    """What one call may still take, measured on its clock's monotonic time.

    Attributes:
        clock: The clock the budget is measured on.
        seconds: The whole budget.
        ends_at: The monotonic time at which it is used up.

    Examples:
        >>> from lib_gls_api.adapters.clock import SystemClock
        >>> budget = CallBudget.starting(SystemClock(), seconds=600.0)
        >>> budget.allows_wait(5.0), budget.allows_wait(600.0)
        (True, False)
    """

    clock: Clock
    seconds: float
    ends_at: float

    @classmethod
    def starting(cls, clock: Clock, *, seconds: float) -> CallBudget:
        """Return a budget of ``seconds`` from now."""
        return cls(clock=clock, seconds=seconds, ends_at=clock.monotonic() + seconds)

    def remaining(self) -> float:
        """Return the seconds left; zero or less when the budget is used up."""
        return self.ends_at - self.clock.monotonic()

    def allows_wait(self, seconds: float) -> bool:
        """Return whether a wait of ``seconds`` leaves something for the request after it."""
        return seconds < self.remaining()


def active_budget() -> CallBudget | None:
    """Return the budget of the call running in this thread, or None outside a call."""
    return _ACTIVE.get()


@contextmanager
def call_budget(clock: Clock, *, seconds: float) -> Generator[CallBudget]:
    """Open a budget for the ``with`` block.

    Args:
        clock: The clock to measure on.
        seconds: The budget in seconds.

    Yields:
        The budget, also returned by :func:`active_budget` inside the block.
    """
    budget = CallBudget.starting(clock, seconds=seconds)
    token = _ACTIVE.set(budget)
    try:
        yield budget
    finally:
        _ACTIVE.reset(token)
