"""Decides which GLS addresses the live tests may use; they create real parcels."""

from __future__ import annotations

import re
import urllib.parse

__all__ = ["names_a_test_system"]

_TEST_WORD = re.compile(r"sandbox|test[0-9]*")


def names_a_test_system(base_url: str) -> bool:
    """Return whether a whole word of the host is ``sandbox`` or ``test``, with a number or without.

    ``latest`` and ``contest`` hold the letters too, but can be production.
    """
    host = urllib.parse.urlsplit(base_url).hostname or ""
    return any(_TEST_WORD.fullmatch(word) for word in re.split(r"[^a-z0-9]+", host))
