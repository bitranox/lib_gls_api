"""Reads JSON text."""

from __future__ import annotations

from typing import cast

import pydantic_core

__all__ = ["read_json"]


def read_json(text: bytes | str) -> object:
    """Return the value of a JSON text.

    ``NaN`` and ``Infinity`` are refused. A number too large for a float, such as ``1e400``, still
    becomes infinity: refusing it would cost the caller everything else in the answer.

    Args:
        text: The whole text.

    Returns:
        The value, made of the plain Python types.

    Raises:
        ValueError: The text is not JSON, or nested too deeply.

    Examples:
        >>> read_json(b'{"TrackID": "ABCD1234"}')
        {'TrackID': 'ABCD1234'}
        >>> read_json("NaN")
        Traceback (most recent call last):
        ...
        ValueError: expected value at line 1 column 1
    """
    # The string cache grows with every distinct text, for the life of the process.
    return cast("object", pydantic_core.from_json(text, allow_inf_nan=False, cache_strings=False))
