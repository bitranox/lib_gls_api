"""The largest timeout the library accepts."""

__all__ = ["MAX_TIMEOUT_SECONDS"]

#: Largest timeout accepted, in whole seconds. A socket waits with ``poll()``, which takes an int of
#: milliseconds, at most 2**31 - 1; a larger one would fail only when the socket is used, far from
#: the bad value.
MAX_TIMEOUT_SECONDS = 2147483
