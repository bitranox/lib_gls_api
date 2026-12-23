"""A hard deadline: the caller gets control back after ``timeout`` seconds, always.

A socket timeout bounds each blocking read, not the whole exchange, so a peer that sends one byte
now and then keeps a request alive for ever. Running the exchange on a worker thread and waiting
for its result with a timeout bounds what the caller waits.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["call_with_deadline"]

_T = TypeVar("_T")


def call_with_deadline(work: Callable[[], _T], *, timeout: float, discard: Callable[[_T], None]) -> _T:
    """Run ``work`` on a worker thread; give the caller control back after ``timeout`` seconds.

    The worker is never waited for: after a timeout it may run on in the background until the peer
    closes or its socket's own timeout ends it. What it may still do then is for ``work`` to
    settle; an HTTP exchange asks its :class:`~lib_gls_api.application.handover.Handover` before
    it sends. The worker is a daemon thread, so it never holds up the exit of the process.

    Args:
        work: The blocking call.
        timeout: Seconds the caller waits, at most
            :data:`~lib_gls_api.domain.timeouts.MAX_TIMEOUT_SECONDS`.
        discard: Releases a result that nobody receives, because it came after the deadline or
            after an interrupt.

    Returns:
        Whatever ``work`` returned.

    Raises:
        TimeoutError: ``work`` did not finish in time.
        BaseException: Whatever ``work`` raised.

    Examples:
        >>> call_with_deadline(lambda: 42, timeout=10.0, discard=print)
        42
    """

    def drop(late: Future[_T]) -> None:
        if late.exception() is None:
            discard(late.result())

    # Not a ThreadPoolExecutor: Python joins its threads at interpreter exit, so a worker left
    # behind by a timeout would hold the process open.
    future: Future[_T] = Future()
    threading.Thread(target=_run, args=(work, future), name="lib_gls_api-http", daemon=True).start()
    try:
        return future.result(timeout=timeout)
    except BaseException:
        # Runs at once when the result arrived in the meantime, else when it arrives.
        future.add_done_callback(drop)
        raise


def _run(work: Callable[[], _T], future: Future[_T]) -> None:
    """Run ``work`` and hand its result or its exception to ``future``."""
    try:
        result = work()
    except BaseException as exc:  # handed to the waiting caller, who re-raises it
        future.set_exception(exc)
    else:
        future.set_result(result)
