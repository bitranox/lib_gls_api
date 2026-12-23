"""One decision between a caller and its worker: does the request leave, or did the caller give up first?"""

from __future__ import annotations

import threading

__all__ = ["Handover", "SendRecord"]


class Handover:
    """Settles, once and for both sides, whether a request is sent.

    The worker calls :meth:`claim` just before the first byte leaves; the caller calls
    :meth:`abandon` when it stops waiting. Whoever is first decides. So a caller that is told
    "not sent" can rely on it, also when its worker is still busy with a name lookup.

    Examples:
        >>> first, second = Handover(), Handover()
        >>> first.claim(), first.abandon(), first.sent
        (True, None, True)
        >>> second.abandon(), second.claim(), second.sent
        (None, False, False)
    """

    def __init__(self) -> None:
        """Start with a request that is not sent and a caller that waits."""
        self._lock = threading.Lock()
        self._sent = False
        self._abandoned = False

    def claim(self) -> bool:
        """Mark the request as sent; return False, and leave it unsent, when nobody waits any more."""
        with self._lock:
            self._sent = self._sent or not self._abandoned
            return not self._abandoned

    def abandon(self) -> None:
        """Say that nobody waits any more; after this an unsent request stays unsent."""
        with self._lock:
            self._abandoned = True

    @property
    def sent(self) -> bool:
        """Whether the first byte may have left; final once the caller has abandoned the request."""
        with self._lock:
            return self._sent

    @property
    def abandoned(self) -> bool:
        """Whether nobody waits any more."""
        with self._lock:
            return self._abandoned


class SendRecord:
    """Tells who made a call, also after an interrupt, whether its request was sent.

    A call can take several attempts, each with a :class:`Handover` of its own. Only an attempt
    that was not sent is followed by another one of a write, so the last one decides.

    Attributes:
        last: The latest attempt, or None before the first.

    Examples:
        >>> record = SendRecord()
        >>> record.sent
        False
        >>> record.last = Handover()
        >>> record.last.claim(), record.sent
        (True, True)
    """

    def __init__(self) -> None:
        """Start before the first attempt."""
        self.last: Handover | None = None

    @property
    def sent(self) -> bool:
        """Whether the request of the latest attempt may have left."""
        return self.last is not None and self.last.sent
