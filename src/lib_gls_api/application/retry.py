"""How often and how patiently a failed request is retried: counts and equal-jitter backoff.

A pure value, used by the transport for an operation and by the authenticator for a token
request.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["RetryPolicy", "retry_after"]

_DIGITS = re.compile(r"[0-9]+")
_LONGEST_WAIT_DIGITS = 15


def retry_after(header: str) -> float:
    """Return the seconds a ``Retry-After`` header asks for.

    Args:
        header: The value of the header, or the empty text.

    Returns:
        The seconds; 0 for no header, and for its other form, a date, which is not used.

    Examples:
        >>> retry_after("7"), retry_after("Wed, 01 Jan 2020 00:00:00 GMT"), retry_after("9" * 400)
        (7.0, 0.0, inf)
    """
    text = header.strip()
    if _DIGITS.fullmatch(text) is None:
        return 0.0
    # A number of this length is above every cap; int() refuses the very long ones.
    return float(text) if len(text) <= _LONGEST_WAIT_DIGITS else math.inf


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """How often and how patiently throttled and failed calls are retried.

    Attributes:
        max_retries: Retries after the first attempt (0 sends once).
        backoff_base: Seconds of the first backoff step.
        backoff_cap: Longest backoff step, and the longest wait a server may ask for, in seconds.
        jitter: Returns a number in [0, 1) that spreads each wait; tests pass a fixed one.

    Examples:
        >>> RetryPolicy(max_retries=3, backoff_base=1.0, backoff_cap=4.0).step(3)
        4.0
        >>> RetryPolicy(max_retries=3, backoff_base=1.0, backoff_cap=4.0, jitter=lambda: 0.5).wait(2)
        1.5
    """

    max_retries: int
    backoff_base: float
    backoff_cap: float
    jitter: Callable[[], float] = field(default=random.random, compare=False)

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError(f"max_retries must be 0 or more, got {self.max_retries}")
        if not 0 < self.backoff_base <= self.backoff_cap:
            raise ValueError("backoff_base must be above 0 and at most backoff_cap")

    def step(self, retry: int) -> float:
        """Return the full backoff step before retry ``retry`` (1-based), before jitter."""
        return min(self.backoff_cap, self.backoff_base * 2 ** (retry - 1))

    def wait(self, retry: int) -> float:
        """Return the wait before retry ``retry`` (1-based): half the step plus a random share of the other half."""
        step = self.step(retry)
        return step / 2 + self.jitter() * step / 2

    def wait_after(self, retry: int, *, asked: float = 0.0) -> float | None:
        """Return the wait before retry ``retry`` (1-based), or None when there is to be none.

        A server that asks for more than ``backoff_cap`` is not asked again: earlier than it said
        is too early, and that long a wait is the caller's to decide.

        Args:
            retry: The number of the retry.
            asked: The seconds the server asked for; never makes the own wait shorter.

        Returns:
            The seconds, or None after the last retry and above ``backoff_cap``.

        Examples:
            >>> policy = RetryPolicy(max_retries=1, backoff_base=1.0, backoff_cap=4.0, jitter=lambda: 1.0)
            >>> policy.wait_after(1), policy.wait_after(1, asked=3.0), policy.wait_after(1, asked=5.0), policy.wait_after(2)
            (1.0, 3.0, None, None)
        """
        if retry > self.max_retries or asked > self.backoff_cap:
            return None
        return max(self.wait(retry), asked)
